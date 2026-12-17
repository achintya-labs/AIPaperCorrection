# Paper Grader

TAs verify AI-graded, scanned answer sheets. Claude (via the Claude Code CLI) transcribes each page, works out
which questions are on it, grades every question against a rubric with feedback, and reports a confidence for
each page and each grade. TAs then approve or edit; their edits are stored separately (`final_*`) so the AI's
original output is always kept.

## How it fits together

```
 browser ──HTTPS :5904──► caddy (Coraza WAF + OWASP CRS) ──► tinyauth (login) ──► web ──► api ──► db (Postgres)
                                                                 │                          │        ▲
                                                       lldap (users + groups,               └─ worker ─┘──► claude ──► Anthropic
                                                       stored in the same Postgres)
```

- **One door.** The gateway is the only thing published on the network. The other containers publish no port.
- **Login is not in the app.** Tinyauth signs people in (LDAP users, optionally Google). For every request the API asks Tinyauth who the
  visitor is, using the visitor's own session cookie, and believes nothing else (no identity headers). It then looks the person up in LDAP and takes
  their **role from LDAP groups**: `papergrader_admins` are admins, `papergrader_tas` are TAs, anyone else is "not enrolled". Users are created,
  renamed and given passwords in **LLDAP**, not in the app.
- **Descriptive containers:** `papergrader-gateway`, `-sso`, `-directory`, `-web`, `-api`, `-worker`, `-claude-runner`, `-database`
  (`./run.sh status` shows them; extra domains add `papergrader-sso-<domain>`).

```
web/       Astro (React islands) UI. Also proxies /api/* to the API so the browser is same-origin.
api/       FastAPI + SQLAlchemy/Alembic: rubrics, import, review, export, LDAP sign-in. Also runs as the worker.
claude/    The `claude` container: Claude Code CLI + the Claude login + a small authenticated HTTP runner.
gateway/   Caddy + Coraza WAF image and Caddyfile (the front door); gateway/tls/ holds its certificates (the base domain's, and one folder per extra domain).
scripts/   developer tools: make-sample-data.py, export-openapi.py, precommit.sh, ...
samples/   A small sample exam (paper, rubric, answer sheets, CSVs) for trying the system
run.sh     The one script: installs, starts, updates and migrates (podman + podman-compose, version-locked to its images)
docs/      Full documentation (start at docs/README.md)
```

## Quick start

You need **Podman** (rootless, with subuid/subgid ranges; `run.sh` prints the fix if they are missing). `run.sh` installs
`podman-compose` into `./.venv` itself if you don't have it. From a release bundle (`papergrader-vX.Y.Z.tar.gz` on the GitHub
Releases page) or a git checkout (the first start builds the images, which takes a few minutes):

```sh
./run.sh --domain lan.internal --admin-email me@example.edu   # first run: writes .env with fresh secrets, then starts everything
./run.sh claude-token                                         # once: prints a token; put it in .env as CLAUDE_CODE_OAUTH_TOKEN, then ./run.sh restart
```

1. **Hosts file.** Every machine that browses to it needs a line for the three names, with this machine's address
   (`127.0.0.1` if you browse from the same machine):
   `127.0.0.1  lan.internal  auth.lan.internal  lldap.lan.internal`
2. **Open** `https://lan.internal:5904`. The certificate is self-signed: accept the warning for `lan.internal` and again for `auth.lan.internal` (signing in
   redirects there). You land on the login portal.
3. **Sign in as `admin`.** The password is `LLDAP_ADMIN_PASSWORD` in `.env` (also printed on the first run:
   `grep ^LLDAP_ADMIN_PASSWORD .env`). That account is an app admin.
4. **Add people** at `https://lldap.lan.internal:5904` (log in as `admin`): Users, create a user, set a password, then add them to
   `papergrader_tas` or `papergrader_admins` ([steps](#people-and-roles)).
5. **Grade.** Create an exam, write its rubric, import papers, start grading, review ([workflows](#day-to-day-workflows)).

Want something to try? [`samples/`](samples/README.md) has a small exam: question paper, rubric, four handwritten-style answer sheets
and the CSVs for every import mode (`scripts/make-sample-data.py` regenerates it).

### Commands

`run.sh` is the only entry point. A release's `run.sh` and its images are always the same version.

| Command | Does |
|---|---|
| `./run.sh up` | start or recreate everything (a git checkout builds the images first; a release bundle pulls them) |
| `./run.sh down` / `restart` | stop and remove the containers (data stays in `./data`) / down then up |
| `./run.sh update [VERSION]` | install the newest release (or the given one): downloads its `run.sh` and compose file, then restarts on it. `--check` only reports. Not for a git checkout (`git pull`) |
| `./run.sh status`, `logs [service]` | the containers, follow logs (e.g. `logs gateway`, `logs directory`) |
| `./run.sh claude-token` | sign Claude in once and print the token for `.env` (also `claude-status`; `claude-login`/`claude-logout` were removed) |
| `./run.sh backup [--db-only\|--files-only] [DIR]` | back up the database (`pg_dumpall`) and the uploaded scans to `backups/<time>/` |
| `./run.sh restore [--db-only\|--files-only] BACKUP_DIR` | put a backup back (replaces the database and/or the scans; asks for `yes`, saves what is there first) |
| `./run.sh migrate-volumes` | **manual, one-time**: for installs that still keep their data in podman volumes: copies it into `./data`, verifies it, then deletes the volumes |
| `./run.sh domains [list\|add D\|remove D\|set A,B]` | serve the app on more, unrelated domains ([details](docs/how-it-runs.md#single-sign-on)) |
| `./run.sh migrate-passwords` | **manual, never part of `up`**: only for installs that used the old password login ([below](#moving-users-from-an-older-install)) |
| `./run.sh caddy FILE` | put a new Caddyfile into the running gateway and reload it, no rebuild (`--show`, `--revert`; [details](docs/how-it-runs.md#changing-the-gateways-caddyfile-on-a-live-server)) |
| `./run.sh compose ARGS` | any `podman-compose` command for this project, e.g. `./run.sh compose exec -T database psql -U grader grader` |
| `./run.sh dev ...` | developers, in a git checkout: `setup`, `test`, `test-api`, `test-web`, `test-pg`, `test-claude`, `lint`, `rebuild` |

Options (first run only; they are stored in `.env`): `--domain D` (base domain), `--admin-email E`, `--https-port P` (default 5904).
The release version is baked into `run.sh` and printed on every call; on `up` it also says when a newer release is out.

Commands from older versions (`pull`, `pullup`, `login`, `export-users`, `env`, `--extra-domains`, `--auth-mode`, `--host`) print what replaced them.

## Day-to-day workflows

### Admin: run an exam
1. **Exams → create** the exam, then write its **Rubric** (questions, max points, expected answers, criteria). *JSON template* downloads a
   starting file; *Download PDF* prints the rubric.
2. **Import** the scans: one PDF per student named `<roll>.pdf`, or one combined PDF with a CSV of page ranges, or *auto-split* (Claude finds
   the boundaries and roll numbers). Preview first, assign TAs while importing or later.
3. **Papers tab:** nothing is graded automatically. *Grade* one paper, tick several and *Grade selected*, or *Grade all ungraded*.
   Tick papers to assign TAs in bulk (add, set, remove, or deal them out round robin across chosen TAs), export PDFs (graded papers annotated, ungraded as the original scan), or delete.
4. Papers go `uploaded` → `queued` → `grading` → `ready for review`. Each paper (Papers table) and each question (review page) shows the **rubric version** it was
   evaluated on. After the first full evaluation you can **re-evaluate a single question** from the review page (admins): pick a rubric version, and only the pages that
   question is on go to Claude; the question then needs review again and a paper can mix versions (shown as `rubric v1 + v2`). The Rubric tab keeps **every version**
   readable, old ones included. Check Claude's remaining plan quota with **Admin → Models → Check quota**.
5. Export grades (TSV) and annotated PDFs (ZIP) from the Papers tab when the TAs are done.

### TA: review
Sign in and open **My queue**: only papers assigned to you. Review each question (Claude's score, feedback, confidence and a private note for
you), edit or approve, and complete the paper. Your edits are kept next to Claude's untouched output.

### People and roles
Everything about accounts happens in **LLDAP** (`https://lldap.lan.internal:5904`, log in as `admin`). The app's **Admin** page only lists who is
enrolled and links there.

- **Add someone:** Users → *Create a user* (user id, email, name, password) → open them → *Group memberships* → add `papergrader_tas`
  (or `papergrader_admins`). They can sign in right away; they show up in the app's Admin list and TA pickers within about 30 seconds, even
  before their first sign-in, so you can assign them papers first.
- **Change role:** move them between the two groups. **Remove access:** remove them from both (or delete the user); they get "not enrolled",
  and their papers, grades and review history stay.
- **Change name, email or password:** edit the user in LLDAP as `admin`. The user id (what they type at login) can't change. Only administrators can
  open LLDAP at all: the gateway shows everyone else a 403 page (the email is people's identity in the app, so they must not edit it). The ids allowed
  in are `LLDAP_ADMIN_USERS` in `.env` (default `admin`; list every LLDAP admin, e.g. `admin|alice`). People change their own password on the app's Account page (turn that off with `PASSWORD_CHANGE_ENABLED=false`); an admin resets a forgotten one.
- Anyone in LDAP who is in neither group can sign in at the gateway but sees *"Your account is not enrolled in Paper Grader"*.

### Updating
- **Release bundle:** `./run.sh update`. It downloads the newest release's `run.sh` and compose file (so they match the images), then restarts on
  it. Your data and `.env` are untouched. `./run.sh update v0.10.1-beta` installs a specific version (the database only migrates forward, so going
  back to an older release may not start).
- **Git checkout:** `git pull && ./run.sh up` (it rebuilds the changed images first).
- **Installs from before `update` existed (older than this version):** their `run.sh` has no `update`, and `latest` is no longer published (so `pullup` does
  nothing). Do the hop once by hand: download the new release bundle, copy its `run.sh`, `docker-compose.yml` and `.env.example` over the ones in your install folder
  (keep `.env`, `gateway/` and `ldap-bootstrap/`), then run `./run.sh up`. From then on `./run.sh update` does it.
- **First update to this version from an older one:** the containers are renamed (`papergrader_api_1` becomes `papergrader-api`). `up` stops and
  removes the old ones first (the database gets time to flush); the data is kept. An install that used the old password
  login is told to run `./run.sh migrate-passwords`.

### Moving users from an older install
The app's own password login is gone; sign-in is Tinyauth + LLDAP. An install that used passwords (`AUTH_MODE=local`) is switched over by
`./run.sh up`, which **does not touch your users**, then reminds you until you run **`./run.sh migrate-passwords`**. It exports the active users (id, email,
name, role) and imports them into LLDAP, each in the group matching their old role. It is manual on purpose and safe to run again. Everyone
keeps their papers and grades: on first sign-in they are matched by email. **Passwords can't be carried over** (they were bcrypt hashes): set one
per person in LLDAP, or use Google sign-in (`OAUTH_WHITELIST` in `.env`). Back up the database first: `./run.sh backup`.

### Resetting and starting over
`./run.sh down` keeps all data. To wipe a stack, delete the `data` folder ([Reset](docs/how-it-runs.md#reset)); delete `.env` too for new secrets.
Neither re-runs a migration.

### Development
`./run.sh dev setup` prepares a checkout (venv, web deps, commit hook); `./run.sh dev test` runs the checks CI runs. The API tests fake Tinyauth and LDAP, so
they need no containers. See [docs/development.md](docs/development.md).

## Troubleshooting (the usual first-run problems)

| Symptom | Fix |
|---|---|
| Browser can't connect to `lan.internal:5904` | The hosts line is missing, or the gateway isn't up: `./run.sh status` should show `papergrader-gateway`, `papergrader-sso`, `papergrader-directory` |
| Certificate warning / "invalid signature" | Expected once per name (self-signed). If it is a *signature* error, an old "Caddy Local Authority" certificate is cached: remove it in the browser's certificate manager |
| LLDAP shows "Invalid JWT" | Another LLDAP on the same domain (an old gateway) left a login cookie. Clear cookies for `lan.internal`, stop the old stack, or use another `--domain` |
| 403 with an empty page on something legitimate | The WAF blocked it. Find the rule: `./run.sh logs gateway \| grep "rule violation"`, then add a narrow exclusion in `gateway/Caddyfile` ([how](docs/how-it-runs.md#troubleshooting)) |
| "Your account is not enrolled in Paper Grader" | The person is in neither LDAP group; add them in LLDAP |
| Stack stuck at "Created" | A service waits on a health check: `./run.sh logs directory`; `./run.sh up` again usually fixes it |

More in [docs/how-it-runs.md](docs/how-it-runs.md#troubleshooting).

## Documentation

| | |
|---|---|
| [docs/how-it-runs.md](docs/how-it-runs.md) | Run, configure (every environment variable), single sign-on, Claude login, telemetry, operations, troubleshooting |
| [docs/architecture.md](docs/architecture.md) | Components, data model, design decisions, trust boundaries |
| [docs/workflows.md](docs/workflows.md) | Flowcharts: lifecycle, states, import, grading pipeline, review conflicts, sign-in, people and roles, migration |
| [docs/api.md](docs/api.md) | API reference with examples; [docs/openapi.json](docs/openapi.json) is the generated spec |
| [docs/development.md](docs/development.md) | Repo-local tooling, tests, the commit gate, CI and publishing images |
| [docs/libraries.md](docs/libraries.md) | Suggested standard libraries |

Data lives in plain folders under `./data` (no podman volumes) and survives restarts and crashes (see [how-it-runs.md](docs/how-it-runs.md#restarts-reboots-and-durability)).

Two things to know before you deploy:

- **`ALLOWED_HOSTS`** (runtime, in `.env`): the hostname(s) users browse to, or uploads fail the cross-site check. `run.sh` adds `<DOMAIN>` and every `EXTRA_DOMAINS` entry (more, unrelated domains serving the same app; see [how-it-runs.md](docs/how-it-runs.md)).
- A Claude **subscription login** is meant for interactive personal use and has usage limits; check the terms before running a whole course
  on one. An API key (`ANTHROPIC_API_KEY`) is the supported route for an automated service.

## Tests, commits and CI

```sh
./run.sh dev test      # API (~8 s), web unit tests, type check, openapi.json check
./run.sh dev test-pg   # Postgres-only tests against a throwaway container
```

A git hook (`.githooks/pre-commit`, installed by `./scripts/setup-dev.sh`) runs the relevant tests before every commit
and blocks the commit if they fail. GitHub Actions runs the same checks on every pull request, builds the container images,
and publishes them to GHCR **only when you push a `v*` tag** (which also creates a GitHub Release with the version-locked bundle
above: its `run.sh` and compose file name exactly that tag's images). See [docs/development.md](docs/development.md).
