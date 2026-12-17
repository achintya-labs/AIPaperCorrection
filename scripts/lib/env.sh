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
    d=${DOMAIN_ARG:-$(env_get DOMAIN)}; d=${d:-lan.internal}
    p=${HTTPS_PORT_ARG:-5904}
    ensure_sso_env "$d" "$p"
    hint "Your people are not in the new user directory yet: run ./run.sh migrate-passwords (after ./run.sh up) to copy them (without passwords)"
    [ "$NEW_LLDAP_ADMIN" = 0 ] || { info "LDAP admin: user ${BD}admin${R}, password ${BD}$(env_get LLDAP_ADMIN_PASSWORD)${R}"; note "also in .env as LLDAP_ADMIN_PASSWORD"; }
  elif [ -n "$DOMAIN_ARG$HTTPS_PORT_ARG" ]; then
    ensure_sso_env "${DOMAIN_ARG:-$(env_get DOMAIN)}" "${HTTPS_PORT_ARG:-$(env_get HTTPS_PORT)}"
  fi
  envdel AUTH_MODE COMPOSE_PROFILES JWT_SECRET JWT_EXPIRE_MINUTES COOKIE_SECURE BOOTSTRAP_ADMIN_PASSWORD PUBLIC_BASE_URL LOGOUT_URL
  [ "$PUBLISHED" = 0 ] || envdel PAPERGRADER_REGISTRY PAPERGRADER_TAG
}

CREATED_ENV=0; NEW_LLDAP_ADMIN=0
