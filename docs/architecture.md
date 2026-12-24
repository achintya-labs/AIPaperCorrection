# Architecture

This document explains how Paper Grader is put together: which services run in production, where the code lives, how the database is shaped, why key design choices were made, and where the security boundaries sit.

## What the system does

Paper Grader helps teaching assistants (TAs) verify AI-graded, scanned answer sheets. An admin begins by defining a grading rubric and importing student PDFs. In the background, Claude transcribes each page, figures out which questions appear on it, grades every question with feedback, and reports a confidence score for both the page and each grade.

TAs then review the results in the browser, approving scores they agree with or editing the ones that need adjustment. Because human edits are stored separately from Claude's output, the AI's original grading is always preserved for comparison and auditing.

## Components

The entire stack runs as a single Compose project on one host. Only the gateway (`caddy`) listens on a host port; everything else communicates over an internal container network and shares state through Postgres and a local storage folder.

```mermaid
flowchart LR
    U["Browser<br/>TA or admin"] -->|"HTTPS :5904"| GW

    subgraph stack["Compose project: one host"]
        subgraph gwsub["Gateway"]
            GW["caddy<br/>Coraza WAF + OWASP CRS<br/>the only published port"]
            TA["tinyauth<br/>login; says who a cookie is"]
            LD["lldap<br/>users and groups"]
            GW -->|"forward_auth"| TA
            TA -->|"LDAP bind"| LD
        end
        WEB["web<br/>Astro server + React islands<br/>proxies /api/*"]
        API["api<br/>FastAPI"]
        WRK["worker<br/>same image as api<br/>python -m app.jobs.worker"]
        CLD["claude<br/>runner + Claude Code CLI<br/>port 9000, internal only"]
        DB[("db<br/>Postgres 16<br/>databases: grader, lldap")]

        GW -->|"HTTP"| WEB
        API -->|"GET /api/context/user<br/>with the visitor's cookie"| TA
        API -->|"read-only LDAP:<br/>role from groups"| LD
        LD --> DB
        WEB -->|"/api/* proxied"| API
        API --> DB
        WRK --> DB
        WRK -->|"HTTP + bearer token<br/>pages and prompt"| CLD
        API -->|"status check<br/>bearer token"| CLD

        V1[("data/storage folder<br/>PDFs, page PNGs")]
        V3[("data/db folder<br/>Postgres")]
        API --- V1
        WRK --- V1
        DB --- V3
    end

    CLD -->|"HTTPS"| ANT["Anthropic API"]
    CLD -.->|"OTLP, optional"| OTEL["Your telemetry collector"]
    DEV["Developer / scripts"] -.->|"compose exec / run, no published port"| API
```

Each service has a clear, narrow job and holds only the secrets it needs to do it:

| Service | Image / code | Responsibility | Secrets / state held |
|---|---|---|---|
| `caddy` (container `papergrader-gateway`) | `gateway/Dockerfile` (Caddy + Coraza + OWASP CRS), `gateway/Caddyfile` | The **only published port**. Runs the WAF first, then Tinyauth `forward_auth` (keeping signed-out visitors out), then proxies to `web`. Serves `<PRIMARY_DOMAIN>` (the app), `auth.<PRIMARY_DOMAIN>`, `lldap.<PRIMARY_DOMAIN>`, and any extra domains | Its TLS certificates (`gateway/tls/`) |
| `tinyauth` (`papergrader-sso`) | `ghcr.io/tinyauthapp/tinyauth` | Login portal that checks LDAP (and optionally Google) and **answers the API's "who is this cookie?"** (`/api/context/user`). When `ADDITIONAL_DOMAINS` is set, there is one extra instance per separate (non-alias) domain (`papergrader-sso-<domain>`), each with its own cookie | Its bind password and Google keys |
| `lldap` (`papergrader-directory`) | `lldap/lldap` on Postgres | The user directory and its admin UI: manages users, passwords, and the two role groups | Its Postgres password, JWT secret, and key seed |
| `papergrader-directory-db-init`, `-bootstrap` | `postgres:16`, `lldap/lldap` | One-shot setup containers (profile `setup`) that `./run.sh up` runs with `--rm` before starting the main services: they create the `lldap` role/database, the read-only LDAP account, the two role groups, and the built-in admin as an app admin. `-import` (profile `migrate`) runs only on `./run.sh migrate-passwords` | — |
| `web` | `web/` (Astro 7, Node adapter, React 18 islands) | Serves pages, sign-in notices, the role gate for `/admin`, and the same-origin proxy from `/api/*` to `api` | Nothing secret |
| `api` (`papergrader-api`) | `api/` (FastAPI, SQLAlchemy 2, Alembic) | Verifies the visitor with Tinyauth using their cookie, looks up their role in LDAP, and handles exams, rubrics, imports, review, and exports. Runs database migrations on startup | DB password and LDAP bind password |
| `worker` | Same image as `api` | A Procrastinate worker: runs the grading, re-evaluation and split jobs (renders pages, calls the grader, validates and stores results) and, every minute, requeues orphaned rows and re-defers jobs that were lost | DB password and runner token |
| `claude` | `claude/Dockerfile` (Python + Node + Claude Code CLI) | Runs `claude -p` on request and owns the Claude login | Claude credentials and runner token |
| `db` | `postgres:16` | Stores all application state, the directory database, and the job queue | Data (`data/db`) |

**Secret isolation note:** Neither `api` nor `worker` ever sees Claude credentials. In `docker-compose.yml`, both containers receive an explicit list of environment variables instead of loading the entire `env_file`: a shared block (`x-base-env`) plus an api-only block (`x-api-env`) holding the Tinyauth and LDAP settings, so the worker never receives the LDAP bind password.

## Code map

If you are looking for where a piece of behavior lives, the repository is laid out like this:

```text
api/app/
  main.py            app, CORS, routers
  permissions.py     role -> permissions table (the one place to change what a role may do); stats.py: mean/std/histogram helpers
  config.py          Settings (env vars)
  db.py, models/     SQLAlchemy engine/session, all tables
  auth/              current_user (identity.py: cookie -> Tinyauth -> email; directory.py: LDAP role), require_admin, require_permission,
                     directory.py (LDAP: person by email, role from groups, listing), sso.py (users-table cache sync)
  export_ldap_users.py  one-off: prints existing users as LLDAP import lines (used by ./run.sh migrate-passwords)
  routes/            auth, exams, overview, submissions, imports, grading, review
  pdf/               pypdfium2 (read, render, split, merge) + reportlab (rubric, cover, comment margin) + Pillow (contact sheets) under a global lock
  storage/           Storage protocol + LocalStorage (path-traversal guarded)
  grader/            base (contracts, check_result, retry), claude_cli (providers/executors),
                     fake, anthropic_api (stub), __init__ (registry)
  jobs/              queue.py (claim/process/recover), tasks.py (Procrastinate tasks), dispatch.py (defer + reconcile), procrastinate_app.py, worker.py
  claude_runner.py   the runner served by the claude container
api/alembic/         migrations (0001_initial ... 0009_user_ldap_uid)
gateway/             Dockerfile (Caddy + Coraza), Caddyfile (WAF rules, forward_auth), tls/ (certificate, not in git)
web/src/             pages/ (Astro), components/ (React), lib/api.ts, middleware.ts, pages/api/[...path].ts
claude/              Dockerfile, requirements.txt
scripts/             export-openapi.py, precommit.sh, setup-dev.sh, ...
```

## Data model

The database is organized around exams and their versioned rubrics. Each student gets one submission per exam, which holds the rendered page images, the shared grade rows (one per question), and an audit trail of every grading attempt. User records mirror the LDAP directory so historical reviews and assignments stay intact even if someone leaves the course.

```mermaid
erDiagram
    USERS {
        int id PK
        string email UK
        string name
        enum role "admin or ta"
        bool active
        string ldap_uid UK "the directory entry this cache row mirrors"
    }
    EXAMS {
        int id PK
        string name
        string model_override "nullable"
    }
    RUBRICS {
        int id PK
        int exam_id FK
        int version "unique per exam"
    }
    QUESTIONS {
        int id PK
        int rubric_id FK
        string number
        text text
        float max_points
        text expected_answer
        json criteria "description and points"
    }
    STUDENTS {
        int id PK
        string external_id UK
        string name
    }
    SUBMISSIONS {
        int id PK
        int exam_id FK
        int student_id FK
        int rubric_id FK "nullable, set when graded"
        string pdf_path
        enum status
        float overall_confidence
        text error
        datetime claimed_at
        string claimed_by "worker that took the job"
    }
    SUBMISSION_TAS {
        int submission_id PK
        int user_id PK
    }
    PAGES {
        int id PK
        int submission_id FK
        int index
        string image_path
        text transcription
        json question_numbers
        float confidence
    }
    GRADES {
        int id PK
        int submission_id FK
        int question_id FK
        float ai_score
        text ai_feedback
        text ai_note "for the TA only, never exported"
        float ai_confidence
        float final_score "TA, nullable"
        text final_feedback "TA, nullable"
        enum status "pending reviewed overridden"
        int reviewed_by FK
        int version "optimistic lock"
    }
    GRADING_RUNS {
        int id PK
        int submission_id FK
        string provider
        string model
        text raw_output
        text error
    }

    EXAMS ||--o{ RUBRICS : "versions"
    RUBRICS ||--o{ QUESTIONS : "has"
    EXAMS ||--o{ SUBMISSIONS : "receives"
    STUDENTS ||--o{ SUBMISSIONS : "submits"
    RUBRICS |o--o{ SUBMISSIONS : "graded against"
    SUBMISSIONS ||--o{ SUBMISSION_TAS : "assigned to"
    USERS ||--o{ SUBMISSION_TAS : "reviews"
    SUBMISSIONS ||--o{ PAGES : "has"
    SUBMISSIONS ||--o{ GRADES : "has"
    QUESTIONS ||--o{ GRADES : "scored by"
    USERS |o--o{ GRADES : "reviewed_by"
    SUBMISSIONS ||--o{ GRADING_RUNS : "audit trail"
```

Three uniqueness constraints enforce the core invariants:
- One submission per `(exam, student)`
- One grade per `(submission, question)`
- One rubric row per `(exam, version)`

## Design decisions

Several architectural choices shape how the system behaves day to day. They are grouped below by area, along with the reasoning behind each one and the files where it lives.

### Grading and data integrity

- **AI output is immutable** (`models`, `routes/review.py`). Claude writes to the `ai_*` columns, while TAs write to `final_*`. Keeping them separate means disagreements remain measurable and a bad edit never destroys the AI's original work.
- **Rubrics are versioned, never edited in place** (`routes/exams.py`). Every grade stays traceable to the exact rubric version that produced it, and regrading against a newer version is always an explicit action.
- **Several TAs can share a paper** (`models`, `routes/submissions.py`). Assignments live in `submission_tas` and point to shared grade rows, supporting double-marking without duplicating grades.
- **Optimistic locking on grades** (`routes/review.py`). Each grade carries a `version` integer so two TAs cannot silently overwrite each other's work; the losing write receives a `409` containing the current grade.
- **Explicit, guarded deletion** (`deletion.py`, `routes/submissions.py`, `routes/exams.py`). Admins can delete papers and exams, but anything containing TA-reviewed work requires `force`, and a paper currently being graded can never be deleted. Rows are locked with `FOR UPDATE` between the safety check and the delete so a worker cannot claim a paper mid-deletion. Files on disk are removed best-effort after the database commit.
- **Confidence is a triage signal, not an auto-grader** (`web/src/components/Queue.tsx`). The confidence score is the model's self-estimate and is not calibrated, so the review queue uses it for sorting rather than auto-approving any grades.
- **Prompt-injection stance** (`grader/claude_cli.py: PROMPT`). Student handwriting and text are treated strictly as untrusted data. The grading prompt explicitly states this and instructs Claude to lower its confidence if an answer sheet attempts to instruct the grader.

### Grader and background jobs

- **Procrastinate dispatches, the domain rows stay the truth** (`jobs/procrastinate_app.py`, `dispatch.py`, `tasks.py`, `worker.py`). Postgres is still the only moving part (no broker): [Procrastinate](https://procrastinate.readthedocs.io) keeps its job table in the same database (migration `0013`). The status columns the UI reads (`Submission.status`, `SplitJob.status`, `Grade.regrade_status`, `claimed_by`/`claimed_at`) are unchanged: a Procrastinate job only says "look at this row". Where a route sets a row to `queued` it also defers a job (`enqueue_grading` / `enqueue_regrades` / `enqueue_splits`), **on the request's own database connection**, so the row and its job commit or roll back together. Each task (`grade_submission(submission_id)`, `regrade_questions(submission_id)`, `split_pdf(job_id)`) first claims its row with a conditional `UPDATE` (queued → grading), so a duplicate, deleted or already-finished row means nothing happens. A queueing lock (`grade:<id>` ...) keeps at most one *waiting* job per row; one `regrade_questions` job takes every queued question of a paper, as before. The worker runs `WORKER_CONCURRENCY` jobs at once (sync tasks in threads).
- **Recovery has three layers** (`worker.py: maintenance`, every 60 s, beside the job slots). (1) A restarted worker requeues the rows it had claimed (`recover_own`, matched by `claimed_by`) and defers jobs for them at once. (2) Rows older than `GRADER_TIMEOUT_SECONDS × GRADER_MAX_ATTEMPTS + 120 s` that anyone claimed are requeued (`recover_stale`). (3) Procrastinate's own heartbeat (10 s; a worker silent for 30 s is dead): its `doing` jobs are retried, and `reconcile` defers a job for every row that is `queued` but has no waiting job (a lost job, a requeued row, rows from before Procrastinate).
- **Quota pause:** while the plan's usage limit is exhausted (`provider.blocked_until()`), a task claims nothing and reschedules *itself* for the moment the limit lifts (`QuotaRetry`); the row stays `queued`. Only that is retried; any other exception ends the Procrastinate job (visible in `procrastinate_jobs`), because the domain code marks papers `failed` itself.
- **SQLite has no Procrastinate:** tests and local development (`DATABASE_URL=sqlite:...`) keep the old polling loop (`worker.run_once`, `queue.claim_next*`); the routes defer nothing there. Production is Postgres.
- **`GraderProvider` template method** (`grader/base.py`). Adding a new grading backend only requires implementing one method (`_attempt`); validation, retry-with-feedback, and persistence are shared across providers.
- **`ClaudeExecutor` protocol** (`grader/claude_cli.py`). `LocalExecutor` and `RemoteExecutor` let the same provider run the Claude Code CLI either in-process during development or inside the dedicated `claude` container (the default).
- **The runner owns the CLI flags** (`grader/claude_cli.py`, `claude_runner.py`). Even if a runner token were leaked, a caller could not grant Claude shell access. The flags are fixed inside `build_command`: read-only `Read` tool, confined to the temporary directory, no interactive prompts, and no saved session.
- **Auto-split reads contact sheets instead of individual pages** (`pdf/__init__.py: contact_sheets`, `grader/claude_cli.py: propose_split`, `grader/base.py: merge_chunk_splits`). Sending one model round-trip per page caused a 158-page PDF to take minutes and overflow the context window. Packing the top of roughly six pages per image into a single tool-free message finishes in about half a minute; very long PDFs are processed in overlapping chunks.
- **One global lock around the PDF libraries** (`pdf/__init__.py`). pdfium (and reportlab's global font/state) is not thread-safe, and both worker threads and the API threadpool invoke it, so all calls go through a single lock.
- **`Storage` protocol** (`storage/__init__.py`). Abstracting file storage keeps local disk simple today while allowing an S3-style backend later without changing callers.

### Authentication, access control, and roles

- **LDAP decides; the `users` table is a cache** (`auth/`). Tinyauth identifies the visitor (the API forwards their cookie to it in `auth/identity.py`), and the API reads the person's groups from LDAP (`auth/directory.py`). It creates or updates the cache row matched by UID or case-insensitive email (`auth/sso.py`), and deactivates it if they leave the groups.
- **People are never deleted by the app** (`auth/sso.py`). Leaving the LDAP groups only deactivates the cache row, so assignments, grades, and review history remain attached to it.
- **One table maps roles to permissions** (`permissions.py`, `auth/__init__.py`, `routes/*`). Per-exam tabs correspond to `tab.*` permissions enforced on the API via `require_permission` and mirrored in the UI from the `permissions` list returned by `/auth/me` (`web/src/lib/access.ts`). Adding a new role is a single entry, and opening a tab to it opens only the endpoints behind that tab:
  - TAs get a read-only view: the Exams page, and inside an assigned exam the Papers, Rubric, and Overview tabs. They cannot grade, assign, edit, delete, or import (those require `papers.manage` and `rubric.edit`), though they may download PDFs of their own papers (`papers.download`).
  - Exams can be locked per exam via `exams.ta_locked`. Locked papers leave a TA's queue and grade-writing endpoints (`review.py`, `_require_unlocked`) refuse TAs, while viewing and downloads continue to work.
  - User management and grader status remain restricted to `require_admin`.
- **TAs only see exams they are assigned to** (`routes/exams.py: visible_exams`). `GET /exams` and the rubric endpoints are filtered on the server rather than just hidden in the UI, so exam names and model answers are never exposed to TAs who do not grade them, and the exam selector updates automatically with assignments.
- **Return `404` instead of `403` for hidden papers** (`routes/submissions.py`). Returning `404` avoids revealing which submission IDs exist.

### Web proxy, CSRF, and overview statistics

- **Browser → Astro → API proxy** (`web/src/pages/api/[...path].ts`). Proxying `/api/*` through Astro keeps the session cookie same-origin (no CORS needed), keeps the API off the public internet, and leaves a single TLS endpoint.
- **Runtime cross-site check** (`web/src/lib/csrf.ts`, `web/src/middleware.ts`). Because a published Docker image cannot know the deployer's hostname at build time, the app uses its own unit-tested CSRF check configured via `ALLOWED_HOSTS` rather than Astro's build-time check. It follows the same rule as Astro with an added host allow-list, so one image works everywhere.
- **Server-side overview statistics** (`routes/overview.py`, `stats.py`). Statistics are calculated on the server across the whole exam using the same histogram bins for both the plots and the CSV export. Having one implementation of "graded" (Claude's marks) versus "reviewed" (final marks of completed papers) ensures the page and the export always match.
- **Client-side table search** (`web/src/lib/search.ts`, `web/src/components/SearchBox.tsx`). Searches require all terms to match and are case- and accent-insensitive. For classroom-sized lists that are already loaded in memory, this is instant and avoids extra API calls; revisit with server-side search and pagination if a list ever grows to thousands of rows.

## Trust boundaries

Understanding who can talk to what—and which containers can read which secrets—makes it easier to reason about the security model.

```mermaid
flowchart TB
    subgraph pub["Reachable by users"]
        X["gateway :5904 (HTTPS)"]
    end
    subgraph priv["Private network"]
        W["web"]
        T["tinyauth + lldap"]
        A["api"]
        K["worker"]
        C["claude"]
        D[("db")]
    end
    subgraph secrets["Secrets and who sees them"]
        S1["LDAP bind password -> api, worker (shared env block), tinyauth"]
        S2["DB_PASSWORD -> api, worker, db"]
        S3["CLAUDE_RUNNER_TOKEN -> api, worker, claude"]
        S4["Claude login / API key / OAuth token -> claude only"]
    end
    X -->|"WAF, then forward_auth"| T
    X --> W
    W --> A
    A -->|"read-only LDAP"| T
    A --> D
    K --> D
    K --> C
    A --> C
```

- **Single exposed port.** Only the **gateway** (HTTPS `:5904`) is published on the network. `web`, `api`, `db`, `lldap`, `tinyauth`, and `claude` publish no host ports, and CI verifies that exactly one port is published.
- **Identity is verified with Tinyauth, never read from request headers.** The API forwards the visitor's own `Cookie` header to Tinyauth (`GET /api/context/user`) and trusts only Tinyauth's response, cached for a few seconds per cookie. A forged cookie is treated as "not signed in," and any `Remote-Email` (or similar) header is ignored. Earlier versions trusted headers injected by the gateway, which was safe only while nothing else could reach `web`—any other container on the private network could have posed as an admin. Today the gateway's `forward_auth` still blocks signed-out visitors from reaching the app, while the API's own check decides who is actually calling.
- **Users cannot edit their own identity.** LLDAP allows every user to modify their own email and display name, but the app keys on the email. To prevent self-impersonation, `lldap.<PRIMARY_DOMAIN>` is closed to everyone except the user IDs listed in `LLDAP_ADMIN_USERS` (checked by the gateway against Tinyauth's `Remote-User` after `forward_auth`—the one place the gateway still passes an identity header, to LLDAP's own UI). LDAP itself is not published, so the UI is the only write path.
- **Authorisation comes from LDAP groups.** Group membership is re-read on every request (cached ~30 s) and resolves to admin, TA, or "not enrolled." The app stores no passwords and has no password login; it only relays a user's own password change to LLDAP (`POST /auth/password`: it binds as that person with their current password and sends the LDAP password-modify request), unless `PASSWORD_CHANGE_ENABLED=false`.
- **Web Application Firewall (WAF).** The OWASP Core Rule Set runs in front of authentication. Exclusions in `gateway/Caddyfile` are kept narrow: allowed HTTP methods include `PUT`, `PATCH`, and `DELETE` (which the app requires), the two upload routes skip body buffering, and only free-text JSON fields (rubric text, grade feedback) skip the injection rules. Everything else—including URLs, headers, cookies, and names—is inspected in full, and `scripts/waf-probe.py` checks both directions.
- **External data and telemetry.** Student work is sent to Anthropic (via Claude) for grading. If telemetry is enabled, it exports usage metrics only—never prompt text.
- **Untrusted input surfaces.** Uploaded PDFs and CSVs are validated, size-limited, and never used as file paths. Page content is treated strictly as data during grading. Runner requests are authenticated and validate both file names and the requested model.
