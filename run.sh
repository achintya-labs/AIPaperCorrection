#!/usr/bin/env sh
# Paper Grader: the one script that installs, runs and updates it. Podman + podman-compose only (installed for you if missing).
# Run it from the folder it lives in. Everything it needs is stored in .env there.
#
#   ./run.sh --help            every command and option, laid out for the terminal (./run.sh help COMMAND for one)
#
# First run: ./run.sh up --domain lan.internal --admin-email me@example.edu   (every option is optional and stored in .env)
#
# Sign-in is a gateway (Caddy + Coraza WAF + Tinyauth, people stored in LLDAP on Postgres): the only thing published on the network
# is https://<DOMAIN>:<HTTPS_PORT>. Who may enter, and as what, comes from LLDAP groups. There is no password login in the app itself.
#
# What it does for you, in order:
#   1. checks that podman is installed and that your user has subuid/subgid ranges (rootless needs them);
#   2. uses podman-compose if it is installed; otherwise makes ./.venv and installs podman-compose into it;
#   3. uses ./.env if it exists, otherwise creates it with fresh random secrets, then brings an older .env up to date.
# Re-running never overwrites an existing .env or certificate. To start over, delete them (and the volumes, see docs/how-it-runs.md).
#
# A release bundle has no source (no ./api): its docker-compose.yml names the images of exactly this version, which are pulled.
# In a git checkout the images are built locally.
set -eu
cd "$(dirname "$0")"

# Baked in by the release workflow (it rewrites this line in the bundle); "dev" in a git checkout.
VERSION=dev

# ---------------------------------------------------------------- output
# What run.sh says is short and structured: a bold header per step, one line per thing done (tick, label, seconds when slow), and the
# noisy output of podman and podman-compose goes to ./.run.log, shown (its tail) only when something fails. Colours and symbols only on a
# terminal; NO_COLOR turns the colours off, and a non-UTF-8 locale gets plain ASCII symbols.
ESC=$(printf '\033')
if [ -t 1 ] && [ -z "${NO_COLOR:-}" ] && [ "${TERM:-dumb}" != dumb ]; then
  R="$ESC[0m"; BD="$ESC[1m"; DM="$ESC[2m"; RD="$ESC[31m"; GN="$ESC[32m"; YL="$ESC[33m"; CY="$ESC[36m"; TTY=1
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

# ---------------------------------------------------------------- help
# ./run.sh --help, help [command], <command> --help. Pure POSIX sh, no library: run.sh has to work on a bare host and ships alone in release
# bundles. The width follows the terminal (60-100 columns, 80 when piped); descriptions wrap at words and hang under their own column.
help_width() {
  w=${COLUMNS:-}
  [ -n "$w" ] || { [ -t 1 ] && w=$(tput cols 2>/dev/null) || w=80; }
  case "$w" in ""|*[!0-9]*) w=80 ;; esac
  [ "$w" -ge 60 ] || w=60
  [ "$w" -le 100 ] || w=100
  echo "$w"
}
# hh TITLE: a section heading. hrow NAME ARGS DESC: "  name args    description", the description wrapped under its column.
# hp TEXT: a wrapped paragraph. hx CMD: an example line.
hh() { printf '\n%s%s%s\n' "$BD" "$1" "$R"; }
hrow() {
  _lw=26; _w=$(help_width)
  _used=$(( ${#1} + ${#2} )); [ -z "$2" ] || _used=$((_used + 1))
  printf '  %s%s%s' "$CY" "$1" "$R"; [ -z "$2" ] || printf ' %s%s%s' "$DM" "$2" "$R"
  if [ "$_used" -ge "$_lw" ]; then printf '\n'; _pad=0; else _pad=$(( _lw - _used )); fi  # too long for the column: description on the next line
  _first=1
  printf '%s\n' "$3" | fold -s -w $(( _w - _lw - 4 )) | sed 's/ *$//' | while IFS= read -r _l; do
    if [ -n "$_first" ] && [ "$_pad" -gt 0 ]; then printf '%*s%s\n' "$_pad" "" "$_l"
    else printf '%*s%s\n' $(( _lw + 2 )) "" "$_l"; fi
    _first=""
  done
}
hp() { printf '%s\n' "$1" | fold -s -w $(( $(help_width) - 4 )) | sed 's/^/  /;s/ *$//'; }
hx() { printf '  %s$%s %s\n' "$DM" "$R" "$1"; }

# Lines without a bar are group headings; the others are name|args|description, in the order shown. Keep in step with the command list below.
help_commands() {
  cat <<'LIST'
Run
up|[options]|Start or recreate everything. The first run creates .env with fresh random secrets.
down||Stop and remove the containers. Your data is kept.
restart||Down, then up.
status||Show the containers.
logs|[service]|Follow the logs: api, worker, web, claude, gateway, sso, directory or database.
Maintain
update|[--check] [VERSION]|Install the newest release (or the given one) and restart. --check only says whether a newer one exists.
self-destruct||Permanently delete the grader from this machine: containers, data volumes, images and its files. Asks you to type a sentence.
domains|[subcommand]|Serve the app on more, unrelated domains: list, add D, remove D or set A,B (D may end in :port).
caddy|FILE|Put a new Caddyfile into the running gateway and reload it (--show prints the live one, --revert undoes).
compose|ARGS...|Run podman-compose for this project (exec, ps, build ...).
migrate||Only for installs that used the old password login: copy their users into the new user directory.
Claude
claude-login||Sign Claude in, once.
claude-status||Show whether Claude is signed in.
claude-logout||Sign Claude out.
claude-token||Print the token Claude uses.
Developers, in a git checkout only
dev|subcommand|Set up, test, lint or rebuild: setup, test, test-api, test-web, test-pg, test-claude, lint, rebuild.
Other
version||Print the version.
help|[command]|This screen, or the details of one command.
LIST
}

# show_help [command]: the overview, or one command's usage, description and an example.
show_help() {
  topic=${1:-}
  if [ -n "$topic" ]; then
    _x=""
    case "$topic" in
      up) _u="up [--domain D] [--https-port P] [--admin-email E]"
          _d="Builds or pulls the images, creates the certificates and the user directory, then starts everything. Run it again after changing .env. Re-running never overwrites an existing .env or certificate."
          _x="up --domain lan.internal --admin-email me@example.edu" ;;
      down) _u="down"; _d="Stops and removes the containers. The database and uploads are volumes and stay." ;;
      restart) _u="restart"; _d="Down, then up. Needed after changing domains or the Caddyfile." ;;
      status) _u="status"; _d="Shows every container and whether it is healthy." ;;
      logs) _u="logs [service]"; _d="Follows the last 200 lines of the logs. Services: api, worker, web, claude, gateway, sso (sso-<domain with dashes> for an extra domain), directory, database. With none, all of them."
            _x="logs worker" ;;
      update) _u="update [--check] [VERSION]"
              _d="Release bundles only. Downloads the newest release (or VERSION) with its run.sh and images, which always match, then restarts and removes the older images. --check only says whether a newer release exists."
              _x="update --check" ;;
      self-destruct) _u="self-destruct"
              _d="PERMANENT. Removes every container, volume (database, uploads, user directory, Claude login), network and image of Paper Grader, and the files it keeps in this folder, including .env and the certificates. There is no backup and no undo. Works only in a terminal, after you type the sentence it shows. In a git checkout the source code stays." ;;
      domains) _u="domains [list | add NAME[:port] | remove NAME | set A,B]"
               _d="Extra domains get their own certificate and sign-in portal; sessions are per domain. NAME may end in :port. Each change restarts the stack. set with nothing removes them all."
               _x="domains add grader.other.org" ;;
      caddy) _u="caddy FILE | --show | --revert"; _d="Replaces the running gateway's Caddyfile and reloads it without a restart. --show prints the live one, --revert goes back to the previous one." ;;
      compose) _u="compose ARGS..."; _d="Runs podman-compose with this project's files. Its output stays on stdout, so it can be redirected."
               _x="compose exec -T db pg_dump -U grader grader > backup.sql" ;;
      migrate) _u="migrate"; _d="Only for installs that used the old password login. Copies their users (no passwords) into the new user directory; they keep their papers and grades." ;;
      claude-login|claude-status|claude-logout|claude-token) _u="$topic"
              _d="Manages the Claude account the grader uses. Sign in once with claude-login; claude-status checks it, claude-logout signs out, claude-token prints the token." ;;
      dev) _u="dev setup | test | test-api | test-web | test-pg | test-claude | lint | rebuild"
           _d="Developer tools, in a git checkout only. test runs everything; rebuild rebuilds and recreates api, worker, web and claude without touching the gateway."
           _x="dev test-api" ;;
      version) _u="version"; _d="Prints the version this run.sh belongs to." ;;
      help) _u="help [command]"; _d="Shows the overview, or the details of one command." ;;
      *) die "no help for '$topic' (see ./run.sh --help)" ;;
    esac
    banner
    hh "USAGE"; printf '  %s./run.sh %s%s\n' "$CY" "$_u" "$R"
    hh "ABOUT"; hp "$_d"
    [ -z "$_x" ] || { hh "EXAMPLE"; hx "./run.sh $_x"; }
    echo
    return 0
  fi
  banner
  hp "Install, run and update Paper Grader (podman + podman-compose)."
  hh "USAGE"; printf '  %s./run.sh%s [options] [command]   %s(no command means up)%s\n' "$CY" "$R" "$DM" "$R"
  help_commands | while IFS='|' read -r a b c; do
    if [ -z "$b$c" ]; then hh "$(printf '%s' "$a" | tr '[:lower:]' '[:upper:]')"; else hrow "$a" "$b" "$c"; fi
  done
  hh "FIRST-RUN OPTIONS"
  hp "Stored in .env, so later runs need none of them."
  hrow "--domain" "D" "Base domain: the app is at D, the sign-in portal at auth.D, user management at lldap.D."
  hrow "--https-port" "P" "The one published HTTPS port (default 5904; rootless podman can't bind below 1024)."
  hrow "--admin-email" "E" "The first admin's email."
  hrow "-h, --help" "" "This screen. Also: help COMMAND."
  hh "EXAMPLES"
  hx "./run.sh up --domain lan.internal"
  hx "./run.sh logs worker"
  hx "./run.sh domains add grader.other.org"
  hx "./run.sh update --check"
  hh "MORE"
  hp "Sign-in is a gateway (Caddy + Coraza WAF + Tinyauth, people stored in LLDAP on Postgres). Only https://DOMAIN:HTTPS_PORT is published. Who may enter, and as what, comes from LLDAP groups. Details: docs/how-it-runs.md"
  echo
}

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

# ---------------------------------------------------------------- options and commands
DOMAIN_ARG=""; ADMIN_EMAIL=""; HTTPS_PORT_ARG=""
CMD=""; REST=""
while [ $# -gt 0 ]; do
  case "$1" in
    --admin-email) [ $# -ge 2 ] || die "--admin-email needs a value"; ADMIN_EMAIL=$2; shift 2 ;;
    --https-port) [ $# -ge 2 ] || die "--https-port needs a value"; HTTPS_PORT_ARG=$2; shift 2 ;;
    --domain) [ $# -ge 2 ] || die "--domain needs a value"; DOMAIN_ARG=$2; shift 2 ;;
    --extra-domains) die "--extra-domains is now a command: ./run.sh domains set A,B   (or: domains add D, domains remove D, domains list)" ;;
    --auth-mode|--host) die "$1 is gone: the app's own password login (AUTH_MODE=local) was removed. Sign-in is the gateway now. If this install used passwords, run ./run.sh migrate once." ;;
    -h|--help) show_help "$CMD"; exit 0 ;;
    -*) if [ -n "$CMD" ]; then REST="$REST $1"; shift   # a flag that belongs to the command (update --check)
        else die "unknown option $1 (see ./run.sh --help)"; fi ;;
    *) if [ -z "$CMD" ]; then
         CMD=$1; shift
         case "$CMD" in compose|caddy|dev|domains) break ;; esac   # everything after these belongs to them, flags included: "$@" keeps it intact
       else REST="$REST $1"; shift; fi ;;
  esac
done
CMD=${CMD:-up}
case "$CMD" in
  up|down|restart|status|logs|update|self-destruct|migrate|claude-login|claude-status|claude-logout|claude-token|domains|compose|caddy|dev|version|help) ;;
  pull|pullup) die "'$CMD' was replaced by: ./run.sh update   (it downloads the newest release's run.sh and images together, then restarts)" ;;
  login) die "'login' was renamed: ./run.sh claude-login" ;;
  export-users) die "'export-users' is part of: ./run.sh migrate" ;;
  env) die "'env' was removed: ./run.sh status shows the containers, and the settings are in .env" ;;
  *) die "unknown command '$CMD' (see ./run.sh --help)" ;;
esac
case "$CMD:${1:-}" in compose:-h|compose:--help|caddy:-h|caddy:--help|dev:-h|dev:--help|domains:-h|domains:--help) show_help "$CMD"; exit 0 ;; esac
if [ "$CMD" = help ]; then
  # shellcheck disable=SC2086
  set -- $REST; show_help "${1:-}"; exit 0
fi
if [ "$CMD" = version ]; then echo "Paper Grader $VERSION"; exit 0; fi
# compose and logs print someone else's output on stdout (a pg_dump, say, redirected to a file): run.sh's own messages go to stderr then.
case "$CMD" in compose|logs) exec 3>&1 1>&2 ;; caddy) [ "${1:-}" != --show ] || exec 3>&1 1>&2 ;; esac
case "$CMD" in dev|update) ;; *) banner ;; esac

# A release bundle has no source tree: its compose file names the images of this exact version, which are pulled.
PUBLISHED=0
[ -d api ] || PUBLISHED=1
setenv() { # setenv KEY VALUE  (replace the line, or append)
  case "$2" in *'|'*|*'
'*) die "value for $1 contains a character that is not allowed" ;; esac
  if grep -q "^$1=" .env 2>/dev/null; then
    tmp=$(mktemp); sed "s|^$1=.*|$1=$2|" .env > "$tmp" && cat "$tmp" > .env; rm -f "$tmp"
  else
    # An .env whose last line has no newline (older copies of .env.example) would get the new key glued onto it.
    [ ! -s .env ] || [ -z "$(tail -c1 .env)" ] || echo >> .env
    printf '%s=%s\n' "$1" "$2" >> .env
  fi
}
env_get() { sed -n "s/^$1=//p" .env 2>/dev/null | head -1; }

setenv_missing() { [ -n "$(env_get "$1")" ] || setenv "$1" "$2"; }
envdel() { # envdel KEY...  (remove the lines of keys that no longer exist)
  [ -f .env ] || return 0
  for k in "$@"; do
    grep -q "^$k=" .env || continue
    tmp=$(mktemp); grep -v "^$k=" .env > "$tmp" || true; cat "$tmp" > .env; rm -f "$tmp"
  done
}

# ---------------------------------------------------------------- update
fetch() { # fetch URL [SECONDS]: print the body; best effort
  if command -v curl >/dev/null 2>&1; then curl -fsSL --connect-timeout 5 --max-time "${2:-30}" "$1" 2>/dev/null
  elif command -v wget >/dev/null 2>&1; then wget -qO- -T "${2:-30}" -t 1 "$1" 2>/dev/null
  else return 1; fi
}
release_repo() { # owner/repo of the published images, from the bundle's compose file
  registry=$(sed -n 's/.*image: \${PAPERGRADER_REGISTRY:-\([^}]*\)}\/api:.*/\1/p' docker-compose.yml | head -1)
  case "$registry" in ghcr.io/*) printf '%s' "${registry#ghcr.io/}" ;; esac
}
latest_release() { # latest_release OWNER/REPO [SECONDS]: the newest release tag, or nothing
  t=$(fetch "https://api.github.com/repos/$1/releases/latest" "${2:-30}" | sed -n 's/.*"tag_name": *"\([^"]*\)".*/\1/p' | head -1)
  [ -n "$t" ] || t=$(fetch "https://api.github.com/repos/$1/releases?per_page=1" "${2:-30}" | sed -n 's/.*"tag_name": *"\([^"]*\)".*/\1/p' | head -1)
  printf '%s' "$t"
}
# Is a newer release out? Best effort and quiet: offline, private repo or slow network say nothing.
check_update() {
  [ "$PUBLISHED" = 1 ] && [ "$VERSION" != dev ] || return 0
  repo=$(release_repo); [ -n "$repo" ] || return 0
  latest=$(latest_release "$repo" 3); [ -n "$latest" ] || return 0
  [ "${latest#v}" != "${VERSION#v}" ] || return 0
  [ "$(printf '%s\n%s\n' "${VERSION#v}" "${latest#v}" | sort -V | tail -1)" = "${latest#v}" ] || return 0
  hint "A new version is available: $latest (this is $VERSION). Update with  ./run.sh update"
}
# Replace this install's run.sh and compose file with another release's. The images are named by that compose file, so a release's
# run.sh and its images are always the same version. .env, certificates and data are never touched.
do_update() {
  [ "$PUBLISHED" = 1 ] || die "update is for release bundles. This is a git checkout: git pull, then ./run.sh up"
  [ "$VERSION" != dev ] || die "this run.sh has no version (it is not from a release); download a release bundle instead"
  check=0; want=""
  for a in $REST; do case "$a" in --check) check=1 ;; -*) die "unknown option $a (usage: ./run.sh update [--check] [VERSION])" ;; *) want=$a ;; esac; done
  repo=$(release_repo); [ -n "$repo" ] || die "can't tell where this release came from (no ghcr.io image in docker-compose.yml)"
  tag=$want; [ -n "$tag" ] || tag=$(latest_release "$repo")
  [ -n "$tag" ] || die "could not find the latest release of $repo (offline?)"
  case "$tag" in v*) ;; [0-9]*) tag=v$tag ;; esac
  case "$tag" in *[!A-Za-z0-9._-]*) die "'$tag' is not a release name" ;; esac
  if [ "$tag" = "$VERSION" ]; then banner; ok "Already on the newest release ($VERSION)"; return 0; fi
  if [ "$check" = 1 ]; then banner; hint "$tag is available (this is $VERSION). Update with  ./run.sh update"; return 0; fi
  if [ "$(printf '%s\n%s\n' "${VERSION#v}" "${tag#v}" | sort -V | tail -1)" = "${VERSION#v}" ]; then
    warn "$tag is OLDER than $VERSION. Releases migrate the database forward only; an older release may not start on data an newer one has changed."
  fi
  banner
  step "Updating $VERSION $S_HINT $tag"
  tmp=$(mktemp -d "${TMPDIR:-/tmp}/papergrader-update.XXXXXX")
  trap 'rm -rf "$tmp"' EXIT
  fetch "https://github.com/$repo/releases/download/$tag/papergrader-$tag.tar.gz" 300 > "$tmp/bundle.tar.gz" && [ -s "$tmp/bundle.tar.gz" ] \
    || die "could not download release $tag of $repo (no such release, or offline)"
  tar -tzf "$tmp/bundle.tar.gz" | grep -qv "^papergrader-$tag/" && die "the bundle has unexpected paths; refusing to extract it"
  tar -tzf "$tmp/bundle.tar.gz" | grep -q '\.\./' && die "the bundle has unexpected paths; refusing to extract it"
  ok "Downloaded release $tag"
  mkdir "$tmp/x" && tar -xzf "$tmp/bundle.tar.gz" -C "$tmp/x" || die "could not unpack the bundle"
  new="$tmp/x/papergrader-$tag"
  [ -f "$new/run.sh" ] && [ -f "$new/docker-compose.yml" ] || die "the bundle is missing run.sh or docker-compose.yml"
  grep -qx "VERSION=$tag" "$new/run.sh" || die "the bundle's run.sh is not version $tag"
  # Every other file first, then run.sh last, as a new file moved into place (a shell reads its script as it runs: overwriting this
  # one in place would corrupt the run in progress).
  ( cd "$new" && find . -type f ! -name run.sh ) | while IFS= read -r f; do
    mkdir -p "$(dirname "$f")"; cp "$new/$f" "$f"
  done
  cp "$new/run.sh" run.sh.new && chmod 755 run.sh.new && mv run.sh.new run.sh
  trap - EXIT; rm -rf "$tmp"
  ok "Installed $tag (run.sh and compose file; .env, certificates and data untouched)"
  exec ./run.sh up
}
# ---------------------------------------------------------------- self-destruct
DESTROY_SENTENCE="permanently delete paper grader and all its data"

image_registries() { # every registry this install may have taken its own images from, one per line
  { echo localhost/papergrader
    sed -n 's/.*image: \${PAPERGRADER_REGISTRY:-\([^}]*\)}\/api:.*/\1/p' docker-compose.yml
    env_get PAPERGRADER_REGISTRY
    echo "${PAPERGRADER_REGISTRY:-}"
  } | grep . | sort -u
}
own_images() { # the api, web, claude and gateway images present, every tag
  all=$(podman images --format '{{.Repository}}:{{.Tag}}') || return 1
  for r in $(image_registries); do
    for n in api web claude gateway; do printf '%s\n' "$all" | awk -v p="$r/$n:" 'index($0, p) == 1 && !/<none>/'; done
  done
}
other_images() { # images of other projects that the stack runs on or is built from (keep in step with docker-compose.yml and the Dockerfiles)
  podman images --format '{{.Repository}}:{{.Tag}}' | grep -E '^(docker\.io/library/postgres:16|docker\.io/lldap/lldap:stable|ghcr\.io/tinyauthapp/tinyauth:[^<]*)$' || true
  [ "$PUBLISHED" = 1 ] || podman images --format '{{.Repository}}:{{.Tag}}' | grep -E '^docker\.io/library/(node:22-slim|python:3\.12-slim|caddy:2|caddy:2-builder)$' || true
}
project_containers() {
  { podman ps -a --filter label=io.podman.compose.project=papergrader --format '{{.Names}}'
    podman ps -a --format '{{.Names}}' | grep -E '^papergrader[-_]' || true
  } | sort -u
}
# What run.sh and the stack put in this folder. In a release folder the bundle's own files go too; in a git checkout the source stays.
project_files() {
  for f in .env .run.log .migrate-pending run.sh.new docker-compose.domains.yml .venv backgrounds ldap-bootstrap/users.jsonl \
           gateway/tls/* gateway/tls/.domain gateway/sites/* gateway/sites/.hosts; do
    [ ! -e "$f" ] || echo "$f"
  done
  [ "$PUBLISHED" = 0 ] || for f in .env.example docker-compose.yml run.sh; do [ ! -e "$f" ] || echo "$f"; done
}
list_them() { # list_them TITLE ITEMS
  [ -n "$2" ] || return 0
  printf '\n  %s%s%s\n' "$BD" "$1" "$R"
  printf '%s\n' "$2" | sed 's/^/      /'
}
self_destruct() {
  [ -z "$REST" ] || die "self-destruct takes no options"
  # No flag or pipe can stand in for the person: this cannot be undone.
  [ -t 0 ] || die "self-destruct only runs from a terminal, where you type the confirmation yourself"
  command -v podman >/dev/null 2>&1 || die "podman is not installed, so the containers and data cannot be removed; nothing was deleted"
  podman ps -a >/dev/null 2>&1 || die "podman is not working (try: podman ps -a); nothing was deleted"

  containers=$(project_containers)
  volumes=$(podman volume ls --format '{{.Name}}' | grep '^papergrader_' || true)
  networks=$(podman network ls --format '{{.Name}}' | grep -E '^papergrader_(default|edge)$' || true)
  ours=$(own_images) || die "could not list the images; nothing was deleted"
  others=$(other_images)
  files=$(project_files)

  step "Self-destruct"
  warn "This PERMANENTLY deletes Paper Grader from this machine: all papers, grades, users and the Claude login. There is no backup and no undo."
  list_them "Containers" "$containers"
  list_them "Data volumes" "$volumes"
  list_them "Networks" "$networks"
  list_them "Images" "$ours"
  list_them "Images of other software (kept if another container uses them)" "$others"
  list_them "Files in $PWD" "$files"
  [ -n "$volumes" ] || { echo; warn "No data volumes found for this user. If the stack runs under another user (or with sudo), run this as that user."; }
  printf '\n  To go ahead, type exactly:  %s%s%s\n  > ' "$BD" "$DESTROY_SENTENCE" "$R"
  answer=""; read -r answer || true
  [ "$answer" = "$DESTROY_SENTENCE" ] || die "that is not the sentence; nothing was deleted"

  step "Deleting"
  failed=0
  for c in $containers; do podman rm -f -t 10 "$c" >/dev/null 2>&1 || ! podman container exists "$c" || { warn "could not remove container $c"; failed=1; }; done
  podman pod rm -f pod_papergrader >/dev/null 2>&1 || true
  for v in $volumes; do podman volume rm -f "$v" >/dev/null 2>&1 || { warn "could not remove volume $v"; failed=1; }; done
  for n in $networks; do podman network rm "$n" >/dev/null 2>&1 || { warn "could not remove network $n"; failed=1; }; done
  # Stop here if something is left: .env holds the passwords for that data, and run.sh is needed to try again.
  [ "$failed" = 0 ] || die "not everything could be removed, so the files were left in place; fix the above and run ./run.sh self-destruct again"
  ok "Containers, volumes and networks removed"
  for i in $ours $others; do podman rmi "$i" >/dev/null 2>&1 || warn "kept image $i (something else uses it)"; done
  ok "Images removed"

  printf '%s\n' "$files" | while IFS= read -r f; do [ -z "$f" ] || rm -rf -- "$f"; done
  rmdir gateway/tls gateway/sites gateway ldap-bootstrap 2>/dev/null || true  # only when empty (a checkout keeps its tracked files)
  ok "Files removed"
  here=$PWD
  if [ "$PUBLISHED" = 0 ]; then
    info "This is a git checkout, so the source code is still in $here: delete that folder to remove it too"
  elif cd .. && rmdir "$here" 2>/dev/null; then
    ok "Removed $here"
  else
    info "$here was not removed: it has files Paper Grader did not make"
  fi
  note "not touched: podman and podman-compose themselves, podman's build cache (podman system prune), and any backups or downloads you made"
}

case "$CMD" in
  update) do_update; exit 0 ;;
  self-destruct) self_destruct; exit 0 ;;
  dev) # developers, in a git checkout
       [ "$PUBLISHED" = 0 ] || die "dev commands need a git checkout"
       case "${1:-}" in
         setup) exec ./scripts/setup-dev.sh ;;
         test) exec ./scripts/precommit.sh --all ;;
         test-api) cd api && exec ../.venv/bin/python -m pytest ;;
         test-web) cd web && npm test && npx astro sync && exec npx tsc --noEmit ;;
         test-pg) exec ./scripts/test-postgres.sh ;;
         test-claude) exec ./scripts/test-claude.sh ;;
         lint) exec .venv/bin/actionlint ;;
         rebuild|"") ;;  # needs the stack: below
         *) die "usage: ./run.sh dev setup|test|test-api|test-web|test-pg|test-claude|lint|rebuild" ;;
       esac
       [ "${1:-}" = rebuild ] || die "usage: ./run.sh dev setup|test|test-api|test-web|test-pg|test-claude|lint|rebuild" ;;
esac
# ---------------------------------------------------------------- 1. podman, subuid/subgid
command -v podman >/dev/null 2>&1 || die "podman is not installed. Install it first:
    Fedora/RHEL:    sudo dnf install podman
    Debian/Ubuntu:  sudo apt install podman
    macOS:          brew install podman && podman machine init && podman machine start
    other:          https://podman.io/docs/installation"

if [ "$(uname -s)" = Linux ] && [ "$(id -u)" != 0 ]; then
  me=$(id -un); uid=$(id -u)
  for f in /etc/subuid /etc/subgid; do
    grep -Eq "^($me|$uid):[0-9]+:[0-9]+" "$f" 2>/dev/null || die "no entry for '$me' in $f. Rootless podman needs a range of subordinate ids. Fix (needs root once):
    sudo usermod --add-subuids 100000-165535 --add-subgids 100000-165535 $me
    podman system migrate
  then run ./run.sh again."
  done
fi

# ---------------------------------------------------------------- 2. podman-compose (PATH, else ./.venv)
PC=""
if command -v podman-compose >/dev/null 2>&1; then PC=$(command -v podman-compose)
elif [ -x ./.venv/bin/podman-compose ]; then PC=$PWD/.venv/bin/podman-compose
else
  PYBIN=""
  # `command -v` is not enough: a pyenv shim exists for versions that aren't active. The interpreter must run.
  if python3.14 -c 'import sys; sys.exit(sys.version_info[:2] != (3, 14))' >/dev/null 2>&1; then PYBIN=python3.14
  elif python3 -c 'import sys' >/dev/null 2>&1; then
    PYBIN=python3
    warn "Python 3.14 was not found; continuing with $(python3 --version 2>&1)."
  else
    die "podman-compose is not installed and there is no python3 to install it with. Install podman-compose (e.g. 'sudo dnf install podman-compose') or python3, then run ./run.sh again."
  fi
  if [ ! -x ./.venv/bin/python ]; then
    task "Creating ./.venv with $PYBIN" "$PYBIN" -m venv .venv
  fi
  task "Installing podman-compose into ./.venv" ./.venv/bin/pip install --quiet --disable-pip-version-check podman-compose
  PC=$PWD/.venv/bin/podman-compose
fi

COMPOSE_FILES=""  # becomes "-f docker-compose.yml -f docker-compose.domains.yml" when there are extra domains (render_domains)
# shellcheck disable=SC2086
compose() { "$PC" -p papergrader $COMPOSE_FILES "$@"; }
compose_profile() { p=$1; shift; "$PC" -p papergrader $COMPOSE_FILES --profile "$p" "$@"; }  # the one-shot containers (setup, migrate)

# ---------------------------------------------------------------- .env
# The values the gateway needs. On a new .env everything is generated; on an existing one only what is missing is added.
ensure_sso_env() { # ensure_sso_env DOMAIN PORT
  domain=$1; port=$2
  setenv DOMAIN "$domain"
  setenv_missing LLDAP_JWT_SECRET "$(rand_hex 32)"
  setenv_missing LLDAP_KEY_SEED "$(rand_hex 32)"
  setenv_missing LLDAP_DB_PASSWORD "$(rand_hex 16)"
  setenv_missing LDAP_OBSERVER_PASSWORD "$(rand_hex 16)"
  if [ -z "$(env_get LLDAP_ADMIN_PASSWORD)" ]; then
    setenv LLDAP_ADMIN_PASSWORD "$(rand_hex 9)"; NEW_LLDAP_ADMIN=1
  fi
  d=$(env_get DOMAIN)
  setenv HTTPS_PORT "$port"
  setenv_missing ALLOWED_HOSTS "localhost,127.0.0.1"
  case ",$(env_get ALLOWED_HOSTS)," in *",$d,"*) ;; *) setenv ALLOWED_HOSTS "$(env_get ALLOWED_HOSTS),$d" ;; esac
  setenv LDAP_ADMIN_URL "https://lldap.$d:$port"
}

CREATED_ENV=0; NEW_LLDAP_ADMIN=0
make_env() {
  [ -f .env.example ] || die ".env.example is missing next to run.sh"
  admin_email=${ADMIN_EMAIL:-admin@example.com}
  umask 077
  cp .env.example .env
  chmod 600 .env
  setenv CLAUDE_RUNNER_TOKEN "$(rand_hex 32)"
  setenv DB_PASSWORD "$(rand_hex 16)"
  setenv BOOTSTRAP_ADMIN_EMAIL "$admin_email"
  ensure_sso_env "${DOMAIN_ARG:-lan.internal}" "${HTTPS_PORT_ARG:-5904}"
  cfg_step
  ok "Created .env with new random secrets (mode 600)"
  info "First admin: user ${BD}admin${R} ($admin_email), password ${BD}$(env_get LLDAP_ADMIN_PASSWORD)${R}"
  note "also in .env as LLDAP_ADMIN_PASSWORD"
  CREATED_ENV=1
}

[ -f .env ] || make_env

# Bring an .env from an earlier version up to date (idempotent; it only ever removes settings that nothing reads any more).
#  - An install that used the app's own password login (AUTH_MODE=local, or from before single sign-on existed) has no user directory
#    yet: it gets the gateway's settings, and a reminder (.migrate-pending) to run ./run.sh migrate, which is never automatic.
#  - AUTH_MODE, COMPOSE_PROFILES, JWT_*, COOKIE_SECURE, BOOTSTRAP_ADMIN_PASSWORD and PUBLIC_BASE_URL went away with the old login.
#  - A release bundle's images are named by its compose file (the version is locked to this run.sh): a hand-set tag would break that.
upgrade_env() {
  [ "$CREATED_ENV" = 0 ] || return 0
  mode=$(env_get AUTH_MODE)
  if [ "$mode" = local ] || [ -z "$(env_get LLDAP_JWT_SECRET)" ]; then
    cfg_step
    [ -e .migrate-pending ] || warn "This install used the app's own password login, which no longer exists. Sign-in is the gateway now (Tinyauth + LLDAP)."
    : > .migrate-pending
    d=${DOMAIN_ARG:-$(env_get DOMAIN)}; d=${d:-lan.internal}
    p=${HTTPS_PORT_ARG:-5904}
    ensure_sso_env "$d" "$p"
    hint "Your people are not in the new user directory yet: run ./run.sh migrate (after ./run.sh up) to copy them (without passwords)"
    [ "$NEW_LLDAP_ADMIN" = 0 ] || { info "LDAP admin: user ${BD}admin${R}, password ${BD}$(env_get LLDAP_ADMIN_PASSWORD)${R}"; note "also in .env as LLDAP_ADMIN_PASSWORD"; }
  elif [ -n "$DOMAIN_ARG$HTTPS_PORT_ARG" ]; then
    ensure_sso_env "${DOMAIN_ARG:-$(env_get DOMAIN)}" "${HTTPS_PORT_ARG:-$(env_get HTTPS_PORT)}"
  fi
  envdel AUTH_MODE COMPOSE_PROFILES JWT_SECRET JWT_EXPIRE_MINUTES COOKIE_SECURE BOOTSTRAP_ADMIN_PASSWORD PUBLIC_BASE_URL LOGOUT_URL
  [ "$PUBLISHED" = 0 ] || envdel PAPERGRADER_REGISTRY PAPERGRADER_TAG
}
upgrade_env
# ---------------------------------------------------------------- extra domains (sso)
# EXTRA_DOMAINS=a.org,b.com (set with ./run.sh domains) serves the same app on more, unrelated domains. Tinyauth's session cookie belongs to the parent of its portal's
# domain, so one login can't span unrelated domains: every extra domain X gets its own portal auth.X, run by its own Tinyauth (tinyauth-<domain>).
# All of them use the same users (LLDAP), the same app and the same published port. Generated on every run, never edited by hand:
#   gateway/sites/domains.caddy      the Caddy sites for each extra domain (imported by gateway/Caddyfile)
#   docker-compose.domains.yml       the tinyauth-<domain> services (added with -f; removed again when EXTRA_DOMAINS is empty)
# Browsers may reach a domain on a port other than HTTPS_PORT (HTTPS_PORT is where the gateway container is published; an nginx or other proxy in front
# of it can listen on 443 or anything else). The ports the PEOPLE use are PUBLIC_PORT (the base domain; default HTTPS_PORT) and an optional
# ":port" on each EXTRA_DOMAINS entry (default PUBLIC_PORT). Port 443 is left out of URLs.
port_suffix() { case "$1" in ""|443) ;; *) printf ':%s' "$1" ;; esac; }
domain_names() { o=""; for x in $1; do o="$o ${x%%:*}"; done; printf '%s' "${o# }"; }  # "a.org:8443 b.com" -> "a.org b.com"
normalize_extra_domains() { # prints the cleaned, space-separated name[:port] list; dies on a bad entry
  primary=$(env_get DOMAIN | tr 'A-Z' 'a-z'); out=""; seen=""
  for raw in $(printf '%s' "$1" | tr ',' ' ' | tr 'A-Z' 'a-z'); do
    e=${raw%%:*}; port=""
    case "$raw" in *:*) port=${raw#*:}
      case "$port" in ""|*[!0-9]*) die "EXTRA_DOMAINS: '$raw' has a bad port (use name:port, for example grader.other.org:443)" ;; esac
      [ "$port" -ge 1 ] && [ "$port" -le 65535 ] || die "EXTRA_DOMAINS: port $port in '$raw' is out of range" ;;
    esac
    case "$e" in
      ""|*[!a-z0-9.-]*|.*|*.|*..*|-*|*.-*|*-.*) die "EXTRA_DOMAINS: '$e' is not a valid domain name" ;;
      *.*) ;;
      *) die "EXTRA_DOMAINS: '$e' needs at least two labels (for example lan.internal)" ;;
    esac
    case "$e" in "$primary") die "EXTRA_DOMAINS: '$e' is already DOMAIN" ;; *".$primary") die "EXTRA_DOMAINS: '$e' is a subdomain of DOMAIN ($primary). It already shares the login cookie: just add it to ALLOWED_HOSTS instead" ;; esac
    case "$primary" in *".$e") die "EXTRA_DOMAINS: DOMAIN ($primary) is a subdomain of '$e'; they share one login cookie, so use '$e' as DOMAIN and list the other as an alias in ALLOWED_HOSTS" ;; esac
    case " $seen " in *" $e "*) die "EXTRA_DOMAINS: '$e' is listed twice" ;; esac
    seen="$seen $e"; out="$out $e${port:+:$port}"
  done
  printf '%s' "${out# }"
}
# a.org -> a-org: the name suffix of that domain's sign-in service and container (papergrader-sso-a-org)
slug() { printf '%s' "$1" | tr '.' '-'; }

render_domains() {
  COMPOSE_FILES=""
  mkdir -p gateway/sites  # bind-mount source must exist
  list=$(normalize_extra_domains "$(env_get EXTRA_DOMAINS)")
  defp=$(env_get PUBLIC_PORT); [ -n "$defp" ] || defp=$(env_get HTTPS_PORT)
  caddy=gateway/sites/domains.caddy
  yml=docker-compose.domains.yml
  # The API asks the Tinyauth of the domain the person used (their login cookie belongs to it): host as the browser sends it -> Tinyauth.
  instances=""
  for item in $list; do
    e=${item%%:*}; ep=${item#*:}; [ "$ep" != "$item" ] || ep=$defp
    instances="$instances,$e$(port_suffix "$ep")=http://tinyauth-$(slug "$e"):3000"
  done
  setenv TINYAUTH_INSTANCES "${instances#,}"
  {
    echo "# Generated by run.sh from EXTRA_DOMAINS in .env. Do not edit."
    for item in $list; do
      e=${item%%:*}; s=$(slug "$e")
      printf '\n%s {\n\timport /etc/caddy/tls/%s/tls.caddy\n\n\timport paper_grader tinyauth-%s\n}\n' "$e" "$e" "$s"
      printf '\nauth.%s {\n\timport /etc/caddy/tls/%s/tls.caddy\n\n\timport login_assets\n\n\thandle {\n\t\treverse_proxy tinyauth-%s:3000\n\t}\n}\n' "$e" "$e" "$s"
    done
  } > "$caddy"
  if [ -z "$list" ]; then rm -f "$yml"; return 0; fi
  # LDAP_LOGIN_PRIMARY_ONLY (default true): the extra domains' sign-in services get no LDAP settings, so Tinyauth offers no LDAP login there
  # (only Google / TINYAUTH_USERS, if configured). false: they offer LDAP like the base domain.
  case "$(env_get LDAP_LOGIN_PRIMARY_ONLY | tr 'A-Z' 'a-z')" in false|0|no|off) ldap_extra=1 ;; *) ldap_extra=0 ;; esac
  {
    echo "# Generated by run.sh from EXTRA_DOMAINS in .env. Do not edit. Keep each service in step with \`tinyauth\` in docker-compose.yml."
    echo "services:"
    for item in $list; do
      e=${item%%:*}; ep=${item#*:}; [ "$ep" != "$item" ] || ep=$defp  # the port people use on this domain
      s=$(slug "$e")
      cat <<YML
  tinyauth-$s:
    container_name: papergrader-sso-$s
    image: ghcr.io/tinyauthapp/tinyauth:\${TINYAUTH_VERSION:-v5.2.0}
    environment:
      TINYAUTH_APPURL: https://auth.$e$(port_suffix "$ep")
      TINYAUTH_AUTH_SECURECOOKIE: "true"
      TINYAUTH_UI_TITLE: \${LOGIN_TITLE:-Paper Grader}
      TINYAUTH_UI_BACKGROUNDIMAGE: \${LOGIN_BACKGROUND:-/background.webp}
      TINYAUTH_UI_FORGOTPASSWORDMESSAGE: \${LOGIN_FORGOT_MESSAGE:-Ask the administrator to reset your password.}
      TINYAUTH_AUTH_USERS: \${TINYAUTH_USERS:-}
      TINYAUTH_OAUTH_PROVIDERS_GOOGLE_CLIENTID: \${GOOGLE_CLIENT_ID:-}
      TINYAUTH_OAUTH_PROVIDERS_GOOGLE_CLIENTSECRET: \${GOOGLE_CLIENT_SECRET:-}
      TINYAUTH_OAUTH_WHITELIST: \${OAUTH_WHITELIST:-}
YML
      if [ "$ldap_extra" = 1 ]; then cat <<YML
      TINYAUTH_LDAP_ADDRESS: ldap://lldap:3890
      TINYAUTH_LDAP_BINDDN: uid=\${LDAP_OBSERVER_USER:-tinyauth_observer},ou=people,\${LDAP_BASE_DN:-dc=example,dc=com}
      TINYAUTH_LDAP_BINDPASSWORD: \${LDAP_OBSERVER_PASSWORD:-}
      TINYAUTH_LDAP_BASEDN: \${LDAP_BASE_DN:-dc=example,dc=com}
      TINYAUTH_LDAP_SEARCHFILTER: (uid=%s)
      TINYAUTH_LDAP_INSECURE: "true"
YML
      fi
      cat <<YML
    networks: [default, edge]
    depends_on:
      lldap:
        condition: service_healthy
    restart: unless-stopped

YML
    done
    # Caddy has to resolve tinyauth-<domain> when it starts, so it waits for them (they are long-running, never one-shots).
    echo "  caddy:"
    echo "    depends_on:"
    for item in $list; do printf '      tinyauth-%s:\n        condition: service_started\n' "$(slug "${item%%:*}")"; done
  } > "$yml"
  COMPOSE_FILES="-f docker-compose.yml -f $yml"
}

# PUBLIC_PORT: people reach the base domain on a port other than HTTPS_PORT (a proxy in front of the gateway). The URLs that go to browsers
# (the LLDAP link, the portal Tinyauth redirects to) must then use it. Only rewritten while PUBLIC_PORT is set.
if [ -n "$(env_get PUBLIC_PORT)" ]; then
  pp=$(env_get PUBLIC_PORT); d=$(env_get DOMAIN)
  case "$pp" in *[!0-9]*) die "PUBLIC_PORT in .env must be a port number (found '$pp')" ;; esac
  sfx=$(port_suffix "$pp")
  setenv AUTH_URL "https://auth.$d$sfx"
  setenv LDAP_ADMIN_URL "https://lldap.$d$sfx"
fi

# Every extra domain is also an allowed host (uploads fail the cross-site check otherwise). gateway/sites/.hosts remembers the hosts added
# here, so one dropped from EXTRA_DOMAINS is taken out of ALLOWED_HOSTS again (a host you put there yourself is never removed).
sync_allowed_hosts() {
  mkdir -p gateway/sites
  want=$(domain_names "$(normalize_extra_domains "$(env_get EXTRA_DOMAINS)")"); kept=""
  for h in $(cat gateway/sites/.hosts 2>/dev/null || true); do
    case " $want " in
      *" $h "*) kept="$kept $h" ;;
      *) setenv ALLOWED_HOSTS "$(env_get ALLOWED_HOSTS | tr ',' '\n' | grep -vxF "$h" | paste -sd, -)"; cfg_step; info "Removed $h from ALLOWED_HOSTS (no longer in EXTRA_DOMAINS)" ;;
    esac
  done
  for e in $want; do
    case ",$(env_get ALLOWED_HOSTS)," in *",$e,"*) ;; *) setenv ALLOWED_HOSTS "$(env_get ALLOWED_HOSTS),$e"; kept="$kept $e" ;; esac
  done
  printf '%s\n' "${kept# }" > gateway/sites/.hosts
}

# ./run.sh domains list|add|remove|set: edits EXTRA_DOMAINS, then restarts so the gateway, certificates and sign-in services follow.
domains_cmd() {
  cur=$(env_get EXTRA_DOMAINS)
  case "${1:-list}" in
    list) step "Domains"
          ok "Base domain     ${BD}$(env_get DOMAIN)${R}"
          if [ -n "$cur" ]; then ok "Extra domains   ${BD}$cur${R}"; else info "Extra domains   none (add one: ./run.sh domains add grader.other.org)"; fi
          return 0 ;;
    add) [ -n "${2:-}" ] || die "usage: ./run.sh domains add NAME[:port]"
         new=$(normalize_extra_domains "${cur:+$cur,}$2") ;;
    remove) [ -n "${2:-}" ] || die "usage: ./run.sh domains remove NAME"
            new=""; for item in $(printf '%s' "$cur" | tr ',' ' '); do [ "${item%%:*}" = "$2" ] || new="$new,$item"; done
            new=${new#,}
            [ "$new" != "$cur" ] || die "$2 is not in EXTRA_DOMAINS (./run.sh domains list)" ;;
    set) new=$(normalize_extra_domains "${2:-}") ;;
    *) die "usage: ./run.sh domains [list | add NAME[:port] | remove NAME | set A,B]   (set with nothing removes them all)" ;;
  esac
  setenv EXTRA_DOMAINS "$(printf '%s' "$new" | tr ' ' ',')"
  step "Domains"
  ok "Extra domains are now: ${BD}${new:-none}${R}"
  sync_allowed_hosts
  render_domains
  do_down && do_up
}

# LOGIN_BACKGROUND is a web address, not a file path: "./backgrounds/x.webp" would be read relative to the login page. Make it absolute.
case "$(env_get LOGIN_BACKGROUND)" in
  ./*) cfg_step; info "LOGIN_BACKGROUND: made absolute ($(env_get LOGIN_BACKGROUND) -> $(env_get LOGIN_BACKGROUND | sed 's|^\.||'))"
       setenv LOGIN_BACKGROUND "$(env_get LOGIN_BACKGROUND | sed 's|^\.||')" ;;
esac
sync_allowed_hosts
render_domains

# ---------------------------------------------------------------- containers
# Containers have descriptive names (papergrader-<role>, see docker-compose.yml). Versions before this one let podman-compose pick them
# (papergrader_<service>_1). Those must be gone BEFORE anything is started: an old database container and a new one must never run on the
# same data volume, and an old gateway would still hold the published port. They are stopped gracefully (the database gets time to flush)
# and removed; volumes, and so all data, are untouched.
retire_legacy_stop() { for c in $LEGACY; do podman stop -t 30 "$c" || true; done; }
retire_legacy_rm() {
  for c in $LEGACY; do podman rm -f "$c" || return 1; done
  podman pod rm -f pod_papergrader || true  # the old stack's pod; the new one is made by `up`
}
retire_legacy_containers() {
  LEGACY=""
  for svc in caddy proxy web worker api claude tinyauth lldap lldap-db-init lldap-bootstrap lldap-import db; do
    podman container exists "papergrader_${svc}_1" 2>/dev/null && LEGACY="$LEGACY papergrader_${svc}_1"
  done
  for c in $(podman ps -a --format '{{.Names}}' 2>/dev/null | grep '^papergrader_tinyauth-[0-9][0-9]*_1$' || true); do LEGACY="$LEGACY $c"; done
  [ -n "$LEGACY" ] || return 0
  step "Replacing containers from an earlier version"
  info "their data is kept; the new containers use the same volumes"
  task "Stopping the old containers (the database gets 30 s to flush)" retire_legacy_stop
  task "Removing them" retire_legacy_rm
}

# Part of ./run.sh migrate: print the existing users as LLDAP bootstrap documents into
# ldap-bootstrap/users.jsonl. Nothing here runs on `up`, so nothing ever re-triggers a migration by itself. The file is written HERE, on
# the host, from the container's stdout: a container can't write into a bind-mounted host folder under rootless Podman (the api
# runs as uid 1000, the folder belongs to another uid). Users keep their papers and grades: the app matches them by email on
# their first sign-in.
db_up() { compose up -d db && wait_until 60 compose exec -T db pg_isready -U grader; }
directory_up() { compose up -d lldap && wait_until 90 compose exec -T lldap /app/lldap healthcheck --config-file /data/lldap_config.toml; }
export_run() { compose run --rm -T --no-deps api python -m app.export_ldap_users > "$EXPORT_TMP"; }
export_users() {
  mkdir -p ldap-bootstrap && chmod 755 ldap-bootstrap
  task "Database" db_up
  EXPORT_TMP=$(mktemp)
  if ! task_try "Exporting the active users" export_run; then
    rm -f "$EXPORT_TMP"
    hint "an api image older than this run.sh also causes this: git checkout -> ./run.sh up rebuilds, release bundle -> ./run.sh update"
    return 1
  fi
  grep '^{' "$EXPORT_TMP" > ldap-bootstrap/users.jsonl || true  # keep only the JSON lines; an empty file means "nobody to export"
  chmod 644 ldap-bootstrap/users.jsonl
  rm -f "$EXPORT_TMP"
  info "$(wc -l < ldap-bootstrap/users.jsonl | tr -d ' ') user(s) written to ldap-bootstrap/users.jsonl"
}

# MANUAL, only ./run.sh migrate: for an install that used the app's own password login. Copies its people (id, email, name, role) into the new user
# directory (LLDAP) WITHOUT passwords (bcrypt hashes can't be imported), in the group matching their old role. They keep their papers and grades:
# on first sign-in the app matches them by email. Safe to repeat. After this, give people a password in LLDAP, or let them use Google sign-in.
migrate_users() {
  : > "$RUNLOG" 2>/dev/null || true
  retire_legacy_containers
  build_images
  step "User directory"
  sso_setup  # starts the database and the new user directory, and makes its groups and service account
  step "Moving the people"
  task "Database schema up to date" compose run --rm -T --no-deps api alembic upgrade head
  export_users || die "the export failed; nothing was imported"
  if [ -s ldap-bootstrap/users.jsonl ]; then
    task "Importing them into the user directory" compose_profile migrate run --rm -T --no-deps lldap-import
    step "Done"
    ok "They keep their papers and grades (matched by email on their first sign-in)"
    hint "Give each person a password in LLDAP: https://lldap.$(env_get DOMAIN)$(port_suffix "$(env_get HTTPS_PORT)"), user ${BD}admin${R}, Users, the person, Modify password"
    note "or let them use Google sign-in (OAUTH_WHITELIST in .env)"
  else
    info "No active users to migrate"
  fi
  rm -f .migrate-pending
}

build_images() {
  step "Images"
  if [ "$PUBLISHED" = 0 ]; then
    APP_VERSION=$(git describe --tags --always --dirty 2>/dev/null || echo dev); export APP_VERSION  # the footer of the app shows it
    task "Building from this checkout (cached layers are reused; the first time takes a few minutes)" compose build
  else
    task "Pulling the images of $VERSION" compose pull
  fi
}
# sso: SELF-SIGNED certificates, one per domain, made only when that domain has none (an existing certificate is never touched, so a real one
# you put in place stays). The base domain's lives in gateway/tls/ (wildcard.crt, wildcard.key, tls.caddy; covers <DOMAIN>, auth.<DOMAIN>,
# lldap.<DOMAIN>); each extra domain's in gateway/tls/<name>/ (the same three files; covers <name> and auth.<name>). Caddy takes each domain's
# certificate through its tls.caddy. (Caddy's own CA would need its root trusted in every browser, and a browser that has met another "Caddy Local
# Authority" before rejects the new one with "certificate has an invalid signature".) To use a real certificate, replace the three files of that
# domain (the file names must stay). Certificates of domains removed from EXTRA_DOMAINS are left in place, in case you add them back.
make_cert_in() { # make_cert_in DIR NAME SANS  (DIR under gateway/tls; "" = the base domain's, in gateway/tls itself)
  dir=gateway/tls${1:+/$1}; name=$2; sans=$3
  if [ -f "$dir/wildcard.crt" ] && [ -f "$dir/wildcard.key" ] && [ -f "$dir/tls.caddy" ]; then return 0; fi
  command -v openssl >/dev/null 2>&1 || die "openssl is needed once to make the self-signed certificate. Install it, or put your own certificate in $dir/ (wildcard.crt, wildcard.key, tls.caddy)."
  mkdir -p "$dir"
  ( umask 077
    openssl req -x509 -newkey rsa:2048 -nodes -sha256 -days 365 \
      -keyout "$dir/wildcard.key" -out "$dir/wildcard.crt" \
      -subj "/CN=$name" -addext "subjectAltName=$sans" 2>/dev/null ) \
    || die "could not create the self-signed certificate for $name"
  chmod 644 "$dir/wildcard.crt"
  chmod 600 "$dir/wildcard.key"  # Caddy runs as the container's root, which is this user under rootless Podman
  printf 'tls /etc/caddy/tls/%swildcard.crt /etc/caddy/tls/%swildcard.key\n' "${1:+$1/}" "${1:+$1/}" > "$dir/tls.caddy"
  ok "Self-signed certificate for $name (in $dir/, valid 365 days)"; CERTS_MADE=1
}

CERTS_MADE=""
make_gateway_cert() {
  d=$(env_get DOMAIN)
  mkdir -p gateway/tls
  # An install from before per-domain certificates has one certificate that also names the extra domains; .domain recorded them after the
  # base domain. It still serves the base domain, so only a changed DOMAIN (the first word) makes a new one.
  if [ -f gateway/tls/.domain ] && [ "$(cut -d' ' -f1 gateway/tls/.domain)" != "$d" ]; then
    rm -f gateway/tls/wildcard.crt gateway/tls/wildcard.key gateway/tls/tls.caddy gateway/tls/.domain
  fi
  make_cert_in "" "$d" "DNS:$d,DNS:auth.$d,DNS:lldap.$d,DNS:*.$d"
  printf '%s\n' "$d" > gateway/tls/.domain
  for e in $(domain_names "$(normalize_extra_domains "$(env_get EXTRA_DOMAINS)")"); do
    make_cert_in "$e" "$e" "DNS:$e,DNS:auth.$e,DNS:*.$e"
  done
}
# sso: the one-shot setup (create the lldap database, then the read-only account, groups and first admin), done BEFORE the long-running
# services start and run with --rm so nothing is left over for them to depend on. A service that depends on a finished one-shot
# can't be restarted by Podman after a reboot ("dependencies ... are not running: container state improper").
sso_setup() {
  podman rm -f papergrader-directory-db-init papergrader-directory-bootstrap >/dev/null 2>&1 || true  # leftovers of an interrupted run
  task "Database" db_up
  task "Directory database" compose_profile setup run --rm -T --no-deps lldap-db-init
  task "Directory service" directory_up
  # The bootstrap logs in as `admin` with LLDAP_ADMIN_PASSWORD from .env. LLDAP reads that password only when it first creates `admin`, so if
  # LLDAP now answers 401 the admin password has been changed since: the directory has been set up and is in use, and there is nothing
  # for the bootstrap to do (it would just die with "jq: parse error: Invalid numeric literal"). Skip it.
  code=$(compose exec -T lldap sh -c 'curl -s -o /dev/null -w "%{http_code}" -X POST -H "Content-Type: application/json" -d "{\"username\":\"admin\",\"password\":\"$LLDAP_LDAP_USER_PASS\"}" http://localhost:17170/auth/simple/login' 2>/dev/null || true)
  if [ "$code" = 401 ]; then
    info "Directory accounts and groups: already set up (the admin password was changed from .env), skipped"
    return 0
  fi
  task "Directory accounts and groups" compose_profile setup run --rm -T --no-deps lldap-bootstrap
}

# Stop and remove the containers (volumes and data are kept). The one-shot containers and the sign-in services of domains that are no longer
# in EXTRA_DOMAINS are not in the compose files any more, so they are removed here by name, only when they actually exist.
do_down() {
  retire_legacy_containers
  step "Stopping"
  for c in papergrader-directory-db-init papergrader-directory-bootstrap papergrader-directory-import \
           $(podman ps -a --format '{{.Names}}' 2>/dev/null | grep '^papergrader-sso-' || true); do
    if podman container exists "$c" 2>/dev/null; then
      podman rm -f "$c" >/dev/null 2>&1 || warn "could not remove $c"
    fi
  done
  task "Stopping and removing the containers" compose down
  info "your data is kept in the volumes"
}

# MANUAL: put a new Caddyfile into the RUNNING gateway container and reload Caddy (no downtime, no rebuild). This is for a server that
# only has the release bundle (the Caddyfile is baked into the image there). The file is validated inside the container first, so it sees
# the container's real DOMAIN, LLDAP_ADMIN_USERS and certificates; a failed reload restores the previous file. The change lives in the
# container only: up / pullup recreate it from the image. To keep it, change gateway/Caddyfile in the repo and release.
caddy_update() {
  conf=/etc/caddy/Caddyfile
  compose exec -T caddy true >/dev/null 2>&1 || die "the gateway is not running (./run.sh status). Start the stack first: ./run.sh up"
  case "${1:-}" in
    --show) compose exec -T caddy cat "$conf" >&3; return ;;
    --revert)
      compose exec -T caddy sh -c "test -f $conf.bak" || die "there is no previous Caddyfile to go back to"
      compose exec -T caddy sh -c "cp $conf.bak $conf"
      compose exec -T caddy caddy reload --config "$conf" --adapter caddyfile || die "reloading the previous Caddyfile failed (see above)"
      ok "Reverted to the previous Caddyfile"; return ;;
    ""|-h|--help) echo "usage: ./run.sh caddy FILE | --show | --revert" >&3; return ;;
  esac
  [ -s "$1" ] || die "'$1' does not exist or is empty"
  step "New Caddyfile"
  info "Uploading $1"
  compose exec -T caddy sh -c 'cat > /tmp/Caddyfile.new' < "$1" || die "could not copy the file into the container"
  info "Validating inside the container"
  if ! cout=$(compose exec -T caddy caddy validate --config /tmp/Caddyfile.new --adapter caddyfile 2>&1); then
    printf '%s\n' "$cout" | grep -v '^{"level":"info"' || true   # Caddy's info lines are noise; its error line is JSON too, so keep it
    die "the new Caddyfile is not valid; nothing was changed"
  fi
  printf '%s\n' "$cout" | grep -v '^{"level":"info"' || true
  info "Installing and reloading"
  compose exec -T caddy sh -c "cp $conf $conf.bak && cp /tmp/Caddyfile.new $conf"
  if ! compose exec -T caddy caddy reload --config "$conf" --adapter caddyfile; then
    compose exec -T caddy sh -c "cp $conf.bak $conf"
    die "reload failed; the previous Caddyfile was restored"
  fi
  ok "Caddy runs the new Caddyfile until the container is recreated (./run.sh up or update)"
  note "undo with: ./run.sh caddy --revert"
}

# The Claude login lives in the claude container's home (volume papergrader_claude-home), so it survives restarts, recreates and updates.
claude_cli() { # claude_cli ONE-OFF-NAME ARGS...: run the Claude CLI in a one-off container that shares the login volume
  n=$1; shift
  podman rm -f "$n" >/dev/null 2>&1 || true
  compose run --rm --name "$n" "$@"
}
do_claude() {
  [ "$PUBLISHED" = 1 ] || task "Building the claude image" compose build claude
  case "$1" in
    claude-login)
      step "Claude login"
      info "Follow the prompts: open the printed URL in your browser, sign in, and paste the code back here"
      echo
      claude_cli papergrader-claude-login claude claude auth login
      echo
      claude_cli papergrader-claude-login claude claude auth status --text
      echo
      ok "The login is stored in the 'papergrader_claude-home' volume and survives restarts and updates" ;;
    claude-status) claude_cli papergrader-claude-status claude claude auth status --text ;;
    claude-logout) claude_cli papergrader-claude-logout claude claude auth logout ;;
    claude-token)
      step "Claude token"
      info "This prints a long-lived token. Put it in .env as CLAUDE_CODE_OAUTH_TOKEN=..., then run ./run.sh restart"
      echo
      claude_cli papergrader-claude-login claude claude setup-token ;;
  esac
}

# The containers of this project, one line each: green when running (and healthy), yellow while starting or waiting for another, red when stopped.
show_containers() {
  podman ps -a --filter name=papergrader --format '{{.Names}}|{{.Status}}' 2>/dev/null | sort | while IFS='|' read -r n st; do
    case "$st" in
      *unhealthy*|Exited*|Stopped*|Dead*) col=$RD ;;
      Created*|*starting*|*Paused*) col=$YL ;;
      *) col=$GN ;;
    esac
    printf '  %s%s%s %-34s %s%s%s\n' "$col" "$S_UP" "$R" "$n" "$DM" "$st" "$R"
  done
}
# Succeeds once no container is still starting or waiting for the ones it depends on.
wait_ready() {
  n=$1; i=0
  while [ "$i" -lt "$n" ]; do
    pending=$(podman ps -a --filter name=papergrader --format '{{.Status}}' 2>/dev/null | grep -cE '^(Created|.*starting)' || true)
    [ "$pending" = 0 ] && return 0
    i=$((i+2)); sleep 2
  done
  return 1
}

# Release installs: once the new version is up, the images of earlier versions are only taking disk space. `rmi` without -f never removes
# one that a container still uses. Nothing happens while any container is stopped or unhealthy, so a bad update can still be rolled back.
remove_old_images() {
  [ "$PUBLISHED" = 1 ] && [ "$VERSION" != dev ] || return 0
  if podman ps -a --filter name=papergrader --format '{{.Status}}' | grep -qE 'unhealthy|starting|^(Exited|Stopped|Dead|Created)'; then
    info "Older images were kept, because not every container is up"
    return 0
  fi
  n=0
  for i in $(own_images | grep -v ":$VERSION\$" || true); do
    ! podman rmi "$i" >/dev/null 2>&1 || n=$((n+1))
  done
  [ "$n" = 0 ] || ok "Removed $n image(s) of earlier versions"
}

do_up() {
  : > "$RUNLOG" 2>/dev/null || true
  check_update
  retire_legacy_containers
  build_images
  step "Certificates"
  mkdir -p gateway/tls backgrounds  # bind-mount sources must exist
  CERTS_MADE=""
  make_gateway_cert
  [ -n "$CERTS_MADE" ] || ok "Certificates are in place (gateway/tls/)"
  step "User directory"
  sso_setup
  step "Starting"
  task "Creating and starting the containers" compose up -d --force-recreate
  if task_try "Waiting for everything to come up" wait_ready 150; then remove_old_images
  else warn "some containers are still starting; check ./run.sh status in a minute"; fi
  show_containers
  d=$(env_get DOMAIN); p=$(env_get PUBLIC_PORT); [ -n "$p" ] || p=$(env_get HTTPS_PORT)
  step "Ready"
  ok "Open ${BD}https://$d$(port_suffix "$p")${R}"
  note "self-signed certificate: accept the browser warning once for each of $d, auth.$d and lldap.$d"
  info "Hosts file on every machine that browses to it: <this machine's IP>  $d auth.$d lldap.$d"
  for item in $(normalize_extra_domains "$(env_get EXTRA_DOMAINS)"); do
    e=${item%%:*}; ep=${item#*:}; [ "$ep" != "$item" ] || ep=$p
    info "Also served at ${BD}https://$e$(port_suffix "$ep")${R} (own sign-in portal; sessions are per domain), hosts file: <this machine's IP>  $e auth.$e"
  done
  info "Sign in as ${BD}admin${R}; the password is LLDAP_ADMIN_PASSWORD in .env"
  ag=$(env_get LDAP_ADMIN_GROUP); tg=$(env_get LDAP_TA_GROUP)
  info "People are managed at https://lldap.$d$(port_suffix "$p"): put them in ${ag:-papergrader_admins} (admins) or ${tg:-papergrader_tas} (TAs)"
  hint "Claude must be signed in once:  ./run.sh claude-login"
  pending_notice
}
pending_notice() {
  [ ! -e .migrate-pending ] || {
    step "Action needed"
    warn "This install used the old password login and its people are not in the new user directory yet."
    note "Run ./run.sh migrate once to copy them (no passwords; they keep their papers and grades)."
  }
}

case "$CMD" in
  up) do_up ;;
  down) do_down ;;
  restart) do_down && do_up ;;
  migrate) migrate_users ;;
  domains) domains_cmd "$@" ;;
  compose) [ $# -gt 0 ] || die "usage: ./run.sh compose <podman-compose arguments>, e.g. ./run.sh compose exec -T db pg_dump -U grader grader"
           compose "$@" >&3 ;;
  caddy) caddy_update "$@" ;;
  status) step "Containers"; show_containers; pending_notice ;;
  logs) # The names in the help are the roles; the compose services are called tinyauth, lldap, db and caddy.
        svcs=""
        for w in $REST; do
          case "$w" in
            sso) w=tinyauth ;; directory) w=lldap ;; database) w=db ;; gateway) w=caddy ;;
            sso-*) w=tinyauth-${w#sso-} ;;  # an extra domain's sign-in service: sso-lan-internal2
          esac
          svcs="$svcs $w"
        done
        # shellcheck disable=SC2086
        compose logs -f --tail 200 $svcs >&3 ;;
  claude-*) do_claude "$CMD" ;;
  dev) # only rebuild is left here: the others ran above
       step "Rebuilding api, worker, web and claude"
       task "Building the images" compose build api worker web claude
       task "Recreating those containers" compose up -d --force-recreate --no-deps api worker web claude
       ok "Done (the gateway was not touched: use ./run.sh restart after changing domains or the Caddyfile)" ;;
esac
