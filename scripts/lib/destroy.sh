# shellcheck shell=sh
# Sourced by run.sh (never run on its own): ./run.sh self-destruct and the lists it shows.
# Definitions only. They use run.sh's globals (REST, PC, PUBLISHED, VERSION, the colours ...), so they only work when sourced from it.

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

project_containers() { # this project's containers only: another checkout on the same server has its own PROJECT_NAME
  { podman ps -a --filter "label=io.podman.compose.project=$PROJECT" --format '{{.Names}}'
    # exact role names (docker-compose.yml container_name), not a bare prefix: project "papergrader-2" also starts with "papergrader-"
    podman ps -a --format '{{.Names}}' \
      | grep -E "^$PROJECT-(database|api|worker|claude-runner|web|gateway|sso|sso-.+|directory|directory-db-init|directory-bootstrap|directory-import|claude-token|claude-status)$" || true
    # names from before container_name existed (papergrader_<service>_1): only the default project ever had them
    [ "$PROJECT" != papergrader ] || podman ps -a --format '{{.Names}}' | grep -E '^papergrader_' || true
  } | sort -u
}

old_volumes() { # podman volumes from before ./data: only the default project had them (see legacy_guard)
  [ "$PROJECT" = papergrader ] || return 0
  podman volume ls --format '{{.Name}}' | grep '^papergrader_' || true
}

# What run.sh and the stack put in this folder. In a release folder the bundle's own files go too; in a git checkout the source stays.
project_files() {
  for f in .env .run.log .migrate-pending run.sh.new docker-compose.domains.yml .venv backgrounds data ldap-bootstrap/users.jsonl \
           gateway/tls/* gateway/tls/.domain gateway/sites/* gateway/sites/.hosts; do
    [ ! -e "$f" ] || echo "$f"
  done
  [ "$PUBLISHED" = 0 ] || for f in .env.example docker-compose.yml run.sh scripts/lib/*.sh; do [ ! -e "$f" ] || echo "$f"; done
}

list_them() { # list_them TITLE ITEMS
  [ -n "$2" ] || return 0
  printf '\n  %s%s%s\n' "$BD" "$1" "$R"
  printf '%s\n' "$2" | sed 's/^/      /'
}

DESTROY_SENTENCE="permanently delete paper grader and all its data"

self_destruct() {
  [ -z "$REST" ] || die "self-destruct takes no options"
  # No flag or pipe can stand in for the person: this cannot be undone.
  [ -t 0 ] || die "self-destruct only runs from a terminal, where you type the confirmation yourself"
  command -v podman >/dev/null 2>&1 || die "podman is not installed, so the containers and data cannot be removed; nothing was deleted"
  podman ps -a >/dev/null 2>&1 || die "podman is not working (try: podman ps -a); nothing was deleted"

  containers=$(project_containers)
  volumes=$(old_volumes)
  networks=$(podman network ls --format '{{.Name}}' | grep -E "^${PROJECT}_(default|edge)$" || true)
  ours=$(own_images) || die "could not list the images; nothing was deleted"
  others=$(other_images)
  files=$(project_files)

  step "Self-destruct"
  warn "This PERMANENTLY deletes Paper Grader from this machine: all papers, grades and users (the ./data folder). Your backups/ are kept; nothing else is backed up."
  list_them "Containers" "$containers"
  list_them "Old data volumes (installs that were never moved to ./data)" "$volumes"
  list_them "Networks" "$networks"
  list_them "Images" "$ours"
  list_them "Images of other software (kept if another container uses them)" "$others"
  list_them "Files in $PWD" "$files"
  { [ -n "$volumes" ] || [ -d data ]; } || { echo; warn "No data found for this user. If the stack runs under another user (or with sudo), run this as that user."; }
  printf '\n  To go ahead, type exactly:  %s%s%s\n  > ' "$BD" "$DESTROY_SENTENCE" "$R"
  answer=""; read -r answer || true
  [ "$answer" = "$DESTROY_SENTENCE" ] || die "that is not the sentence; nothing was deleted"

  step "Deleting"
  failed=0
  for c in $containers; do podman rm -f -t 10 "$c" >/dev/null 2>&1 || ! podman container exists "$c" || { warn "could not remove container $c"; failed=1; }; done
  podman pod rm -f "pod_$PROJECT" >/dev/null 2>&1 || true
  for v in $volumes; do podman volume rm -f "$v" >/dev/null 2>&1 || { warn "could not remove volume $v"; failed=1; }; done
  for n in $networks; do podman network rm "$n" >/dev/null 2>&1 || { warn "could not remove network $n"; failed=1; }; done
  # Stop here if something is left: .env holds the passwords for that data, and run.sh is needed to try again.
  [ "$failed" = 0 ] || die "not everything could be removed, so the files were left in place; fix the above and run ./run.sh self-destruct again"
  ok "Containers, old volumes and networks removed"
  for i in $ours $others; do podman rmi "$i" >/dev/null 2>&1 || warn "kept image $i (something else uses it)"; done
  ok "Images removed"

  printf '%s\n' "$files" | while IFS= read -r f; do [ -z "$f" ] || as_ctr_root rm -rf -- "$f"; done  # ./data is owned by container uids (rootless)
  rmdir gateway/tls gateway/sites gateway ldap-bootstrap scripts/lib scripts 2>/dev/null || true  # only when empty (a checkout keeps its tracked files)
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
