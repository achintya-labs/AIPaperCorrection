#!/usr/bin/env sh
# Runs the Postgres-only tests (api/tests_pg). tests_pg/conftest.py starts a throwaway postgres:16 with testcontainers
# (or uses PG_TEST_URL); with rootless podman it needs the API socket: systemctl --user start podman.socket
set -eu
cd "$(dirname "$0")/.."
PY="$PWD/.venv/bin/python"
[ -x "$PY" ] || { echo "No .venv yet. Run ./scripts/setup-dev.sh first." >&2; exit 1; }
cd api
exec "$PY" -m pytest tests_pg "$@"
