# shellcheck shell=sh
# Sourced by run.sh (never run on its own): the ./data folders (bind mounts), their owners, and the guard against starting on an old install.
# Definitions only. They use run.sh's globals (REST, PC, PUBLISHED, VERSION, the colours ...), so they only work when sourced from it.

# Rootless podman maps the container's root to YOU, but the postgres user (uid 999) and the app (uid 1000) are other uids, i.e. part of your
# subuid range, so those folders look foreign (or unreadable) from the host. `podman unshare` enters that mapping: use it to look inside,
# copy or delete them (as root, plain commands do).
as_ctr_root() { if [ "$(id -u)" = 0 ]; then "$@"; else podman unshare "$@"; fi; }

dir_empty() { [ -z "$(as_ctr_root ls -A "$1" 2>/dev/null)" ]; }

volume_exists() { podman volume exists "$1" 2>/dev/null; }

# podman volume -> the folder that replaces it (the other two old volumes, claude-home and caddy_config, just go away)
MOVED_VOLUMES="papergrader_dbdata:data/db papergrader_storage:data/storage papergrader_caddy_data:data/caddy"

OLD_VOLUMES="papergrader_dbdata papergrader_storage papergrader_caddy_data papergrader_caddy_config papergrader_claude-home"

ensure_data_dirs() {
  for d in data/db data/storage data/caddy; do
    [ ! -d "$d" ] || continue
    mkdir -p "$d"
    case "$d" in
      data/db) as_ctr_root chown 999:999 "$d" && as_ctr_root chmod 700 "$d" ;;   # postgres
      data/storage) as_ctr_root chown 1000:1000 "$d" ;;                          # app (api and worker)
    esac || die "could not set the owner of $d (podman unshare chown failed)"
  done
}

# An install from before ./data still has its database in a podman volume. Starting now would create an EMPTY database in ./data/db and the
# volume would be left behind, so refuse until ./run.sh migrate-volumes has moved it.
legacy_guard() {
  [ "$PROJECT" = papergrader ] || return 0  # the old volumes belong to the default project
  volume_exists papergrader_dbdata || return 0
  dir_empty data/db || return 0
  die "This install still keeps its database in the podman volume papergrader_dbdata; starting now would create an empty database in ./data/db next to it. Move the data first (once, by hand):  ./run.sh migrate-volumes"
}
