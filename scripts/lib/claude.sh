# shellcheck shell=sh
# Sourced by run.sh (never run on its own): ./run.sh claude-token and claude-status.
# Definitions only. They use run.sh's globals (REST, PC, PUBLISHED, VERSION, the colours ...), so they only work when sourced from it.

# Claude signs in with CLAUDE_CODE_OAUTH_TOKEN or ANTHROPIC_API_KEY from .env: nothing is stored in a volume. These two commands run the Claude
# CLI in a one-off container of the claude service (so it sees the same .env).
claude_cli() { # claude_cli ONE-OFF-NAME ARGS...
  n=$1; shift
  podman rm -f "$n" >/dev/null 2>&1 || true
  compose run --rm --name "$n" "$@"
}

do_claude() {
  [ "$PUBLISHED" = 1 ] || task "Building the claude image" compose build claude
  case "$1" in
    claude-status) claude_cli papergrader-claude-status claude claude auth status --text ;;
    claude-token)
      step "Claude token"
      info "Follow the prompts: open the printed URL, sign in, paste the code back here. It then prints a long-lived token."
      info "Put it in .env as CLAUDE_CODE_OAUTH_TOKEN=..., then run ./run.sh restart. (Or set ANTHROPIC_API_KEY instead.)"
      echo
      claude_cli papergrader-claude-token claude claude setup-token ;;
  esac
}
