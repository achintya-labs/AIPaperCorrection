# Development, CI and releases

Everything a developer needs lives **inside the repo**: a `.venv` with the Python tools (including
`podman-compose`), `web/node_modules`, scripts, a commit hook and CI workflows. Nothing depends on a system-wide
install or on files outside the checkout.

## One-time setup

```sh
./run.sh dev setup            # runs ./scripts/setup-dev.sh
```

It creates `.venv` (pytest, podman-compose, actionlint and the API's dependencies from `requirements-dev.txt`),
runs `npm ci` in `web/`, and installs the commit hook (`git config core.hooksPath .githooks`). Re-run it any time
the requirements change; it is idempotent. Python 3.12 is what the images use; newer versions work for development.

| File | Contents |
|---|---|
| `api/requirements.txt` | **Runtime** dependencies only. This is what the API and worker images install |
| `claude/requirements.txt` | Runtime dependencies of the Claude runner image |
| `requirements-dev.txt` | Everything for development: includes `api/requirements.txt`, plus pytest, podman-compose, actionlint |
| `web/package.json`, `package-lock.json` | Web dependencies; the lockfile is used by `npm ci` locally, in CI and in the image |

## Everyday commands

`run.sh` is the only entry point, for running the stack and for development alike (`./run.sh --help` lists everything). There is no Makefile and no
other compose wrapper: `run.sh` adds the project name, the generated extra-domains file and the profiles. `run.sh` itself only parses the command line and
dispatches; its functions are one file per job in `scripts/lib/*.sh` (POSIX sh, sourced at the top, copied into release bundles; `scripts/*.sh` are developer tools).
Because they are sourced, they share run.sh's variables; keep every `name() {` and its closing `}` at column 0 (`api/tests/test_run_sh.py` extracts functions that way).

| Command | Does |
|---|---|
| `./run.sh dev test` | The checks the commit hook and CI run: API tests, web unit tests, type check, `openapi.json` check |
| `./run.sh dev test-api` / `dev test-web` | One half only |
| `./run.sh dev test-pg` | The Postgres-only tests against a throwaway container (podman) |
| `./run.sh dev test-claude` | Live smoke test against the running claude container |
| `./run.sh dev lint` | Lint the GitHub workflows (actionlint from the `.venv`) |
| `./run.sh up` / `down` / `restart` | Start (building the images from the checkout), stop and remove containers, restart them (the data in `./data` is kept) |
| `./run.sh dev rebuild` | Rebuild the `api`, `worker`, `web` and `claude` images and recreate just those containers (the gateway is not touched: use `restart` after changing domains or the Caddyfile) |
| `./run.sh status` / `logs [service]` | List containers, follow logs |
| `./run.sh compose ...` | Any `podman-compose` command for the project (`exec`, `ps`, `build`, ...) |

Container names are `papergrader-<role>` (`./run.sh status`); service names, used for `logs` and `compose`, are `db`, `api`, `worker`, `claude`, `web`,
`caddy` (the gateway), `tinyauth`, `lldap`.

## Tests

| Suite | Where | Runs on | Time |
|---|---|---|---|
| API (auth, import, grading, review, deletion, runner, docs drift) | `api/tests` | SQLite, a stand-in `claude` executable, a fake Tinyauth identity and a fake directory (`tests/support.py`: `login(client, email)` acts as that person) | ~8 s |
| Sign-in (`tests/test_identity.py`: the visitor's cookie is checked with Tinyauth, forged cookies and identity headers are refused, the answer is cached, the instance is chosen by host; `tests/test_password.py`: changing your own password, throttling and the LDAP password-modify call; `tests/test_sso.py`: LDAP -> cache row, roles from groups, not enrolled, directory listing, import of never-signed-in TAs, the LDAP client against an in-memory server, the user export) | `api/tests` | a fake directory and ldap3's mock server | ~1 s |
| Web unit tests (table search, cross-site request check, import button state) | `web/src/lib/*.test.ts` | Node's built-in runner | <1 s |
| Type check and build | `web/` | `astro sync` (generates the `astro:*` types), `tsc`, `astro build` | ~10 s |
| SQLite engine used by the tests (`tests/test_sqlite_mode.py`: migrations on a file, pragmas, racing claims) | `api/tests` | a temporary SQLite file | ~2 s |
| Postgres-only (foreign keys, row locks, job claiming, migrations) | `api/tests_pg` | a real Postgres; skipped unless `PG_TEST_URL` is set | ~2 s |

The tests run on in-memory SQLite, which does not enforce foreign keys and ignores
`FOR UPDATE`, which is why `tests_pg` exists. Browser end-to-end tests are not in the repo yet (see
[libraries.md](libraries.md#testing-and-quality)).

## The commit gate

`.githooks/pre-commit` runs `scripts/precommit.sh`, which looks at what is **staged** and runs only what it can affect:

| Staged paths | Checks |
|---|---|
| `api/`, `docs/`, `scripts/export-openapi.py`, `requirements-dev.txt` | API tests, then `openapi.json` is current |
| `web/` | Web unit tests, then type check |
| `.github/workflows/` | `actionlint` |
| anything else (e.g. `README.md`) | nothing to test |

A failing check makes the hook exit non-zero and git refuses the commit. `./scripts/precommit.sh --all` runs everything.
`git commit --no-verify` skips the hook, but CI runs the same checks, so it only postpones the failure. To make CI
binding, protect `main` on GitHub and require these status checks: **API tests**, **Postgres tests and migrations**,
**Web**, **Compose and workflows**.

The Postgres suite includes a migration round trip that works for whatever the newest migration is: it undoes one
step, restores the head and runs `alembic check`. Adding a migration needs no test change.

**Sample data.** `samples/` is a small generated exam (question paper, rubric, four handwritten-style answer sheets, the
CSVs for each import mode, expected marks in its README). Regenerate with `.venv/bin/python scripts/make-sample-data.py`.

**Gotcha: `.gitignore` and `storage/`.** The runtime-data rules are anchored (`/storage/`, `/api/storage/`) because an
unanchored `storage/` also hides the `api/app/storage` Python package, which passes locally but fails CI on a fresh clone.

## CI

`.github/workflows/ci.yml` runs on every pull request and on pushes to `main`:

| Job | Does |
|---|---|
| **API tests** | `pytest` on Python 3.12, and `docs/openapi.json` matches the code |
| **Postgres tests and migrations** | Postgres 16 service: `alembic upgrade head` on an empty database, `alembic check`, then `tests_pg` |
| **Web** | `npm ci`, unit tests, `astro sync`, type check, build |
| **Compose and workflows** | `podman-compose config` parses (including the one-shot profiles) and with published images; every container has its `papergrader-<role>` name and there are no podman volumes (the data is under `./data`); the stack publishes **exactly one** host port; `run.sh` and `scripts/*.sh` parse; `actionlint` on the workflows |
| **Image builds** (pull requests only) | Builds the `api`, `web`, `claude` and `gateway` Dockerfiles without pushing, so a broken Dockerfile fails before merge |

`scripts/waf-probe.py` sends realistic API requests (every endpoint: JSON edits with PUT/PATCH/DELETE, rubrics and feedback full of code, 14 to 100 MB multipart uploads, long ID lists, 1800 random session cookies) through the real `(waf)` snippet of `gateway/Caddyfile` in a throwaway container and lists any that are blocked, with the rule id; it also checks that XSS/SQLi in a URL, attack-like names and error text in an HTML response still are. Run it after changing the Caddyfile or the API. It needs podman and the built gateway image.

Not covered by CI: the gateway itself (Caddy/Coraza rules, Tinyauth, LLDAP, the self-signed certificate) needs real containers. After changing
`gateway/Caddyfile`, `docker-compose.yml` or `run.sh`, start the stack (`./run.sh up`) and walk through the checks in
[how-it-runs.md](how-it-runs.md#first-run-checklist); the sign-in flow is diagrammed in [workflows.md](workflows.md#9-signing-in-with-the-gateway-sso).

### Compose profiles

The gateway services (`caddy`, `tinyauth`, `lldap`) always run. Only the one-shots sit behind profiles: `setup` (`lldap-db-init` and `lldap-bootstrap`, run with `--rm` by
`./run.sh up` *before* the long-running services) and `migrate` (`lldap-import`, run only by `./run.sh migrate-passwords`). Long-running services must never `depends_on` a one-shot: Podman records that as
`--requires`, and after a reboot it then refuses to restart the service (`dependencies … are not running: container state improper`). A plain `podman-compose` call is
not supported: it skips the project name and the generated `docker-compose.domains.yml`.

There is one way to sign in (Tinyauth + LDAP), so development uses the stack too: `./run.sh up`, then `./run.sh dev rebuild` after code changes. The API tests fake both.

## Publishing images

`.github/workflows/release.yml` runs the whole CI first (`uses: ./.github/workflows/ci.yml`) and **only then** builds
and pushes `linux/amd64` images to GitHub Container Registry (**amd64 only**: the images do not run on arm64 hosts such as Raspberry Pi or Apple-silicon Linux VMs):

| Image | Built from | Notes |
|---|---|---|
| `ghcr.io/<owner>/<repo>/api` | `api/Dockerfile` | Also run as the **worker** (same image, different command) |
| `ghcr.io/<owner>/<repo>/web` | `web/Dockerfile` | Hostnames are configured at runtime (`ALLOWED_HOSTS`), nothing is baked in |
| `ghcr.io/<owner>/<repo>/claude` | `claude/Dockerfile` | Contains the native Claude Code binary (the newest release at build time) |
| `ghcr.io/<owner>/<repo>/gateway` | `gateway/Dockerfile` | Caddy with the Coraza WAF module and the Caddyfile (sso front door) |

**Why a release takes the time it does.** The four images build in parallel and the slowest one sets the total. Each is built for `linux/amd64` only.
Building `arm64` as well ran under QEMU emulation on an x86 runner, which made compiling Caddy with the Coraza WAF module take ~20 minutes
(a release went from ~8 to ~22 minutes when the gateway was added), so it was dropped; `gateway/Dockerfile` still cross-compiles
(`--platform=$BUILDPLATFORM` plus `GOOS/GOARCH`), so adding `linux/arm64` back to `platforms:` in `release.yml` (and a `docker/setup-qemu-action` step for the other images)
costs little for the gateway. Every image uses a **registry** layer cache (`ghcr.io/<owner>/<repo>/cache:<image>`) between releases; the GitHub Actions cache is scoped to the ref that wrote it, so a new
tag never saw the previous release's layers. The `claude` image installs Anthropic's native Claude Code binary (no Node.js) with a `CLAUDE_VERSION` build argument that the
workflow sets to the newest release: a release whose CLI did not change reuses that layer (same digest, nothing new to pull), and a new CLI version rebuilds only it.
The runner code (`api/app`) is the last layer, so code edits never re-download the CLI.

Publishing happens **only when you push a tag that starts with `v`**. Nothing is published from branches or pull requests.

| Tag you push | Image tags |
|---|---|
| `v1.2.3` | `1.2.3`, `1.2`, `v1.2.3` |
| any other `v*` (for example `v0.10.1-beta`) | the tag itself (`v0.10.1-beta`) |

To release: `git tag v1.0.0 && git push origin v1.0.0`. CI runs first; if it fails nothing is published.

The same run also creates a **GitHub Release** with `papergrader-v1.0.0.tar.gz` attached. It holds `run.sh`, `docker-compose.yml` and `.env.example`.

**`run.sh` and the images are version-locked.** The release workflow bakes the tag into the bundle twice: `VERSION=v1.0.0` in `run.sh`, and in the bundle's compose file every
image is `ghcr.io/<owner>/<repo>/<name>:${PAPERGRADER_TAG:-v1.0.0}` (the tag string `docker/metadata-action` pushes for a tag ref, `type=ref,event=tag`). Each step has a `grep` assertion in the workflow.
The tag is also built into the **web image** (`APP_VERSION` build argument, an `ENV` in the image) and shown in the app's footer; a git checkout shows `git describe` (set by `./run.sh up`), or `dev`. `latest` is **no longer pushed** (an old bundle's `pullup` pulls `latest` and would otherwise get new images under an old compose file, which cannot work together); it stays at the last release made before the version lock. `./run.sh update` asks GitHub for the newest release (3 s timeout and silent when `up` checks), downloads that release's bundle,
copies its files over the install (never `.env`, certificates or data), replaces `run.sh` last (a new file moved into place, so the running shell isn't disturbed) and runs `./run.sh up`
from the new `run.sh`, which pulls exactly the images of that release. `./run.sh update v1.0.0` installs a given release (a release the API lists as the newest also works for prereleases such as `-beta` tags,
as long as the release isn't marked a prerelease on GitHub: `releases/latest` skips those, so `update` then falls back to the newest entry of the release list). The
Dockerfiles stay in the repository: only CI uses them. A server never builds anything.

### Running a release on a server

```sh
tar xzf papergrader-v1.0.0.tar.gz && cd papergrader-v1.0.0
./run.sh up --domain lan.internal --admin-email me@example.edu   # first run: writes .env and the gateway secrets, makes the certificate, pulls, starts
./run.sh claude-token                                            # prints a token for .env (CLAUDE_CODE_OAUTH_TOKEN), then ./run.sh restart
# then: add <DOMAIN>, auth.<DOMAIN> and lldap.<DOMAIN> to /etc/hosts, open https://<DOMAIN>:5904, sign in as admin (LLDAP_ADMIN_PASSWORD in .env)
./run.sh update                                                  # later: the newest release
```

`run.sh` needs only Podman (it installs `podman-compose` into `./.venv` if missing). It generates `CLAUDE_RUNNER_TOKEN`, `DB_PASSWORD`, the LLDAP and Tinyauth secrets and the LDAP admin
password (printed once), sets `DOMAIN`, `HTTPS_PORT` and `ALLOWED_HOSTS`, writes the gitignored `docker-compose.domains.yml`, `gateway/sites/domains.caddy` and `TINYAUTH_INSTANCES` on every run
(from `EXTRA_DOMAINS`), makes the self-signed gateway certificates in `gateway/tls/`, and never overwrites an existing `.env`. In a git checkout (it has `./api`) it builds the images locally instead,
and `update` tells you to `git pull`.

GHCR packages are **private** by default: either make them public in the package settings or `podman login ghcr.io`
on the server. Because the Claude CLI is installed unpinned, two builds of the `claude` image can contain different
CLI versions; the version lock above pins the tag you deploy. `.github/dependabot.yml` opens weekly update PRs, which go through the same CI.

### First push to GitHub

```sh
git remote add origin git@github.com:<owner>/<repo>.git
git add -A && git commit -m "Initial commit"      # the hook runs the tests
git push -u origin main
```

The workflows were checked with `actionlint` and every step's command was run locally, but they have not run on
GitHub yet. Watch the first run.
