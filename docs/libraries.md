# Suggested Standard Libraries

Nothing in this document is required—Paper Grader works well as built. Instead, think of this as a backlog of practical upgrades: places where a well-known library could replace hand-written code, lower a maintenance or legal risk, or save time the next time you work on that area.

To help prioritize, each item has an **Effort** estimate (`S` = under an hour or two, `M` = roughly a day, `L` = several days) and a **Priority**:

- **High** — addresses a real risk or delivers a clear win; worth considering soon.
- **Medium** — good value the next time you're already touching that part of the code.
- **Low** — nice to have, only worth picking up if the need comes up.

## Top things to look at first

1. **Check the PyMuPDF license (AGPL).** If you host Paper Grader for others, this matters legally. See [PDF and images](#pdf-and-images) below.
2. **Generate the TypeScript API client** from `docs/openapi.json` so frontend types can't silently drift away from the backend.
3. **Run Postgres tests with `testcontainers`** so you don't need a separate script or CI service just to exercise `FOR UPDATE SKIP LOCKED`.

## Backend

### Auth and security

| What we do today | Suggested alternative | Why it helps | Effort | Priority |
|---|---|---|---|---|
| Secrets live in `.env` | Podman/Docker **secrets**, or **sops** for committed encrypted config | Keeps tokens out of process listings and shell history | M | Low |

### PDF and images

| What we do today | Suggested alternative | Why it helps | Effort | Priority |
|---|---|---|---|---|
| **PyMuPDF** (`api/app/pdf/__init__.py`) | **pypdfium2** (rendering) and **pypdf** (splitting/counting) | PyMuPDF is licensed under **AGPL-3.0** (a commercial license is sold separately by Artifex). Running it as a network service for others may trigger AGPL source-offer obligations—this isn't legal advice, so check with Artifex or your institution's counsel. `pypdfium2` (Apache-2.0/BSD) and `pypdf` (BSD) use permissive licenses. The PDF module is small and isolated, and its global lock pattern carries over cleanly since `pdfium` is also not thread-safe. | M | **High** (if deployed beyond personal use) |
| Pages are sent at a fixed `RENDER_DPI` | **Pillow** (resize/compress), optionally **opencv-python-headless** (deskew, denoise, contrast) | Cleaner scans improve handwriting recognition, and smaller images reduce model cost. This can sit in the worker right between rendering and sending. | M | Medium |

### Reliability and jobs

| What we do today | Suggested alternative | Why it helps | Effort | Priority |
|---|---|---|---|---|
| Hand-written retry loop in `GraderProvider.grade`, plus a single HTTP attempt to the runner in `RemoteExecutor` | **tenacity** | Gives you declarative retries with backoff and jitter for transient network or runner glitches, while keeping the existing "retry with the rejection reason" logic for invalid model output. | S | Medium |
| Postgres used directly as the job queue (`jobs/queue.py`: `status='queued'`, `SKIP LOCKED`, `claimed_at`) | **Procrastinate** (Postgres-native task queue), or **arq** / **Celery** with Redis if you grow much larger | The current queue is simple and solid for classroom volume. A queue library adds delayed retries, scheduling, per-job visibility, and a worker CLI, at the cost of another dependency—probably not worth switching until you need those. | L | Low |
| `LocalStorage` behind a `Storage` protocol | **fsspec** (+ **s3fs**) or **boto3** | Keeps the same storage interface while letting multiple hosts share scanned PDFs via S3 or MinIO. | M | Low |

### Observability

| What we do today | Suggested alternative | Why it helps | Effort | Priority |
|---|---|---|---|---|
| Standard `logging` in the worker only | **structlog** | Structured JSON logs with submission and user IDs attached to every line, making debugging much easier. | S | Medium |
| No metrics endpoint | **prometheus-fastapi-instrumentator** | Gives you request rates, latencies, and error rates out of the box; you can add counters for graded and failed jobs on top. | S | Medium |
| Claude Code already exports OTel (see [how-it-runs.md](how-it-runs.md#telemetry)) | **OpenTelemetry Python SDK** + `opentelemetry-instrumentation-fastapi` / `-sqlalchemy` | Lets you trace a single request from the browser all the way through the grading job in the same collector as the Claude metrics. | M | Low |
| `/health` checks liveness only | Add a readiness check (DB reachable, runner reachable) | Helps orchestrators and load balancers tell the difference between "process is up" and "ready to serve traffic." | S | Medium |

## Frontend

| What we do today | Suggested alternative | Why it helps | Effort | Priority |
|---|---|---|---|---|
| Hand-written `web/src/lib/api.ts` and `types.ts` | **openapi-typescript** + **openapi-fetch**, generated from `docs/openapi.json` (`npx openapi-typescript docs/openapi.json -o web/src/lib/schema.d.ts`) | Keeps frontend types guaranteed to match the API. You can check it in CI right alongside `scripts/export-openapi.py --check`. | M | High |
| Manual `useEffect` + `setInterval` polling in `Queue.tsx`, `ExamSubmissions.tsx`, and `Review.tsx` | **TanStack Query** | Handles caching, request deduplication, background refetching, loading/error states, and optimistic updates for the grade editor. | M | Medium |
| Hand-rolled form state and validation in `RubricEditor.tsx`, `Users.tsx`, and `ImportWizard.tsx` | **react-hook-form** + **zod** | Cuts down on boilerplate, and `zod` schemas can mirror backend rules directly (unique question numbers, criteria totaling ≤ max points). | M | Medium |
| Plain HTML `<table>` | **TanStack Table** | Adds sorting, filtering, and virtualization once a course grows to hundreds of papers. | M | Low |
| No linter or formatter for the web app | **ESLint** + **Prettier**, plus `@astrojs/check` | Catches `.astro` template issues that `tsc --noEmit` misses. | S | Medium |

## Testing and quality

| What we do today | Suggested alternative | Why it helps | Effort | Priority |
|---|---|---|---|---|
| Main API tests run on SQLite (`api/tests/*`), with a smaller Postgres-only suite (`api/tests_pg`, run in CI and via `./run.sh dev test-pg`) covering foreign keys, row locks, and job claiming | **testcontainers-python** | Lets you run the Postgres suite directly without a separate wrapper script or CI service. SQLite ignores `FOR UPDATE SKIP LOCKED` and differs on enum/JSON behavior, so testing claims and migrations on real Postgres matters. | M | High |
| Hand-written API tests | **schemathesis** against `docs/openapi.json` | Property-based fuzzing finds unexpected 500s and schema mismatches that manual tests rarely hit. | S | Medium |
| Full-stack browser checks were run manually during development, but aren't committed to the repo | **@playwright/test** with a compose-based fixture | Turns manual smoke tests (login, import, review, edit conflicts, logout) into an automated regression suite. | M | High |
| `FakeProvider` and a stand-in `claude` script | Keep those, and add **respx** or **pytest-httpx** for the runner client | Makes it easy to test HTTP edge cases like timeouts and 5xx responses without spinning up real sockets. | S | Low |
| No linter or type checker for Python | **ruff** (lint + format) and **mypy** or **pyright**, wired into `.githooks/pre-commit` or **pre-commit** | Cheap consistency and catches type bugs early. | S | Medium |

## Build and operations

| What we do today | Suggested alternative | Why it helps | Effort | Priority |
|---|---|---|---|---|
| `requirements.txt` with range pins like `fastapi==0.115.*` installed via `pip install` | **uv** (`uv lock`, `uv sync`) or **pip-tools** | Gives you reproducible, hash-pinned builds and noticeably faster container builds. (`web/` already has `package-lock.json`.) | S | Medium |
| TLS is left to "a reverse proxy" | **Caddy** (automatic HTTPS) or **Traefik** inside the compose file | Ensures `Host` and `X-Forwarded-Proto` are forwarded correctly, which the web service's CSRF check relies on. | M | Medium |
| One shared env block (`x-app-env`) for both `api` and `worker` | Split `x-app-env` so the worker doesn't receive the LDAP bind password | Better least-privilege separation (see [architecture.md](architecture.md#components)). | S | Low |
| Some knobs like `MAX_UPLOAD_MB`, `RENDER_DPI`, and `GRADER_MAX_ATTEMPTS` aren't wired through compose | Add them to `x-app-env` | Makes documented settings actually configurable from `.env` (see [how-it-runs.md](how-it-runs.md#configuration-reference)). | S | Medium |

## Choices we're happy keeping as-is

- **FastAPI, SQLAlchemy 2, Alembic, pydantic-settings, Astro, and React** are already solid, standard choices.
- **The `GraderProvider` / `ClaudeExecutor` abstractions** make it straightforward to swap in a different model provider—such as the Anthropic Messages API—without touching callers. If you want to use the Anthropic SDK directly instead of the CLI, implement `_attempt` in `anthropic_api.py`.
- **Postgres-as-queue** is a great fit for classroom scale; see the Procrastinate note above for when it might make sense to move on.
