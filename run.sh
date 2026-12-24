#!/usr/bin/env sh
# Paper Grader: the one script that installs, runs and updates it. Podman + podman-compose only (installed for you if missing).
# Run it from the folder it lives in. Everything it needs is stored in .env there.
#
#   ./run.sh --help            every command and option, laid out for the terminal (./run.sh help COMMAND for one)
#
# First run: ./run.sh up --domain lan.internal --admin-email me@example.edu   (every option is optional and stored in .env)
#
# Sign-in is a gateway (Caddy + Coraza WAF + Tinyauth, people stored in LLDAP on Postgres): the only thing published on the network
# is https://<PRIMARY_DOMAIN>:<GATEWAY_PORT>. Who may enter, and as what, comes from LLDAP groups. There is no password login in the app itself.
#
# What it does for you, in order:
#   1. checks that podman is installed and that your user has subuid/subgid ranges (rootless needs them);
#   2. uses podman-compose if it is installed; otherwise makes ./.venv and installs podman-compose into it;
#   3. uses ./.env if it exists, otherwise creates it with fresh random secrets, then brings an older .env up to date.
# Re-running never overwrites an existing .env or certificate. To start over, delete them and ./data (see docs/how-it-runs.md).
# The data lives in plain folders next to this script (./data/db, ./data/storage, ./data/caddy), not in podman volumes.
#
# A release bundle has no source (no ./api): its docker-compose.yml names the images of exactly this version, which are pulled.
# In a git checkout the images are built locally.
set -eu
cd "$(dirname "$0")"

# Baked in by the release workflow (it rewrites this line in the bundle); "dev" in a git checkout.
VERSION=dev

# The functions live in scripts/lib/*.sh (definitions only, sourced here so they share this script's variables). The folder must stay next to
# run.sh; a release bundle ships it too. One file per job: output, tasks, help, env, update, destroy, data, migrate, backup, restore, domains, stack, caddy, claude.
for _lib in output tasks help env update destroy data migrate backup restore domains stack caddy claude; do
  [ -f "scripts/lib/$_lib.sh" ] || { echo "run.sh: scripts/lib/$_lib.sh is missing: the scripts/lib folder must stay next to run.sh" >&2; exit 1; }
  # shellcheck disable=SC1090
  . "scripts/lib/$_lib.sh"
done

# ---------------------------------------------------------------- options and commands
PRIMARY_DOMAIN_ARG=""; ADMIN_EMAIL=""; GATEWAY_PORT_ARG=""  # first-run values from the command line (stored in .env)
CMD=""; REST=""
while [ $# -gt 0 ]; do
  case "$1" in
    --admin-email) [ $# -ge 2 ] || die "--admin-email needs a value"; ADMIN_EMAIL=$2; shift 2 ;;
    --https-port) [ $# -ge 2 ] || die "--https-port needs a value"; GATEWAY_PORT_ARG=$2; shift 2 ;;
    --domain) [ $# -ge 2 ] || die "--domain needs a value"; PRIMARY_DOMAIN_ARG=$2; shift 2 ;;
    --extra-domains) die "--extra-domains is now a command: ./run.sh domains set A,B   (or: domains add D, domains remove D, domains list)" ;;
    --auth-mode|--host) die "$1 is gone: the app's own password login (AUTH_MODE=local) was removed. Sign-in is the gateway now. If this install used passwords, run ./run.sh migrate-passwords once." ;;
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
  up|down|restart|status|logs|update|self-destruct|migrate-passwords|migrate-volumes|backup|restore|claude-status|claude-token|domains|compose|caddy|dev|version|help) ;;
  claude-login|claude-logout) die "'$CMD' was removed (the Claude login no longer lives in a volume). To sign in: ./run.sh claude-token, put the token in .env as CLAUDE_CODE_OAUTH_TOKEN=..., then ./run.sh restart. To sign out: delete that line (or ANTHROPIC_API_KEY) from .env." ;;
  pull|pullup) die "'$CMD' was replaced by: ./run.sh update   (it downloads the newest release's run.sh and images together, then restarts)" ;;
  login) die "'login' was removed: ./run.sh claude-token prints a token for .env (CLAUDE_CODE_OAUTH_TOKEN)" ;;
  migrate) die "'migrate' was renamed: ./run.sh migrate-passwords (copies the users of the old password login). To move the data out of podman volumes: ./run.sh migrate-volumes" ;;
  export-users) die "'export-users' is part of: ./run.sh migrate-passwords" ;;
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
compose() { "$PC" -p "$PROJECT" $COMPOSE_FILES "$@"; }
compose_profile() { p=$1; shift; "$PC" -p "$PROJECT" $COMPOSE_FILES --profile "$p" "$@"; }  # the one-shot containers (setup, migrate)

[ ! -f .env ] || migrate_env_names  # older setting names (DOMAIN, EXTRA_DOMAINS, HTTPS_PORT ...) -> today's, before anything reads them
if [ ! -f .env ]; then make_env
elif [ -z "$(env_get LLDAP_JWT_SECRET)" ] && ! had_data_before_sso; then complete_new_env  # written by hand before the first run
fi

# PROJECT_NAME (.env, default papergrader): the compose project and the prefix of every container name. A second copy of the stack on the same
# server (same user) needs its own, plus its own GATEWAY_PORT. The default keeps the names of existing installs.
PROJECT=$(env_get PROJECT_NAME); PROJECT=${PROJECT:-papergrader}
case "$PROJECT" in [a-z0-9]*) ;; *) die "PROJECT_NAME in .env must start with a lowercase letter or digit (found '$PROJECT')" ;; esac
case "$PROJECT" in *[!a-z0-9-]*) die "PROJECT_NAME in .env may only hold lowercase letters, digits and - (found '$PROJECT')" ;; esac
case "$CMD" in up|down|restart|domains|backup|restore|self-destruct) project_guard ;; esac  # not while another folder's stack has this name

upgrade_env

# LOGIN_BACKGROUND is a web address, not a file path: "./backgrounds/x.webp" would be read relative to the login page. Make it absolute.
case "$(env_get LOGIN_BACKGROUND)" in
  ./*) cfg_step; info "LOGIN_BACKGROUND: made absolute ($(env_get LOGIN_BACKGROUND) -> $(env_get LOGIN_BACKGROUND | sed 's|^\.||'))"
       setenv LOGIN_BACKGROUND "$(env_get LOGIN_BACKGROUND | sed 's|^\.||')" ;;
esac
render_domains          # gateway/sites/domains.caddy and docker-compose.domains.yml from ADDITIONAL_DOMAINS
derive_domain_settings  # the portal URL, LLDAP link, Tinyauth map and allowed hosts, exported for compose (never stored in .env)
ensure_data_dirs  # the bind-mount sources must exist, with the right owners, before podman starts anything

CERTS_MADE=""  # set by make_gateway_cert (scripts/lib/stack.sh)

case "$CMD" in
  up) do_up ;;
  down) do_down ;;
  restart) legacy_guard; do_down && do_up ;;
  migrate-passwords) migrate_users ;;
  migrate-volumes) migrate_volumes ;;
  backup) do_backup $REST ;;
  restore) do_restore $REST ;;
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
       legacy_guard
       step "Rebuilding api, worker, web and claude"
       task "Building the images" compose build api worker web claude
       task "Recreating those containers" compose up -d --force-recreate --no-deps api worker web claude
       ok "Done (the gateway was not touched: use ./run.sh restart after changing domains or the Caddyfile)" ;;
esac
