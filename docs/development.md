# Development, CI and Releases

Everything you need to work on Paper Grader lives **inside this repository**: a local `.venv` with the Python tools (including `podman-compose`), `web/node_modules`, helper scripts, a pre-commit hook, and GitHub Actions workflows. Nothing relies on global installs or files outside the checkout.

## One-time setup

Run this once after cloning:

```sh
./run.sh dev setup            # calls ./scripts/setup-dev.sh
```

It sets up three things:
1. A `.venv` directory (Python 3.12, like the images) with `pytest`, `ruff`, `mypy`, `pip-audit`, `schemathesis`, `testcontainers`, `podman-compose`, `actionlint` and the API dependencies, installed from `uv.lock` with [uv](https://docs.astral.sh/uv/) (install it first).
2. Frontend dependencies via `npm ci` inside `web/`.
3. The local Git commit hook (`git config core.hooksPath .githooks`).

It's safe to re-run whenever dependencies change. The container images use Python 3.12, though newer versions work fine locally for development.

Here is where dependencies are declared:

| File | What's in it |
|---|---|
| `api/pyproject.toml`, `claude/pyproject.toml` | **Runtime** dependencies (version ranges) of the API/worker and the Claude runner image; `api/pyproject.toml` also holds the mypy settings |
| `pyproject.toml` (root) | The uv workspace and the `dev` group (pytest, ruff, mypy, pip-audit, schemathesis, testcontainers, podman-compose, actionlint) |
| `uv.lock` | Every version and hash, for the whole workspace. `uv lock --upgrade` to update, then `./scripts/export-requirements.sh` |
| `api/requirements.txt`, `claude/requirements.txt` | **Generated** from `uv.lock` (pinned, hashed, transitive deps included); the images install them with `pip install --require-hashes`. CI fails if they are stale |
| `ruff.toml` | Lint rules (`E4 E7 E9 F B I`; `api/alembic/versions` excluded): `.venv/bin/ruff check api scripts` |
| `web/package.json`, `package-lock.json` | Web dependencies; the lockfile is used by `npm ci` locally, in CI, and in the image |

## Everyday commands

`run.sh` is the single entry point for both running the stack and doing development tasks (run `./run.sh --help` to see every option). There's no Makefile or alternate compose wrapper—`run.sh` handles the project name, generated extra-domains file, and compose profiles for you.

Under the hood, `run.sh` mostly parses arguments and dispatches to POSIX shell libraries in `scripts/lib/*.sh` (one file per job, sourced at the top and copied into release bundles; `scripts/*.sh` are dev-only tools). Because those libraries are sourced, they share `run.sh`'s variables—so keep every `name() {` and its closing `}` at column 0 (`api/tests/test_run_sh.py` extracts functions that way).

| Command | What it does |
|---|---|
| `./run.sh dev test` | Runs the same checks as the commit hook and CI: API tests, web unit tests, type check, and the `openapi.json` check |
| `./run.sh dev test-api` / `dev test-web` | Runs just the API tests or just the web tests |
| `./run.sh dev test-pg` | Runs the Postgres-only tests against a temporary container (testcontainers) |
| `./run.sh dev test-claude` | Runs a live smoke test against the running `claude` container |
| `./run.sh dev lint` | Lints the GitHub workflows with `actionlint` from `.venv` |
| `./run.sh up` / `down` / `restart` | Starts (building images from your checkout), stops and removes containers, or restarts them. Data in `./data` is preserved |
| `./run.sh dev rebuild` | Rebuilds `api`, `worker`, `web`, and `claude` and recreates only those containers. Leaves the gateway alone—use `restart` after changing domains or the Caddyfile |
| `./run.sh status` / `logs [service]` | Lists running containers or tails logs |
| `./run.sh compose ...` | Passes any `podman-compose` command through with the right project settings (`exec`, `ps`, `build`, etc.) |

Container names follow `papergrader-<role>` (visible in `./run.sh status`). The service names you pass to `logs` and `compose` are `db`, `api`, `worker`, `claude`, `web`, `caddy` (the gateway), `tinyauth`, and `lldap`.

## Test suites

Most tests run fast against in-memory SQLite so you get quick feedback. Because SQLite doesn't enforce foreign keys and ignores `FOR UPDATE`, we also keep a small Postgres-only suite (`api/tests_pg`).

| Suite | Location | What it runs against | Typical time |
|---|---|---|---|
| API tests (auth, import, grading, review, deletion, runner, docs drift) | `api/tests` | In-memory SQLite, a stand-in `claude` binary, a fake Tinyauth identity, and a fake directory (`tests/support.py`: `login(client, email)` acts as that user) | ~8 s |
| Sign-in tests (`test_identity.py`: cookie checks with Tinyauth, forged cookies/headers rejected, caching, instance routing by host; `test_password.py`: password changes, throttling, LDAP password-modify; `test_sso.py`: LDAP → cache sync, group-based roles, not-enrolled handling, directory listing, importing never-signed-in TAs, mock LDAP client, user export) | `api/tests` | Fake directory and `ldap3`'s in-memory mock server | ~1 s |
| Web unit tests (table search, CSRF check, import button state) | `web/src/lib/*.test.ts` | Node's built-in test runner | <1 s |
| Web type check, lint and build | `web/` | `astro sync` (generates `astro:*` types), `tsc`, `astro check`, `eslint`, and `astro build` | ~30 s |
| SQLite mode tests (`test_sqlite_mode.py`: migrations on a file, pragmas, racing claims) | `api/tests` | Temporary SQLite file | ~2 s |
| Postgres-only tests (foreign keys, row locks, job claiming, migrations) | `api/tests_pg` | Real Postgres: `PG_TEST_URL` if set (CI), else a throwaway `postgres:16` started by testcontainers (Docker, or rootless podman's API socket: `systemctl --user start podman.socket`) | ~5 s |
| API fuzzing (`test_schemathesis.py`: every JSON endpoint, generated inputs, no 5xx) | `api/tests` | Same fakes as the API tests; uploads, PDFs and `/grader/usage` are excluded | ~50 s |

We don't have browser end-to-end tests in the repo yet (see [libraries.md](libraries.md#testing-and-quality)).

## The commit gate

The pre-commit hook (`.githooks/pre-commit`) calls `scripts/precommit.sh`, which inspects your **staged** files and runs only the checks that could be affected:

| Staged paths | Checks that run |
|---|---|
| `api/`, `docs/`, `scripts/export-openapi.py`, `pyproject.toml`, `uv.lock`, `ruff.toml` | `ruff`, `mypy`, requirements.txt match `uv.lock`, API tests, then verify `docs/openapi.json` is up to date |
| `web/` | Web unit tests, type check, `eslint`, `astro check`, `prettier --check` on the files listed in `format:check`, and `check:api` |
| `docs/openapi.json` | `check:api` (the generated web types are current) |
| `.github/workflows/` | `actionlint` |
| Anything else (e.g. `README.md`) | None |

If a check fails, git blocks the commit. You can run everything at once with `./scripts/precommit.sh --all`. `git commit --no-verify` bypasses the hook, though CI runs the same checks anyway, so it only pushes the failure downstream.

If you're configuring branch protection on GitHub for `main`, require these status checks: **API tests**, **Postgres tests and migrations**, **Web**, and **Compose and workflows**.

### Web scripts

Run from `web/` (`npm run <name>`):

| Script | What it does |
|---|---|
| `test` | Unit tests (`src/lib/*.test.ts`, Node's runner) |
| `lint` | `eslint .`: typescript-eslint recommended, `react-hooks` (rules-of-hooks is an error, exhaustive-deps a warning) and Astro rules (`eslint.config.js`) |
| `check` | `astro check`: type-checks `.astro` files as well as `.ts`/`.tsx` (needs `astro sync` once, which `check` does itself) |
| `gen:api` | Regenerates `src/lib/schema.d.ts` (the API's types) from `docs/openapi.json` with `openapi-typescript`. Run it after `scripts/export-openapi.py` changes the spec, and commit the result |
| `check:api` | Fails if `schema.d.ts` differs from what `gen:api` would write |
| `format:check` | Prettier (`.prettierrc.json`) on the files that were written with it, listed in `package.json`; existing files are not reformatted. Add a file to the list when you create or rewrite it |
| `build` / `dev` | Astro build / dev server |

`src/lib/api.ts` exports the typed `client` (openapi-fetch, paths from `schema.d.ts`; failures throw `ApiError`, use `unwrap(client.GET(...))` for the data) next to the older `api()` / `apiBlob()` helpers, which stay for multipart uploads and downloads. `src/lib/types.ts` re-exports the generated types and keeps a few hand-written ones where the schema is looser than the UI needs.

### Migrations, sample data, and a `.gitignore` gotcha

- **Migration round-trip test:** The Postgres suite automatically checks whatever the newest Alembic migration is—it downgrades one step, upgrades back to `head`, and runs `alembic check`. Adding a new migration doesn't require touching the test.
- **Sample data:** `samples/` contains a small generated exam (question paper, rubric, four handwritten-style answer sheets, CSVs for each import mode, and expected marks in its README). Regenerate it anytime with `uv run --with pymupdf python scripts/make-sample-data.py` (PyMuPDF is deliberately not a project dependency).
- **`.gitignore` gotcha:** Rules for runtime data are anchored (`/storage/`, `/api/storage/`). An unanchored `storage/` would accidentally ignore the `api/app/storage` Python package—which works locally if it's already tracked, but breaks CI on a fresh clone.

## End-to-end tests

Playwright specs in `web/e2e/` drive a **running stack** through the gateway, signing in with the real Tinyauth form. They are not part of `./run.sh dev test`, `npm test` or CI (CI can't bring the stack up); run them by hand after changing the UI, the review flow or the gateway.

**Prerequisites**

1. The stack is up (`./run.sh up`) and the browsing machine resolves `<PRIMARY_DOMAIN>` and `auth.<PRIMARY_DOMAIN>` (`/etc/hosts`, see [how-it-runs.md](how-it-runs.md#first-run-checklist)).
2. `GRADER_PROVIDER=fake` in `.env` (then `./run.sh up` or `restart`): the fake grader marks every question at half marks in seconds, with no Claude calls. The grading specs (`import-review`, `conflict`, `export`, `ta`) ask `/api/grader/status` and **skip** themselves unless the provider is `fake`; set `E2E_GRADING=1` to run them against a real provider anyway (slow, costs tokens). Switch back to your real provider afterwards.
3. Two LDAP users that can sign in: an admin and a TA. Open `https://lldap.<PRIMARY_DOMAIN>:<GATEWAY_PORT>` (user `admin`, password `LLDAP_ADMIN_PASSWORD` in `.env`), create the users, set their passwords, and add them to the groups `papergrader_admins` and `papergrader_tas`. The built-in `admin` user is already an app admin, so it can be the admin. The specs reuse these accounts and create their own exams (named `e2e ... <suffix>`) which they delete when they finish; a run that is killed halfway can leave one behind to delete by hand.
4. Browsers for Playwright, once: `cd web && npx playwright install chromium` (add `--with-deps` on a fresh Linux box).

**Environment**

| Variable | Meaning |
|---|---|
| `E2E_BASE_URL` | The app's address as the browser uses it, e.g. `https://grader.lan.internal:5904` (required) |
| `E2E_ADMIN_USER`, `E2E_ADMIN_PASSWORD` | An account in the admin group |
| `E2E_TA_USER`, `E2E_TA_PASSWORD` | An account in the TA group |
| `E2E_GRADING=1` | Run the grading specs even when the stack isn't using `GRADER_PROVIDER=fake` |

HTTPS errors are ignored (the default certificates are self-signed).

**Running**

```bash
cd web
export E2E_BASE_URL=https://grader.lan.internal:5904 E2E_ADMIN_USER=admin E2E_ADMIN_PASSWORD=... E2E_TA_USER=ta1 E2E_TA_PASSWORD=...
npm run e2e                      # everything (a `setup` project signs in first and saves e2e/.auth/*.json, git-ignored)
npm run e2e -- auth.spec.ts      # one spec
npm run e2e:ui                   # Playwright's UI mode
npx playwright test --list       # list the specs without a stack or a browser (E2E_BASE_URL still has to be set)
```

Specs run one at a time. Traces are recorded on the first retry (`npm run e2e -- --retries=1`); open a failure with `npx playwright show-trace e2e/.results/<test>/trace.zip`, or the HTML report with `npx playwright show-report e2e/.report`. Signing in is done once per role; the `log out` test signs in again by itself, because logging out ends that session on the server.

## Continuous integration (CI)

`.github/workflows/ci.yml` runs on every pull request and on pushes to `main`:

| Job | What it checks |
|---|---|
| **API tests** | Runs `pytest` on Python 3.12 and verifies `docs/openapi.json` matches the code |
| **Postgres tests and migrations** | Spins up Postgres 16, runs `alembic upgrade head` on an empty database, `alembic check`, and `tests_pg` |
| **Web** | Runs `npm ci`, unit tests, `astro sync`, type check, `eslint`, `astro check`, `check:api`, `format:check`, build, and `npm audit --omit=dev --audit-level=high` (advisory: it does not fail the job while the findings have no fix) |
| **Compose and workflows** | Checks that `podman-compose config` parses (including one-shot profiles and published images), verifies every container is named `papergrader-<role>` with no podman volumes (data lives in `./data`), confirms the stack exposes **exactly one** host port, syntax-checks `run.sh` and `scripts/*.sh`, and runs `actionlint` |
| **Image builds** (PRs only) | Builds the `api`, `web`, `claude`, and `gateway` Dockerfiles without pushing, catching broken Dockerfiles before merge |

### Testing the WAF locally

`scripts/waf-probe.py` sends realistic API traffic—every endpoint, JSON edits with `PUT`/`PATCH`/`DELETE`, rubrics and feedback containing code, 14–100 MB multipart uploads, long ID lists, and 1,800 random session cookies—through the real `(waf)` snippet from `gateway/Caddyfile` inside a temporary container. It reports anything that gets blocked along with the rule ID, and also verifies that real attack payloads (XSS/SQLi in URLs, suspicious names, error text in HTML responses) are still blocked. Run it whenever you change the Caddyfile or the API. You'll need Podman and the built gateway image.

### What CI doesn't cover

CI doesn't run the full gateway stack (Caddy/Coraza rules, Tinyauth, LLDAP, and self-signed TLS together); the [end-to-end tests](#end-to-end-tests) do, but only by hand. Whenever you change `gateway/Caddyfile`, `docker-compose.yml`, or `run.sh`, bring the stack up with `./run.sh up` and walk through the [first-run checklist](how-it-runs.md#first-run-checklist). The sign-in flow is also diagrammed in [workflows.md](workflows.md#9-signing-in-with-the-gateway-sso).

### Compose profiles

The gateway services (`caddy`, `tinyauth`, `lldap`) always run. Only one-shot setup tasks sit behind profiles:
- `setup` (`lldap-db-init` and `lldap-bootstrap`), executed with `--rm` by `./run.sh up` *before* long-running services start.
- `migrate` (`lldap-import`), executed only by `./run.sh migrate-passwords`.

Long-running services must **never** declare `depends_on` for a one-shot service. Podman records that as `--requires`, and after a host reboot it will refuse to start the service (`dependencies … are not running: container state improper`).

Also avoid running `podman-compose` directly—it skips the project name and the generated `docker-compose.domains.yml`. Always go through `./run.sh`.

Because there is only one sign-in method (Tinyauth + LDAP), local development uses the full stack too (`./run.sh up`, then `./run.sh dev rebuild` after edits). Only the automated API tests fake them.

## Publishing releases and images

`.github/workflows/release.yml` runs the entire CI workflow first (`uses: ./.github/workflows/ci.yml`). Only if CI passes does it build and push `linux/amd64` images to GitHub Container Registry (**amd64 only**—these images won't run on arm64 hosts like a Raspberry Pi or Apple-silicon Linux VM):

| Image | Dockerfile | Notes |
|---|---|---|
| `ghcr.io/<owner>/<repo>/api` | `api/Dockerfile` | Reused for the **worker** service with a different command |
| `ghcr.io/<owner>/<repo>/web` | `web/Dockerfile` | Hostnames are set at runtime (`ALLOWED_HOSTS`), nothing is baked in |
| `ghcr.io/<owner>/<repo>/claude` | `claude/Dockerfile` | Bundles the native Claude Code binary (newest release at build time) |
| `ghcr.io/<owner>/<repo>/gateway` | `gateway/Dockerfile` | Caddy with the Coraza WAF module and the Caddyfile baked in |

### Why builds take the time they do

All four images build in parallel, so the slowest one sets the total release time. We build for `linux/amd64` only because emulating `arm64` under QEMU on an x86 runner made compiling Caddy with Coraza take ~20 minutes (pushing total release time from ~8 to ~22 minutes). That said, `gateway/Dockerfile` still supports cross-compilation (`--platform=$BUILDPLATFORM` with `GOOS`/`GOARCH`), so re-enabling `linux/arm64` later in `release.yml` (plus `docker/setup-qemu-action` for the other images) wouldn't add much cost for the gateway itself.

Each image uses a **registry** layer cache (`ghcr.io/<owner>/<repo>/cache:<image>`) between releases. (GitHub Actions' built-in cache is scoped to the git ref that wrote it, so a new tag wouldn't benefit from the previous release's layers.)

The `claude` image installs Anthropic's native Claude Code binary (no Node.js), passing the newest release as the `CLAUDE_VERSION` build argument. If the CLI version hasn't changed between releases, that layer is reused as-is (same digest, nothing extra to pull). Because the runner code (`api/app`) is the final layer, edits to our Python code never trigger a re-download of the CLI.

### Tagging and release bundles

Images are published **only when you push a tag starting with `v`**—never from branches or pull requests:

| Tag pushed | Container image tags published |
|---|---|
| `v1.2.3` | `1.2.3`, `1.2`, `v1.2.3` |
| Any other `v*` (e.g. `v0.10.1-beta`) | Just the tag itself (`v0.10.1-beta`) |

To cut a release:

```sh
git tag v1.0.0 && git push origin v1.0.0
```

Once CI passes, the workflow also attaches a **GitHub Release** bundle named `papergrader-v1.0.0.tar.gz` containing `run.sh`, `docker-compose.yml`, and `.env.example`.

### Version locking

`run.sh` and the container images are locked to the same version so an old compose file can never accidentally pull incompatible newer images:

- The release workflow stamps `VERSION=v1.0.0` into `run.sh` and sets every image in the bundle's `docker-compose.yml` to `ghcr.io/<owner>/<repo>/<name>:${PAPERGRADER_TAG:-v1.0.0}` (matching the tag string pushed by `docker/metadata-action` for `type=ref,event=tag`). Both steps are verified with `grep` assertions in the workflow.
- The tag is also passed into the **web image** as `APP_VERSION` (an `ENV` displayed in the app footer). In a git checkout, `./run.sh up` sets this from `git describe`, falling back to `dev`.
- We **no longer push `latest`**. If we did, older bundles pulling `latest` would end up mixing new images with an old compose file. `latest` stays frozen at the last release before version locking was added.
- `./run.sh update` checks GitHub for the newest release (with a 3-second silent timeout when `up` checks automatically), downloads its bundle, copies over the updated files (never touching `.env`, certificates, or `./data`), atomically moves the new `run.sh` into place last so the running shell isn't interrupted, and then invokes `./run.sh up` from the new script to pull that exact release's images.
- You can also pin an update with `./run.sh update v1.0.0`. For prereleases like `-beta` tags, GitHub's `releases/latest` endpoint skips releases marked as prerelease, so `update` falls back to the newest entry in the full release list.

Dockerfiles stay in the repo and are only used by CI—a production server never builds images.

### Running a release on a server

```sh
tar xzf papergrader-v1.0.0.tar.gz && cd papergrader-v1.0.0
./run.sh up --domain lan.internal --admin-email me@example.edu   # first run: writes .env & secrets, generates certs, pulls, starts
./run.sh claude-token                                            # prints a token for .env (CLAUDE_CODE_OAUTH_TOKEN), then ./run.sh restart
# then add <PRIMARY_DOMAIN>, auth.<PRIMARY_DOMAIN>, and lldap.<PRIMARY_DOMAIN> to /etc/hosts
# open https://<PRIMARY_DOMAIN>:5904 and sign in as admin (password is LLDAP_ADMIN_PASSWORD in .env)
./run.sh update                                                  # later: upgrade to the newest release
```

On a server, `run.sh` only needs Podman (it installs `podman-compose` into `./.venv` if missing). On first run, it generates `CLAUDE_RUNNER_TOKEN`, `DB_PASSWORD`, the LLDAP and Tinyauth secrets, and the LDAP admin password (printed once), records `PRIMARY_DOMAIN` and `GATEWAY_PORT`, and creates the self-signed certificates in `gateway/tls/`. On every run, it regenerates the gitignored `docker-compose.domains.yml` and `gateway/sites/domains.caddy` from `ADDITIONAL_DOMAINS` (while deriving and passing the portal URL, LLDAP link, `TINYAUTH_INSTANCES`, and `ALLOWED_HOSTS` to compose). It never overwrites an existing `.env`.

When run inside a git checkout (detected by the presence of `./api`), `run.sh` builds images locally instead of pulling, and `update` simply tells you to `git pull`.

Two things to keep in mind about GHCR:
- **Packages are private by default**, so either make them public in GitHub's package settings or run `podman login ghcr.io` on the server.
- Because the Claude CLI is installed unpinned at build time, two builds of the `claude` image might contain different CLI versions; the version lock above guarantees you know which build you deployed.

`.github/dependabot.yml` opens weekly dependency update PRs, which run through the same CI checks.

### First push to GitHub

```sh
git remote add origin git@github.com:<owner>/<repo>.git
git add -A && git commit -m "Initial commit"      # pre-commit hook runs the checks
git push -u origin main
```

The workflows have been checked with `actionlint` and their commands tested locally, though keep an eye on the very first run on GitHub to confirm everything behaves as expected.
