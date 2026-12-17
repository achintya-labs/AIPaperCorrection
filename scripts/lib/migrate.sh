# shellcheck shell=sh
# Sourced by run.sh (never run on its own): ./run.sh migrate-volumes: move the old podman volumes into ./data (manual, one time).
# Definitions only. They use run.sh's globals (REST, PC, PUBLISHED, VERSION, the colours ...), so they only work when sourced from it.

# MANUAL, only ./run.sh migrate-volumes: older versions kept the database, the uploads and Caddy's state in podman volumes. This copies each into
# ./data (stack stopped, so Postgres's files are quiet), proves the copy identical (same names, owners, modes and bytes), and only then, after a typed
# second yes, deletes the volumes, plus claude-home and caddy_config, which have no replacement. Safe to repeat: a folder that already has files is
# compared with its volume instead of overwritten, and nothing is deleted unless that comparison passes.
MIGRATE_IMAGE=docker.io/library/postgres:16  # the database's own image, already on this machine: it has cp, find and diff


vol_run() { # vol_run VOLUME DIR EXTRA-MOUNT-OPTIONS SCRIPT: SCRIPT as root in a one-off container; the volume is /from (read-only), DIR is /to
  podman run --rm --entrypoint sh -v "$1:/from:ro" -v "$PWD/$2:/to:z$3" "$MIGRATE_IMAGE" -c "$4"
}

vol_copy() { vol_run "$1" "$2" "" 'cp -a /from/. /to/ && chown --reference=/from /to && chmod --reference=/from /to'; }

vol_verify() { # same entries with the same type, owner and mode, and the same bytes in every file
  vol_run "$1" "$2" ",ro" 'cd /from && find . -printf "%P %y %U:%G %m\n" | sort > /tmp/a && cd /to && find . -printf "%P %y %U:%G %m\n" | sort > /tmp/b && cmp /tmp/a /tmp/b && diff -rq /from /to'
}

migrate_volumes() {
  [ -z "$REST" ] || die "migrate-volumes takes no options"
  [ -t 0 ] || die "migrate-volumes only runs from a terminal, where you type the confirmations yourself"
  podman ps -a >/dev/null 2>&1 || die "podman is not working (try: podman ps -a); nothing was changed"
  present=""; for v in $OLD_VOLUMES; do ! volume_exists "$v" || present="$present $v"; done
  step "Moving the data out of podman volumes"
  [ -n "$present" ] || { ok "No old volumes found: this install already keeps its data in ./data"; return 0; }
  for pair in $MOVED_VOLUMES; do
    v=${pair%%:*}; d=${pair#*:}
    volume_exists "$v" || continue
    if dir_empty "$d"; then info "$v  ->  $d   (copy)"
    else info "$v  ->  $d   (has files already: compared with the volume, not overwritten)"; fi
  done
  note "also deleted afterwards, with no replacement: papergrader_claude-home (the login: Claude then needs CLAUDE_CODE_OAUTH_TOKEN or ANTHROPIC_API_KEY in .env), papergrader_caddy_config"
  printf '\n  The stack is stopped while the data is copied (the site is down). Nothing is deleted yet. Type  yes  to continue: '
  a=""; read -r a || true
  [ "$a" = yes ] || die "stopped; nothing was changed"
  : > "$RUNLOG" 2>/dev/null || true
  do_down
  step "Copying"
  stage=data/.migrating
  as_ctr_root rm -rf "$stage"
  mkdir -p "$stage"
  for pair in $MOVED_VOLUMES; do
    v=${pair%%:*}; d=${pair#*:}
    volume_exists "$v" || continue
    if dir_empty "$d"; then
      mkdir -p "$stage/${d#data/}"
      task "Copying $v" vol_copy "$v" "$stage/${d#data/}"
      task "Checking that the copy of $v is identical" vol_verify "$v" "$stage/${d#data/}"
    else
      task_try "Comparing $d with $v" vol_verify "$v" "$d" \
        || die "$d has files that differ from $v (the stack has probably run on it since). Nothing was deleted. If $d is the data you want, delete the volume yourself: podman volume rm $v"
    fi
  done
  # every copy passed: only now put them in place (a rename, so ./data/db is never half-filled)
  for pair in $MOVED_VOLUMES; do
    v=${pair%%:*}; d=${pair#*:}
    [ -d "$stage/${d#data/}" ] || continue
    as_ctr_root rmdir "$d" && as_ctr_root mv "$stage/${d#data/}" "$d" || die "could not move the verified copy into $d; it is still in $stage. Nothing was deleted."
    ok "$d is in place"
  done
  as_ctr_root rmdir "$stage" 2>/dev/null || true

  step "Old volumes"
  gone=""
  for v in $present; do
    if [ "$v" = papergrader_claude-home ] && [ -z "$(env_get CLAUDE_CODE_OAUTH_TOKEN)" ] && [ -z "$(env_get ANTHROPIC_API_KEY)" ]; then
      warn "keeping papergrader_claude-home: .env has no CLAUDE_CODE_OAUTH_TOKEN or ANTHROPIC_API_KEY, so it holds the only Claude login"
      note "run ./run.sh claude-token, put the token in .env, then ./run.sh migrate-volumes again"
      continue
    fi
    gone="$gone $v"
  done
  [ -n "$gone" ] || { info "nothing to delete"; return 0; }
  list_them "To be deleted (the copies in ./data were checked above)" "$(printf '%s\n' $gone)"
  warn "This DELETES the volumes listed above. The copies in ./data were checked; the volumes cannot be recovered."
  printf '\n  Type  yes  to delete them: '
  a=""; read -r a || true
  if [ "$a" != yes ]; then
    info "kept the old volumes. Run ./run.sh migrate-volumes again to delete them after you have looked at ./data"
    return 0
  fi
  failed=0
  for v in $gone; do podman volume rm -f "$v" >/dev/null 2>&1 && ok "deleted $v" || { warn "could not delete $v"; failed=1; }; done
  step "Done"
  [ "$failed" = 0 ] || warn "some volumes are still there: delete them by hand (podman volume rm NAME)"
  ok "The data is in ./data. Start everything with: ./run.sh up"
  hint "Back up the database any time with: ./run.sh backup"
}
