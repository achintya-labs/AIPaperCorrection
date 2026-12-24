"""Hand rows that became `queued` to Procrastinate, and find the ones that were missed.

enqueue_*: called by the routes right before their commit. On Postgres the job is inserted on the request's own connection, so the
row and its job commit (or roll back) together. A queueing lock (one waiting job per row) makes a second request for the same row
a no-op. reconcile(): the worker defers a job for every row still `queued` without a waiting one (crash safety: a row requeued by
the orphan sweep, a job lost to a failed task, an older version without Procrastinate).

SQLite (tests, local development) has no Procrastinate: nothing is deferred and the worker polls (jobs/worker.py)."""

import asyncio
import logging
from collections.abc import Callable, Iterable

from procrastinate import exceptions as pexc
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import SessionLocal, is_sqlite
from app.jobs.tasks import grade_submission, regrade_questions, split_pdf
from app.models import Grade, SplitJob, SplitJobStatus, Submission, SubmissionStatus

log = logging.getLogger("worker.dispatch")

_force = False


def force_enabled(on: bool) -> None:
    """Tests: defer even though the database is SQLite (the test replaces the app's connector with an InMemoryConnector)."""
    global _force
    _force = on


def enabled(db: Session) -> bool:
    return _force or not is_sqlite(db.get_bind())


def _conn(db: Session):
    """The request's own psycopg connection, so the job is inserted in the same transaction as the status change."""
    if _force:
        return None
    db.flush()
    return db.connection().connection.driver_connection


def _defer(db: Session, task, lock: str, **kwargs) -> bool:
    try:
        with db.begin_nested():  # a lock conflict must only undo itself, not the whole request
            task.configure(queueing_lock=lock, connection=_conn(db)).defer(**kwargs)
        return True
    except pexc.AlreadyEnqueued:
        return False  # a job for this row is already waiting; it will find the new state when it runs


def enqueue_grading(db: Session, submission_ids: Iterable[int]) -> None:
    if enabled(db):
        for i in submission_ids:
            _defer(db, grade_submission, f"grade:{i}", submission_id=i)


def enqueue_regrades(db: Session, submission_ids: Iterable[int]) -> None:
    """One job per paper: it takes every queued question of that paper (grouped per rubric version)."""
    if enabled(db):
        for i in sorted(set(submission_ids)):
            _defer(db, regrade_questions, f"regrade:{i}", submission_id=i)


def enqueue_splits(db: Session, job_ids: Iterable[int]) -> None:
    if enabled(db):
        for i in job_ids:
            _defer(db, split_pdf, f"split:{i}", job_id=i)


def pending(session_factory: Callable[[], Session] = SessionLocal) -> tuple[list[int], list[int], list[int]]:
    """(papers to grade, papers with questions to re-evaluate, split jobs) that are `queued` in the domain tables."""
    with session_factory() as db:
        subs = list(db.scalars(select(Submission.id).where(Submission.status == SubmissionStatus.queued).order_by(Submission.id)))
        regrades = list(db.scalars(select(Grade.submission_id).where(Grade.regrade_status == "queued").distinct().order_by(Grade.submission_id)))
        splits = list(db.scalars(select(SplitJob.id).where(SplitJob.status == SplitJobStatus.queued).order_by(SplitJob.id)))
    return subs, regrades, splits


async def reconcile(session_factory: Callable[[], Session] = SessionLocal) -> int:
    """Defer a job for every queued row that has none waiting. Returns how many were added."""
    subs, regrades, splits = await asyncio.to_thread(pending, session_factory)
    added = 0
    for task, lock, key, ids in (
        (grade_submission, "grade", "submission_id", subs),
        (regrade_questions, "regrade", "submission_id", regrades),
        (split_pdf, "split", "job_id", splits),
    ):
        for i in ids:
            try:
                await task.configure(queueing_lock=f"{lock}:{i}").defer_async(**{key: i})
                added += 1
            except pexc.AlreadyEnqueued:
                pass
    if added:
        log.warning("deferred %d queued row(s) that had no job waiting", added)
    return added
