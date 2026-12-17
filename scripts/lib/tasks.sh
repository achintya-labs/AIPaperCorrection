# shellcheck shell=sh
# Sourced by run.sh (never run on its own): task / task_try (run quietly, show one line), wait_until, rand_hex.
# Definitions only. They use run.sh's globals (REST, PC, PUBLISHED, VERSION, the colours ...), so they only work when sourced from it.

# task_try LABEL CMD...: run CMD quietly (its output goes to .run.log) and show one line for it. Returns 1 if it failed, after showing the end
# of its output. task is the same but stops run.sh on failure. wait_until SECONDS CMD...: retry CMD once a second.
task_try() {
  label=$1; shift
  tmp=$(mktemp)
  t0=$(date +%s)
  [ -z "$TTY" ] || printf '  %s%s%s %s' "$DM" "$S_WAIT" "$R" "$label"
  if "$@" > "$tmp" 2>&1 < /dev/null; then rc=0; else rc=1; fi
  dt=$(( $(date +%s) - t0 ))
  { printf '=== %s\n' "$label"; cat "$tmp"; } >> "$RUNLOG" 2>/dev/null || true
  [ -z "$TTY" ] || printf '\r%s[K' "$ESC"
  if [ "$rc" = 0 ]; then
    printf '  %s%s%s %s' "$GN" "$S_OK" "$R" "$label"
    [ "$dt" -lt 3 ] || printf ' %s(%ss)%s' "$DM" "$dt" "$R"
    printf '\n'
  else
    printf '  %s%s %s%s\n' "$RD" "$S_BAD" "$label" "$R"
    tail -n 20 "$tmp" | sed "s/^/      $DM/; s/\$/$R/"
    printf '      %sfull output: %s%s\n' "$DM" "$RUNLOG" "$R"
  fi
  rm -f "$tmp"
  return "$rc"
}

task() { task_try "$@" || exit 1; }

wait_until() { n=$1; shift; i=0; until "$@" > /dev/null 2>&1; do i=$((i+1)); [ "$i" -lt "$n" ] || return 1; sleep 1; done; }

rand_hex() {
  if command -v openssl >/dev/null 2>&1; then openssl rand -hex "$1"
  else head -c "$1" /dev/urandom | od -An -tx1 | tr -d ' \n'; fi
}
