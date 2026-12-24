"""Procrastinate on a real Postgres: a job is inserted in the request's own transaction, a worker consumes it, stalled jobs come back,
and migration 0013 creates (and removes) its tables."""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from app.config import Settings
from app.db import SessionLocal, engine
from app.grader.fake import FakeProvider
from app.jobs import dispatch, tasks
from app.jobs.procrastinate_app import app as papp
from app.jobs.worker import retry_stalled_jobs
from app.models import Exam, Question, Rubric, Student, Submission, SubmissionStatus
from app.storage import LocalStorage
from tests.test_import import make_pdf

pytestmark = pytest.mark.postgres
SETTINGS = Settings(claude_model="m", render_dpi=50)


class Blocked(FakeProvider):
    until: datetime | None = None

    def blocked_until(self):
        return self.until


@pytest.fixture()
def rt(tmp_path):
    provider = Blocked()
    tasks.set_runtime(tasks.Runtime(provider, LocalStorage(tmp_path), SETTINGS, SessionLocal, "w1"))
    yield tasks.get_runtime()
    tasks.set_runtime(None)


def seed(rt, status=SubmissionStatus.uploaded):
    with SessionLocal() as s:
        exam = Exam(name="E")
        s.add(exam)
        s.flush()
        s.add(Rubric(exam_id=exam.id, version=1, questions=[Question(number="1", max_points=4), Question(number="2", max_points=6)]))
        st = Student(external_id="s1")
        s.add(st)
        s.flush()
        rt.storage.save("a.pdf", make_pdf(2))
        sub = Submission(exam_id=exam.id, student_id=st.id, pdf_path="a.pdf", status=status)
        s.add(sub)
        s.commit()
        return sub.id


def jobs():
    with engine.connect() as c:
        return c.execute(text("SELECT task_name, status, queueing_lock, attempts, scheduled_at FROM procrastinate_jobs ORDER BY id")).all()


async def _work():
    async with papp.open_async():
        await papp.run_worker_async(wait=False, concurrency=1, install_signal_handlers=False)


def queue_it(sid):
    with SessionLocal() as db:
        db.get(Submission, sid).status = SubmissionStatus.queued
        dispatch.enqueue_grading(db, [sid])
        db.commit()


def test_the_job_commits_or_rolls_back_with_the_row(rt):
    sid = seed(rt)
    with SessionLocal() as db:
        db.get(Submission, sid).status = SubmissionStatus.queued
        dispatch.enqueue_grading(db, [sid])
        db.rollback()  # the request failed after deferring
    assert jobs() == []
    queue_it(sid)
    with SessionLocal() as db:  # a second request for the same row: the queueing lock keeps it to one waiting job
        dispatch.enqueue_grading(db, [sid])
        db.commit()
    assert [(j.task_name, j.status, j.queueing_lock) for j in jobs()] == [("grade_submission", "todo", f"grade:{sid}")]


def test_a_worker_consumes_the_job_and_the_domain_row_ends_graded(rt):
    sid = seed(rt)
    queue_it(sid)
    asyncio.run(_work())
    with SessionLocal() as db:
        assert db.get(Submission, sid).status == SubmissionStatus.ready_for_review
    assert [j.status for j in jobs()] == ["succeeded"]


def test_quota_pause_reschedules_the_job_and_keeps_the_row_queued(rt):
    sid = seed(rt)
    queue_it(sid)
    until = datetime.now(timezone.utc) + timedelta(hours=1)
    rt.provider.until = until
    asyncio.run(_work())
    with SessionLocal() as db:
        assert db.get(Submission, sid).status == SubmissionStatus.queued
    (j,) = jobs()
    assert j.status == "todo" and j.attempts == 1 and abs((j.scheduled_at - until).total_seconds()) < 5


def test_reconcile_defers_a_queued_row_whose_job_is_gone(rt):
    seed(rt, status=SubmissionStatus.queued)  # e. requeued by the orphan sweep
    assert jobs() == []

    async def go():
        async with papp.open_async():
            return await dispatch.reconcile()

    assert asyncio.run(go()) == 1 and asyncio.run(go()) == 0
    assert len(jobs()) == 1


def test_a_job_left_doing_by_a_dead_worker_is_retried(rt):
    sid = seed(rt)
    queue_it(sid)
    with engine.begin() as c:
        c.execute(text("UPDATE procrastinate_jobs SET status = 'doing'"))  # fetched by a worker that then died (no worker row)

    async def go():
        async with papp.open_async():
            return await retry_stalled_jobs()

    assert asyncio.run(go()) == 1
    assert [j.status for j in jobs()] == ["todo"]


def test_the_migration_creates_and_removes_the_queue_tables():
    from alembic import command
    from alembic.config import Config

    def tables():
        with engine.connect() as c:
            return {r[0] for r in c.execute(text("SELECT tablename FROM pg_tables WHERE tablename LIKE 'procrastinate\\_%'"))}

    assert {"procrastinate_jobs", "procrastinate_workers", "procrastinate_events", "procrastinate_periodic_defers"} <= tables()
    cfg = Config("alembic.ini")
    command.downgrade(cfg, "0012")
    try:
        assert tables() == set()
        with engine.connect() as c:
            assert c.execute(text("SELECT count(*) FROM pg_proc WHERE proname LIKE 'procrastinate\\_%'")).scalar() == 0
    finally:
        command.upgrade(cfg, "head")
    assert "procrastinate_jobs" in tables()
    command.check(cfg)  # the queue tables are not drift
