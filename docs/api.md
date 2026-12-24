# API reference

This document covers every endpoint served by the FastAPI backend, plus the four internal endpoints on the Claude runner
([appendix](#appendix-claude-runner-internal)). For the machine-readable schema, see [`openapi.json`](openapi.json)
(regenerated with `python scripts/export-openapi.py`). While running in development mode, the API also serves interactive
Swagger UI at `/docs`.

**Jump to a section:**
[Conventions](#conventions) · [Auth](#auth) · [Exams and rubrics](#exams-and-rubrics) · [Students](#students) ·
[Submissions](#submissions) · [Import](#import) · [Grading control](#grading-control) ·
[Review and export](#review-and-export) · [Moodle export](#moodle-export) · [Health](#health)

---

## Conventions

### Base URL and curl setup

Browsers call `/api/...` on the web service, which forwards the request to the API with the `/api` prefix stripped.
No host port exposes the API directly:

- **SSO mode:** requests go through the gateway at `https://<PRIMARY_DOMAIN>:5904/api` after signing in.
- **Local mode:** requests go through the nginx proxy at `https://localhost:8443/api` (pass `-k` to `curl` for the
  self-signed certificate).

The examples in this guide use `API=https://localhost:8443/api` (local mode). On non-`GET` requests, the web service's
CSRF check expects an `Origin: https://localhost:8443` header, and body-less `POST` requests should also include
`Content-Type: application/json`.

### Authentication (local mode)

In local mode, `POST /auth/login` sets an HttpOnly cookie named `session` containing a signed JWT. Send that cookie on
every subsequent call. With `curl`, store it in a cookie jar:

```sh
API=https://localhost:8443/api
curl -s -c jar -H 'content-type: application/json' \
     -d '{"email":"admin@example.com","password":"…"}' $API/auth/login
curl -s -b jar $API/auth/me
```

### Roles and permissions

Paper Grader has two roles:

| Role | What they can do |
|---|---|
| `admin` | Everything across all exams, submissions, rubrics, grading, and users. |
| `ta` | **Read-only** access to each assigned exam: the Papers tab (marks, status, assigned TAs), the Rubric, and the **Overview** (statistics, plots, export). Can review and download PDFs (including ZIPs) for papers assigned to them—the Papers tab shows the per-paper download icon only on their own papers. Cannot grade, assign, edit, delete, or import. Sees exams, papers, and rubrics **only for exams where at least one paper is assigned to them**. |

Roles map to granular **permissions** in `api/app/permissions.py` (a single lookup table, so adding a new role means
adding one entry there). `GET /auth/me` returns the caller's `permissions` list, which the web UI uses to show or hide
pages and tabs. Endpoints marked "Needs `<permission>`" return `403` to anyone who lacks it.

- **Per-exam tab (view) permissions:** `tab.papers`, `tab.rubric`, `tab.upload`, `tab.overview`, `tab.advanced`.
- **Action permissions:** `papers.manage` (grade, assign, delete, edit students, export the grades TSV), `rubric.edit`,
  `papers.download` (PDF ZIP of papers; admin and TA), `exams.view`, `exams.create`, `exams.delete`, and
  `overview.export`.
- **Always admin-only:** User management, `GET /grader/status`, and `POST /grader/usage` stay admin-only regardless of
  the permission table.

In this reference, **"any"** means any signed-in, enrolled user. When a TA requests a submission or grade that is not
assigned to them, the API returns **404** (not `403`) so it looks identical to one that does not exist.

### Error responses

All error responses return JSON:

| Status | Meaning | Body shape |
|---|---|---|
| `401` | Missing, invalid, or expired session, or deactivated user | `{"detail": "Not authenticated"}` |
| `403` | Signed in, but not allowed to perform this action | `{"detail": "Admin only"}` (user management, grader status), or `{"detail": "You don't have permission to do that"}` (permission-gated endpoints) |
| `404` | Resource not found, or not visible to you | `{"detail": "…"}` |
| `409` | State conflict (details noted per endpoint) | `{"detail": "…"}`, or for stale grade edits `{"detail": {"message": "…", "current": {…grade…}}}` |
| `413` | Upload exceeds the size limit | `{"detail": "name.pdf exceeds 100 MB"}` |
| `422` | Validation error | `{"detail": "…"}` for business rules, or FastAPI's list `{"detail": [{"loc": ["body","email"], "msg": "…", "type": "…"}]}` |

### Password rules, sessions, and shared types

- **Password rules.** Wherever a new password is set (create user, change, reset), it must be **at least 8 characters
  and at most 72 bytes**. Bcrypt ignores everything past 72 bytes, so longer passwords are rejected instead of silently
  truncated.
- **Sessions.** The API does not maintain its own session store: the browser holds the Tinyauth session cookie, and
  every request is verified against Tinyauth (see [Auth](#auth)). Role changes and LDAP group removals take effect
  within seconds.
- **Shared types:**
  - `SubmissionStatus`: `uploaded | queued | grading | ready_for_review | reviewed | failed`
  - `GradeStatus`: `pending | reviewed | overridden`
  - `Role`: `admin | ta`
  - Confidences are numbers from `0` to `1`.

---

## Auth

Authentication is handled by **Tinyauth** (the gateway's login portal) together with **LDAP** (LLDAP) for enrollment
and roles. The API has no login endpoint and stores no passwords.

On every request, the API forwards the browser's `Cookie` header to Tinyauth (`GET /api/context/user`) and trusts only
Tinyauth's response—any identity headers sent by a client are ignored.

- An **LDAP login** is looked up in LDAP by the **uid** used to sign in (never by `mail`, which a user could edit).
- Any other provider (such as Google) is looked up by the email address Tinyauth returns.
- Members of the admin or TA group receive that role; anyone else receives **403** (`"Your account is not enrolled in
  Paper Grader"`).
- A missing or rejected cookie returns **401**.
- If Tinyauth or the directory cannot be reached, the API returns **503** and logs the reason.
- Responses are cached for a few seconds per cookie.

**Tinyauth's CSRF guard.** Newer Tinyauth builds (`nightly` after 5.2.0) reject a bare `GET /api/context/user` or
`POST /api/user/logout` with **403 "Forbidden"** unless the request also includes Tinyauth's CSRF cookie and an
`x-csrf-token` header (browsers have both, whereas the API forwards only the session cookie). To handle this cleanly,
the API retries a `403` once: it calls `GET /api/context/app` with the visitor's cookie, reads the token from
`app.csrf` and the CSRF cookie from `Set-Cookie`, and repeats the call with both. Tinyauth 5.2.0 never returns `403`,
so behavior there is unchanged.

The `users` table is only a local cache kept in sync with LDAP. People are added, renamed, promoted, and removed in
LLDAP rather than through this API.

### `POST /auth/logout`

Ends the visitor's Tinyauth session by calling Tinyauth's logout endpoint with their cookie, then forwarding Tinyauth's
`Set-Cookie` header to clear the cookie in the browser.

This endpoint is public and needs only the Tinyauth cookie, so even someone who is signed in but not enrolled can sign
out. Newer Tinyauth builds also require the CSRF cookie and token on this `POST`; the API attaches them automatically
(see [Auth](#auth)) so the cookie is always cleared properly.

- **Response:** `204` (also returned when no cookie is present, since there is nothing to end).
- **Errors:** `503` if Tinyauth cannot be reached.

### `GET /auth/me`

Returns the currently signed-in user's profile and permission list.

- **Access:** Any.
- **Response:** `200` → `UserOut`:

```json
{"id": 1, "email": "admin@example.com", "name": "Admin", "role": "admin", "permissions": ["exams.create", "…"], "password_change": true}
```

`password_change` indicates whether this server allows users to change their own password (`PASSWORD_CHANGE_ENABLED`,
enabled by default). The Account page shows the password-change form only when this is `true`.

- **Errors:**
  - `401` if not signed in.
  - `403` if signed in but not enrolled.
  - `409` if the person's email is already held by another account that still exists in the directory.

### `POST /auth/password`

Lets a signed-in, enrolled user change **their own** LDAP password. The API binds to the directory **as that person**
using `current_password` (which verifies it) and sends the standard RFC 3062 password-modify request over that
connection. The read-only service account is never used, and passwords are never stored or logged.

People who normally sign in with Google can also use this endpoint if they have an LDAP password.

- **Access:** Any signed-in, enrolled user.
- **Body:** `{"current_password": str, "new_password": str}` (`new_password` must be 8–1024 characters).
- **Response:** `204` on success.
- **Errors:**
  - `400` if `current_password` is wrong.
  - `403` if password changes are disabled (`PASSWORD_CHANGE_ENABLED=false`) or the user is not enrolled.
  - `409` if the account has no directory login.
  - `422` if `new_password` equals `current_password`, is shorter than 8 characters, or is refused by the directory
    (the directory's message is returned in `detail`).
  - `429` after 5 wrong `current_password` attempts within 15 minutes for that person (includes `Retry-After`; tracked
    in memory per API process and cleared on a successful change).
  - `503` if the directory cannot be reached.

### `GET /auth/people`

Returns the list of **active** people (id, email, name, role, and permissions—without activity counts or account
state). This lets the Papers tab display the names of TAs assigned to each paper for roles that cannot call
`GET /auth/users`.

- **Access:** Needs `tab.papers` (admin and TA).
- **Response:** `200` → `UserOut[]`.

### `GET /auth/users`

Returns enrolled users from the LDAP directory ordered by id, along with their account state and workload counts. The
local cache is synced first so every user has an id ready for TA assignment.

- **Access:** Admin.
- **Response:** `200` → `UserAdminOut[]`:

```json
{"id": 2, "email": "ta1@school.edu", "name": "Tess", "role": "ta",
 "active": true, "assigned_papers": 12, "reviewed_grades": 31}
```

---

## Exams and rubrics

Exams group together papers, versioned rubrics, and overview statistics. Rubrics are immutable—saving changes always
creates a new version so you always know exactly which criteria a paper was evaluated against.

### `GET /exams`

Lists exams visible to the caller. Admins see every exam; TAs see only exams in which at least one paper is assigned to
them, so their exam selector never lists exams they are not grading. The list updates immediately when assignments
change.

- **Access:** Any (scoped).
- **Response:** `200` → `ExamOut[]`:

```json
{"id": 1, "name": "Midterm", "model_override": null, "ta_locked": false}
```

### `POST /exams`

Creates a new exam.

- **Access:** Needs `exams.create` (admin).
- **Body:** `{"name": str, "model_override": str | null}`. `model_override` specifies a model id to use instead of
  `CLAUDE_MODEL` for this exam's papers (applies to papers graded from then on).
- **Response:** `201` → `ExamOut`.

### `PATCH /exams/{exam_id}`

Updates an exam's name, model override, or TA lockout flag. The body uses the same shape as create and **replaces
`name` and `model_override`**—always send `name`, and note that omitting `model_override` resets it to `null`.

Omit `ta_locked` (bool) to leave it unchanged. While `ta_locked` is `true`, TAs can still view the exam, browse its
papers, and download them, but cannot grade: the exam's papers disappear from their review queue (`GET /submissions`
with `scope=mine`), grade edits/approve/reset/complete calls return **403**, and `GET /submissions/{id}/detail` includes
`"locked": true` for them. Admins are unaffected; existing papers, grades, and the grading queue are preserved, and
setting `ta_locked` back to `false` restores grading.

- **Access:** Needs `tab.advanced` (admin).
- **Response:** `200` → `ExamOut`.
- **Errors:** `404` if the exam does not exist.

### `POST /exams/{exam_id}/rubrics`

Creates a **new rubric version** (`version = previous + 1`). Rubrics are never edited in place.

- **Access:** Needs `rubric.edit` (admin).
- **Body:**

```json
{"questions": [
  {"number": "1", "text": "Average speed?", "max_points": 2, "expected_answer": "5 m/s",
   "criteria": [{"description": "correct formula", "points": 1}, {"description": "correct result", "points": 1}]},
  {"number": "2a", "max_points": 3}
]}
```

Rules:
- `questions` must contain at least one question.
- `number` is a string and must be unique within the rubric.
- `max_points` must be greater than `0`.
- Each criterion's `points` may be negative (a deduction), and the **positive** criteria points for a question must sum
  to at most its `max_points`.

- **Response:** `201` → `RubricOut` (`{id, exam_id, version, questions[{id, number, text, max_points, expected_answer, criteria}]}`).
- **Errors:** `404` exam not found; `422` duplicate question numbers, positive criteria over `max_points`, or schema errors.

### `POST /exams/{exam_id}/rubric.pdf`

Generates a **PDF of the rubric on the fly** from the JSON body so you can print unsaved editor drafts too. Nothing is
stored on the server.

- **Access:** Needs `rubric.edit` (admin).
- **Body:** Same as `POST /exams/{exam_id}/rubrics`, plus an optional `"version"` shown in the header (omit it for a
  draft): `{"version": 3, "questions": [...]}`.
- **Response:** `200` → `application/pdf` (`rubric-exam-{id}-v3.pdf`, or `…-draft.pdf`). Includes the exam name,
  question count, and total marks, followed by each question's number, marks, text, expected answer, and criteria
  (formatted with `+`/`-` points).
- **Errors:** `404` exam not found; `422` same validation rules as saving a rubric (no questions, duplicate numbers,
  positive criteria above `max_points`).

### `GET /exams/{exam_id}/rubric`

Returns the **latest** rubric version for an exam.

- **Access:** Needs `tab.rubric` (admin and TA), scoped like `GET /exams`.
- **Response:** `200` → `RubricOut`.
- **Errors:** `404` if the exam has no rubric, or (for a TA) if none of its papers are assigned to them. Because the
  rubric contains model answers, an unassigned exam looks identical to a missing one.

### `GET /exams/{exam_id}/rubrics`

Lists every rubric version for an exam, newest first.

- **Access:** Needs `tab.rubric` (admin and TA), scoped like `GET /exams/{exam_id}/rubric`.
- **Response:** `200` → `[{"version": 2, "created_at": "…", "questions": 12, "total_points": 40, "papers": 3}, …]`.
  `papers` counts how many papers have at least one question evaluated on that version.
- **Errors:** `404` if the exam is not found or not visible to the caller.

### `GET /exams/{exam_id}/rubrics/{version}`

Returns a specific rubric version, including older ones. Because versions are immutable, this shows exactly what
papers evaluated on that version were graded against.

- **Access:** Needs `tab.rubric` (admin and TA), scoped like `GET /exams/{exam_id}/rubric`.
- **Response:** `200` → `RubricOut`.
- **Errors:** `404` if no such version exists (or the exam is not visible to the caller).

### `DELETE /exams/{exam_id}`

**Permanently deletes an exam** along with every rubric version and every paper in it—including their grades, page
images, grading history, assignments, and stored PDFs. Student records are kept because they may have papers in other
exams.

An exam with no papers deletes without `force`. In the web UI, deleting an exam asks for confirmation and, when papers
exist, requires typing the exam's name.

- **Access:** Needs `exams.delete` (admin).
- **Query:** `force` (bool, default `false`).
- **Response:** `204`.
- **Errors:**

| Status | When |
|---|---|
| `404` | No such exam |
| `409` | The exam has papers and `force` is not set. The message reports the paper count and how many TA-reviewed grades would be discarded |
| `409` | A paper in the exam is currently being graded. Wait for it to finish (a stuck job is requeued automatically after a while) |

```sh
curl -s -b jar -X DELETE $API/exams/3                  # refused if it has papers
curl -s -b jar -X DELETE "$API/exams/3?force=true"     # deletes the exam and all its papers
```

### `GET /exams/{exam_id}/overview`

Returns summary statistics and histogram bin counts for **every paper in the exam** (not just the caller's papers).

- **Access:** Needs `tab.overview` (admin and TA), scoped like `GET /exams` (a TA gets `404` if none of the exam's
  papers are assigned to them).
- **Query:** `bin_width` (number > 0, marks per histogram bar; defaults to a width chosen from the data).
- **Response:** `200` → `Overview`:

```json
{"exam_id": 1, "exam_name": "Midterm", "total_papers": 4, "max_score": 10.0,
 "graded":   {"count": 3, "mean": 6.0, "std_dev": 1.63},
 "reviewed": {"count": 2, "mean": 5.5, "std_dev": 1.5},
 "bin_width": 5.0, "auto_bin_width": 2.0,
 "bins": [{"start": 0, "end": 5, "graded": 1, "reviewed": 1}, {"start": 5, "end": 10, "graded": 2, "reviewed": 1}]}
```

How the numbers are calculated:
- `graded` covers papers in `ready_for_review` or `reviewed`, summed using **Claude's** marks (`ai_score`).
- `reviewed` covers papers marked `reviewed`, summed using the **final** marks (`final_score`, falling back to
  `ai_score`).
  - "Papers graded x/y" corresponds to `graded.count / total_papers`.
  - "Papers reviewed z/y" corresponds to `reviewed.count / total_papers`.
- `std_dev` is the population standard deviation; both `mean` and `std_dev` are `null` when a series is empty.
- Histogram bins start at `0` (or lower if negative marking produced a negative total) and run to the larger of
  `max_score` and the top score. Both series share the same bins.
- The automatic bin width uses the Freedman–Diaconis rule (falling back to Sturges' rule when spread is zero),
  clamped between `max_score/30` and `max_score/5`, and rounded to `1`, `2`, `2.5`, or `5` times a power of ten.

- **Errors:** `404` exam not found (or not visible); `422` if `bin_width` ≤ 0 or would produce more than 200 bars.

### `GET /exams/{exam_id}/overview.csv`

Downloads the same overview numbers as a CSV file (`exam-{id}-overview.csv`). The file contains the exam header, total
papers, and max marks; a `statistic,graded,reviewed` block (`papers`, `mean`, `std_dev`); a blank line; and then
`bin_start,bin_end,graded,reviewed` rows.

- **Access:** Needs `tab.overview` and `overview.export` (admin and TA).
- **Query & errors:** Same `bin_width` parameter and error codes as `GET /exams/{exam_id}/overview`.

```sh
curl -s -b jar -o overview.csv "$API/exams/1/overview.csv?bin_width=5"
```

---

## Students

Students are normally created automatically during import. Use these endpoints when you want to add, list, or correct
student records directly.

### `POST /students`

Creates or updates students in bulk, matching by `external_id`. For an existing student, `name` is updated only if you
provide one.

- **Access:** Needs `papers.manage` (admin).
- **Body:** JSON **array**, e.g. `[{"external_id": "1001", "name": "Ann Lee"}]`.
- **Response:** `201` → `StudentOut[]` (`{id, external_id, name}`).

### `GET /students`

Lists all students ordered by `external_id`.

- **Access:** Needs `papers.manage` (admin).
- **Response:** `200` → `StudentOut[]`.

### `PATCH /students/{student_id}`

Corrects a student's roll number (`external_id`) and/or `name`.

- **Access:** Needs `papers.manage` (admin).
- **Body:** `{"external_id": "EE24B001", "name": "Ann Lee"}` (send at least one field).
- **Response:** `200` → `StudentOut`.
- **Errors:** `404` no such student; `409` another student already has that roll number; `422` nothing to change or an
  empty roll number.

---

## Submissions

A submission represents one student's answer sheet for one exam.

### `GET /submissions`

Lists submissions ordered by id. By default (`scope=mine`), admins see all submissions while TAs see only papers
assigned to them (their review queue).

Passing `scope=exam` returns **every paper of that exam** (used by the read-only Papers tab), provided the caller has
`tab.papers` and supplies `exam_id`. Opening, reviewing, or downloading an individual paper remains restricted to the
caller's own assigned papers either way.

- **Access:** Any (scoped).
- **Query:**
  - `exam_id` (int, optional—required when `scope=exam`).
  - `status` (`SubmissionStatus`, optional).
  - `scope`: `mine` (default) or `exam`.
- **Response:** `200` → `SubmissionOut[]`:

```json
{"id": 7, "exam_id": 1,
 "student": {"id": 3, "external_id": "1001", "name": "Ann Lee"},
 "ta_ids": [2, 5], "status": "ready_for_review",
 "overall_confidence": 0.82,
 "grades_total": 4, "grades_reviewed": 1, "min_confidence": 0.55,
 "score_total": 14.5, "max_score": 20.0}
```

The five summary fields are populated only by this list endpoint (they are `0` or `null` elsewhere):
- `grades_total` / `grades_reviewed`: total grades and how many are no longer `pending`.
- `min_confidence`: lowest per-question AI confidence.
- `score_total` / `max_score`: sum of effective scores (`final_score` when set, else `ai_score`) and question
  `max_points`.

- **Errors:** `404` for a TA using `scope=exam` on an exam they are not assigned to; `422` for `scope=exam` without
  `exam_id`.

### `GET /submissions/{submission_id}`

Fetches a single submission's metadata.

- **Access:** Any (scoped).
- **Response:** `200` → `SubmissionOut`.
- **Errors:** `404` if missing or not assigned to the caller.

### `PUT /submissions/{submission_id}/assignment`

**Replaces** the set of TAs assigned to one submission. Multiple TAs are allowed; pass an empty list `[]` to unassign
everyone.

- **Access:** Needs `papers.manage` (admin).
- **Body:** `{"ta_ids": [2, 5]}`.
- **Response:** `200` → `SubmissionOut`.
- **Errors:** `404` submission not found; `422` if any TA id is unknown or inactive.

### `PUT /submissions/bulk/assignment`

Updates TA assignments across multiple papers in a single request.

- **Access:** Needs `papers.manage` (admin).
- **Body:** `{"submission_ids": [3, 4], "ta_ids": [2, 5], "mode": "replace"}`.

Available `mode` values:
- `replace` (default): sets each paper's TAs to exactly `ta_ids` (`[]` unassigns everyone).
- `add`: keeps existing TAs and adds `ta_ids`.
- `remove`: removes `ta_ids` from each paper.
- `round_robin`: deals the papers out in turn (by id) across the chosen TAs, adding each TA to that paper's existing
  assignments.

- **Response:** `200` → `{"updated": 2}`.
- **Errors:** `404` if any submission id is unknown; `422` for an unknown/inactive TA, or `add`/`remove`/`round_robin`
  with an empty `ta_ids` list.

### `POST /submissions/bulk/delete`

Permanently deletes several papers at once—the same operation as `DELETE /submissions/{id}`, applied atomically
(all or nothing).

- **Access:** Needs `papers.manage` (admin).
- **Body:** `{"submission_ids": [3, 4], "force": false}`.
- **Response:** `200` → `{"deleted": 2}`.
- **Errors:** `404` if any submission id is unknown; `409` if any paper is currently being graded, or holds TA-reviewed
  grades while `force` is `false`.

### `DELETE /submissions/{submission_id}`

**Permanently deletes one paper**: its grades, page images, grading history, assignments, and stored PDF. The student
record is preserved.

- **Access:** Needs `papers.manage` (admin).
- **Query:** `force` (bool, default `false`).
- **Response:** `204`.
- **Errors:**

| Status | When |
|---|---|
| `404` | No such submission |
| `409` | The paper has TA-reviewed grades and `force` is not set (deleting would discard that work) |
| `409` | The paper is being graded right now. Refused even with `force`, because the worker would otherwise write results for a deleted paper |

```sh
curl -s -b jar -X DELETE $API/submissions/7
curl -s -b jar -X DELETE "$API/submissions/7?force=true"
```

---

## Import

There are two ways to bring scanned PDFs into an exam: direct upload (either one PDF per student or one combined PDF
with a mapping CSV), and AI-assisted auto-split of a combined scan.

### `POST /exams/{exam_id}/imports`

Uploads scanned answer sheets as `multipart/form-data`. Two layouts are supported:
1. **One PDF per student**, named `<student_id>.pdf`.
2. **One combined PDF** with page ranges specified in `mapping_csv`.

A common workflow is to preview first with `dry_run=true`, review the item statuses, and then re-submit with
`dry_run=false`. See the decision flow in [workflows.md#3](workflows.md#3-import-decision-flow).

- **Access:** Needs `tab.upload` (admin).
- **Form fields:**

| Field | Type | Notes |
|---|---|---|
| `files` | file, repeated | Required. One PDF per student, or exactly one combined PDF |
| `mapping_csv` | file | Optional unless using page ranges. UTF-8 with a header row |
| `assign` | `csv` \| `round_robin` \| `none` | Default: `csv` if the CSV contains any `ta_emails`, otherwise `none` |
| `reviewers_per_paper` | int ≥ 1, default `1` | `round_robin` only; capped at the number of active TAs |
| `dry_run` | bool, default `false` | `true` validates and previews without saving anything |

**CSV columns:** `student_id` (required), `name`, `ta_emails` (multiple separated by `;`, must be active TAs), and
optionally `first_page` + `last_page` (1-based, inclusive; supply both or neither). Providing page ranges on any row
switches to combined-PDF mode: pages outside every range are skipped, and ranges cannot overlap or exceed the PDF's
page count.

```sh
curl -s -b jar -F files=@1001.pdf -F files=@1002.pdf -F mapping_csv=@map.csv \
     -F assign=round_robin -F reviewers_per_paper=2 -F dry_run=true $API/exams/1/imports
```

- **Response:** `200` → `ImportResult`:

```json
{"dry_run": true, "created": 0, "items": [
  {"student_external_id": "1001", "filename": "1001.pdf", "pages": 6, "status": "ok",
   "detail": "", "ta_emails": ["ta1@school.edu", "ta2@school.edu"], "submission_id": null},
  {"student_external_id": "1002", "filename": "1002.pdf", "pages": null, "status": "error",
   "detail": "Not a readable PDF: …", "ta_emails": [], "submission_id": null}
]}
```

Each item's `status` is `ok`, `conflict` (that student already has a submission in this exam), or `error`. Only `ok`
items are saved; the rest are reported and skipped. When `dry_run=false`, `created` counts the saved submissions and
each saved item includes its `submission_id`. Newly imported submissions always start in status `uploaded`; grading is
started separately (see [Grading control](#grading-control)).

- **Errors:**
  - `404` exam not found.
  - `413` if a file exceeds `MAX_UPLOAD_MB`.
  - `422` for request-level errors: invalid CSV, duplicate `student_id`, bad or overlapping page ranges, combined
    import without exactly one PDF, or `round_robin` when there are no active TAs.

### `POST /exams/{exam_id}/imports/auto-split`

Stages a single combined PDF (`multipart/form-data` field `file`) and queues a background job for the worker (Claude) to
propose paper boundaries (`first_page`, `last_page`) and extract student roll numbers (`student_external_id`) and names.
You can also include an optional **roster** (`roll_numbers_csv`) to restrict Claude to known roll numbers.

Claude inspects the top of every page tiled onto a small set of contact-sheet images in a single request
([how it works](workflows.md#auto-split-of-a-combined-pdf)), so even a 150-page scan finishes in roughly half a minute.

**Roster CSV format** (UTF-8, comma-separated; Excel's "CSV UTF-8" works):

| Layout | Example |
|---|---|
| One column: roll numbers | `2024CS01` ⏎ `2024CS02` |
| Two columns: roll number, name | `2024CS01,Ann Lee` ⏎ `2024CS02,Bo Chen` |

A header row is optional: `roll_number` (also `roll`, `roll_no`, `student_id`, `id`, `registration_number`, `reg_no`),
followed by `name` (also `student_name`, `full_name`). Blank lines are skipped, values are trimmed, individual names may
be left empty, and quoted values may contain commas. Roster names help Claude match papers and are **authoritative
afterwards**: a split whose roll number is on the roster receives the roster's name, and a split with no readable roll
number whose name matches exactly one roster name receives that name's roll number.

- **Access:** Needs `tab.upload` (admin).
- **Response:** `AutoSplitResult` containing `split_token`, `filename`, `page_count`, `status`, `error`,
  `allowed_roll_numbers`, `roll_names` (roll number → name, only for rows that included one), `splits`, and
  `existing_student_ids`.
- **Errors:**
  - `404` exam not found.
  - `413` if the PDF exceeds `MAX_UPLOAD_MB`.
  - `422` for an invalid PDF or a malformed roster CSV. The error names the offending line (for example:
    `Roster CSV: line 3: roll number '2024CS01' appears twice (first on line 1)`). Validation rejects empty files,
    non-UTF-8 encoding, more than two columns, empty or duplicate roll numbers, unrecognized second-column headers, and
    `;` or tab separators.

### `GET /exams/{exam_id}/imports/auto-split`

Lists staged/background auto-split jobs for the exam (`AutoSplitResult[]`, newest first) so the UI can resume
in-progress or finished splits after you leave the page.

- **Access:** Needs `tab.upload` (admin).
- **Errors:** `404` exam not found.

### `GET /exams/{exam_id}/imports/auto-split/{split_token}`

Polls one auto-split job for its current `status` (`queued | processing | ready | failed`) and proposed splits.

- **Access:** Needs `tab.upload` (admin).
- **Errors:** `404` if the split session does not exist.

### `DELETE /exams/{exam_id}/imports/auto-split/{split_token}`

Discards a staged auto-split job and deletes its temporary PDF.

- **Access:** Needs `tab.upload` (admin).
- **Response:** `204`.
- **Errors:** `404` if the split session does not exist.

### `POST /exams/{exam_id}/imports/auto-split/{split_token}/retry`

Requeues a `failed` (or `ready`) auto-split job using the PDF that is already staged.

- **Access:** Needs `tab.upload` (admin).
- **Response:** `200` → `AutoSplitResult`.
- **Errors:** `404` if missing; `409` if already `queued` or `processing`.

### `GET /exams/{exam_id}/imports/auto-split/{split_token}/pages/{index}/thumb`

Returns a small preview of 1-based page `index` for the thumbnail strip: a **JPEG** rendered at 30 dpi (roughly 15 KB,
compared to ~770 KB for the full-size `/image`). Cached in server memory after the first request and cached by the
browser for a day (`Cache-Control: private, max-age=86400`). Click-to-zoom uses `/image`.

- **Access:** Needs `tab.upload` (admin).
- **Errors:** `404` if the token is missing or `index` is out of range.

### `GET /exams/{exam_id}/imports/auto-split/{split_token}/pages/{index}/image`

Returns a full-size PNG preview (`image/png`) of 1-based page `index` from the staged PDF so an admin can visually
check proposed page boundaries and roll numbers.

- **Access:** Needs `tab.upload` (admin).
- **Errors:** `404` for an invalid token, missing session, or out-of-range page.

### `POST /exams/{exam_id}/imports/auto-split/{split_token}/commit`

Finalizes an auto-split session: slices the staged PDF into per-student submissions, assigns the specified TAs, deletes
the temporary staged PDF, and returns `ImportResult`.

- **Access:** Needs `tab.upload` (admin).
- **Body:** `{"items": [{"student_external_id": str, "student_name": str, "first_page": int, "last_page": int, "ta_ids": [int]}]}`.
- **Errors:** `404` exam or split session not found; `422` empty or duplicate `student_external_id`, invalid or
  overlapping page ranges, or unknown/inactive TA.

---

## Grading control

Nothing is graded automatically on import: papers remain in `uploaded` until an admin explicitly queues grading for a
single paper (`regrade`), a selected batch (`bulk/grade`), or the entire exam (`queue`).

Queueing and regrading endpoints require `papers.manage` (admin). `GET /grader/status` and `POST /grader/usage` are
always admin-only.

### `POST /exams/{exam_id}/queue`

"Grade everything": queues every `uploaded` or `failed` submission in the exam.

- **Response:** `200` → `{"queued": 3}`.
- **Errors:** `404` exam not found; `409` if the exam has no rubric.

### `POST /submissions/{submission_id}/regrade`

Sends a finished or failed submission back to the grading queue—and also starts grading an `uploaded` paper for the
first time. When grading finishes, Claude's previous grades are replaced.

- **Body:** Send `{}` for defaults.

| Field | Default | Meaning |
|---|---|---|
| `rubric_version` | `null` | Specific rubric version to grade against; `null` uses the latest when the job runs |
| `force` | `false` | Allow discarding grades a TA has already reviewed or edited |

- **Response:** `200` → `{"queued": 1}`.
- **Errors:** `404` submission not found; `409` no rubric, already `queued`/`grading`, or TA-reviewed grades exist with
  `force` set to `false`; `422` unknown `rubric_version`.

### `POST /grades/{grade_id}/regrade`

**Re-evaluates a single question** after the paper's initial full evaluation (which determines which pages contain that
question). Only those pages—or all pages if none were matched—and only that single question are sent to the grader.

While the worker job waits or runs, the grade shows `regrade_status` (`queued` or `processing`) and
`regrade_rubric_version`. On completion, the grade moves to the chosen rubric version (`rubric_version`, `max_points`,
and question text update), the new AI result replaces the old one, `final_*` is cleared, `status` resets to `pending`,
and `version` increments (so an open review receives the usual `409`). If the paper was `reviewed`, it moves back to
`ready_for_review`. If the job fails, the grade keeps its previous values and sets `regrade_status: "failed"` with
`regrade_error`; call this endpoint again to retry.

- **Access:** Needs `papers.manage` (admin).
- **Body:** Send `{}` for defaults.

| Field | Default | Meaning |
|---|---|---|
| `rubric_version` | `null` | Rubric version containing the same question number; `null` uses the latest |
| `force` | `false` | Allow discarding a TA's review of this question |

- **Response:** `200` → `{"queued": 1, "rubric_version": 2}`.
- **Errors:** `404` grade not found; `409` paper is not yet evaluated (or is queued/grading), this question is already
  being re-evaluated, or it is TA-reviewed while `force` is `false`; `422` unknown `rubric_version` or the question does
  not exist in that version.

### `POST /submissions/bulk/regrade-questions`

**Re-evaluates chosen questions across multiple selected papers**, behaving like `POST /grades/{grade_id}/regrade` for
each matching grade.

A question is **skipped** (counted, not treated as an error) if its paper is not evaluated yet or is currently
queued/grading, if the question is already being re-evaluated, if it does not exist in the target rubric version, or if
a TA has reviewed it while `force` is `false`.

- **Access:** Needs `papers.manage` (admin).
- **Body:**

| Field | Default | Meaning |
|---|---|---|
| `submission_ids` | required | Target papers |
| `question_numbers` | required, at least one | Question numbers to re-evaluate in each paper (e.g. `["1", "2a"]`) |
| `rubric_version` | `null` | Target rubric version; `null` uses the latest |
| `force` | `false` | Also re-evaluate questions a TA has reviewed (discards their review) |

- **Response:** `200` → `{"queued": 3, "skipped": 1, "papers": 2, "rubric_version": 2}` (`rubric_version` is `null` if
  the selected papers span exams with different latest versions).
- **Errors:** `404` if any submission id is unknown; `422` unknown `rubric_version` or empty `question_numbers`.

### `POST /submissions/bulk/grade`

Queues grading (or regrading) for the selected papers using the latest rubric. Papers already `queued` or `grading` are
skipped, as are papers with TA-reviewed grades unless `force` is `true`.

- **Body:** `{"submission_ids": [3, 4, 9], "force": false}`.
- **Response:** `200` → `{"queued": 2, "skipped": 1}`.
- **Errors:** `404` if any submission id is unknown; `409` if any involved exam has no rubric.

### `GET /grader/status`

Checks whether the grading backend is currently usable.

- **Access:** Admin.
- **Response:** Always `200`:

```json
{"provider": "claude_runner", "ready": false, "auth_method": "none", "plan_quota": true, "detail": "Not logged in"}
```

`plan_quota` is `false` when authenticating with an API key (`ANTHROPIC_API_KEY`): API keys have per-minute rate limits
rather than a Claude plan quota, so the Admin page hides its **Models** section. On misconfiguration (such as a missing
runner token), it returns `{"ready": false, "detail": "…"}`.

### `POST /grader/usage`

**Checks remaining quota right now** by sending one tiny, tool-less Haiku request through the grading backend. Because
this consumes a sliver of quota, it is a `POST`—the web UI calls it only when an admin clicks *Check quota* on the Admin
page.

- **Access:** Admin.
- **Response:** `200` → `UsageOut`:

```json
{"source": "subscription", "model": "haiku", "checked_at": "2030-01-01T12:00:00+00:00",
 "windows": [
   {"key": "five_hour", "label": "Session (5-hour)", "used_percent": 23.5, "resets_at": "2030-01-01T17:00:00+00:00", "status": "allowed", "detail": null},
   {"key": "seven_day", "label": "Weekly (7-day)",   "used_percent": 41.0, "resets_at": "2030-01-04T09:00:00+00:00", "status": "allowed", "detail": null}]}
```

- `source: "subscription"` (Claude Pro/Max login): reports the plan's **session (5-hour)** and **weekly (7-day)**
  limits read from `rate_limit_event` messages printed by the Claude CLI. Some plans also report per-model weekly
  windows (Opus, Sonnet).
- `source: "api_key"` (`ANTHROPIC_API_KEY` set in the `claude` container, or `GRADER_PROVIDER=anthropic_api`): sends a
  1-token Messages API request and converts `anthropic-ratelimit-*` headers into **requests**, **tokens**,
  **input tokens**, and **output tokens per minute** windows, with `detail` like `"45 of 50 left"` and `resets_at` from
  the header.
- `used_percent` is `0`–`100`, or `null` when only `status` is available. `status` is `allowed`, `allowed_warning`, or
  `rejected`.

- **Errors:** `502` if the check cannot run (not signed in, rejected API key, unreachable runner, or no limit info
  returned).

---

## Review and export

These endpoints power the TA review screen (viewing pages, approving or overriding grades, marking papers complete) and
export finished grades and annotated PDFs.

### `GET /submissions/{submission_id}/detail`

Returns everything the review screen needs in one payload: `SubmissionOut` fields plus `error`, `pages`, `grades`, and
`rubric_versions`. Grades are sorted numerically by question number (so `2` precedes `10`, and `2a` follows `2`).

- **Access:** Any (scoped).
- **Response:** `200` → `SubmissionDetail`:

```json
{"id": 7, "status": "ready_for_review", "error": null, "overall_confidence": 0.82, "...": "…",
 "pages": [
   {"index": 1, "question_numbers": ["1"], "transcription": "Q1. Speed = 100 m / 20 s = 5 m/s", "confidence": 0.95},
   {"index": 2, "question_numbers": ["2"], "transcription": "…", "confidence": 0.95}],
 "grades": [
   {"id": 42, "question_id": 11, "question_number": "1", "question_text": "Average speed?",
    "expected_answer": "5 m/s", "criteria": [{"description": "correct result", "points": 1}], "max_points": 2,
    "ai_score": 2, "ai_feedback": "Correct.", "ai_note": "", "ai_confidence": 0.95,
    "final_score": null, "final_feedback": null, "status": "pending", "version": 1, "reviewed_by": null,
    "rubric_version": 1, "regrade_status": null, "regrade_error": null, "regrade_rubric_version": null}],
 "rubric_versions": [1]}
```

- `rubric_version` is the rubric version that specific question was evaluated on (questions can differ after
  single-question re-evaluations). `rubric_versions` lists the distinct versions used on the paper (also included in
  `GET /submissions`).
- `ai_*` fields are never overwritten by a TA (they change only when that question is re-evaluated). `final_*` fields
  hold the TA's decision (`null` until reviewed).

### `GET /submissions/{submission_id}/pages/{index}/image`

Returns the rendered PNG (`image/png`) for 1-based page `index`, cached privately for one hour
(`Cache-Control: private, max-age=3600`).

- **Access:** Any (scoped).
- **Errors:** `404` if the page or submission is missing or not visible to the caller.

### `PATCH /grades/{grade_id}`

Saves a TA's decision on one question using optimistic locking (`version`).

- **Access:** Any (scoped).
- **Body:**

| Field | Notes |
|---|---|
| `version` | Required. The `version` you last read |
| `final_score` | Number between `-max_points` and `max_points` (negative marking is allowed) |
| `final_feedback` | Text |

To **approve** Claude's grade as-is, send its `ai_score` and `ai_feedback` unchanged—the grade becomes
`status: "reviewed"`. Sending any other value marks it `"overridden"`. On success, `version` increments by `1` and
`reviewed_by`/`reviewed_at` are updated.

Note that `ai_note` is Claude's internal note to the reviewing TA (e.g., unclear handwriting or an accepted alternative
method). It appears only on the review screen and is excluded from student-facing feedback and CSV/PDF exports.

See the sequence diagram in [workflows.md#5](workflows.md#5-review-and-edit-conflicts).

- **Response:** `200` → `GradeOut`.
- **Errors:**

| Status | When |
|---|---|
| `404` | Grade missing or its submission is not visible to you |
| `409` | Submission is not `ready_for_review`/`reviewed` (`detail` is a string) |
| `409` | **Stale version:** someone else saved first. `detail` is `{"message": …, "current": <GradeOut>}`; re-send with `current.version` |
| `422` | Score is above `max_points` or below `-max_points` |

### `POST /grades/{grade_id}/unapprove`

Reverts a reviewed or overridden grade back to Claude's suggestion: clears `final_*` and reviewer fields, resets
`status` to `pending`, and increments `version`. If the paper was marked `reviewed`, it moves back to
`ready_for_review`.

- **Access:** Any (scoped).
- **Body:** `{"version": int}`.
- **Response:** `200` → `GradeOut`.
- **Errors:** `404` if missing or not visible; `409` if the submission is not reviewable, or if `version` is stale
  (returns `{"message", "current"}` just like `PATCH /grades/{grade_id}`).

### `POST /submissions/{submission_id}/complete`

Approves every grade still in `pending` using Claude's values (`final_*` = `ai_*`, reviewer = caller) and marks the
paper `reviewed`. This operation is idempotent.

Even without calling this endpoint, a paper's status stays in sync with its grades automatically: saving or approving
the last pending grade marks it `reviewed`, and un-approving any grade returns it to `ready_for_review`.

- **Access:** Any (scoped).
- **Response:** `200` → `SubmissionOut`.
- **Errors:** `404` if missing or not visible; `409` if the submission is not reviewable or has no grades.

### `GET /exams/{exam_id}/export.tsv`

Downloads all grades for the exam as a **tab-separated** file (`text/tab-separated-values; charset=utf-8`,
`Content-Disposition: attachment; filename="exam-{id}-grades.tsv"`), with one row per paper. This replaced the former
`export.csv`, which no longer exists.

**Column order:**
1. `student_id`, `name`
2. One `Q<number>` score column per question (latest rubric)
3. `total`, `status`, `ta_names`, `ta_emails`
4. One `Q<number> feedback` column per question

Scores and totals come before feedback so column positions stay predictable for spreadsheet formulas.
- `ta_names` and `ta_emails` list assigned TAs separated by `; ` in matching order (a TA without a name shows their
  email in both).
- Each question's score and feedback use the TA's `final_*` value when set, falling back to Claude's `ai_*` value. The
  paper's `status` shows whether review is complete.
- Free text (names, ids, feedback) is sanitized for plain parsing: tabs become spaces and line breaks become ` | `
  (commas are ordinary text; cells containing double quotes are quoted normally).
- Text cells starting with `=`, `+`, `-`, or `@` are prefixed with `'` to prevent spreadsheet formula injection.

- **Access:** Needs `papers.manage` (admin).
- **Errors:** `404` exam not found.

```sh
curl -s -b jar -o grades.tsv $API/exams/1/export.tsv
```

### `GET /submissions/{submission_id}/raw.pdf`

Downloads the **original scan** (`application/pdf`) exactly as uploaded, regardless of whether the paper has been
graded.

- **Access:** Any (scoped).
- **Errors:** `404` if the submission is missing, not yours, or its PDF file is not found.

### `GET /submissions/{submission_id}/view.pdf`

Serves the original scan inline for the review screen's PDF viewer (`application/pdf`, `Content-Disposition: inline`,
`Accept-Ranges: bytes`, cached privately for one hour). Works for papers in any status (always unannotated).

Supports a single `Range: bytes=a-b` header (including `a-` and `-n`), replying **206** with `Content-Range` so the
viewer can render the first page before downloading the entire file. A malformed, multi-part, or unsatisfiable range
returns **416** with `Content-Range: bytes */<size>`.

- **Access:** Any (scoped).
- **Errors:** `404` if missing, out of scope, or the PDF file is not found.

### `GET /submissions/{submission_id}/export.pdf`

Downloads the **graded PDF** (`application/pdf`). If the paper has not been graded yet (`uploaded`, `queued`,
`grading`, or `failed`), this returns the **original scan** instead (same as `raw.pdf`).

Once graded (`ready_for_review` or `reviewed`), each page is extended to the right so question scores and comments
(`final_*` when reviewed/overridden, otherwise `ai_*`) sit beside the corresponding answers without covering the
student's work. Any question not matched to a page is placed on the last page. A **marks summary page** is prepended
at the same size as the first page, showing the exam name, student, total marks obtained out of the maximum, and a
per-section breakdown (the part of each question number before the first `.`, so `II.3` belongs to Section II; numbers
without a dot are grouped together).

- **Access:** Any (scoped).
- **Errors:** `404` if missing, not yours, or its PDF file is not found.

```sh
curl -s -b jar -o paper.pdf $API/submissions/7/export.pdf
```

### `GET /exams/{exam_id}/export.zip`

Downloads a ZIP archive (`application/zip`, `Content-Disposition: attachment; filename="exam-{id}-papers.zip"`) with one
PDF (`<student_id>.pdf`) per submission. Graded papers include annotations and the marks summary front page; ungraded
papers are included as original scans (the same rule as `export.pdf`).

TAs receive only the papers assigned to them (a locked exam can still be downloaded).

- **Access:** Needs `papers.download` (admin and TA).
- **Query (both optional):**

| Param | Meaning |
|---|---|
| `ids` | Comma-separated submission ids to include (used by the web UI's selection) |
| `raw` | `true` exports the **original scans** of every paper (or of `ids`), with no marks or summary page |

- **Errors:** `404` exam not found (or a TA has no papers assigned in it); `422` for malformed `ids`.

```sh
curl -s -b jar -o papers.zip $API/exams/1/export.zip
```

---

## Moodle export

These four endpoints populate a Moodle assignment's **offline grading worksheet** and build **feedback-file ZIPs**
ready for upload back into Moodle. All four require `papers.manage` (admin) and accept the same `multipart/form-data`
fields. Nothing is stored between requests—each call supplies the worksheet and options fresh.

| Field | Meaning |
|---|---|
| `worksheet` | CSV downloaded from Moodle (UTF-8, English column names, max 5 MB). Must include `Identifier` and `Grade` columns |
| `match_column` | Column holding the student ID. If omitted, picks the column matching the most students in the exam (full cell, prefix before `@`, or one whitespace-separated token) |
| `overwrite` | `true` replaces grades and feedback already present in the worksheet. Default `false` |
| `include_unreviewed` | `true` also exports papers containing grades no TA has reviewed yet. Default `false` |
| `scale` | `true` rescales each total to the worksheet's `Maximum Grade`. Default `false` |
| `exclude` | Comma-separated `Identifier` values to leave untouched |

**Scoring and skipping rules:**
- Each paper's mark is the sum of its questions' `final_score` (falling back to `ai_score`), rounded to 2 decimals; a
  total below zero is clamped to `0`.
- Only `Grade` and `Feedback comments` change on rows that receive a mark; all other cells are returned untouched.
  Feedback is formatted as HTML, one line per question.
- With `overwrite` off, a row with a different existing grade is left alone, and existing feedback on any row is left
  alone.
- A row receives no mark when it is excluded, has no matching paper, matches the same paper as another row, has
  `Grade can be changed` = `No`, or when the paper is not graded, not reviewed, missing a mark on a question, exceeds
  the maximum grade, or has a non-numeric existing grade.

**Shared errors on all four endpoints:** `404` exam not found; `413` worksheet exceeds 5 MB; `422` not a valid grading
worksheet or unknown `match_column`.

### `POST /exams/{exam_id}/moodle/preview`

Previews how the worksheet will be updated without generating downloads.

- **Response:** `200` → `{columns, match_column, max_grade: {worksheet, exam}, rows, only_in_worksheet, only_in_exam, warnings}`.
  - `match_column` is `null` if no column matched; `max_grade.worksheet` is `null` without a `Maximum Grade` column.
  - Each entry in `rows` (every worksheet row) is
    `{identifier, name, student_id, submission_id, state, reason, current_grade, new_grade, reviewed}`.
  - `state` is `new` (no grade yet), `unchanged` (same grade), `override` (different grade will be replaced), `kept`
    (different grade stays), or `skipped` (see `reason`).
  - `only_in_worksheet` contains `[{identifier, name, student_id}]`.
  - `only_in_exam` contains `[{submission_id, student_id, name}]`.

### `POST /exams/{exam_id}/moodle/worksheet`

Downloads the filled grading worksheet CSV (`text/csv`, `exam-{id}-moodle-grades.csv`) for Moodle's *Upload grading
worksheet*.

- **Response:** `200` → `text/csv`.

### `POST /exams/{exam_id}/moodle/chunks`

Renders the annotated PDFs (for rows in state `new`, `unchanged`, or `override`) and plans how to split them into ZIP
archives of at most 100 MB (`10^8` bytes) each, in worksheet order.

- **Response:** `200` → `{plan, parts: [{part, filename, size_bytes, count}], too_large: [{identifier, name, size_bytes}]}`.
  PDFs listed in `too_large` are bigger than the limit on their own and fit in no ZIP.
- **Exact sizes:** `size_bytes` for each part is exact—annotated PDFs are rendered deterministically (no fresh PDF
  `/ID` per render) and stored uncompressed inside the ZIP, so the downloaded file matches `size_bytes` byte for byte.
- **Errors:** `409` if a scan file is missing.

### `POST /exams/{exam_id}/moodle/feedback.zip`

Downloads one planned feedback-file ZIP for Moodle's *Upload multiple feedback files in a zip* (the Moodle assignment
must have **Feedback files** enabled).

Files inside the ZIP are named `<Full name>_<participant number>_assignsubmission_file_<student_id>.pdf`. Underscores
in a name are converted to spaces, and any row whose `Identifier` contains no participant number receives no file.

- **Query:** `part` (1-based).
- **Optional form field:** `plan` (returned by `/chunks`).
- **Response:** `200` → `application/zip`.
- **Errors:** `404` no such part; `409` if `plan` no longer matches (marks or papers changed) or a scan file is missing.

```sh
curl -s -b jar -H 'origin: https://localhost:8443' -F worksheet=@grades.csv -F overwrite=false \
     -o part1.zip "$API/exams/1/moodle/feedback.zip?part=1"
```

---

## Health

### `GET /health`

Simple liveness check.

- **Access:** Public.
- **Response:** `200` → `{"status": "ok"}`.

### `GET /ready`

Readiness check: runs `SELECT 1` against the database (`/health` only says the process is up).

- **Access:** Public.
- **Response:** `200` → `{"status": "ready"}`; `503` if the database does not answer.

---

## Appendix: Claude runner (internal)

The `claude` container exposes a small internal HTTP service on port `9000` (reachable only on the internal network,
called by the worker and API). It has no OpenAPI/Swagger schema. Protected endpoints require
`Authorization: Bearer <CLAUDE_RUNNER_TOKEN>`, and the runner refuses to start without a token configured.

| Endpoint | Auth | Purpose |
|---|---|---|
| `GET /health` | none | Liveness check |
| `GET /status` | bearer | `{"ready": bool, "auth_method": …, "detail": …}` from `claude auth status` |
| `POST /usage` | bearer | Runs one tiny Haiku request to report plan or API-key rate limits (same body as `POST /grader/usage`) |
| `POST /run` | bearer | Runs `claude -p` on the supplied page images and prompt |

`POST /run` accepts `multipart/form-data`:

| Field | Rules |
|---|---|
| `model` | `[A-Za-z0-9._:\-\[\]]{1,100}` |
| `prompt` | ≤ 50,000 characters; passed on stdin |
| `timeout` | Seconds, `1`–`3600`, default `600` |
| `files` | Up to 400 files; **names must be `page-<n>.png` or `rubric.json`** and unique; total size ≤ `CLAUDE_RUNNER_MAX_REQUEST_MB` |

Callers cannot pass arbitrary CLI flags—the runner pins them server-side to a read-only configuration.

- **Responses:**
  - `200` → `{"returncode": int, "stdout": str, "stderr": str}` (the CLI's own exit code is in `returncode`).
  - `401` invalid token.
  - `413` request too large.
  - `422` invalid model or file names.
  - `502` CLI could not be started.
  - `504` timed out.
