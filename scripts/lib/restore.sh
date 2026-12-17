# shellcheck shell=sh
# Sourced by run.sh (never run on its own): ./run.sh restore: put a backup made by ./run.sh backup back.
# Definitions only. They use run.sh's globals (REST, PC, PUBLISHED, VERSION, the colours ...), so they only work when sourced from it.

# ./run.sh restore [--db-only | --files-only] [--no-safety-copy] BACKUP_DIR
# BACKUP_DIR is a folder made by ./run.sh backup (db.sql.gz and/or storage.tar.gz). Restoring REPLACES what is in ./data/db and/or
# ./data/storage. Order of events: both archives are checked first, a terminal confirmation is needed, a safety backup of what is there now
# goes to backups/before-restore-<time>/ (skip with --no-safety-copy), the stack is stopped, the data is replaced, and the stack stays
# down: ./run.sh up starts it. People, exams and grades come back with db.sql.gz (the LLDAP users are in the same Postgres).
restore_list() { # the backups there are, one per line, for the usage message
  for d in backups/*/; do [ ! -d "$d" ] || printf '      %s\n' "${d%/}"; done
}
restore_db() { # restore_db DUMP.gz: empty ./data/db, start a new cluster, load the dump, give it back .env's password
  [ ! -e data/db ] || as_ctr_root find data/db -mindepth 1 -delete || die "could not empty data/db"
  task "Starting a new, empty database" compose up -d db
  # not pg_isready: the image's first-run server listens on the socket only, and is then restarted; TCP answers only for the real one
  wait_until 90 compose exec -T db psql -h 127.0.0.1 -U grader -d grader -tAc 'select 1' || die "the new database did not start (./run.sh logs database); the dump was not loaded. data/db is empty now: the safety copy is in backups/"
  info "loading the dump"
  rlog=$(mktemp)
  gunzip -c "$1" | podman exec -i papergrader-database psql -U grader -d postgres > /dev/null 2> "$rlog" || true
  # a new cluster already has the grader role and database, so those two statements of the dump are expected to fail
  bad=$(grep 'ERROR' "$rlog" | grep -v -E 'role "grader" already exists|database "grader" already exists' || true)
  cat "$rlog" >> "$RUNLOG" 2>/dev/null || true
  rm -f "$rlog"
  [ -z "$bad" ] || { printf '%s\n' "$bad" | head -5 | sed 's/^/      /' >&2; die "the dump loaded with errors (above, more in $RUNLOG). data/db is half-restored: restore again, or use the safety copy in backups/"; }
  # the dump carries the role passwords of the day it was made; .env is the truth for the database password
  printf "ALTER ROLE grader PASSWORD :'pw';\n" | podman exec -i papergrader-database sh -c 'psql -U grader -d postgres -v pw="$POSTGRES_PASSWORD" -q' > /dev/null || warn "could not set the database password from .env; if the api cannot connect, check DB_PASSWORD"
  tables=$(podman exec papergrader-database psql -U grader -d grader -tAc "select count(*) from information_schema.tables where table_schema='public'" 2>/dev/null || echo 0)
  users_db=$(podman exec papergrader-database psql -U grader -d postgres -tAc "select count(*) from pg_database where datname='lldap'" 2>/dev/null || echo 0)
  [ "${tables:-0}" -gt 0 ] || die "the restored database has no tables: is this backup empty? Nothing else was changed (safety copy in backups/)"
  ok "database restored ($tables tables in grader; the user directory database is $( [ "${users_db:-0}" = 1 ] && echo present || echo MISSING ))"
}
restore_files() { # restore_files ARCHIVE
  [ -d data/storage ] || mkdir -p data/storage
  as_ctr_root find data/storage -mindepth 1 -delete || die "could not empty data/storage"
  as_ctr_root tar --numeric-owner -xpzf "$1" -C data/storage || die "could not unpack the archive into data/storage"
  want=$(tar -tzf "$1" | grep -vc '/$' || true)
  have=$(as_ctr_root find data/storage -type f | wc -l | tr -d ' ')
  [ "$want" = "$have" ] || die "data/storage has $have files but the archive has $want"
  ok "uploaded files restored ($have files)"
}
do_restore() {
  only=""; safety=1; src=""
  for a in "$@"; do
    case "$a" in
      --db-only) [ "$only" != files ] || die "--db-only and --files-only cannot be combined (leave both out to restore both)"; only=db ;;
      --files-only) [ "$only" != db ] || die "--db-only and --files-only cannot be combined (leave both out to restore both)"; only=files ;;
      --no-safety-copy) safety=0 ;;
      -*) die "unknown option $a (usage: ./run.sh restore [--db-only | --files-only] [--no-safety-copy] BACKUP_DIR)" ;;
      *) [ -z "$src" ] || die "usage: ./run.sh restore [--db-only | --files-only] [--no-safety-copy] BACKUP_DIR"; src=${a%/} ;;
    esac
  done
  [ -t 0 ] || die "restore only runs from a terminal, where you type the confirmation yourself"
  if [ -z "$src" ]; then
    echo "usage: ./run.sh restore [--db-only | --files-only] [--no-safety-copy] BACKUP_DIR" >&2
    [ -z "$(restore_list)" ] || { echo "  backups here:" >&2; restore_list >&2; }
    exit 1
  fi
  [ -d "$src" ] || die "$src is not a folder (give the folder ./run.sh backup made)"
  legacy_guard   # the data is still in the old podman volumes: restoring into ./data would hide it
  want_db=1; want_files=1
  [ "$only" != files ] || want_db=0
  [ "$only" != db ] || want_files=0
  [ "$want_db" = 0 ] || [ -f "$src/db.sql.gz" ] || { [ "$only" = db ] && die "$src has no db.sql.gz"; want_db=0; }
  [ "$want_files" = 0 ] || [ -f "$src/storage.tar.gz" ] || { [ "$only" = files ] && die "$src has no storage.tar.gz"; want_files=0; }
  [ "$want_db" = 1 ] || [ "$want_files" = 1 ] || die "$src has neither db.sql.gz nor storage.tar.gz: it is not a backup"
  step "Restore from $src"
  if [ "$want_db" = 1 ]; then
    gzip -t "$src/db.sql.gz" && gunzip -c "$src/db.sql.gz" | tail -n 10 | grep -q "PostgreSQL database cluster dump complete" || die "$src/db.sql.gz is damaged or incomplete; nothing was changed"
    ok "db.sql.gz is intact"
  fi
  if [ "$want_files" = 1 ]; then
    tar -tzf "$src/storage.tar.gz" > /dev/null || die "$src/storage.tar.gz is damaged; nothing was changed"
    ok "storage.tar.gz is intact"
  fi
  warn "This REPLACES the current $( [ "$want_db" = 1 ] && printf 'database (every user, exam and grade)' )$( [ "$want_db" = 1 ] && [ "$want_files" = 1 ] && printf ' and ' )$( [ "$want_files" = 1 ] && printf 'uploaded files' ) with the backup, and stops the stack."
  [ "$safety" = 0 ] || note "what is there now is saved first to backups/before-restore-<time>/"
  printf '\n  Type  yes  to restore: '
  a=""; read -r a || true
  [ "$a" = yes ] || die "stopped; nothing was changed"
  : > "$RUNLOG" 2>/dev/null || true
  if [ "$safety" = 1 ]; then
    sdir=backups/before-restore-$(date +%Y%m%d-%H%M%S)
    if [ "$(podman inspect -f '{{.State.Running}}' papergrader-database 2>/dev/null)" = true ]; then
      do_backup "$sdir"
    else
      warn "the database is not running, so there is no safety copy of the database; only the files are copied"
      dir_empty data/storage || do_backup --files-only "$sdir"
    fi
  fi
  do_down
  if [ "$want_files" = 1 ]; then step "Uploaded files"; restore_files "$src/storage.tar.gz"; fi
  if [ "$want_db" = 1 ]; then step "Database"; restore_db "$src/db.sql.gz"; do_down; fi
  step "Done"
  ok "Restored. Nothing is running: start it with ./run.sh up"
  [ "$safety" = 0 ] || note "what was replaced is in $sdir"
}
