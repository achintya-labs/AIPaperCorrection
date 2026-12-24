"""The worker process. On Postgres it is a Procrastinate worker (jobs/tasks.py), plus a maintenance loop that keeps the domain rows and
the job table in step. On SQLite (tests, local development), which Procrastinate does not support, it polls the queue tables."""

import asyncio
import logging
import signal
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from app.config import Settings, get_settings
from app.db import SessionLocal, engine, is_sqlite
from app.grader import GraderProvider, get_provider
from app.jobs import dispatch, queue
from app.jobs.procrastinate_app import app
from app.jobs.tasks import get_runtime, worker_id
from app.logs import configure_logging
from app.storage import Storage, get_storage
from app.telemetry import setup_tracing

log = logging.getLogger("worker")
_last_block_log = 0.0


def run_once(
    provider: GraderProvider,
    storage: Storage,
    settings: Settings,
    session_factory=SessionLocal,
    wid: str | None = None,
) -> bool:
    """Claim and process a single job (grading, a single-question re-evaluation or PDF auto-split). Returns False if the queues were
    empty or the plan's usage limit is known to be exhausted."""
    global _last_block_log
    until = provider.blocked_until()
    if until is not None:  # the plan's usage limit is used up (as the last call reported): leave the jobs queued
        if time.monotonic() - _last_block_log > 300:
            _last_block_log = time.monotonic()
            log.warning("Claude usage limit reached; not taking jobs until %s (restart the worker to clear this)", until.isoformat(timespec="minutes"))
        return False
    wid_val = wid or worker_id()
    with session_factory() as db:
        sub = queue.claim_next(db, wid_val)
        if sub is not None:
            log.info("grading submission %s", sub.id)
            queue.process(db, sub, provider, storage, settings)
            log.info("submission %s -> %s", sub.id, sub.status.value)
            return True
        regrade = queue.claim_next_regrade(db, wid_val)
        if regrade:
            log.info("re-evaluating %d question(s) of submission %s", len(regrade), regrade[0].submission_id)
            queue.process_regrade(db, regrade, provider, storage, settings)
            return True
        split_job = queue.claim_next_split(db, wid_val)
        if split_job is not None:
            log.info("splitting PDF job %s (exam %s)", split_job.id, split_job.exam_id)
            queue.process_split(db, split_job, provider, storage, settings)
            log.info("split job %s -> %s", split_job.id, split_job.status.value)
            return True
        return False


def _loop(stop: threading.Event, step: Callable[[], bool], poll: float) -> None:
    while not stop.is_set():
        try:
            busy = step()
        except Exception:
            log.exception("worker step failed")
            busy = False
        if not busy:
            stop.wait(poll)


def main() -> None:
    configure_logging()
    setup_tracing("paper-grader-worker", engine=engine)  # no-op unless OTEL_EXPORTER_OTLP_ENDPOINT is set
    if is_sqlite(engine):
        log.warning("SQLite: no Procrastinate; polling the queue tables (development only)")
        _main_polling()
    else:
        asyncio.run(_amain(get_settings()))


STALLED_WORKER_SECONDS = 30.0
MAINTENANCE_SECONDS = 60.0


def stale_after(settings: Settings) -> timedelta:
    """A job can legitimately run for timeout * attempts; anything older was orphaned."""
    return timedelta(seconds=settings.grader_timeout_seconds * settings.grader_max_attempts + 120)


async def retry_stalled_jobs() -> int:
    """Procrastinate jobs left `doing` by a worker that stopped sending heartbeats go back to `todo`. The task then claims nothing
    unless the domain row is `queued` again (recover_own / recover_stale do that); reconcile covers the rest."""
    jm = app.job_manager
    await jm.prune_stalled_workers(STALLED_WORKER_SECONDS)
    n = 0
    for job in await jm.get_stalled_jobs(seconds_since_heartbeat=STALLED_WORKER_SECONDS):
        assert job.id is not None
        try:
            await jm.retry_job_by_id_async(job.id, retry_at=datetime.now(timezone.utc))
            n += 1
        except Exception:  # e.g. another job for the same row is already waiting: this one has no purpose left
            from procrastinate import jobs as pjobs

            await jm.finish_job_by_id_async(job.id, status=pjobs.Status.FAILED, delete_job=False)
            log.info("stalled job %s superseded by a waiting one", job.id)
    if n:
        log.warning("retried %d stalled job(s) of workers that died", n)
    return n


async def maintenance(settings: Settings, every: float = MAINTENANCE_SECONDS) -> None:
    """Every minute: requeue orphaned rows (the old stale sweep), retry stalled Procrastinate jobs, defer jobs for queued rows without one.
    Runs beside the job slots, so a long grading never delays it."""
    stale = stale_after(settings)
    while True:
        await asyncio.sleep(every)
        try:
            def sweep() -> int:
                with SessionLocal() as db:
                    return queue.recover_stale(db, stale)

            n = await asyncio.to_thread(sweep)
            if n:
                log.warning("requeued %d stale job(s)", n)
            await retry_stalled_jobs()
            await dispatch.reconcile()
        except Exception:
            log.exception("maintenance failed")


def _wait_for_schema(attempts: int = 90) -> None:
    """After a host restart the database may still be starting, or the api may not have migrated yet (it creates Procrastinate's tables)."""
    for _ in range(attempts):
        try:
            with engine.connect() as c:
                if c.execute(text("SELECT to_regclass('procrastinate_jobs')")).scalar() is not None:
                    return
            log.info("waiting for the api to migrate the database")
        except Exception as e:
            log.info("database not ready (%s); retrying", type(e).__name__)
        time.sleep(2)
    raise RuntimeError("database schema never became ready (is the api migrating?)")


async def _amain(settings: Settings) -> None:
    rt = get_runtime()
    wid = rt.worker_id
    await asyncio.to_thread(_wait_for_schema)
    async with app.open_async():
        # Rows this worker had claimed before it was restarted go back to queued at once (its threads are gone), then get a job.
        def own() -> int:
            with SessionLocal() as db:
                return queue.recover_own(db, wid)

        n = await asyncio.to_thread(own)
        if n:
            log.warning("requeued %d job(s) orphaned by a previous run of worker %s", n, wid)
        await dispatch.reconcile()
        side = asyncio.create_task(maintenance(settings), name="maintenance")
        log.info("worker up: provider=%s concurrency=%d (procrastinate)", rt.provider.name, settings.worker_concurrency)
        try:
            await app.run_worker_async(
                concurrency=settings.worker_concurrency,
                name=wid,
                fetch_job_polling_interval=settings.job_poll_seconds,
                update_heartbeat_interval=10.0,
                stalled_worker_timeout=STALLED_WORKER_SECONDS,
            )
        finally:
            side.cancel()


def _main_polling() -> None:
    settings = get_settings()
    provider, storage = get_provider(settings), get_storage()
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())

    wid = worker_id()
    # After a host restart the database may still be starting; retry for about a minute.
    for attempt in range(30):
        try:
            with SessionLocal() as db:
                n = queue.recover_own(db, wid)
            if n:
                log.warning("requeued %d job(s) orphaned by a previous run of worker %s", n, wid)
            break
        except Exception as e:
            if attempt == 29 or stop.is_set():
                # The periodic stale-job sweep will still catch them, just later.
                log.exception("could not recover own jobs at start-up")
                break
            log.info("database not ready (%s); retrying", type(e).__name__)
            stop.wait(2)

    stale = stale_after(settings)

    def recover() -> bool:
        with SessionLocal() as db:
            n = queue.recover_stale(db, stale)
        if n:
            log.warning("requeued %d stale job(s)", n)
        return False

    threads = [
        threading.Thread(
            target=_loop,
            args=(stop, lambda: run_once(provider, storage, settings, wid=wid), settings.job_poll_seconds),
            name=f"grader-{i}",
        )
        for i in range(settings.worker_concurrency)
    ]
    threads.append(threading.Thread(target=_loop, args=(stop, recover, 60), name="recovery"))
    log.info("worker up: provider=%s concurrency=%d", provider.name, settings.worker_concurrency)
    for t in threads:
        t.start()
    while not stop.is_set():
        time.sleep(0.5)
    for t in threads:
        t.join()


if __name__ == "__main__":
    main()
