# shellcheck shell=sh
# Sourced by run.sh (never run on its own): ./run.sh caddy: replace the live Caddyfile.
# Definitions only. They use run.sh's globals (REST, PC, PUBLISHED, VERSION, the colours ...), so they only work when sourced from it.

# MANUAL: put a new Caddyfile into the RUNNING gateway container and reload Caddy (no downtime, no rebuild). This is for a server that
# only has the release bundle (the Caddyfile is baked into the image there). The file is validated inside the container first, so it sees
# the container's real DOMAIN (PRIMARY_DOMAIN from .env), LLDAP_ADMIN_USERS and certificates; a failed reload restores the previous file. The change lives in the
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
