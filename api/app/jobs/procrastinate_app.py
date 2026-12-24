"""The Procrastinate app: the job dispatcher (it replaced the SKIP LOCKED polling loop). The domain status columns stay the truth the
UI reads; a Procrastinate job only says "this row needs working on" (see dispatch.py, tasks.py and docs/architecture.md)."""

from datetime import datetime, timezone

import procrastinate
from procrastinate import RetryDecision, testing
from sqlalchemy.engine import make_url

from app.config import get_settings
from app.db import is_sqlite


class QuotaBlocked(Exception):
    """The Claude plan's usage limit is used up until `until`: the job waits (stays queued) instead of failing."""

    def __init__(self, until: datetime):
        super().__init__(f"Claude usage limit reached until {until.isoformat(timespec='minutes')}")
        self.until = until if until.tzinfo else until.replace(tzinfo=timezone.utc)


class QuotaRetry(procrastinate.BaseRetryStrategy):
    """Only a quota pause is retried (at the moment the limit lifts, without a limit on the attempts). Any other exception ends the job:
    the domain code already marks papers `failed` itself, so a real exception here is a bug or an outage worth seeing in the job list."""

    def get_retry_decision(self, *, exception: BaseException, job) -> RetryDecision | None:
        if isinstance(exception, QuotaBlocked):
            return RetryDecision(retry_at=exception.until)
        return None


def conninfo(database_url: str) -> str:
    """The SQLAlchemy URL (postgresql+psycopg://...) as a plain libpq/psycopg connection string."""
    return make_url(database_url).set(drivername="postgresql").render_as_string(hide_password=False)


def make_connector(database_url: str, concurrency: int):
    if is_sqlite(database_url):
        # Procrastinate is Postgres-only. SQLite (tests, local development) keeps the polling loop in worker.py; the in-memory
        # connector is only for tests (dispatch.py never defers on SQLite unless a test switches it on).
        return testing.InMemoryConnector()
    # The listener, the heartbeat, every running job's status update and the maintenance loop each need a connection.
    return procrastinate.PsycopgConnector(conninfo=conninfo(database_url), min_size=1, max_size=concurrency + 4)


_settings = get_settings()
app = procrastinate.App(
    connector=make_connector(_settings.database_url, _settings.worker_concurrency),
    import_paths=["app.jobs.tasks"],
)
