# shellcheck shell=sh
# Sourced by run.sh (never run on its own): ./run.sh backup: the database and the uploaded files.
# Definitions only. They use run.sh's globals (REST, PC, PUBLISHED, VERSION, the colours ...), so they only work when sourced from it.

# ./run.sh backup [--db-only | --files-only] [DIR]
# Writes DIR (default backups/<time>/, mode 700) holding
#   db.sql.gz       pg_dumpall of the running database container: the grades AND the LLDAP people (same Postgres), not pg_dump of one database
#   storage.tar.gz  the uploaded PDFs and page images (data/storage), numeric owners kept
# The database is dumped first, so every file it refers to is in the archive taken after it. Everything is verified (gzip -t, tar -t, the
# dump's closing line) and a failed run leaves no half-written folder. It never starts anything (starting the db on an empty ./data/db would
# make a new, empty cluster). .env and gateway/tls are not included: keep them separately (docs/how-it-runs.md#backups).
backup_fail() { # backup_fail MESSAGE: remove what this run wrote, then die
  [ -z "${BK_MADE:-}" ] || rm -rf -- "$BK_DIR"
  die "$1; no backup was made"
}
backup_db() {
  [ "$(podman inspect -f '{{.State.Running}}' "$PROJECT-database" 2>/dev/null)" = true ] || {
    if [ "$PROJECT" = papergrader ] && volume_exists papergrader_dbdata && dir_empty data/db; then
      backup_fail "the database is still in the old podman volume papergrader_dbdata, and nothing is running: run ./run.sh migrate-volumes, then ./run.sh up, then back up"
    fi
    backup_fail "the database is not running (./run.sh status). Start the stack first: ./run.sh up"
  }
  info "dumping the database (pg_dumpall)"
  ( umask 077; podman exec "$PROJECT-database" pg_dumpall -U grader > "$BK_DIR/db.sql" ) || backup_fail "pg_dumpall failed"
  tail -n 10 "$BK_DIR/db.sql" | grep -q "PostgreSQL database cluster dump complete" || backup_fail "the dump looks incomplete"
  ( umask 077; gzip -c "$BK_DIR/db.sql" > "$BK_DIR/db.sql.gz" ) || backup_fail "could not compress the dump"
  rm -f "$BK_DIR/db.sql"
  gzip -t "$BK_DIR/db.sql.gz" || backup_fail "the compressed dump is damaged"
  ok "db.sql.gz ($(du -h "$BK_DIR/db.sql.gz" | cut -f1))"
}
backup_files() {
  rc=0
  if ! dir_empty data/storage; then
    info "archiving data/storage"
    # as the container's root (rootless podman): the files belong to uid 1000 of the container, which this user cannot always read
    as_ctr_root tar --numeric-owner -czf "$BK_ABS/storage.tar.gz" -C data/storage . || rc=$?
  elif [ "$PROJECT" = papergrader ] && volume_exists papergrader_storage; then
    # an install that has not been moved to ./data yet: the scans are still in the old volume, and data/storage is empty
    info "data/storage is empty; archiving the old podman volume papergrader_storage (read-only)"
    podman run --rm --entrypoint sh -v papergrader_storage:/from:ro "$MIGRATE_IMAGE" -c 'tar --numeric-owner -czf - -C /from .' > "$BK_DIR/storage.tar.gz" || rc=$?
  else
    warn "no uploaded files yet (data/storage is empty): nothing to archive"
    return 0
  fi
  [ "$rc" -le 1 ] || backup_fail "tar failed (exit $rc)"  # 1 = a file changed while it was read (an upload during the backup): the archive is still good
  [ "$rc" -eq 0 ] || warn "a file changed while it was archived (an upload in progress?); run the backup again if that matters"
  chmod 600 "$BK_DIR/storage.tar.gz"
  tar -tzf "$BK_DIR/storage.tar.gz" >/dev/null || backup_fail "the archive is damaged"
  ok "storage.tar.gz ($(du -h "$BK_DIR/storage.tar.gz" | cut -f1), $(tar -tzf "$BK_DIR/storage.tar.gz" | grep -vc '/$') files)"
}
do_backup() {
  only=""; BK_DIR=""; BK_MADE=""
  for a in "$@"; do
    case "$a" in
      --db-only) [ "$only" != files ] || die "--db-only and --files-only cannot be combined (leave both out to back up both)"; only=db ;;
      --files-only) [ "$only" != db ] || die "--db-only and --files-only cannot be combined (leave both out to back up both)"; only=files ;;
      -*) die "unknown option $a (usage: ./run.sh backup [--db-only | --files-only] [DIR])" ;;
      *) [ -z "$BK_DIR" ] || die "usage: ./run.sh backup [--db-only | --files-only] [DIR]"; BK_DIR=$a ;;
    esac
  done
  want_db=1; want_files=1
  [ "$only" != files ] || want_db=0
  [ "$only" != db ] || want_files=0
  [ -n "$BK_DIR" ] || BK_DIR=backups/$(date +%Y%m%d-%H%M%S)
  if [ -e "$BK_DIR" ] && [ -n "$(ls -A "$BK_DIR" 2>/dev/null)" ]; then die "$BK_DIR already exists and is not empty; nothing was overwritten"; fi
  step "Backup to $BK_DIR"
  umask 077
  mkdir -p "$BK_DIR" && BK_MADE=1
  chmod 700 "$BK_DIR"
  case "$BK_DIR" in /*) BK_ABS=$BK_DIR ;; *) BK_ABS=$PWD/$BK_DIR ;; esac
  [ "$want_db" = 0 ] || backup_db
  [ "$want_files" = 0 ] || backup_files
  [ -n "$(ls -A "$BK_DIR")" ] || backup_fail "nothing to back up"
  note "contains every user, exam, grade and scan: keep it private"
  hint "Not in it: .env (secrets; LLDAP_KEY_SEED must never change) and gateway/tls. Copy those too. Restoring: docs/how-it-runs.md#backups"
}
