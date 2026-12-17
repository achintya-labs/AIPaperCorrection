# shellcheck shell=sh
# Sourced by run.sh (never run on its own): ./run.sh update (release bundles) and the new-version notice.
# Definitions only. They use run.sh's globals (REST, PC, PUBLISHED, VERSION, the colours ...), so they only work when sourced from it.

fetch() { # fetch URL [SECONDS]: print the body; best effort
  if command -v curl >/dev/null 2>&1; then curl -fsSL --connect-timeout 5 --max-time "${2:-30}" "$1" 2>/dev/null
  elif command -v wget >/dev/null 2>&1; then wget -qO- -T "${2:-30}" -t 1 "$1" 2>/dev/null
  else return 1; fi
}

release_repo() { # owner/repo of the published images, from the bundle's compose file
  registry=$(sed -n 's/.*image: \${PAPERGRADER_REGISTRY:-\([^}]*\)}\/api:.*/\1/p' docker-compose.yml | head -1)
  case "$registry" in ghcr.io/*) printf '%s' "${registry#ghcr.io/}" ;; esac
}

latest_release() { # latest_release OWNER/REPO [SECONDS]: the newest release tag, or nothing
  t=$(fetch "https://api.github.com/repos/$1/releases/latest" "${2:-30}" | sed -n 's/.*"tag_name": *"\([^"]*\)".*/\1/p' | head -1)
  [ -n "$t" ] || t=$(fetch "https://api.github.com/repos/$1/releases?per_page=1" "${2:-30}" | sed -n 's/.*"tag_name": *"\([^"]*\)".*/\1/p' | head -1)
  printf '%s' "$t"
}

# Is a newer release out? Best effort and quiet: offline, private repo or slow network say nothing.
check_update() {
  [ "$PUBLISHED" = 1 ] && [ "$VERSION" != dev ] || return 0
  repo=$(release_repo); [ -n "$repo" ] || return 0
  latest=$(latest_release "$repo" 3); [ -n "$latest" ] || return 0
  [ "${latest#v}" != "${VERSION#v}" ] || return 0
  [ "$(printf '%s\n%s\n' "${VERSION#v}" "${latest#v}" | sort -V | tail -1)" = "${latest#v}" ] || return 0
  hint "A new version is available: $latest (this is $VERSION). Update with  ./run.sh update"
}

# Replace this install's run.sh and compose file with another release's. The images are named by that compose file, so a release's
# run.sh and its images are always the same version. .env, certificates and data are never touched.
do_update() {
  [ "$PUBLISHED" = 1 ] || die "update is for release bundles. This is a git checkout: git pull, then ./run.sh up"
  [ "$VERSION" != dev ] || die "this run.sh has no version (it is not from a release); download a release bundle instead"
  check=0; want=""
  for a in $REST; do case "$a" in --check) check=1 ;; -*) die "unknown option $a (usage: ./run.sh update [--check] [VERSION])" ;; *) want=$a ;; esac; done
  repo=$(release_repo); [ -n "$repo" ] || die "can't tell where this release came from (no ghcr.io image in docker-compose.yml)"
  tag=$want; [ -n "$tag" ] || tag=$(latest_release "$repo")
  [ -n "$tag" ] || die "could not find the latest release of $repo (offline?)"
  case "$tag" in v*) ;; [0-9]*) tag=v$tag ;; esac
  case "$tag" in *[!A-Za-z0-9._-]*) die "'$tag' is not a release name" ;; esac
  if [ "$tag" = "$VERSION" ]; then banner; ok "Already on the newest release ($VERSION)"; return 0; fi
  if [ "$check" = 1 ]; then banner; hint "$tag is available (this is $VERSION). Update with  ./run.sh update"; return 0; fi
  if [ "$(printf '%s\n%s\n' "${VERSION#v}" "${tag#v}" | sort -V | tail -1)" = "${VERSION#v}" ]; then
    warn "$tag is OLDER than $VERSION. Releases migrate the database forward only; an older release may not start on data an newer one has changed."
  fi
  banner
  step "Updating $VERSION $S_HINT $tag"
  tmp=$(mktemp -d "${TMPDIR:-/tmp}/papergrader-update.XXXXXX")
  trap 'rm -rf "$tmp"' EXIT
  fetch "https://github.com/$repo/releases/download/$tag/papergrader-$tag.tar.gz" 300 > "$tmp/bundle.tar.gz" && [ -s "$tmp/bundle.tar.gz" ] \
    || die "could not download release $tag of $repo (no such release, or offline)"
  tar -tzf "$tmp/bundle.tar.gz" | grep -qv "^papergrader-$tag/" && die "the bundle has unexpected paths; refusing to extract it"
  tar -tzf "$tmp/bundle.tar.gz" | grep -q '\.\./' && die "the bundle has unexpected paths; refusing to extract it"
  ok "Downloaded release $tag"
  mkdir "$tmp/x" && tar -xzf "$tmp/bundle.tar.gz" -C "$tmp/x" || die "could not unpack the bundle"
  new="$tmp/x/papergrader-$tag"
  [ -f "$new/run.sh" ] && [ -f "$new/docker-compose.yml" ] || die "the bundle is missing run.sh or docker-compose.yml"
  grep -qx "VERSION=$tag" "$new/run.sh" || die "the bundle's run.sh is not version $tag"
  # Every other file first, then run.sh last, as a new file moved into place (a shell reads its script as it runs: overwriting this
  # one in place would corrupt the run in progress).
  ( cd "$new" && find . -type f ! -name run.sh ) | while IFS= read -r f; do
    mkdir -p "$(dirname "$f")"; cp "$new/$f" "$f"
  done
  cp "$new/run.sh" run.sh.new && chmod 755 run.sh.new && mv run.sh.new run.sh
  trap - EXIT; rm -rf "$tmp"
  ok "Installed $tag (run.sh and compose file; .env, certificates and data untouched)"
  exec ./run.sh up
}
