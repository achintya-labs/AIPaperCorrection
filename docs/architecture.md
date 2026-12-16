# Architecture

## What the system does

TAs verify AI-graded, scanned answer sheets. An admin defines a rubric and imports PDFs. Claude transcribes
each page, works out which questions appear on it, grades every question with feedback, and reports a
confidence for each page and each grade. TAs then approve or edit those grades; their edits are stored
separately so the AI's original output is always kept.

## Components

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

        V1[("storage volume<br/>PDFs, page PNGs")]
        V2[("claude-home volume<br/>Claude login")]
        V3[("dbdata volume")]
        API --- V1
        WRK --- V1
        CLD --- V2
        DB --- V3
    end

    CLD -->|"HTTPS"| ANT["Anthropic API"]
    CLD -.->|"OTLP, optional"| OTEL["Your telemetry collector"]
    DEV["Developer / scripts"] -.->|"compose exec / run, no published port"| API
```

| Service | Image / code | Responsibility | Holds |
|---|---|---|---|
| `caddy` (container `papergrader-gateway`) | `gateway/Dockerfile` (Caddy + Coraza + OWASP CRS), `gateway/Caddyfile` | The **only published port**. WAF first, then Tinyauth `forward_auth` (keeps signed-out people out), then `web`. Serves `<DOMAIN>` (the app), `auth.<DOMAIN>` and `lldap.<DOMAIN>`, and the extra domains | its TLS certificates (`gateway/tls/`) |
| `tinyauth` (`papergrader-sso`) | `ghcr.io/tinyauthapp/tinyauth` | Login portal; checks LDAP (and optionally Google); **answers the API's "who is this cookie?"** (`/api/context/user`). With `EXTRA_DOMAINS` there is one more instance per extra domain (`papergrader-sso-<domain>`), each with its own cookie | its bind password, Google keys |
| `lldap` (`papergrader-directory`) | `lldap/lldap` on Postgres | The user directory and its admin UI: users, passwords, the two role groups | its Postgres password, JWT secret, key seed |
| `papergrader-directory-db-init`, `-bootstrap` | `postgres:16`, `lldap/lldap` | One-shots (profile `setup`) that `./run.sh up` runs with `--rm` before the services above: create the `lldap` role/database; create the read-only account, the two role groups and the built-in admin as an app admin. `-import` (profile `migrate`) runs only on `./run.sh migrate` | |
| `web` | `web/` (Astro 5, Node adapter, React 18 islands) | Pages, sign-in notices, role gate for `/admin`, same-origin proxy `/api/*` → `api` | nothing secret |
| `api` (`papergrader-api`) | `api/` (FastAPI, SQLAlchemy 2, Alembic) | Asks Tinyauth who the visitor is (with their cookie), looks the person up in LDAP for the role, exams/rubrics, import, review, export. Runs migrations on start | DB password, LDAP bind password |
| `worker` | same image as `api` | Claims queued papers, renders pages, calls the grader, validates and stores results; recovers stale jobs | DB password, runner token |
| `claude` | `claude/Dockerfile` (Python + Node + Claude Code CLI) | Runs `claude -p` on request, owns the Claude login | Claude credentials, runner token |
| `db` | `postgres:16` | All state, and the job queue | data |

The `api` and `worker` containers never see Claude credentials: `docker-compose.yml` passes them an explicit
list of variables (`x-app-env`) instead of `env_file`. Both share that one block, so the worker also receives the
LDAP bind password, which it never uses. Splitting the block would tighten this.

## Code map

```
api/app/
  main.py            app, CORS, routers
  permissions.py     role -> permissions table (the one place to change what a role may do); stats.py: mean/std/histogram helpers
  config.py          Settings (env vars)
  db.py, models/     SQLAlchemy engine/session, all tables
  auth/              current_user (identity.py: cookie -> Tinyauth -> email; directory.py: LDAP role), require_admin, require_permission,
                     directory.py (LDAP: person by email, role from groups, listing), sso.py (users-table cache sync)
  export_ldap_users.py  one-off: prints existing users as LLDAP import lines (used by ./run.sh migrate)
  routes/            auth, exams, overview, submissions, imports, grading, review
  pdf/               PyMuPDF helpers under a global lock: page_count, extract_ranges, render_pages
  storage/           Storage protocol + LocalStorage (path-traversal guarded)
  grader/            base (contracts, check_result, retry), claude_cli (providers/executors),
                     fake, anthropic_api (stub), __init__ (registry)
  jobs/              queue.py (claim/process/recover), worker.py (threads, signals)
  claude_runner.py   the runner served by the claude container
api/alembic/         migrations (0001_initial ... 0009_user_ldap_uid)
gateway/             Dockerfile (Caddy + Coraza), Caddyfile (WAF rules, forward_auth), tls/ (certificate, not in git)
web/src/             pages/ (Astro), components/ (React), lib/api.ts, middleware.ts, pages/api/[...path].ts
claude/              Dockerfile, requirements.txt
scripts/             export-openapi.py, precommit.sh, setup-dev.sh, ...
```

## Data model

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

Uniqueness: one submission per `(exam, student)`, one grade per `(submission, question)`, one rubric row per
`(exam, version)`.

## Design decisions

| Decision | Why | Where |
|---|---|---|
| **AI output is immutable**: Claude writes `ai_*`, TAs write `final_*` | Disagreements stay measurable; a bad edit never destroys the original | `models`, `routes/review.py` |
| **Rubrics are versioned**, never edited in place | A grade stays traceable to the exact rubric used; regrading is explicit | `routes/exams.py` |
| **Several TAs per paper** via `submission_tas`; grade rows are shared | Double-marking without duplicating grades | `models`, `routes/submissions.py` |
| **Optimistic lock on grades** (`version`) | Two TAs can't silently overwrite each other; loser gets a 409 with the current value | `routes/review.py` |
| **Postgres is the queue** (`status='queued'` + `SKIP LOCKED`) | No extra service; fine for classroom volumes. Crash recovery: a restarted worker requeues its own jobs at once (`claimed_by`), anyone else's after a timeout (`claimed_at`) | `jobs/queue.py`, `jobs/worker.py` |
| **LDAP decides, the `users` table is a cache** | Tinyauth says who the visitor is (the API forwards their cookie to it, `auth/identity.py`); the API reads the person's groups from LDAP (`auth/directory.py`), creates/updates the cache row matched by uid or case-insensitive email (`auth/sso.py`) and deactivates it when they leave the groups. Grades and assignments point at the row, so history survives offboarding | `auth/` |
| **People are never deleted by the app**: leaving the LDAP groups deactivates the cache row | Assignments, grades and review history stay attached to it | `auth/sso.py` |
| **`GraderProvider` template method** | A new backend implements one method (`_attempt`); validation, retry-with-feedback and persistence are shared | `grader/base.py` |
| **`ClaudeExecutor` protocol** (`LocalExecutor` / `RemoteExecutor`) | Same provider runs the CLI in-process (dev) or in the dedicated container (default) | `grader/claude_cli.py` |
| **The runner owns the CLI flags** | A leaked runner token can't be used to give Claude shell access; flags are fixed (`build_command`): read-only `Read` tool, confined to the temp dir, no prompts, no session saved | `grader/claude_cli.py`, `claude_runner.py` |
| **Prompt-injection stance** | Student text is treated as data; the prompt says so and asks for lowered confidence if a paper tries to instruct the grader | `grader/claude_cli.py: PROMPT` |
| **Browser → Astro → API proxy** | Same-origin cookie (no CORS), API not public, one TLS endpoint | `web/src/pages/api/[...path].ts` |
| **Deleting is explicit and guarded**: papers and exams can be deleted by admins; anything holding TA-reviewed work needs `force`, a paper being graded can never be deleted, and rows are locked (`FOR UPDATE`) between the check and the delete so a worker can't claim one in between | Prevents a worker writing results for a paper that no longer exists, and accidental loss of review work. Files are removed after the commit, best effort | `deletion.py`, `routes/submissions.py`, `routes/exams.py` |
| **Roles map to permissions in one table** (`api/app/permissions.py`); per-exam tabs are `tab.*` permissions, enforced on the API (`require_permission`) and mirrored in the UI from `permissions` on `/auth/me` (`web/src/lib/access.ts`) | A new role is one entry; opening a tab to it opens the endpoints behind it and nothing else. TAs get a read-only view: the Exams page, and inside an assigned exam the Papers, Rubric and Overview tabs (no grading, assignment, edits, deletion, or imports; those are `papers.manage` and `rubric.edit`; TAs may download PDFs of their own papers, `papers.download`). An exam can be locked per exam (`exams.ta_locked`): its papers then leave a TA's queue and the grade-writing endpoints (`review.py`, `_require_unlocked`) refuse TAs, while viewing and downloads keep working. User management and grader status stay `require_admin` | `permissions.py`, `auth/__init__.py`, `routes/*` |
| **Overview statistics are computed on the server**, over the whole exam, with the same bins for plots and CSV | One implementation of "graded" (Claude's marks) vs "reviewed" (final marks of completed papers), so the page and the export always agree | `routes/overview.py`, `stats.py` |
| **A TA only sees exams they are assigned to**: `GET /exams` and the rubric are filtered on the server, not just hidden in the UI | Exam names and model answers are not exposed to TAs who don't grade them; the exam selector follows assignments automatically | `routes/exams.py: visible_exams` |
| **Table search is client-side** (`web/src/lib/search.ts`): all terms must match, case- and accent-insensitive | Lists are classroom-sized and already loaded; it is instant and needs no API. Revisit with server-side search/pagination if a list reaches thousands of rows | `web/src/components/SearchBox.tsx` |
| **The cross-site check is our own and configured at runtime** (`ALLOWED_HOSTS`), not Astro's build-time one | A published Docker image can't know the deployer's hostname at build time; this makes one image work everywhere. The rule is the same as Astro's, with a host allow-list added, and is unit tested | `web/src/lib/csrf.ts`, `web/src/middleware.ts` |
| **404 instead of 403** for papers you can't see | Doesn't reveal which ids exist | `routes/submissions.py` |
| **Auto-split reads contact sheets, not pages** | One model round-trip per page made a 158-page PDF take minutes and overflow the context. The top of ~6 pages per image, all in one message with no tools, takes about half a minute; very long PDFs go in overlapping chunks | `pdf/__init__.py: contact_sheets`, `grader/claude_cli.py: propose_split`, `grader/base.py: merge_chunk_splits` |
| **One global lock around PyMuPDF** | PyMuPDF is not thread-safe; worker threads and API threadpool both use it | `pdf/__init__.py` |
| **`Storage` protocol** | Local disk now; S3-style backend later without touching callers | `storage/__init__.py` |
| **Confidence is a triage signal** | It is the model's self-estimate, not calibrated; the queue sorts by it, nothing is auto-approved | `web/src/components/Queue.tsx` |

## Trust boundaries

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

- Only the front door is published on the network: the **gateway** (HTTPS `:5904`). `web`, `api`, `db`, `lldap`, `tinyauth` and `claude` publish no host port (CI checks that exactly one port is published).
- **Identity is asked of Tinyauth, not read from the request.** The API forwards the visitor's own `Cookie` header to Tinyauth (`GET /api/context/user`) and believes only
  its answer, cached for a few seconds per cookie. A forged cookie is "not signed in"; a `Remote-Email` header (or any other) is ignored. Earlier versions trusted headers the gateway added,
  which was safe only because nothing but the gateway could reach `web`; any other container on the private network could have posed as an admin. Now it can't. The gateway's `forward_auth` still
  keeps signed-out people from reaching the app at all, and the API's own check is the one that decides who is calling.
- **People can't edit their own identity.** LLDAP lets every user change their own email and display name, but the app keys on the email, so
  `lldap.<DOMAIN>` is closed to everyone except the user ids in `LLDAP_ADMIN_USERS` (checked by the gateway against Tinyauth's `Remote-User` after `forward_auth`; this is the one place the gateway still passes an identity header, to LLDAP's own UI).
  LDAP itself is not published, so the UI is the only write path.
- **Authorisation is LDAP groups**, re-read every request (cached ~30 s): admins, TAs, or "not enrolled". The app stores no password and has no password login; it only relays a person's own password change to LLDAP (`POST /auth/password`: it binds as that person with the current password, then sends the LDAP password-modify request), unless `PASSWORD_CHANGE_ENABLED=false`.
- **WAF:** the OWASP Core Rule Set runs before authentication. Exclusions live in `gateway/Caddyfile` and are narrow: the allowed HTTP methods now include PUT, PATCH and DELETE (the app needs them), the two
  upload routes skip body buffering, and only the free-text JSON fields (rubric text, grade feedback) skip the injection rules; everything else, including
  URLs, headers, cookies and names, is inspected in full (`scripts/waf-probe.py` checks both directions).
- Student work is sent to Anthropic (via Claude) for grading. Telemetry, if enabled, exports usage metrics
  but not prompt text.
- Untrusted input surfaces: uploaded PDFs/CSV (validated, size-limited, never used as file paths), page
  content (treated as data), runner requests (authenticated, validated file names/model).
