# The only container that has the Claude CLI, and the only one that holds the Claude login.
# Build context is the repo root (it needs api/app for the runner).
#
# Layer order matters for build time: what changes rarely comes first and the runner code (api/app) comes LAST, so editing the
# app never re-downloads the CLI. The CLI is Anthropic's native single-file binary (no Node.js needed in this image).
FROM docker.io/library/python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /srv
COPY claude/requirements.txt .
RUN --mount=type=cache,target=/root/.cache/pip pip install --require-hashes -r requirements.txt

# The Claude Code release to install: a version number (the release workflow passes the newest one, so a release whose CLI did not change
# reuses this cached layer and its published digest), or "latest" / "stable". The binary comes straight from Anthropic's release bucket and
# is checked against the sha256 in that release's manifest. It goes to /usr/local/bin, outside the user's home. Auto-update is off: the image is the unit of upgrade.
# A local build with the default keeps whatever "latest" was when the layer was first built; refresh it with `compose build --no-cache claude`.
ARG CLAUDE_VERSION=latest
RUN set -eu; \
    base=https://downloads.claude.ai/claude-code-releases; \
    case "$(uname -m)" in x86_64) platform=linux-x64 ;; aarch64) platform=linux-arm64 ;; *) echo "unsupported arch $(uname -m)" >&2; exit 1 ;; esac; \
    case "$CLAUDE_VERSION" in latest|stable) version=$(curl -fsSL "$base/$CLAUDE_VERSION") ;; *) version=$CLAUDE_VERSION ;; esac; \
    echo "claude code $version ($platform)"; \
    curl -fsSL "$base/$version/manifest.json" -o /tmp/manifest.json; \
    sum=$(python3 -c "import json,sys; print(json.load(open('/tmp/manifest.json'))['platforms'][sys.argv[1]]['checksum'])" "$platform"); \
    curl -fsSL "$base/$version/$platform/claude" -o /usr/local/bin/claude; \
    echo "$sum  /usr/local/bin/claude" | sha256sum -c -; \
    chmod 755 /usr/local/bin/claude; rm -f /tmp/manifest.json; \
    claude --version
ENV DISABLE_AUTOUPDATER=1

# The home is NOT persistent: Claude signs in with CLAUDE_CODE_OAUTH_TOKEN or ANTHROPIC_API_KEY from the environment (./run.sh claude-token).
# The CLI also refuses some modes as root.
RUN useradd -m -u 1000 claude
COPY api/app ./app
ENV HOME=/home/claude
USER claude
EXPOSE 9000
CMD ["uvicorn", "app.claude_runner:create_app", "--factory", "--host", "0.0.0.0", "--port", "9000"]
