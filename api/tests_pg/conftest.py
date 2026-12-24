"""Tests that need a REAL Postgres: SQLite doesn't enforce foreign keys and ignores FOR UPDATE / SKIP LOCKED.

PG_TEST_URL set (CI does, with a service container): that database is used. Otherwise a throwaway postgres:16 is started
with testcontainers (Docker, or rootless podman through its API socket: `systemctl --user start podman.socket`) and
removed at the end. Without either runtime the tests are skipped.

    cd api && ../.venv/bin/python -m pytest tests_pg        (or ./run.sh dev test-pg)

The database is wiped between tests, so never point PG_TEST_URL at a database you care about.
"""

import atexit
import os
import tempfile
from pathlib import Path

import pytest


def _podman_socket():
    """Rootless podman's Docker-compatible socket, so testcontainers works without Docker."""
    sock = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / "podman" / "podman.sock"
    if "DOCKER_HOST" not in os.environ and sock.exists():
        os.environ["DOCKER_HOST"] = f"unix://{sock}"
    os.environ.setdefault("TESTCONTAINERS_RYUK_DISABLED", "true")  # the reaper needs a privileged socket mount; we stop it ourselves


def _start_container():
    _podman_socket()
    try:
        from testcontainers.postgres import PostgresContainer

        container = PostgresContainer("postgres:16", driver="psycopg", dbname="grader_test")
        container.start()
    except Exception as e:  # no container runtime reachable (or no image): skip rather than fail
        print(f"tests_pg: no Postgres available ({type(e).__name__}: {e}); set PG_TEST_URL or start podman.socket")
        return None
    atexit.register(container.stop)
    return container.get_connection_url()


URL = os.environ.get("PG_TEST_URL") or _start_container()
if not URL:
    collect_ignore_glob = ["test_*.py"]
else:
    # Must happen before the app is imported anywhere.
    os.environ["DATABASE_URL"] = URL
    os.environ.setdefault("STORAGE_DIR", tempfile.mkdtemp(prefix="pgtest-storage-"))


@pytest.fixture(scope="session", autouse=True)
def migrated():
    from alembic import command
    from alembic.config import Config

    command.upgrade(Config("alembic.ini"), "head")  # run pytest from api/, where alembic.ini lives


@pytest.fixture(autouse=True)
def clean_database():
    from sqlalchemy import inspect, text

    from app.db import engine

    tables = [t for t in inspect(engine).get_table_names() if t != "alembic_version"]
    with engine.begin() as c:
        c.execute(text(f"TRUNCATE {', '.join(tables)} RESTART IDENTITY CASCADE"))
    yield
