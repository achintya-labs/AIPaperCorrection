# Standard libraries: what we use and what's left

Most of the earlier backlog of library upgrades is now adopted. This page lists where each library lives, then the items still open.

## Adopted

### Backend

| Area | Library | Where |
|---|---|---|
| Runner HTTP retries | **tenacity** | `RemoteExecutor._request` (`api/app/grader/claude_cli.py`). Retries only on `httpx.ConnectError`: a timed-out or 5xx `POST /run` may still be grading, and a retry would bill it twice. The "retry with the rejection reason" loop in `GraderProvider.grade` is separate. |
| Job queue | **Procrastinate** (Postgres) | `api/app/jobs/{procrastinate_app,tasks,dispatch}.py`. Jobs are deferred in the request's own transaction. The status columns on submissions and split jobs stay the source of truth for the UI. The schema is in Alembic `0013`, so a Procrastinate upgrade needs a new revision (a test checks this). SQLite dev/tests keep the polling loop. |
| Storage | **fsspec** (+ optional **s3fs**: the `s3` extra) | `FsspecStorage` in `api/app/storage/`, chosen by `STORAGE_URL`. Empty means local `STORAGE_DIR`. `./run.sh backup` covers local storage only. |
| PDF + images | **pypdfium2** + **reportlab** + **Pillow** | `api/app/pdf/__init__.py`. pypdfium2 (Apache-2.0/BSD, pdfium) reads, renders, splits and merges; reportlab (BSD) generates the rubric PDF, the marks cover page and the comment margin; Pillow tiles the contact sheets. The original page is placed in the annotated export as a form XObject, so it stays vector/text. Bundled DejaVu Sans (`pdf/fonts/`, free licence) gives Unicode coverage. Replaced PyMuPDF (AGPL-3.0). The dev scripts `make-branding.py` and `make-sample-data.py` still use PyMuPDF via `uv run --with pymupdf`; it is in no lock file or image. |
| Page preprocessing | **Pillow** + **opencv-python-headless** | `api/app/pdf/preprocess.py`, used only on images sent to Claude (`IMAGE_PREPROCESS`, off by default; `IMAGE_MAX_EDGE`). Stored page images are unchanged. |
| Logs | **structlog** | `api/app/logs.py`. Output is key=value, or JSON with `LOG_FORMAT=json`. Job lines carry `job_id`/`submission_id`/`exam_id`. |
| Tracing | **OpenTelemetry SDK** + fastapi/sqlalchemy/httpx instrumentation | `api/app/telemetry.py`. Off unless `OTEL_EXPORTER_OTLP_ENDPOINT` is set; see [how-it-runs.md](how-it-runs.md#telemetry). |
| Readiness | (none) | `GET /ready` checks the DB. `/health` stays liveness-only. |

### Frontend

| Area | Library | Where |
|---|---|---|
| API types + client | **openapi-typescript** + **openapi-fetch** | `web/src/lib/schema.d.ts` is generated from `docs/openapi.json` (`npm run gen:api`; `check:api` in precommit/CI). The typed `client` is in `web/src/lib/api.ts`. |
| Server state / polling | **TanStack Query** | `web/src/lib/queryClient.ts`, `components/QueryProvider.tsx` (`withQuery` per island). Used in Review, ExamSubmissions, Queue, Overview, RubricEditor, Users. |
| Forms | **react-hook-form** + **zod** | RubricEditor and the ImportWizard split editor. The schemas in `web/src/lib/{rubric,split}Schema.ts` mirror the backend rules. |
| Tables | **TanStack Table** | ExamSubmissions (sort + search) and the ExamOverview table. |

### Testing, quality and build

| Area | Tool | Where |
|---|---|---|
| Python deps | **uv** | Workspace `pyproject.toml` (+ `api/`, `claude/`), `uv.lock`. The hashed `requirements.txt` files for the images come from `scripts/export-requirements.sh`. |
| Python lint/types | **ruff**, **mypy** | `ruff.toml`, `[tool.mypy]` in `api/pyproject.toml`. Both run in precommit + CI. |
| Postgres tests | **testcontainers** | `api/tests_pg/conftest.py` (uses `PG_TEST_URL` when set, as in CI). |
| API fuzzing | **schemathesis** | `api/tests/test_schemathesis.py` |
| HTTP mocks | **respx** | Runner client tests in `api/tests/test_runner.py` |
| Web lint/format/check | **ESLint**, **Prettier**, **@astrojs/check** | `web/eslint.config.js`, `.prettierrc.json`; `npm run lint|format:check|check` |
| E2E | **@playwright/test** | `web/e2e/`; needs a running stack. See [development.md](development.md#end-to-end-tests). |
| Supply chain | **pip-audit**, **npm audit** | CI steps. Both fail the build: `npm audit` at high and above, `pip-audit` on any finding except one ignored Pillow CVE (see below). `web/package.json` `overrides` pin `css-select`/`css-what` above Astro's SVG optimiser (svgo), whose pinned copies carry advisories: drop them once svgo updates. |

## Still open

| Item | Why it's open | Priority |
|---|---|---|
| Drop the pip-audit `--ignore-vuln CVE-2026-137940` (`.github/workflows/ci.yml`) | Pillow ImageMath crash with no fixed release yet; we never call ImageMath. Remove the ignore once a fixed Pillow ships. | Low |
| **prometheus-fastapi-instrumentator** | First decide how `/metrics` is exposed through the gateway. | Medium |
| Podman **secrets** / **sops** | Keeps tokens out of `.env` and process listings. | Low |
| `@tanstack/react-virtual` | Only once a course reaches hundreds of papers. | Low |

## Choices we're happy keeping

- **FastAPI, SQLAlchemy 2, Alembic, pydantic-settings, Astro and React** are solid, standard choices. TLS and the WAF are already handled by the Caddy gateway.
- **The `GraderProvider` / `ClaudeExecutor` abstractions** let you swap in another model provider (e.g. implement `_attempt` in `anthropic_api.py` for the Anthropic SDK) without touching callers.
