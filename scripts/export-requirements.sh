#!/usr/bin/env sh
# Regenerates the hashed, pinned api/requirements.txt and claude/requirements.txt (what the images install) from uv.lock. --locked: a lock that is stale against a pyproject.toml fails instead of being trusted.
# Run it after changing a pyproject.toml or `uv lock --upgrade`; CI fails if they are stale (`--check`).
set -eu
cd "$(dirname "$0")/.."
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
out() {  # $1 = workspace package, $2 = target file. Written to a temp file first, so a failed export never truncates the real one.
  {
    echo "# GENERATED from uv.lock: do not edit. Change api/pyproject.toml (or claude/pyproject.toml), then ./scripts/export-requirements.sh"
    uv export --locked --package "$1" --no-dev --no-emit-workspace --no-header --no-annotate --format requirements-txt --quiet
  } > "$tmp/new"
  if [ "${CHECK:-}" = 1 ]; then
    cmp -s "$tmp/new" "$2" || { echo "$2 is stale: run ./scripts/export-requirements.sh" >&2; exit 1; }
  else
    mv "$tmp/new" "$2"
  fi
}
[ "${1:-}" = "--check" ] && CHECK=1
out paper-grader-api api/requirements.txt
out paper-grader-claude claude/requirements.txt
