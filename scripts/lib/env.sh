# shellcheck shell=sh
# Sourced by run.sh (never run on its own): .env: reading, writing, creating and bringing it up to date.
# Definitions only. They use run.sh's globals (REST, PC, PUBLISHED, VERSION, the colours ...), so they only work when sourced from it.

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

env_get() { sed -n "s/^$1=//p" .env 2>/dev/null | tail -1; }  # the last line wins, as it does for compose

setenv_missing() { [ -n "$(env_get "$1")" ] || setenv "$1" "$2"; }

envdel() { # envdel KEY...  (remove the lines of keys that no longer exist)
  [ -f .env ] || return 0
  for k in "$@"; do
    grep -q "^$k=" .env || continue
    tmp=$(mktemp); grep -v "^$k=" .env > "$tmp" || true; cat "$tmp" > .env; rm -f "$tmp"
  done
}

# The values the gateway needs. On a new .env everything is generated; on an existing one only what is missing is added. Nothing derived from the
# domain (portal URL, LLDAP link, allowed hosts ...) is stored: run.sh works those out on every run (derive_domain_settings in domains.sh).
ensure_sso_env() { # ensure_sso_env PRIMARY_DOMAIN GATEWAY_PORT
  setenv PRIMARY_DOMAIN "$1"
  setenv GATEWAY_PORT "$2"
  setenv_missing LLDAP_JWT_SECRET "$(rand_hex 32)"
  setenv_missing LLDAP_KEY_SEED "$(rand_hex 32)"
  setenv_missing LLDAP_DB_PASSWORD "$(rand_hex 16)"
  setenv_missing LDAP_OBSERVER_PASSWORD "$(rand_hex 16)"
  if [ -z "$(env_get LLDAP_ADMIN_PASSWORD)" ]; then
    setenv LLDAP_ADMIN_PASSWORD "$(rand_hex 9)"; NEW_LLDAP_ADMIN=1
  fi
}

# ---- first run: the few things only the person can say (asked on a terminal; flags or .env values are never asked again)
check_domain() {
  case "$1" in
    *[!a-z0-9.-]*) echo "use lowercase letters, digits, dots and dashes only" ;;
    .*|*.|-*|*-|*..*) echo "that is not a domain name" ;;
    *.*) ;;
    *) echo "it needs at least two labels, e.g. lan.internal or grader.school.edu" ;;
  esac
}
check_port() {
  case "$1" in ""|*[!0-9]*) echo "a port is a number"; return ;; esac
  if [ "$1" -lt 1 ] || [ "$1" -gt 65535 ]; then echo "a port is between 1 and 65535"
  elif [ "$1" -lt 1024 ] && [ "$(id -u)" != 0 ]; then echo "rootless podman cannot publish ports below 1024; pick 1024 or above"
  elif port_busy "$1"; then echo "port $1 is already in use on this machine"
  fi
}
check_email() {
  case "$1" in *[[:space:]\|]*) echo "no spaces in an email address" ;; ?*@?*.?*) ;; *) echo "that is not an email address" ;; esac
}
check_project() {
  case "$1" in
    [a-z0-9]*) ;; *) echo "start with a lowercase letter or digit"; return ;; esac
  case "$1" in *[!a-z0-9-]*) echo "lowercase letters, digits and - only"; return ;; esac
  other=$(project_elsewhere "$1")
  [ -z "$other" ] || echo "a stack named $1 already runs from $other"
}
port_busy() { # best effort: a listening TCP socket on that port (ss is on nearly every Linux; elsewhere nothing is known)
  command -v ss >/dev/null 2>&1 && [ -n "$(ss -Hltn "sport = :$1" 2>/dev/null)" ]
}
free_port() { p=$1; while port_busy "$p"; do p=$((p + 1)); done; echo "$p"; }
free_project() { n=2; while [ -n "$(project_elsewhere "papergrader-$n")" ]; do n=$((n + 1)); done; echo "papergrader-$n"; }

ask() { # ask QUESTION DEFAULT CHECK: prints the answer (DEFAULT on Enter). CHECK prints why a value is refused; asks again until it is fine
  while :; do
    printf '  %s %s[%s]%s: ' "$1" "$DM" "$2" "$R" >&2
    a=""; read -r a || a=""
    a=$(printf '%s' "$a" | tr -d '[:space:]')
    [ "$3" != check_domain ] || a=$(printf '%s' "$a" | tr 'A-Z' 'a-z')
    [ -n "$a" ] || a=$2
    why=$("$3" "$a")
    [ -n "$why" ] || { printf '%s' "$a"; return 0; }
    warn "$why"
  done
}

# The values a new install needs from the person: PRIMARY_DOMAIN, GATEWAY_PORT, BOOTSTRAP_ADMIN_EMAIL, and PROJECT_NAME when the default name is taken
# by another folder's stack. A flag wins, then what a hand-written .env already says; the rest is asked on a terminal, or defaulted without one.
first_run_values() {
  ask_ok=""; [ -t 0 ] && [ -t 1 ] && ask_ok=1
  d=${PRIMARY_DOMAIN_ARG:-$(env_get PRIMARY_DOMAIN)}
  p=${GATEWAY_PORT_ARG:-$(env_get GATEWAY_PORT)}
  e=${ADMIN_EMAIL:-$(env_get BOOTSTRAP_ADMIN_EMAIL)}; [ "$e" != admin@example.com ] || e=""
  n=$(env_get PROJECT_NAME)
  if [ -n "$ask_ok" ] && { [ -z "$d" ] || [ -z "$e" ] || [ -z "$n" ]; }; then
    cfg_step
    info "First run: a few questions (Enter keeps the suggestion; all of it is stored in .env)"
  fi
  if [ -z "$n" ] && [ -n "$(project_elsewhere papergrader)" ]; then  # a second copy on this server: it needs its own name (and port)
    if [ -n "$ask_ok" ]; then
      note "A Paper Grader named 'papergrader' already runs from $(project_elsewhere papergrader); this copy needs its own name."
      n=$(ask "Name for this copy (containers are <name>-api ...)" "$(free_project)" check_project)
      [ -n "$GATEWAY_PORT_ARG" ] || p=""  # the other copy has the default port: ask for this one's below
    else
      die "A Paper Grader named 'papergrader' already runs from $(project_elsewhere papergrader). Set PROJECT_NAME and GATEWAY_PORT in .env for this copy, or run ./run.sh up on a terminal to be asked."
    fi
  fi
  [ -z "$n" ] || setenv PROJECT_NAME "$n"
  if [ -z "$d" ]; then
    if [ -n "$ask_ok" ]; then d=$(ask "Primary domain people browse to (login at auth.<it>, user management at lldap.<it>)" lan.internal check_domain); else d=lan.internal; fi
  fi
  if [ -z "$p" ]; then
    if [ -n "$ask_ok" ]; then p=$(ask "HTTPS port the gateway listens on (GATEWAY_PORT)" "$(free_port 5904)" check_port); else p=5904; fi
  fi
  if [ -z "$e" ]; then
    if [ -n "$ask_ok" ]; then e=$(ask "Email of the first admin (LLDAP user 'admin')" admin@example.com check_email); else e=admin@example.com; fi
  fi
  d=$(printf '%s' "$d" | tr 'A-Z' 'a-z')  # domain names are case-insensitive; certificates and Host checks want them lowercase
  why=$(check_domain "$d"); [ -z "$why" ] || die "domain '$d': $why"  # flags and .env values are checked too, not only answers
  why=$(check_email "$e"); [ -z "$why" ] || die "admin email '$e': $why"
  setenv BOOTSTRAP_ADMIN_EMAIL "$e"
  ensure_sso_env "$d" "$p"
}

new_env_secrets() { # the generated values of a new install. DB_PASSWORD is only ever generated here, before any database exists
  setenv_missing CLAUDE_RUNNER_TOKEN "$(rand_hex 32)"
  dbp=$(env_get DB_PASSWORD)
  if [ -z "$dbp" ] || [ "$dbp" = grader ]; then setenv DB_PASSWORD "$(rand_hex 16)"; fi
}

first_run_done() {
  cfg_step
  ok "$1"
  info "First admin: user ${BD}admin${R} ($(env_get BOOTSTRAP_ADMIN_EMAIL)), password ${BD}$(env_get LLDAP_ADMIN_PASSWORD)${R}"
  note "also in .env as LLDAP_ADMIN_PASSWORD"
  CREATED_ENV=1
}

make_env() {
  [ -f .env.example ] || die ".env.example is missing next to run.sh"
  umask 077
  cp .env.example .env
  chmod 600 .env
  envdel GATEWAY_PORT  # the example's 5904 is a suggestion, not a choice: asked (or defaulted) like the rest
  first_run_values
  new_env_secrets
  first_run_done "Created .env with new random secrets (mode 600)"
}

# A .env without the user directory's secrets is either an install from before single sign-on (it has data: its people must be migrated) or a NEW
# one whose .env was written by hand before the first ./run.sh (PROJECT_NAME and GATEWAY_PORT for a second copy, say), or a make_env that was
# interrupted. Only the first has anybody to migrate.
had_data_before_sso() {
  [ "$(env_get AUTH_MODE)" = local ] && return 0
  dir_empty data/db || return 0
  pn=$(env_get PROJECT_NAME); [ "${pn:-papergrader}" = papergrader ] && volume_exists papergrader_dbdata && return 0
  return 1
}

complete_new_env() { # a hand-written .env of a new install: fill in what it lacks, as make_env would have
  [ -f .env.example ] || die ".env.example is missing next to run.sh"
  chmod 600 .env
  [ ! -s .env ] || [ -z "$(tail -c1 .env)" ] || echo >> .env
  # the example's settings this .env does not have (its own values win); GATEWAY_PORT is asked like on a new install
  grep -E '^[A-Z_][A-Z0-9_]*=' .env.example | while IFS= read -r line; do
    k=${line%%=*}
    [ "$k" = GATEWAY_PORT ] || grep -q "^$k=" .env || printf '%s\n' "$line" >> .env
  done
  first_run_values
  new_env_secrets
  first_run_done "Completed your .env with the missing settings and new random secrets"
}

envrename() { # envrename OLD NEW: rename the key in place (its line, and any comment above it, stay where they are). NEW already set: OLD is dropped
  grep -q "^$1=" .env 2>/dev/null || return 0
  if [ -n "$(env_get "$2")" ]; then envdel "$1"; return 0; fi
  envdel "$2"  # an empty NEW= line (from .env.example) would otherwise shadow the renamed one
  tmp=$(mktemp); sed "s|^$1=|$2=|" .env > "$tmp" && cat "$tmp" > .env; rm -f "$tmp"
  cfg_step; info "Renamed $1 to $2 in .env"
}

# The domain settings were renamed and cut down to two (see .env.example and scripts/lib/domains.sh). Runs on EVERY .env before anything reads it,
# so an older one keeps working; idempotent.
migrate_env_names() {
  envrename DOMAIN PRIMARY_DOMAIN
  envrename EXTRA_DOMAINS ADDITIONAL_DOMAINS
  envrename HTTPS_PORT GATEWAY_PORT
  envrename PUBLIC_PORT PUBLIC_HTTPS_PORT
  envrename HTTPS_BIND GATEWAY_BIND_ADDRESS
  # LDAP_LOGIN_PRIMARY_ONLY=false meant "LDAP login on the extra domains too"; the new switch says that the positive way round (default false)
  if grep -q '^LDAP_LOGIN_PRIMARY_ONLY=' .env; then
    case "$(env_get LDAP_LOGIN_PRIMARY_ONLY | tr 'A-Z' 'a-z')" in
      false|0|no|off) setenv_missing LDAP_LOGIN_ON_ADDITIONAL_DOMAINS true ;;
    esac
    envdel LDAP_LOGIN_PRIMARY_ONLY
    cfg_step; info "Replaced LDAP_LOGIN_PRIMARY_ONLY with LDAP_LOGIN_ON_ADDITIONAL_DOMAINS in .env"
  fi
  # ALLOWED_HOSTS is derived now. Hosts someone added by hand (not localhost, the domains, or what run.sh itself added, listed in
  # gateway/sites/.hosts) were aliases of the primary domain: those become ADDITIONAL_DOMAINS entries; anything else can't be served and is dropped.
  if grep -q '^ALLOWED_HOSTS=' .env; then
    primary=$(env_get PRIMARY_DOMAIN | tr 'A-Z' 'a-z'); managed=" localhost 127.0.0.1 $primary $(cat gateway/sites/.hosts 2>/dev/null || true) "
    for e in $(printf '%s' "$(env_get ADDITIONAL_DOMAINS)" | tr ',' ' '); do managed="$managed ${e%%:*} "; done
    set -f  # entries like *.school.edu are patterns for the web app, not file names to expand
    for h in $(env_get ALLOWED_HOSTS | tr ',' ' ' | tr 'A-Z' 'a-z'); do
      case "$managed" in *" $h "*) continue ;; esac
      case "$h" in
        *".$primary") case "${h%".$primary"}" in
                        *.*|"*"|auth|lldap) ;;
                        *) cur=$(env_get ADDITIONAL_DOMAINS); setenv ADDITIONAL_DOMAINS "${cur:+$cur,}$h"
                           cfg_step; info "ALLOWED_HOSTS: $h is now an alias in ADDITIONAL_DOMAINS"; continue ;;
                      esac ;;
      esac
      cfg_step; warn "ALLOWED_HOSTS: dropped $h (allowed hosts now follow PRIMARY_DOMAIN and ADDITIONAL_DOMAINS; add it there if it is a domain this app is served on)"
    done
    set +f
    envdel ALLOWED_HOSTS
    rm -f gateway/sites/.hosts
  fi
  envdel AUTH_URL LDAP_ADMIN_URL TINYAUTH_INSTANCES CORS_ORIGINS  # derived on every run now (or never used: CORS_ORIGINS)
}

# Bring an .env from an earlier version up to date (idempotent; it only ever removes settings that nothing reads any more).
#  - An install that used the app's own password login (AUTH_MODE=local, or from before single sign-on existed) has no user directory
#    yet: it gets the gateway's settings, and a reminder (.migrate-pending) to run ./run.sh migrate-passwords, which is never automatic.
#  - AUTH_MODE, COMPOSE_PROFILES, JWT_*, COOKIE_SECURE, BOOTSTRAP_ADMIN_PASSWORD and PUBLIC_BASE_URL went away with the old login.
#  - A release bundle's images are named by its compose file (the version is locked to this run.sh): a hand-set tag would break that.
upgrade_env() {
  [ "$CREATED_ENV" = 0 ] || return 0
  mode=$(env_get AUTH_MODE)
  if [ "$mode" = local ] || [ -z "$(env_get LLDAP_JWT_SECRET)" ]; then
    cfg_step
    [ -e .migrate-pending ] || warn "This install used the app's own password login, which no longer exists. Sign-in is the gateway now (Tinyauth + LLDAP)."
    : > .migrate-pending
    d=${PRIMARY_DOMAIN_ARG:-$(env_get PRIMARY_DOMAIN)}; d=${d:-lan.internal}
    p=${GATEWAY_PORT_ARG:-$(env_get GATEWAY_PORT)}; p=${p:-5904}  # keep the port the install already used
    ensure_sso_env "$d" "$p"
    hint "Your people are not in the new user directory yet: run ./run.sh migrate-passwords (after ./run.sh up) to copy them (without passwords)"
    [ "$NEW_LLDAP_ADMIN" = 0 ] || { info "LDAP admin: user ${BD}admin${R}, password ${BD}$(env_get LLDAP_ADMIN_PASSWORD)${R}"; note "also in .env as LLDAP_ADMIN_PASSWORD"; }
  elif [ -n "$PRIMARY_DOMAIN_ARG$GATEWAY_PORT_ARG" ]; then
    ensure_sso_env "${PRIMARY_DOMAIN_ARG:-$(env_get PRIMARY_DOMAIN)}" "${GATEWAY_PORT_ARG:-$(env_get GATEWAY_PORT)}"
  fi
  envdel AUTH_MODE COMPOSE_PROFILES JWT_SECRET JWT_EXPIRE_MINUTES COOKIE_SECURE BOOTSTRAP_ADMIN_PASSWORD PUBLIC_BASE_URL LOGOUT_URL
  [ "$PUBLISHED" = 0 ] || envdel PAPERGRADER_REGISTRY PAPERGRADER_TAG
}

CREATED_ENV=0; NEW_LLDAP_ADMIN=0
