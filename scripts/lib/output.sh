# shellcheck shell=sh
# Sourced by run.sh (never run on its own): colours, symbols and the one-line message helpers (step, ok, info, note, hint, warn, die).
# Definitions only. They use run.sh's globals (REST, PC, PUBLISHED, VERSION, the colours ...), so they only work when sourced from it.

# What run.sh says is short and structured: a bold header per step, one line per thing done (tick, label, seconds when slow), and the
# noisy output of podman and podman-compose goes to ./.run.log, shown (its tail) only when something fails. Colours and symbols only on a
# terminal; NO_COLOR turns the colours off, and a non-UTF-8 locale gets plain ASCII symbols.
ESC=$(printf '\033')
if [ -t 1 ] && [ -z "${NO_COLOR:-}" ] && [ "${TERM:-dumb}" != dumb ]; then
  R="${ESC}[0m"; BD="${ESC}[1m"; DM="${ESC}[2m"; RD="${ESC}[31m"; GN="${ESC}[32m"; YL="${ESC}[33m"; CY="${ESC}[36m"; TTY=1
else
  R=""; BD=""; DM=""; RD=""; GN=""; YL=""; CY=""; TTY=""
fi
case "${LC_ALL:-${LC_CTYPE:-${LANG:-}}}" in
  *UTF-8*|*utf-8*|*UTF8*|*utf8*) S_OK="✓"; S_BAD="✗"; S_STEP="▸"; S_DOT="·"; S_WAIT="…"; S_WARN="!"; S_HINT="→"; S_UP="●" ;;
  *) S_OK="+"; S_BAD="x"; S_STEP=">"; S_DOT="-"; S_WAIT="..."; S_WARN="!"; S_HINT="->"; S_UP="*" ;;
esac
RUNLOG=.run.log

banner() { printf '%sPaper Grader%s %s%s%s\n' "$BD" "$R" "$DM" "$VERSION" "$R"; }
step() { printf '\n%s%s %s%s\n' "$BD$CY" "$S_STEP" "$*" "$R"; }
ok() { printf '  %s%s%s %s\n' "$GN" "$S_OK" "$R" "$*"; }
info() { printf '  %s%s%s %s\n' "$DM" "$S_DOT" "$R" "$*"; }
note() { printf '      %s%s%s\n' "$DM" "$*" "$R"; }
hint() { printf '  %s%s%s %s\n' "$YL" "$S_HINT" "$R" "$*"; }
warn() { printf '  %s%s%s %s\n' "$YL" "$S_WARN" "$R" "$*" >&2; }
die() { printf '\n%s%s %s%s\n' "$RD$BD" "$S_BAD" "$*" "$R" >&2; exit 1; }
CFG_SHOWN=""
cfg_step() { [ -n "$CFG_SHOWN" ] || { step "Configuration"; CFG_SHOWN=1; }; }
