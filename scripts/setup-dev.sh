#!/usr/bin/env sh
# One-time developer setup, everything local to this repo:
#   - .venv with the Python dev tools (pytest, ruff, mypy, podman-compose, actionlint ...) and the API's dependencies, from uv.lock
#   - web/node_modules
#   - the git hook that runs the tests before every commit
set -eu
cd "$(dirname "$0")/.."

command -v uv >/dev/null 2>&1 || { echo "uv not found: install it (https://docs.astral.sh/uv/getting-started/installation/) and re-run." >&2; exit 1; }
uv sync --locked --all-packages --python 3.12 --quiet   # .venv is the project environment (Python 3.12, what the images run)
echo "python tools: ok  (.venv/bin/pytest, .venv/bin/ruff, .venv/bin/mypy, .venv/bin/podman-compose, .venv/bin/actionlint)"

if command -v npm >/dev/null 2>&1; then
  (cd web && npm ci --no-audit --no-fund >/dev/null)
  echo "web dependencies: ok"
else
  echo "npm not found: skipped web dependencies (install Node 26 to work on the web app)"
fi

if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  git config core.hooksPath .githooks
  echo "git hook: ok  (tests run before every commit; see .githooks/pre-commit)"
else
  echo "not a git repository yet: run 'git init' then re-run this script to install the commit hook"
fi

cat <<'MSG'

Next:
  ./run.sh up                     # builds the images from this checkout and starts everything (creates .env on the first run)
  ./run.sh claude-token           # prints a token: put it in .env as CLAUDE_CODE_OAUTH_TOKEN (or set ANTHROPIC_API_KEY), then ./run.sh restart
  ./run.sh dev test               # the same checks the commit hook and CI run
MSG
