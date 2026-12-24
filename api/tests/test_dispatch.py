"""Procrastinate dispatch on an in-memory connector: routes defer a job where rows become `queued`, tasks claim their row and run the
existing process functions, a quota pause reschedules instead of grading. (Real Postgres: tests_pg/test_procrastinate.py.)"""

import asyncio
from datetime import datetime, timedelta, timezone

import procrastinate
import pytest
from procrastinate.testing import InMemoryConnector

from app.config import Settings
from app.grader.fake import FakeProvider
from app.jobs import dispatch, tasks
from app.jobs.procrastinate_app import app
from app.models import Grade, GradeStatus, SplitJob, Submission, SubmissionStatus
from tests.support import TestSession, client, login  # noqa: F401  (fixtures)
from tests.test_exams_scoping import make_exam  # noqa: F401
from tests.test_jobs import seed, storage, tables  # noqa: F401  (fixtures and helpers)

SETTINGS = Settings(claude_model="default-model", render_dpi=50)


class Blocked(FakeProvider):
    until: datetime | None = None

    def blocked_until(self):
        return self.until


@pytest.fixture()
def conn(storage):
    connector = InMemoryConnector()
    provider = Blocked()
    tasks.set_runtime(tasks.Runtime(provider, storage, SETTINGS, TestSession, "w1"))
    dispatch.force_enabled(True)
    with app.replace_connector(connector):
        connector.provider = provider  # type: ignore[attr-defined]
        yield connector
    dispatch.force_enabled(False)
    tasks.set_runtime(None)


def drain():
    """Run every job that is due, then return (what a worker with wait=False does)."""
    asyncio.run(app.run_worker_async(wait=False, concurrency=1, install_signal_handlers=False))
    c = app.connector
    c.on_notification, c.notify_channels, c._loop = None, [], None  # type: ignore[attr-defined]  # belonged to the loop that just ended


def jobs_of(conn, task):
    return [j for j in conn.jobs.values() if j["task_name"] == task]


def status_of(sid):
    with TestSession() as s:
        return s.get(Submission, sid).status


def test_queue_endpoint_defers_one_job_per_paper_and_the_worker_grades_them(client, conn):
    exam_id, ids = seed_uploaded(client)
    assert client.post(f"/exams/{exam_id}/queue").json() == {"queued": 2}
    jobs = jobs_of(conn, "grade_submission")
    assert sorted(j["args"]["submission_id"] for j in jobs) == sorted(ids)
    assert {j["queueing_lock"] for j in jobs} == {f"grade:{i}" for i in ids}
    drain()
    assert [status_of(i) for i in ids] == [SubmissionStatus.ready_for_review] * 2
    assert all(j["status"] == "succeeded" for j in conn.jobs.values())


def seed_uploaded(client, n=2):
    login(client, "admin@x.io")
    import tempfile
    from pathlib import Path

    from app.storage import LocalStorage

    st = LocalStorage(Path(tempfile.mkdtemp()))
    tasks.get_runtime().storage = st
    exam_id, ids = seed(st, status=SubmissionStatus.uploaded, n_subs=n)
    return exam_id, ids


def test_a_second_request_for_the_same_row_adds_no_second_waiting_job(client, conn):
    exam_id, (sid, _) = seed_uploaded(client)
    with TestSession() as db:
        dispatch.enqueue_grading(db, [sid])
        dispatch.enqueue_grading(db, [sid])
        db.commit()
    assert len(jobs_of(conn, "grade_submission")) == 1


def test_reconcile_defers_queued_rows_that_have_no_job_and_is_idempotent(client, conn):
    _, ids = seed_uploaded(client)
    with TestSession() as s:
        for sub in s.query(Submission):
            sub.status = SubmissionStatus.queued
        s.commit()
    assert asyncio.run(dispatch.reconcile(TestSession)) == 2
    assert asyncio.run(dispatch.reconcile(TestSession)) == 0
    drain()
    assert [status_of(i) for i in ids] == [SubmissionStatus.ready_for_review] * 2


def test_a_task_for_a_row_that_is_no_longer_queued_does_nothing(client, conn):
    _, (sid, _) = seed_uploaded(client)  # status uploaded: never queued
    asyncio.run(tasks.grade_submission.defer_async(submission_id=sid))
    drain()
    assert status_of(sid) == SubmissionStatus.uploaded


def test_quota_pause_keeps_the_row_queued_and_reschedules_the_job_for_when_the_limit_lifts(client, conn):
    exam_id, ids = seed_uploaded(client, n=1)
    client.post(f"/exams/{exam_id}/queue")
    until = datetime.now(timezone.utc) + timedelta(hours=2)
    conn.provider.until = until
    drain()
    assert status_of(ids[0]) == SubmissionStatus.queued  # not claimed, not failed
    (job,) = jobs_of(conn, "grade_submission")
    assert job["status"] == "todo" and job["attempts"] == 1
    assert abs((job["scheduled_at"] - until).total_seconds()) < 5
    # limit lifted and the time came: the very same job runs
    conn.provider.until = None
    job["scheduled_at"] = datetime.now(timezone.utc) - timedelta(seconds=1)
    drain()
    assert status_of(ids[0]) == SubmissionStatus.ready_for_review


def test_question_regrade_is_deferred_per_paper_and_resets_the_grade_to_pending(client, conn):
    exam_id, (sid,) = seed_uploaded(client, n=1)
    client.post(f"/exams/{exam_id}/queue")
    drain()
    with TestSession() as s:
        gids = [g.id for g in s.query(Grade).filter(Grade.submission_id == sid)]
        for g in s.query(Grade):
            g.status, g.final_score = GradeStatus.reviewed, 1
        s.commit()
    for gid in gids:
        assert client.post(f"/grades/{gid}/regrade", json={"force": True}).status_code == 200
    jobs = jobs_of(conn, "regrade_questions")
    assert len(jobs) == 1 and jobs[0]["queueing_lock"] == f"regrade:{sid}"  # two questions, one job
    drain()
    with TestSession() as s:
        grades = list(s.query(Grade).filter(Grade.submission_id == sid))
        assert [g.status for g in grades] == [GradeStatus.pending] * 2
        assert all(g.regrade_status is None and g.final_score is None for g in grades)


def test_split_jobs_are_deferred(client, conn):
    exam_id, _ = seed_uploaded(client, n=1)
    with TestSession() as s:
        job = SplitJob(exam_id=exam_id, token="t", filename="f.pdf", pdf_path="p", page_count=1)
        s.add(job)
        s.flush()
        dispatch.enqueue_splits(s, [job.id])
        s.commit()
        jid = job.id
    (j,) = jobs_of(conn, "split_pdf")
    assert j["args"] == {"job_id": jid} and j["queueing_lock"] == f"split:{jid}"


def test_the_schema_migration_matches_the_installed_procrastinate():
    """0013 applies the schema bundled with procrastinate: moving the pin needs a new migration with its sql/migrations."""
    import runpy
    from pathlib import Path

    ns = runpy.run_path(str(Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0013_procrastinate.py"))
    assert procrastinate.__version__.startswith(ns["PROCRASTINATE_SCHEMA"] + "."), (
        "procrastinate was upgraded: add an Alembic revision applying its sql/migrations, then update PROCRASTINATE_SCHEMA"
    )
