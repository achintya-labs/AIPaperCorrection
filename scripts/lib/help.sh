# shellcheck shell=sh
# Sourced by run.sh (never run on its own): ./run.sh --help and help COMMAND.
# Definitions only. They use run.sh's globals (REST, PC, PUBLISHED, VERSION, the colours ...), so they only work when sourced from it.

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

# Lines without a ^ are group headings; the others are name^args^description (the separator is ^ because the args may contain |), in the order shown. Keep in step with the command list below.
help_commands() {
  cat <<'LIST'
Run
up^[options]^Start or recreate everything. The first run creates .env with fresh random secrets, asking on a terminal for the domain, port and admin email.
down^^Stop and remove the containers. Your data is kept.
restart^^Down, then up.
status^^Show the containers.
logs^[service]^Follow the logs: api, worker, web, claude, gateway, sso, directory or database.
Maintain
update^[--check] [VERSION]^Install the newest release (or the given one) and restart. --check only says whether a newer one exists.
backup^[--db-only|--files-only] [DIR]^Back up the database and the uploaded scans into backups/<time>/. The stack must be running.
restore^[--db-only|--files-only] BACKUP_DIR^Put a backup back (replaces the database and/or the uploaded scans). Asks for a yes; saves what is there first.
migrate-volumes^^One-time: copy the data out of the old podman volumes into ./data, check it, then delete the volumes.
self-destruct^^Permanently delete the grader from this machine: containers, data (./data and any old volumes), images and its files. Asks you to type a sentence.
domains^[subcommand]^Edit ADDITIONAL_DOMAINS (more names for the app): list, add D, remove D or set A,B.
caddy^FILE^Put a new Caddyfile into the running gateway and reload it (--show prints the live one, --revert undoes).
compose^ARGS...^Run podman-compose for this project (exec, ps, build ...).
migrate-passwords^^Only for installs that used the old password login: copy their users into the new user directory.
Claude
claude-token^^Sign in once and print a token to put in .env as CLAUDE_CODE_OAUTH_TOKEN (or set ANTHROPIC_API_KEY).
claude-status^^Show whether Claude is signed in (with what .env provides).
claude-login^^Gone: use claude-token.
claude-logout^^Gone: delete the token or key from .env.
Developers, in a git checkout only
dev^subcommand^Set up, test, lint or rebuild: setup, test, test-api, test-web, test-pg, test-claude, lint, rebuild.
Other
version^^Print the version.
help^[command]^This screen, or the details of one command.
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
      down) _u="down"; _d="Stops and removes the containers. The database and uploads are folders under ./data and stay." ;;
      restart) _u="restart"; _d="Down, then up. Needed after changing domains or the Caddyfile." ;;
      status) _u="status"; _d="Shows every container and whether it is healthy." ;;
      logs) _u="logs [service]"; _d="Follows the last 200 lines of the logs. Services: api, worker, web, claude, gateway, sso (sso-<domain with dashes> for a separate additional domain), directory, database. With none, all of them."
            _x="logs worker" ;;
      update) _u="update [--check] [VERSION]"
              _d="Release bundles only. Downloads the newest release (or VERSION) with its run.sh and images, which always match, then restarts and removes the older images. --check only says whether a newer release exists."
              _x="update --check" ;;
      self-destruct) _u="self-destruct"
              _d="PERMANENT. Removes every container, network and image of Paper Grader, the ./data folder (database, uploads, user directory), any old podman volumes, and the files it keeps in this folder, including .env and the certificates. Your backups/ are kept. There is no undo. Works only in a terminal, after you type the sentence it shows. In a git checkout the source code stays." ;;
      domains) _u="domains [list | add NAME[:port] | remove NAME | set A,B]"
               _d="Edits ADDITIONAL_DOMAINS in .env. A name one level below PRIMARY_DOMAIN (grader.<primary>) is an alias: same login and certificate. Any other name is a separate domain with its own certificate and sign-in portal (sessions are per domain); it may end in :port, the port people use there. Each change restarts the stack. set with nothing removes them all."
               _x="domains add grader.other.org" ;;
      caddy) _u="caddy FILE | --show | --revert"; _d="Replaces the running gateway's Caddyfile and reloads it without a restart. --show prints the live one, --revert goes back to the previous one." ;;
      compose) _u="compose ARGS..."; _d="Runs podman-compose with this project's files. Its output stays on stdout, so it can be redirected."
               _x="compose exec -T db pg_dump -U grader grader > backup.sql" ;;
      backup) _u="backup [--db-only | --files-only] [DIR]"
              _d="Writes DIR (default backups/<time>/, private) with db.sql.gz (pg_dumpall: exams, grades, review history and the LLDAP users) and storage.tar.gz (the uploaded scans in data/storage), checks both, and leaves nothing behind if one fails. --db-only or --files-only does just that part. The stack must be running for the database. .env and gateway/tls are NOT included: copy them too."
              _x="backup --db-only" ;;
      restore) _u="restore [--db-only | --files-only] [--no-safety-copy] BACKUP_DIR"
              _d="Restores a folder made by backup: db.sql.gz into a new, empty database (the users, exams and grades) and/or storage.tar.gz into data/storage. Both archives are checked first, you must type yes in a terminal, what is there now is saved to backups/before-restore-<time>/ (unless --no-safety-copy), then the stack is stopped, the data replaced, and the stack left down: ./run.sh up starts it. Keep .env as it was (LLDAP_KEY_SEED must match the backup's)."
              _x="restore backups/20261218-031307" ;;
      migrate-volumes) _u="migrate-volumes"
              _d="One-time, by hand, for installs that still keep their data in podman volumes (papergrader_dbdata, _storage, _caddy_data). Stops the stack, copies each volume into ./data, proves the copy is identical, and only then, after you type yes a second time, deletes those volumes together with papergrader_claude-home and papergrader_caddy_config. The stack is not started again; run ./run.sh up afterwards." ;;
      migrate-passwords) _u="migrate-passwords"; _d="Only for installs that used the old password login. Copies their users (no passwords) into the new user directory; they keep their papers and grades." ;;
      claude-token|claude-status) _u="$topic"
              _d="Claude signs in with CLAUDE_CODE_OAUTH_TOKEN or ANTHROPIC_API_KEY in .env (nothing is stored in a volume). claude-token walks you through the sign-in once and prints the token to put in .env, then run ./run.sh restart. claude-status shows whether Claude is signed in with what .env provides." ;;
      claude-login|claude-logout) _u="$topic"
              _d="Removed: there is no login volume any more. Use claude-token (sign in and get a token for .env); to sign out, delete CLAUDE_CODE_OAUTH_TOKEN / ANTHROPIC_API_KEY from .env and restart." ;;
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
  help_commands | while IFS='^' read -r a b c; do
    if [ -z "$b$c" ]; then hh "$(printf '%s' "$a" | tr '[:lower:]' '[:upper:]')"; else hrow "$a" "$b" "$c"; fi
  done
  hh "FIRST-RUN OPTIONS"
  hp "Stored in .env, so later runs need none of them."
  hrow "--domain" "D" "PRIMARY_DOMAIN: the app is at D, the sign-in portal at auth.D, user management at lldap.D."
  hrow "--https-port" "P" "GATEWAY_PORT: the one HTTPS port published on this machine (default 5904; rootless podman can't bind below 1024)."
  hrow "--admin-email" "E" "The first admin's email."
  hrow "-h, --help" "" "This screen. Also: help COMMAND."
  hh "EXAMPLES"
  hx "./run.sh up --domain lan.internal"
  hx "./run.sh logs worker"
  hx "./run.sh domains add grader.other.org"
  hx "./run.sh update --check"
  hh "MORE"
  hp "Sign-in is a gateway (Caddy + Coraza WAF + Tinyauth, people stored in LLDAP on Postgres). Only https://PRIMARY_DOMAIN:GATEWAY_PORT (and the ADDITIONAL_DOMAINS) is published. Who may enter, and as what, comes from LLDAP groups. Details: docs/how-it-runs.md"
  echo
}
