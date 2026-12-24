# AGENTS.md: a fast tour of this repo for coding agents

**Paper Grader.** TAs verify AI-graded, scanned answer sheets. An admin writes a rubric and imports PDFs; the worker has Claude (Claude Code CLI) grade
each question; TAs approve or edit in the review screen; admins export grades (TSV) and annotated PDFs. Full docs: `docs/README.md` (read `docs/architecture.md`
and `docs/how-it-runs.md` before anything structural).

## Map

```
api/app/main.py            FastAPI app; routers in api/app/routes/ (auth, exams, imports, submissions, grading, review, overview)
api/app/auth/              identity.py (asks Tinyauth who the cookie is), directory.py (LDAP: roles, uid lookup, password change), sso.py (users-table cache)
api/app/models/            SQLAlchemy models (one file). Migrations: api/alembic/versions/ (numbered 0001...)
api/app/jobs/              queue.py (claim/process/recover rows), tasks.py + dispatch.py + procrastinate_app.py (Procrastinate: defer in the route's transaction, tasks claim rows, reconcile), worker.py (the worker process; polls on SQLite)
api/app/grader/            claude_cli.py (THE grading prompt + JSON rules), base.py (result schema), anthropic_api.py, fake.py (tests)
api/app/pdf/               pypdfium2 + reportlab + Pillow helpers (bundled DejaVu fonts): render pages, split, annotate, cover page, contact sheets
api/app/permissions.py     role -> permission map; routes use require_permission(...)
api/tests/                 pytest; support.py has the fakes (FakeDirectory, fake Tinyauth identity, `login()`); tests_pg/ = Postgres-only
web/src/pages/             Astro pages (thin); web/src/components/ React islands (Review.tsx, PdfViewer.tsx, ExamSubmissions.tsx, Account.tsx ...)
web/src/lib/               small PURE helpers with node tests (*.test.ts): api.ts (fetch wrapper), pdfZoom, pageKeys, password, csrf, access ...
web/src/pages/api/[...path].ts   proxies /api/* to the API (keeps the cookie same-origin); middleware.ts does CSRF + sign-in notices
gateway/Caddyfile          Caddy + Coraza WAF (OWASP CRS) + Tinyauth forward_auth. Baked into the gateway IMAGE
claude/                    the `claude` container: Claude Code CLI + a small authenticated HTTP runner (api/app/claude_runner.py)
ldap-bootstrap/            one-shot LLDAP setup (observer account, the two role groups)
run.sh                     the ONLY entry point for running/updating the stack (podman + podman-compose); version-locked to its images.
                           Parsing + dispatch only: the functions are in scripts/lib/*.sh (POSIX, sourced, shipped in release bundles; scripts/*.sh are dev tools)
docs/                      api.md (every endpoint), architecture.md, how-it-runs.md (env vars, ops), workflows.md (mermaid), development.md
```

Request path: browser -> Caddy (WAF) -> Tinyauth login (LDAP or Google) -> Astro `web` -> `api` -> Postgres. The `worker` and `claude` container do the grading.

## Commands (what to actually run)

- Python tools live in the repo-local `.venv` (create: `./run.sh dev setup`; needs `uv`; deps are in `pyproject.toml`/`uv.lock`; after changing them run `./scripts/export-requirements.sh` to regenerate the hashed `requirements.txt` files the images use). Lint/types: `.venv/bin/ruff check api scripts`, `cd api && ../.venv/bin/python -m mypy`. API tests: `cd api && /abs/path/to/.venv/bin/python -m pytest [file] [-k name]` (use the absolute path).
- Web: `cd web && npx tsc --noEmit -p . && npm test` (node's built-in runner, `src/lib/*.test.ts`); `npm run build` to check the Astro build.
- OpenAPI: `.venv/bin/python scripts/export-openapi.py` regenerates `docs/openapi.json` (`--check` verifies). Whole commit gate: `./run.sh dev test` (= `scripts/precommit.sh --all`).
- Anything touching podman (`./run.sh up|status|logs|compose ...`) must run outside a sandbox. `./run.sh logs <svc>` follows; one-shot: `./run.sh compose logs --tail 80 <service>`.
  Compose service names: `db api worker claude web caddy tinyauth lldap` (and `tinyauth-<domain-with-dashes>` per separate additional domain).
- Don't run the whole suite after every change and never rebuild/redeploy unless asked: run targeted tests for what you touched and say what you did not run.

## Rules that bite

- **Docs are tested.** `api/tests/test_docs.py` fails if a route is missing from `docs/api.md` or `docs/openapi.json` is stale. New/changed endpoint, env var or behaviour => update `docs/api.md`,
  regenerate `openapi.json`, and `docs/how-it-runs.md` (env table) / `.env.example` / `docker-compose.yml` (`x-app-env`) for a setting.
- **Auth model** (do not weaken): the API trusts only Tinyauth's answer for the visitor's own session cookie (`GET /api/context/user`), never a header. An **LDAP login is identified by its uid**
  (`Identity.provider == "ldap"`), never by `mail` (users could edit it); Google/others by the email the provider vouches for. LDAP groups give the role (admin/TA); the `users` table is only a cache
  (`sso.sync_user`). Not in a group => 403 "not enrolled". The LLDAP UI is reachable by admins only (gateway rule), because profile edits would change identities.
- **Passwords:** the app stores none. `POST /auth/password` binds to LLDAP as the person and sends the LDAP password-modify request; `PASSWORD_CHANGE_ENABLED=false` turns it off.
- **Grading data:** Claude's output (`ai_*`) is never overwritten by a TA; TA decisions go in `final_*`. A paper is `reviewed` exactly when no grade is `pending` (`review.sync_status`).
  Grades use optimistic locking (`version`): a stale write gets 409 with the current grade. Regrade resets a grade to pending.
- **Exports** are TSV (`/exams/{id}/export.tsv`): cells hold no tab or line break; text starting `= + - @` is prefixed with `'` (formula injection). The overview export is still CSV (numbers only).
- **Gateway changes** (Caddyfile, WAF exclusions) ship in the gateway image: they need a release (or `./run.sh caddy FILE` on a live server). New JSON fields with free text/passwords often need a CRS exclusion.
- **Data is host folders, not volumes:** `./data/db` (Postgres), `./data/storage`, `./data/caddy` (bind mounts; no top-level `volumes:` in compose). Rootless podman: those belong to container uids, so use `podman unshare` to look inside; `run.sh` (`ensure_data_dirs`) sets owners. `./run.sh backup` = `pg_dumpall` + a tar of `data/storage` (`--db-only`/`--files-only`), `./run.sh restore DIR` puts it back; `./run.sh migrate-volumes` moves old podman volumes in (manual). Claude auth is `.env` only (`CLAUDE_CODE_OAUTH_TOKEN`/`ANTHROPIC_API_KEY`); `claude-login`/`claude-logout` are gone.
- **Generated, git-ignored:** `docker-compose.domains.yml`, `gateway/sites/domains.caddy`, `gateway/tls/*`, `.env` (never overwritten by `run.sh`), `data/`, `backups/`. Image tags are version-locked in release bundles.
- **Generated, committed (never hand-edit):** `api/requirements.txt` + `claude/requirements.txt` (from `uv.lock` via `scripts/export-requirements.sh`), `web/src/lib/schema.d.ts` (`npm run gen:api`), `docs/openapi.json`. A Procrastinate version bump needs a new Alembic revision applying its schema migration (a test fails until then).
- **Tinyauth** is pinned (`TINYAUTH_VERSION`, default v5.2.0). Known bug fixed upstream after 5.2.0: a failed LDAP login left its shared connection unauthenticated (issue #1161); the `nightly` image has it. The nightly also added a CSRF guard (403 without its CSRF cookie + `x-csrf-token`, except `/api/context/app` and `/api/auth/*`): every API-to-Tinyauth call must go through `auth/identity.py`, which retries with them (`_csrf_headers`); a new call there needs the same.
- Git: do not commit or push unless asked. Keep changes minimal and match the surrounding style; tests for new behaviour go next to the existing ones.

## Where to change what

| To change | Look at |
|---|---|
| What Claude is asked / feedback format | `api/app/grader/claude_cli.py` (prompt), `base.py` (schema + field descriptions) |
| Review screen (page viewer, navigation, approve/reset/complete) | `web/src/components/Review.tsx`, `PdfViewer.tsx`; endpoints in `api/app/routes/review.py` |
| Roles / what a TA may do | `api/app/permissions.py`, `web/src/lib/access.ts` (keep in step) |
| Import / auto-split of PDFs | `api/app/routes/imports.py`, `api/app/jobs/queue.py`, `api/app/pdf/` |
| Sign-in, enrollment, user cache | `api/app/auth/` (+ `tests/test_sso.py`, `test_identity.py`, `test_password.py`) |
| Env settings | `api/app/config.py`, `docker-compose.yml`, `.env.example`, `docs/how-it-runs.md` |
| DB schema | `api/app/models/__init__.py` + a new Alembic revision (never edit an old one) |
