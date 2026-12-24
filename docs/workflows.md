# Workflows and flowcharts

This guide walks through how Paper Grader works under the hood—from the moment an admin sets up an exam to how grades are exported, how logins are checked, and what happens if a container restarts mid-job.

All diagrams use [Mermaid](https://mermaid.js.org/), so they render natively on GitHub, GitLab, and in VS Code. Each section names the source files behind the flow so you can cross-check the diagram against the code whenever you need exact details.

1. [End-to-end lifecycle](#1-end-to-end-lifecycle)
2. [Submission states](#2-submission-states)
3. [Import decision flow](#3-import-decision-flow)
4. [Grading pipeline](#4-grading-pipeline)
5. [Review and edit conflicts](#5-review-and-edit-conflicts)
6. [Request path and authentication](#6-request-path-and-authentication)
7. [Claude login and readiness](#7-claude-login-and-readiness)
8. [Restarts and recovery](#8-restarts-and-recovery)
9. [Signing in with the gateway](#9-signing-in-with-the-gateway)
10. [People and roles](#10-people-and-roles)
11. [Moving users from an older install (manual)](#11-moving-users-from-an-older-install-manual)

---

## 1. End-to-end lifecycle

This high-level map shows who does what from a fresh install to a finished gradebook. In short: admins set up the exam and rubric, import scanned answer sheets, and kick off grading; the worker asks Claude for a first-pass grade on every question; TAs verify each answer against the scanned page image; and admins export the final results.

```mermaid
flowchart TD
    subgraph setup["Admin: one-time setup"]
        A1["Start the stack"] --> A2["Sign Claude in once<br/>./run.sh claude-token, token into .env"]
        A2 --> A3["Add TAs in LLDAP<br/>group papergrader_tas"]
        A3 --> A4["Create exam"]
        A4 --> A5["Write rubric<br/>questions, max points, criteria"]
    end

    subgraph imp["Admin: import papers"]
        B1["Upload PDFs + optional CSV"] --> B2["Preview<br/>dry_run=true"]
        B2 --> B3{"Preview OK?"}
        B3 -- "no: fix files or CSV" --> B1
        B3 -- yes --> B4["Import<br/>dry_run=false"]
    end

    subgraph auto["Automatic grading"]
        C1["Paper is queued"] --> C2["Worker renders pages"]
        C2 --> C3["Claude transcribes, finds questions per page,<br/>grades each question, reports confidence"]
        C3 --> C4{"Valid result?"}
        C4 -- yes --> C5["ready_for_review"]
        C4 -- no --> C6["failed + error message"]
    end

    subgraph rev["TA: verification"]
        D1["My queue<br/>least confident first"] --> D2["Open paper"]
        D2 --> D3["Check each question<br/>against the page image"]
        D3 --> D4{"Grade correct?"}
        D4 -- yes --> D5["Approve AI grade"]
        D4 -- no --> D6["Edit score and feedback"]
        D5 --> D7{"All questions checked?"}
        D6 --> D7
        D7 -- no --> D3
        D7 -- yes --> D8["Complete review"]
    end

    A5 --> B1
    B4 --> C1
    C5 --> D1
    C6 --> E1["Admin: Grade all,<br/>or fix the cause first"]
    E1 --> C1
    D8 --> F1["Admin: export CSV"]
```

**What to know before you run it:**
- **Grading starts explicitly, not just by importing.** Imported papers always stay in `uploaded` until an admin queues them from the exam's Papers tab—either *Grade* on a single paper, *Grade selected* on a ticked set (`POST /submissions/bulk/grade`), or *Grade all* (`POST /exams/{id}/queue`). A rubric must exist before any paper can be queued.
- **TAs review the riskiest papers first.** Their queue is ordered least-confident first so uncertain AI judgments get human attention early.
- **Bulk TA assignment works alongside grading.** On the Papers tab, an admin can assign selected papers in one step via `PUT /submissions/bulk/assignment`—adding, setting, or removing TAs, or using `round_robin`, which deals the selected papers out in turn (by id) across the chosen TAs on top of whoever is already assigned.
- **Regrading is always available later.** If a rubric changes or an error is fixed, an admin can send any finished or failed paper back into the queue (see [Submission states](#2-submission-states)).

---

## 2. Submission states

Every paper moves through a small set of statuses stored in `Submission.status` (`api/app/models/__init__.py`). The status columns are the single source of truth for the UI: **a submission in `queued` *is* a pending job**. Procrastinate (job table in the same Postgres) only dispatches: the route that sets `queued` also defers a job for that row in the same transaction, and a worker task claims the row. If a job is ever missing, the worker re-defers one for every `queued` row, so the paper's state and its work can't drift apart.

```mermaid
stateDiagram-v2
    direction LR
    [*] --> uploaded: import

    uploaded --> queued: grade (one, selected, or all)
    queued --> grading: worker claims
    grading --> ready_for_review: saved
    grading --> failed: error
    grading --> queued: worker restart or stale
    failed --> queued: queue or regrade

    ready_for_review --> reviewed: complete
    reviewed --> reviewed: complete again
    ready_for_review --> queued: regrade
    reviewed --> queued: regrade
```

Here is what triggers each transition and what guards it:

| Transition | Where | Condition |
|---|---|---|
| import → `uploaded` | `routes/imports.py` | Always; grading is never started by an import |
| `uploaded`/`failed`/finished → `queued` | `routes/grading.py` | Admin action; needs a rubric. Bulk and regrade skip papers already queued/grading, and TA-reviewed ones without `force` |
| `queued` → `grading` | `jobs/tasks.py: grade_submission` → `queue.claim_submission` | The Procrastinate job for this paper claims it with a conditional `UPDATE` (nothing happens if it is no longer `queued`); sets `claimed_at`/`claimed_by`. Waits instead (row stays `queued`) while Claude's usage limit is exhausted |
| `grading` → `queued` (worker restarted) | `jobs/queue.py: recover_own` | At worker start-up: jobs this worker (`claimed_by` = its container hostname or `WORKER_ID`) had claimed. Immediate |
| `grading` → `queued` (stale) | `jobs/queue.py: recover_stale` | Anyone's job with `claimed_at` older than `GRADER_TIMEOUT_SECONDS × GRADER_MAX_ATTEMPTS + 120 s`; checked every minute |
| `grading` → `failed` | `jobs/queue.py: _fail` | any exception; message stored in `submission.error` and a `GradingRun` row |
| → `reviewed` | `routes/review.py: complete_review` | at least one grade and none `pending`, otherwise 409 |
| regrade | `routes/grading.py: regrade` | 409 if `queued`/`grading`; 409 if any grade is `reviewed`/`overridden` unless `force=true` |

**Grades have their own mini-lifecycle.** Inside a submission, each question's grade starts as `pending` (Claude's suggestion, not yet checked by a human). When a TA saves it, it becomes:
- `reviewed` if the TA kept values identical to Claude's, or
- `overridden` if the TA changed the score or feedback.

TAs can only edit grades while the parent submission is `ready_for_review` or `reviewed`. Once no grade is `pending`, completing the review marks the paper `reviewed`.

---

## 3. Import decision flow

Importing is a two-step safety net handled by `POST /exams/{exam_id}/imports` (`api/app/routes/imports.py`): you always **preview** with `dry_run=true` first so you can spot bad page ranges, duplicate student IDs, or unknown TA emails before anything touches disk or the database. Sending the exact same request with `dry_run=false` commits the batch.

The endpoint supports two upload layouts:
- **Combined PDF** (when any CSV row includes `first_page`/`last_page`): you upload exactly one PDF, and the server slices it into one submission per CSV row.
- **One PDF per student** (no page ranges in the CSV): each file's name without `.pdf` becomes the `student_id`.

```mermaid
flowchart TD
    S["Request: files, optional mapping_csv,<br/>assign, reviewers_per_paper, dry_run"] --> X{"Exam exists?"}
    X -- no --> E404["404"]
    X -- yes --> P["Parse CSV if given<br/>student_id required"]
    P --> PV{"CSV valid?<br/>no duplicate ids,<br/>first_page and last_page together,<br/>integers"}
    PV -- no --> E422["422"]
    PV -- yes --> M{"Any CSV row has<br/>first_page / last_page?"}

    M -- "yes: combined PDF" --> M1{"Exactly one PDF?"}
    M1 -- no --> E422
    M1 -- yes --> M2["Cut the PDF into one part per row<br/>pages are 1-based, inclusive"]
    M2 --> M3{"Ranges in bounds,<br/>no overlaps?"}
    M3 -- no --> E422
    M3 -- yes --> I

    M -- "no: one PDF per student" --> F1["Student id = file name without .pdf"]
    F1 --> F2{"Id empty or<br/>repeated in this upload?"}
    F2 -- yes --> ERR["Item status: error"]
    F2 -- no --> I

    I["Per item checks"] --> I1{"Student already has a<br/>submission for this exam?"}
    I1 -- yes --> CON["Item status: conflict, skipped"]
    I1 -- no --> I2{"PDF readable,<br/>not encrypted?"}
    I2 -- no --> ERR
    I2 -- yes --> A{"Assignment mode"}

    A -- "csv (default if CSV has ta_emails)" --> A1{"Every ta_email is an<br/>active TA?"}
    A1 -- no --> ERR
    A1 -- yes --> OK
    A -- "round_robin" --> A2["Pick reviewers_per_paper TAs<br/>cycling through active TAs by id<br/>422 for the whole request if no active TAs"] --> OK
    A -- "none (default without ta_emails)" --> OK["Item status: ok"]

    OK --> D{"dry_run?"}
    CON --> D
    ERR --> D
    D -- yes --> R1["Return per-item preview<br/>nothing saved"]
    D -- no --> W["Save each ok PDF under a generated key<br/>create Student if new<br/>create Submission"]
    W --> W1{"Rubric exists?"}
    W1 -- yes --> Q["status = queued"]
    W1 -- no --> U["status = uploaded"]
    Q --> R2["Return result, created = number of ok items"]
    U --> R2
```

**Watch out for:**
- **Batch resilience vs. request errors.** Problems with a single paper (an unreadable PDF, a duplicate student in the same upload, an already-imported student, or an unknown `ta_email`) only mark *that item* as `error` or `conflict`—the rest of the batch still goes through. Only request-level mistakes (a malformed CSV, wrong number of PDFs for a combined upload, out-of-bounds/overlapping page ranges, or `round_robin` with zero active TAs) fail the whole request with `422`.
- **Safe storage keys.** Uploaded filenames are never used as filesystem paths; each saved PDF gets a server-generated key (`submissions/{exam}/{uuid}.pdf`).
- **Clean rollbacks.** If saving fails partway through `dry_run=false`, the database transaction rolls back and any PDFs already written during that request are deleted.
- **Upload size cap.** Each individual file must stay within `MAX_UPLOAD_MB` or the request returns `413`.

---

## 4. Grading pipeline

Once a submission is `queued`, a background worker picks it up and coordinates with the isolated `claude` container to produce structured per-question grades (`api/app/jobs/queue.py`, `api/app/grader/*`, `api/app/claude_runner.py`).

The work is intentionally split across two containers: the **worker** owns the database, storage, and PDF rendering, while the **`claude` container** is the only place that holds the Claude Code CLI and its credentials.

```mermaid
sequenceDiagram
    autonumber
    participant W as Worker (Procrastinate job)
    participant DB as Postgres
    participant ST as Storage folder
    participant P as ClaudeCliProvider
    participant R as Runner in claude container
    participant C as claude CLI

    W->>DB: claim_submission: UPDATE ... WHERE status = queued (job deferred with the row)
    DB-->>W: submission now grading
    W->>DB: load rubric, exam model override
    W->>ST: read PDF
    W->>W: render pages to PNG, pypdfium2 under a lock
    W->>DB: release transaction before the long call

    loop up to GRADER_MAX_ATTEMPTS
        W->>P: grade pages, rubric, model
        P->>R: POST /run model, prompt, page PNGs, rubric.json, bearer token
        R->>R: validate file names, model, sizes
        R->>C: claude -p with fixed read-only flags in a temp dir
        C-->>R: JSON envelope on stdout
        R-->>P: returncode, stdout, stderr
        P->>P: parse structured_output, check schema
        P->>P: check_result: every page once, known questions, score within -max and max
        alt result accepted
            P-->>W: GradingOutcome
        else invalid output, retryable
            P->>P: add the rejection reason to the prompt and try again
        else timeout, CLI error or not logged in
            P-->>W: GraderError, no retry
        end
    end

    alt success
        W->>ST: save page PNGs
        W->>DB: replace Pages and Grades, add GradingRun with raw output
        W->>DB: status = ready_for_review, overall_confidence
    else any failure
        W->>DB: status = failed, error text, GradingRun with error
    end
```

**Why it is designed this way:**
- **Strict isolation around the CLI.** Only the `claude` container has the CLI and credentials. The runner builds the CLI flags itself (`build_command` in `grader/claude_cli.py`), so callers can choose a model and attach files, but can never pass arbitrary flags like shell access.
- **Retries fix bad model output, not broken infrastructure.** Schema or consistency failures (e.g., missing a page, inventing a question ID, or returning an out-of-range score) are retryable: the rejection reason is appended to the prompt and tried again up to `GRADER_MAX_ATTEMPTS`. Timeouts, non-zero CLI exits, and `is_error` results fail immediately so a broken setup doesn't stall the queue.
- **No database transaction held during the LLM call.** A model call can take minutes; releasing the DB transaction right after rendering keeps connection pools and locks free.
- **Negative marking is supported.** Each question's score must fall between `-max_points` and `+max_points`. Anything outside that range fails `check_result` and triggers a retry with feedback.
- **Student feedback and TA notes are separate.** `feedback` is the text meant for the student (and exported), while the optional `note` (stored in `ai_note`) is strictly for the TA reviewer and is never exported.
- **AI output is immutable.** Claude's output lands in `ai_*` columns, and TA edits always go into `final_*` columns. A regrade replaces old `Page` and `Grade` rows with fresh ones, while `GradingRun` rows are kept as an audit history.

### Auto-split of a combined PDF

When you upload a large scan of many students' papers without knowing the page boundaries in advance, `POST /exams/{id}/imports/auto-split` stages the PDF and queues a split job. A worker thread then runs `queue.process_split` (`api/app/jobs/queue.py`, `grader/claude_cli.py: propose_split`, `pdf/__init__.py: contact_sheets`) to figure out where each student's paper starts and ends.

```mermaid
flowchart TD
    A["Worker claims a queued split job<br/>(roster CSV already checked and stored with it)"] --> B["Render every page to a PNG<br/>100 dpi"]
    B --> C["Contact sheets: the top SPLIT_TOP_FRACTION of each page,<br/>about 6 per image, each tile labelled PAGE n"]
    C --> D{"More sheets than<br/>one request holds? (60)"}
    D -- no --> E["One request: all sheets inline in one message,<br/>no tools, 2 model turns"]
    D -- yes --> F["Overlapping chunks of 60 sheets,<br/>one request each, 1 sheet shared"]
    E --> G["check_split_result: in range, sorted, no overlap,<br/>roll numbers in the allowed list"]
    F --> H["Per chunk: same check, and splits must start inside the chunk"]
    H --> I["merge_chunk_splits: the overlap is cut in the middle,<br/>pieces touching at a cut join when the roll number matches or is blank"]
    I --> G
    G -- valid --> R["apply_roster: roster names win;<br/>blank roll number + unique matching name gets the roll number"]
    R --> J["Job ready: the admin reviews and edits the proposal"]
    G -- invalid and attempts left --> K["Retry with the reason in the prompt"]
    K --> E
    G -- gives up --> L["Job failed with the message; the admin can retry"]
```

**Why contact sheets in a single message?** The earlier approach asked the CLI to open each page one at a time using its `Read` tool—meaning one model round-trip per page (around 160 turns for a 158-page scan, over two minutes even in ideal conditions, and easy to blow past the context window). By cropping only the top header region (`SPLIT_TOP_FRACTION`) where names and roll numbers live and packing ~6 tiles onto each contact sheet, everything fits cleanly in a couple of turns. Measured on a 158-page test PDF with Haiku:
- Per-page reads: **131 s** and **$0.25**
- All pages inline: **32 s** and **$0.22**
- Contact sheets: **26 s** and **a few cents**

---

## 5. Review and edit conflicts

Multiple TAs can be assigned to the same paper, so two browsers might easily have the same question open at once. To prevent one TA from silently overwriting another's work, every grade carries a `version` integer and updates use optimistic locking (compare-and-set in `routes/review.py: update_grade`): your save only succeeds if the grade in Postgres still has the version you loaded.

```mermaid
sequenceDiagram
    autonumber
    participant A as TA A browser
    participant B as TA B browser
    participant API as API
    participant DB as Postgres

    A->>API: GET /submissions/7/detail
    API-->>A: grade 42, version 3
    B->>API: GET /submissions/7/detail
    API-->>B: grade 42, version 3

    A->>API: PATCH /grades/42 version 3, score 4, feedback A
    API->>DB: UPDATE grade 42 where version = 3, set version = 4
    DB-->>API: 1 row updated
    API-->>A: 200 grade 42, version 4, status overridden

    B->>API: PATCH /grades/42 version 3, score 2, feedback B
    API->>DB: UPDATE grade 42 where version = 3
    DB-->>API: 0 rows updated
    API-->>B: 409 message and current grade, version 4
    Note over B: UI keeps B's draft, shows A's edit,<br/>and uses version 4 for the next save
    B->>API: PATCH /grades/42 version 4, B's values
    API-->>B: 200 grade 42, version 5
```

When a `PATCH /grades/{id}` arrives, the API checks access, submission status, score bounds, and version in this order before deciding whether the grade is `reviewed` or `overridden`:

```mermaid
flowchart TD
    E["PATCH /grades/id<br/>version, final_score, final_feedback"] --> V{"Grade exists and<br/>submission visible to this user?"}
    V -- no --> N["404, same answer for missing and not yours"]
    V -- yes --> S{"Submission is<br/>ready_for_review or reviewed?"}
    S -- no --> C1["409 cannot be reviewed yet"]
    S -- yes --> M{"score within -max_points and max_points?"}
    M -- no --> U["422"]
    M -- yes --> Q{"version matches?"}
    Q -- no --> C2["409 with current grade"]
    Q -- yes --> Z{"Same score and feedback<br/>as Claude's?"}
    Z -- yes --> R1["status = reviewed"]
    Z -- no --> R2["status = overridden"]
    R1 --> OUT["version + 1, reviewed_by, reviewed_at, 200"]
    R2 --> OUT
```

Notice that a TA who tries to edit a paper that doesn't exist gets the **exact same `404`** as a TA who tries to edit a paper assigned to someone else, so the API never leaks whether another submission exists.

---

## 6. Request path and authentication

The browser only ever talks to the gateway (`caddy`), which enforces the Coraza WAF and Tinyauth's `forward_auth` before anything reaches the app. Behind the gateway, `web` serves Astro pages and proxies `/api/*` to the FastAPI `api` over the private network—keeping the session cookie same-origin and keeping the API off the public internet.

Crucially, **the API never trusts an identity header** (like `Remote-Email`). Instead, it asks Tinyauth directly who owns the visitor's session cookie. See [how-it-runs.md](how-it-runs.md#single-sign-on) for the full SSO configuration.

```mermaid
sequenceDiagram
    autonumber
    participant B as Browser
    participant W as web, Astro server
    participant A as api, FastAPI
    participant T as tinyauth
    participant D as Postgres

    Note over B,W: Page request, for example GET /review/7 (already through the gateway)
    B->>W: GET /review/7 with the Tinyauth session cookie
    W->>A: GET /auth/me with the cookie
    A->>T: GET /api/context/user with the same cookie
    alt no cookie, or Tinyauth does not accept it
        T-->>A: not authenticated
        A-->>W: 401
        W-->>B: "Not signed in" page
    else Tinyauth unreachable
        A-->>W: 503
    else signed in
        T-->>A: email, name
        A->>A: LDAP lookup: admin / TA group, else 403 "not enrolled"
        A-->>W: user
        Note over W,B: under /admin and role is not admin: redirect to /. Otherwise the HTML with the React island
    end

    Note over B,A: API call from the island, for example PATCH /api/grades/42
    B->>W: PATCH /api/grades/42 with Origin and JSON body
    W->>W: Astro origin check, form-like or content-type-less non-GET must match host
    W->>A: PATCH /grades/42, cookie and streamed body forwarded
    A->>T: who is this cookie? (answer cached a few seconds)
    A->>A: LDAP role check, TA scoping via visible_submissions
    A->>D: query or update
    D-->>A: rows
    A-->>W: JSON
    W-->>B: same status, headers and body
```

**Key security details:**
- **No app-owned sessions.** The API has no login endpoint, no password store, and no JWT of its own. It forwards the browser's `Cookie` header to Tinyauth and trusts only Tinyauth's reply, cached per cookie for a few seconds (`TINYAUTH_CACHE_SECONDS`) so logouts and group removals take effect almost immediately. When serving multiple domains, each domain has its own Tinyauth instance and the API picks the matching one via `TINYAUTH_INSTANCES`.
- **Spoofed headers are ignored.** Even if something else on the private network sends `Remote-Email`, the API ignores it and verifies the cookie with Tinyauth instead.
- **Scoping lives in one place.** Roles (`admin` and `ta`) come from LDAP groups. TAs can only see submissions assigned to them, enforced through `visible_submissions` in `routes/submissions.py`. Anything outside their scope returns **`404`**, not `403`.
- **CSRF protection.** The web middleware (`web/src/lib/csrf.ts`) requires form-like or content-type-less non-GET requests to carry an `Origin` matching the addressed host, and that host must be listed in `ALLOWED_HOSTS` (read at runtime—see [how-it-runs.md](how-it-runs.md#allowed_hosts)). JSON requests are exempt because a cross-site page cannot send them without a CORS preflight the server never approves; for that reason, body-less `POST`s from the UI send `Content-Type: application/json`.

---

## 7. Claude login and readiness

Because the `claude` container starts cleanly even without credentials, its Docker/Podman health check only checks *liveness* (`GET /health`). Real grading readiness depends on whether an OAuth token or API key is configured in `.env`.

```mermaid
flowchart TD
    S["docker compose up / podman-compose up"] --> H["claude container healthy<br/>liveness only: GET /health"]
    H --> L{"API key or OAuth token<br/>in the container's environment (.env)?"}
    L -- no --> N1["claude auth status: loggedIn false<br/>GET /grader/status: ready false<br/>Admin sees warning banner on Exams page"]
    N1 --> N2["Admin runs: ./run.sh claude-token<br/>= claude setup-token in a one-off container"]
    N2 --> N3["Open printed URL in a browser,<br/>sign in, paste the code back"]
    N3 --> N4["Put the printed token in .env as<br/>CLAUDE_CODE_OAUTH_TOKEN, ./run.sh restart"]
    N4 --> OK
    N1 --> ALT["Alternative: set ANTHROPIC_API_KEY in .env"]
    ALT --> OK
    L -- yes --> OK["ready true<br/>papers grade normally"]
    N1 -. "papers imported meanwhile" .-> F["Fail with: Claude is not logged in.<br/>Run ./run.sh claude-token"]
    F --> R["After login: Grade all"]
    R --> OK
```

**How readiness is checked:** when an admin loads the Exams page, the API calls `GET /grader/status` → the runner's authenticated `GET /status` → `claude auth status --json`. The grader counts as *ready* if `loggedIn` is true **or** `ANTHROPIC_API_KEY` is set in the container. If someone triggers grading before logging in, the job fails with an actionable message naming `./run.sh claude-token` rather than a vague error—and once logged in, *Grade all* picks them right back up.

---

## 8. Restarts and recovery

All persistent state lives in host folders under `./data` (bind mounts), not inside containers. That means containers can be crashed, stopped, or recreated freely without losing committed database rows, PDFs, or TLS certificates.

```mermaid
flowchart TD
    D["Container engine or host restarts,<br/>or a container crashes"] --> V{"Data folders intact?<br/>data/db, data/storage, data/caddy"}
    V -- "yes: normal restart, down, or recreate" --> P["restart: unless-stopped<br/>brings each service back<br/>Docker: automatic<br/>rootless podman after a reboot: needs linger and podman-restart.service"]
    V -- "no: ./data deleted" --> X["Data is gone: restore from backup"]

    P --> DB["db starts<br/>clean stop: normal start<br/>crash: replays its write-ahead log first"]
    P --> API["api starts<br/>retries the migration for about 60 s<br/>until the db accepts connections"]
    P --> WK["worker starts"]
    P --> CL["claude starts<br/>credentials come from .env"]
    P --> WEB["web starts"]

    API --> H{"health check passes?"}
    H -- yes --> WEB
    H -- no --> API

    WK --> R1["recover_own: requeue rows this worker<br/>had claimed before it stopped, defer a job for each"]
    R1 --> R2["Procrastinate worker resumes taking jobs"]
    R2 --> R3["Every minute: recover_stale requeues rows<br/>claimed by anyone but older than the timeout;<br/>stalled jobs retried; queued rows without a job re-deferred"]
    R3 --> R4["Interrupted papers are graded again<br/>one more model call per interrupted paper"]
```

**What survives and what doesn't:**
- **Committed data always survives**, including a hard kill of Postgres (tested by killing it mid-write: zero acknowledged rows lost).
- **Interrupted grading jobs simply re-run.** Because results are written in a single transaction at the end of a grading call, nothing is ever half-saved. The only cost of a crash mid-grade is paying for one extra model call for that paper.
- **Unsaved browser state is lost** (for example, a grade edit typed into the form but not yet saved, or a file upload still in flight).
- Shutdown signals are tuned for quick restarts: Postgres receives `SIGINT` (fast shutdown), and `web` runs under an init process so it obeys `SIGTERM`.
- On **rootless Podman**, automatic restart after a host reboot requires lingering enabled and `podman-restart.service`.

---

## 9. Signing in with the gateway

`caddy` is the only service published on a host port; everything else sits behind it on a private container network. This diagram traces a user's first visit—from typing the URL to landing on their queue.

```mermaid
sequenceDiagram
    autonumber
    actor B as Browser
    participant C as caddy (Coraza WAF + CRS)
    participant T as tinyauth
    participant L as lldap
    participant W as web
    participant A as api

    B->>C: GET https://DOMAIN:5904/
    C->>C: WAF rules (a match returns 403 here)
    C->>T: forward_auth: is this session logged in?
    T-->>C: 401 (no session)
    C-->>B: 302 to https://auth.DOMAIN:5904/login?redirect=...
    B->>T: username (LDAP uid) + password
    T->>L: LDAP bind as the user
    L-->>T: ok
    T-->>B: session cookie for DOMAIN, redirect back to the app
    B->>C: GET https://DOMAIN:5904/ (with cookie)
    C->>T: forward_auth
    T-->>C: 200 (signed in)
    C->>W: the request
    W->>A: GET /auth/me (cookie forwarded)
    A->>T: GET /api/context/user with the visitor's cookie
    T-->>A: authenticated: email, name
    A->>L: read-only bind: find person by mail, read groups
    L-->>A: uid, name, member of papergrader_tas
    A->>A: upsert the users-table cache row (same id as before if the email matches)
    A-->>W: user (role ta)
    W-->>B: the page (My queue)
```

The API re-evaluates access on every request (with LDAP answers cached for about 30 seconds). Here is how each failure or group outcome behaves:

| Situation | Result |
|---|---|
| No cookie, or Tinyauth rejects it (expired, forged) | 401 "Not signed in" page |
| Tinyauth unreachable | 503 "temporarily unavailable" |
| In LDAP but in neither group | 403 "Your account is not enrolled in Paper Grader" page; their cached row is deactivated |
| In `papergrader_admins` (or both groups) | admin |
| In `papergrader_tas` only | TA |
| LLDAP unreachable | 503 "temporarily unavailable" |
| WAF rule matched | 403 from Caddy before anything else sees the request |

**Logging out:** clicking **Log out** calls `POST /auth/logout`, which terminates the Tinyauth session and clears its cookie before returning to the app. On the next load, the gateway naturally bounces the signed-out visitor back to the login screen with the app as the return URL. Because the app keeps no session of its own, there is nothing else to clear.

---

## 10. People and roles

Permissions live in a single table in `api/app/permissions.py` (returned as `permissions` from `GET /auth/me`), so the UI and API stay aligned:

- **Admins** have access to everything.
- **TAs** see the Exams page and, for any exam they are assigned to:
  - A **read-only** Papers tab (marks, status, assigned TAs; no review links or edits, though they can download PDFs for papers assigned to them—the per-paper download icon only appears on their own papers).
  - The **Rubric** tab (display only).
  - The **Overview** tab (papers graded/reviewed, mean, standard deviation, histograms with a selectable bar width, and CSV export).
- Every exam tab (Papers, Rubric, Upload, Overview, Advanced) is gated by its own `tab.*` permission—hidden in the UI and refused by the API without it. Modifying anything requires a separate action permission (`papers.manage`, `rubric.edit`).
- **Locking an exam:** from the Advanced tab, an admin can set `ta_locked`. TAs can still view the exam, its papers, and download their PDFs, but its papers leave their queue and grade edits are refused with `403`. Existing papers, grades, and the grading queue remain untouched; unlocking restores grading immediately.

LLDAP is the single source of truth for accounts. The app's `users` table is just a local cache so papers, grades, and assignments have stable foreign keys to point at.

```mermaid
flowchart TD
    A["Admin opens LLDAP<br/>https://lldap.DOMAIN:5904 as admin"] --> B{"What?"}
    B -- "new person" --> C["Create user: id, email, name, password"]
    C --> D["Add to papergrader_tas or papergrader_admins"]
    B -- "change role" --> E["Move between the two groups"]
    B -- "remove access" --> F["Remove from both groups, or delete the user"]
    B -- "name / email / password" --> G["Edit the user (the id can't change)"]

    D --> S["App: within ~1 min the Admin page and TA pickers list them<br/>(a background sync on requests, at most once a minute, plus listing users and importing, copies the directory into the cache, even before they ever sign in)"]
    E --> S2["App: role changes on their next request"]
    F --> S3["App: next request is 403 not enrolled; cached row deactivated;<br/>papers, grades and review history stay"]
    G --> S4["App: name follows; email changes keep the same account<br/>because the row is matched by LDAP uid first"]

    S --> P["Admin assigns them papers (import CSV ta_emails, Papers tab bulk assign)"]
    P --> T["Person signs in: row is created or matched, they see My queue"]
```

---

## 11. Moving users from an older install (manual)

Older installs that used the app's built-in password login (`AUTH_MODE=local`) keep their users inside Postgres. Upgrading to the gateway/LLDAP stack **never migrates users automatically**—your existing rows stay untouched until you explicitly run `./run.sh migrate-passwords`.

```mermaid
flowchart TD
    U["./run.sh up on an old .env<br/>(AUTH_MODE=local)"] --> M["Generate gateway secrets, retire the old containers,<br/>start the gateway, leave .migrate-pending<br/>(users untouched)"]
    M --> Q{"Ready to move the users?"}
    Q -- "later / never" --> N["Only the built-in LLDAP admin can sign in<br/>(it becomes an app admin)"]
    Q -- "yes" --> R["./run.sh migrate-passwords"]
    R --> R1["export: the api image prints active users as JSON lines<br/>run.sh writes ldap-bootstrap/users.jsonl on the host"]
    R1 --> R2["start the database and LLDAP, upgrade the schema"]
    R2 --> R3["lldap-import (one-shot) creates each user<br/>in papergrader_admins or papergrader_tas, no password"]
    R3 --> R4["Admin sets passwords in LLDAP<br/>or whitelists Google sign-in<br/>(.migrate-pending is removed)"]
    R4 --> R5["First sign-in: matched by email to the old row<br/>-> same papers, grades and review history"]
```

**Good to know:**
- The command is safe to re-run at any time—existing LDAP users are updated rather than duplicated.
- Any user whose email matches `BOOTSTRAP_ADMIN_EMAIL` is skipped because the built-in `admin` account already carries it.
- Normal commands (`up`, `restart`, resets) never run `migrate-passwords` on their own.
- Inactive users are skipped during export.
