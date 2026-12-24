# shellcheck shell=sh
# Sourced by run.sh (never run on its own): bringing the stack up and down: images, certificates, user directory, legacy containers, up/down.
# Definitions only. They use run.sh's globals (REST, PC, PUBLISHED, VERSION, the colours ...), so they only work when sourced from it.

# Containers have descriptive names (papergrader-<role>, see docker-compose.yml). Versions before this one let podman-compose pick them
# (papergrader_<service>_1). Those must be gone BEFORE anything is started: an old database container and a new one must never run on the
# same data volume, and an old gateway would still hold the published port. They are stopped gracefully (the database gets time to flush)
# and removed; the data is untouched.
# Two checkouts with the same PROJECT_NAME share container names, so `up` would replace the other one's containers (and `down`, `restart`,
# `restore` would stop or overwrite them). The containers of project PROJECT must be bind-mounted from THIS checkout's ./data; if the api or
# database container exists and mounts another folder, it belongs to a different checkout: refuse before anything is pulled or touched.
project_elsewhere() { # project_elsewhere NAME: prints the other folder whose stack is called NAME; nothing when it is free or this folder's
  here=$(pwd -P)
  for pair in api:/data/storage database:/var/lib/postgresql/data; do
    c="$1-${pair%%:*}"; dest=${pair#*:}
    podman container exists "$c" 2>/dev/null || continue
    src=$(podman inspect -f "{{range .Mounts}}{{if eq .Destination \"$dest\"}}{{.Source}}{{end}}{{end}}" "$c" 2>/dev/null || true)
    case "$src" in
      ""|"$here"/data/*) ;;
      */data/*) printf '%s\n' "${src%/data/*}"; return 0 ;;
    esac
  done
}

project_guard() {
  other=$(project_elsewhere "$PROJECT")
  [ -z "$other" ] || die "A stack named '$PROJECT' is already on this server and belongs to another folder ($other). Two copies must not share a name: give this one its own, with its own GATEWAY_PORT, in .env (PROJECT_NAME=...) before ./run.sh $CMD. Nothing was pulled, stopped or started."
}

retire_legacy_stop() { for c in $LEGACY; do podman stop -t 30 "$c" || true; done; }

retire_legacy_rm() {
  for c in $LEGACY; do podman rm -f "$c" || return 1; done
  podman pod rm -f pod_papergrader || true  # the old stack's pod; the new one is made by `up`
}

retire_legacy_containers() {
  LEGACY=""
  [ "$PROJECT" = papergrader ] || return 0  # only the default project ever had the old names
  for svc in caddy proxy web worker api claude tinyauth lldap lldap-db-init lldap-bootstrap lldap-import db; do
    podman container exists "papergrader_${svc}_1" 2>/dev/null && LEGACY="$LEGACY papergrader_${svc}_1"
  done
  for c in $(podman ps -a --format '{{.Names}}' 2>/dev/null | grep '^papergrader_tinyauth-[0-9][0-9]*_1$' || true); do LEGACY="$LEGACY $c"; done
  [ -n "$LEGACY" ] || return 0
  step "Replacing containers from an earlier version"
  info "their data is kept; the new containers use the same data"
  task "Stopping the old containers (the database gets 30 s to flush)" retire_legacy_stop
  task "Removing them" retire_legacy_rm
}

# Part of ./run.sh migrate-passwords: print the existing users as LLDAP bootstrap documents into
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

# MANUAL, only ./run.sh migrate-passwords: for an install that used the app's own password login. Copies its people (id, email, name, role) into the new user
# directory (LLDAP) WITHOUT passwords (bcrypt hashes can't be imported), in the group matching their old role. They keep their papers and grades:
# on first sign-in the app matches them by email. Safe to repeat. After this, give people a password in LLDAP, or let them use Google sign-in.
migrate_users() {
  legacy_guard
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
    hint "Give each person a password in LLDAP: $DERIVED_LDAP_ADMIN_URL, user ${BD}admin${R}, Users, the person, Modify password"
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
# you put in place stays). The primary domain's lives in gateway/tls/ (wildcard.crt, wildcard.key, tls.caddy; covers <PRIMARY_DOMAIN>, auth.,
# lldap. and every alias, *.<PRIMARY_DOMAIN>); each separate additional domain's in gateway/tls/<name>/ (the same three files; covers <name> and auth.<name>). Caddy takes each domain's
# certificate through its tls.caddy. (Caddy's own CA would need its root trusted in every browser, and a browser that has met another "Caddy Local
# Authority" before rejects the new one with "certificate has an invalid signature".) To use a real certificate, replace the three files of that
# domain (the file names must stay). Certificates of domains removed from ADDITIONAL_DOMAINS are left in place, in case you add them back.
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

make_gateway_cert() {
  d=$(primary_domain)
  mkdir -p gateway/tls
  # An install from before per-domain certificates has one certificate that also names the extra domains; .domain recorded them after the
  # base domain. It still serves the base domain, so only a changed PRIMARY_DOMAIN (the first word) makes a new one.
  if [ -f gateway/tls/.domain ] && [ "$(cut -d' ' -f1 gateway/tls/.domain)" != "$d" ]; then
    rm -f gateway/tls/wildcard.crt gateway/tls/wildcard.key gateway/tls/tls.caddy gateway/tls/.domain
  fi
  make_cert_in "" "$d" "DNS:$d,DNS:auth.$d,DNS:lldap.$d,DNS:*.$d"
  printf '%s\n' "$d" > gateway/tls/.domain
  for e in $(domain_names "$(separate_domains)"); do  # aliases need none: *.<primary> above covers them
    make_cert_in "$e" "$e" "DNS:$e,DNS:auth.$e,DNS:*.$e"
  done
}

# sso: the one-shot setup (create the lldap database, then the read-only account, groups and first admin), done BEFORE the long-running
# services start and run with --rm so nothing is left over for them to depend on. A service that depends on a finished one-shot
# can't be restarted by Podman after a reboot ("dependencies ... are not running: container state improper").
sso_setup() {
  podman rm -f "$PROJECT-directory-db-init" "$PROJECT-directory-bootstrap" >/dev/null 2>&1 || true  # leftovers of an interrupted run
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

# Stop and remove the containers (the data in ./data is kept). The one-shot containers and the sign-in services of domains that are no longer
# in ADDITIONAL_DOMAINS are not in the compose files any more, so they are removed here by name, only when they actually exist.
do_down() {
  retire_legacy_containers
  step "Stopping"
  for c in "$PROJECT-directory-db-init" "$PROJECT-directory-bootstrap" "$PROJECT-directory-import" \
           $(podman ps -a --format '{{.Names}}' 2>/dev/null | grep "^$PROJECT-sso-" || true); do
    if podman container exists "$c" 2>/dev/null; then
      podman rm -f "$c" >/dev/null 2>&1 || warn "could not remove $c"
    fi
  done
  task "Stopping and removing the containers" compose down
  info "your data is kept in ./data"
}

# The containers of this project, one line each: green when running (and healthy), yellow while starting or waiting for another, red when stopped.
show_containers() {
  podman ps -a --filter "label=io.podman.compose.project=$PROJECT" --format '{{.Names}}|{{.Status}}' 2>/dev/null | sort | while IFS='|' read -r n st; do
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
    pending=$(podman ps -a --filter "label=io.podman.compose.project=$PROJECT" --format '{{.Status}}' 2>/dev/null | grep -cE '^(Created|.*starting)' || true)
    [ "$pending" = 0 ] && return 0
    i=$((i+2)); sleep 2
  done
  return 1
}

# Release installs: once the new version is up, the images of earlier versions are only taking disk space. `rmi` without -f never removes
# one that a container still uses. Nothing happens while any container is stopped or unhealthy, so a bad update can still be rolled back.
remove_old_images() {
  [ "$PUBLISHED" = 1 ] && [ "$VERSION" != dev ] || return 0
  if podman ps -a --filter "label=io.podman.compose.project=$PROJECT" --format '{{.Status}}' | grep -qE 'unhealthy|starting|^(Exited|Stopped|Dead|Created)'; then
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
  legacy_guard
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
  d=$(primary_domain); p=$(public_port)
  step "Ready"
  ok "Open ${BD}https://$d$(port_suffix "$p")${R}"
  note "self-signed certificate: accept the browser warning once for each of $d, auth.$d and lldap.$d"
  info "Hosts file on every machine that browses to it: <this machine's IP>  $d auth.$d lldap.$d$(for a in $(alias_domains); do printf ' %s' "$a"; done)"
  for a in $(alias_domains); do info "Also served at ${BD}https://$a$(port_suffix "$p")${R} (alias: same login as $d)"; done
  for item in $(separate_domains); do
    e=${item%%:*}; ep=${item#*:}; [ "$ep" != "$item" ] || ep=$p
    info "Also served at ${BD}https://$e$(port_suffix "$ep")${R} (own sign-in portal; sessions are per domain), hosts file: <this machine's IP>  $e auth.$e"
  done
  info "Sign in as ${BD}admin${R}; the password is LLDAP_ADMIN_PASSWORD in .env"
  ag=$(env_get LDAP_ADMIN_GROUP); tg=$(env_get LDAP_TA_GROUP)
  info "People are managed at $DERIVED_LDAP_ADMIN_URL: put them in ${ag:-papergrader_admins} (admins) or ${tg:-papergrader_tas} (TAs)"
  if [ -z "$(env_get CLAUDE_CODE_OAUTH_TOKEN)" ] && [ -z "$(env_get ANTHROPIC_API_KEY)" ]; then
    hint "Claude has no credentials yet: ./run.sh claude-token prints a token for .env (CLAUDE_CODE_OAUTH_TOKEN), or set ANTHROPIC_API_KEY; then ./run.sh restart"
  fi
  pending_notice
}

pending_notice() {
  old=""; [ "$PROJECT" != papergrader ] || for v in $OLD_VOLUMES; do ! volume_exists "$v" || old="$old $v"; done  # only the default project had volumes
  [ -z "$old" ] || {
    step "Action needed"
    warn "Old podman volumes are still on this machine:$old"
    note "Run ./run.sh migrate-volumes (by hand, once): it copies what is not in ./data yet, checks it, then deletes them."
  }
  [ ! -e .migrate-pending ] || {
    step "Action needed"
    warn "This install used the old password login and its people are not in the new user directory yet."
    note "Run ./run.sh migrate-passwords once to copy them (no passwords; they keep their papers and grades)."
  }
}
