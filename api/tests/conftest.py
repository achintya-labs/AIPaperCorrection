import os

# Before the app is imported anywhere: the test suite runs on in-memory SQLite.
os.environ.setdefault("DATABASE_URL", "sqlite://")

from tests.support import client, directory  # noqa: E402,F401  (shared fixtures, see tests/support.py)
