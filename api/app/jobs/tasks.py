"""Procrastinate tasks: thin wrappers over queue.process / process_regrade / process_split.

Each task claims its row with a conditional UPDATE (status queued -> grading ...), so a job that is delivered twice, or whose row was
deleted, requeued or finished meanwhile, does nothing. The domain status columns (and claimed_by/claimed_at) stay what the UI shows
and what restart recovery uses. While the plan's usage limit is exhausted a task claims nothing: it reschedules itself for the
moment the limit lifts, and the row stays `queued`.
"""

import logging
import os
import socket
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import SessionLocal
from app.grader import GraderProvider, get_provider
from app.jobs import queue
from app.jobs.procrastinate_app import QuotaBlocked, QuotaRetry, app
from app.storage import Storage, get_storage

log = logging.getLogger("worker.tasks")


def worker_id() -> str:
    """Identifies this worker for restart recovery. Containers have unique, restart-stable hostnames."""
    return os.environ.get("WORKER_ID") or socket.gethostname()


@dataclass
class Runtime:
    provider: GraderProvider
    storage: Storage
    settings: Settings
    session_factory: Callable[[], Session] = SessionLocal
    worker_id: str = ""


_runtime: Runtime | None = None


def set_runtime(rt: Runtime | None) -> None:
    global _runtime
    _runtime = rt


def get_runtime() -> Runtime:
    """Built on first use in the worker process (the API never runs tasks), or set by tests."""
    global _runtime
    if _runtime is None:
        s = get_settings()
        _runtime = Runtime(get_provider(s), get_storage(), s, SessionLocal, worker_id())
    return _runtime


def _pause_while_blocked(rt: Runtime) -> None:
    until = rt.provider.blocked_until()
    if until is not None:
        log.warning("Claude usage limit reached; job waits until %s", until.isoformat(timespec="minutes"))
        raise QuotaBlocked(max(until if until.tzinfo else until.replace(tzinfo=timezone.utc), datetime.now(timezone.utc) + timedelta(seconds=5)))


@app.task(name="grade_submission", retry=QuotaRetry())
def grade_submission(submission_id: int) -> None:
    rt = get_runtime()
    _pause_while_blocked(rt)
    with rt.session_factory() as db:
        sub = queue.claim_submission(db, submission_id, rt.worker_id)
        if sub is None:
            log.info("submission %s is not queued any more; nothing to do", submission_id)
            return
        log.info("grading submission %s", sub.id)
        queue.process(db, sub, rt.provider, rt.storage, rt.settings)
        log.info("submission %s -> %s", sub.id, sub.status.value)


@app.task(name="regrade_questions", retry=QuotaRetry())
def regrade_questions(submission_id: int) -> None:
    """Every queued single-question re-evaluation of one paper (grouped by rubric version, one model call per group)."""
    rt = get_runtime()
    _pause_while_blocked(rt)
    with rt.session_factory() as db:
        while True:
            grades = queue.claim_next_regrade(db, rt.worker_id, submission_id)
            if not grades:
                return
            log.info("re-evaluating %d question(s) of submission %s", len(grades), submission_id)
            queue.process_regrade(db, grades, rt.provider, rt.storage, rt.settings)
            _pause_while_blocked(rt)  # the call just made may have used up the limit; leave the rest queued (the retry finds them)


@app.task(name="split_pdf", retry=QuotaRetry())
def split_pdf(job_id: int) -> None:
    rt = get_runtime()
    _pause_while_blocked(rt)
    with rt.session_factory() as db:
        job = queue.claim_split_job(db, job_id, rt.worker_id)
        if job is None:
            log.info("split job %s is not queued any more; nothing to do", job_id)
            return
        log.info("splitting PDF job %s (exam %s)", job.id, job.exam_id)
        queue.process_split(db, job, rt.provider, rt.storage, rt.settings)
        log.info("split job %s -> %s", job.id, job.status.value)
