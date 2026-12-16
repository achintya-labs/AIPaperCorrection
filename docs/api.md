# API reference

48 endpoints on the FastAPI service, plus 3 internal endpoints on the Claude runner
([appendix](#appendix-claude-runner-internal)). The machine-readable spec is [`openapi.json`](openapi.json),
regenerated with `python scripts/export-openapi.py`. The running API also serves Swagger UI at `/docs`
(development port only).

- [Conventions](#conventions)
- [Auth](#auth) · [Exams and rubrics](#exams-and-rubrics) · [Students](#students) · [Submissions](#submissions)
  · [Import](#import) · [Grading control](#grading-control) · [Review](#review-and-export)
  · [Moodle export](#moodle-export) · [Health](#health)

## Conventions

**Base URL.** Browsers use `/api/...` on the web service, which proxies to the API with the prefix removed. No host port
reaches the API directly: in sso mode everything goes through the gateway (`https://<DOMAIN>:5904/api`, after signing in), in
local mode through the nginx proxy (`https://localhost:8443/api`; add `-k` to curl for the self-signed certificate). The examples
below use `API=https://localhost:8443/api` (local mode) and add two things the web service's CSRF check wants on non-GET requests:
an `Origin: https://localhost:8443` header and, for body-less POSTs, `Content-Type: application/json`.

**Authentication (local mode).** `POST /auth/login` sets an HttpOnly cookie named `session` (a signed JWT). Send it back on
every call. With curl keep a cookie jar:

```sh
API=https://localhost:8443/api
curl -s -c jar -H 'content-type: application/json' \
     -d '{"email":"admin@example.com","password":"…"}' $API/auth/login
curl -s -b jar $API/auth/me
```

**Roles.**

| Role | Can |
|---|---|
| `admin` | everything |
| `ta` | **read-only** view of each assigned exam: the Papers tab (marks, status, assigned TAs), the Rubric and the **Overview** (statistics, plots, export); and review the papers assigned to them. No grading, assignment, edits, deletion or imports; they can download the PDFs (ZIP) of their own papers; the Papers tab shows the per-paper download icon only on papers assigned to them. Sees exams, papers and the rubric **only for exams where a paper is assigned to them** |

Roles are mapped to **permissions** in `api/app/permissions.py` (one table; a new role is one entry there). `GET /auth/me`
returns the caller's `permissions`, which the web app uses to show pages and tabs, and each endpoint below that says
"Needs `x`" refuses roles without that permission (403). Per-exam tabs are *view* permissions: `tab.papers`, `tab.rubric`,
`tab.upload`, `tab.overview`, `tab.advanced`. Changing things is separate: `papers.manage` (grade, assign, delete, edit students,
export the grades TSV) and `rubric.edit`. The rest are `papers.download` (PDF ZIP of papers; admin, TA), `exams.view`, `exams.create`, `exams.delete` and `overview.export`.
User management, `GET /grader/status` and `POST /grader/usage` stay admin-only whatever the table says.

"any" in the tables below means any signed-in user. A TA asking for a submission or grade that is not theirs gets
**404** (not 403), the same as for one that does not exist.

**Errors.** Bodies are JSON.

| Status | Meaning | Body |
|---|---|---|
| 401 | Missing, invalid or expired session, or user deactivated | `{"detail": "Not authenticated"}` |
| 403 | Signed in but not allowed | `{"detail": "Admin only"}` (user management, grader status), or `{"detail": "You don't have permission to do that"}` (permission-gated endpoints) |
| 404 | Not found, or not visible to you | `{"detail": "…"}` |
| 409 | State conflict (details per endpoint) | `{"detail": "…"}`, or for stale grade edits `{"detail": {"message": "…", "current": {…grade…}}}` |
| 413 | Upload too large | `{"detail": "name.pdf exceeds 100 MB"}` |
| 422 | Validation error | `{"detail": "…"}` for business rules, or FastAPI's list `{"detail": [{"loc": ["body","email"], "msg": "…", "type": "…"}]}` |

**Password rules.** Wherever a new password is set (create user, change, reset): **at least 8 characters and at most
72 bytes** (bcrypt ignores anything beyond 72 bytes, so longer passwords are rejected instead of silently truncated).
**Sessions.** There is no API session of its own: the browser holds the Tinyauth session cookie, and every request is checked against Tinyauth with it (see [Auth](#auth)). Role changes and removal from the LDAP groups apply within seconds.

**Types.** `SubmissionStatus` = `uploaded | queued | grading | ready_for_review | reviewed | failed`.
`GradeStatus` = `pending | reviewed | overridden`. `Role` = `admin | ta`. Confidences are numbers from 0 to 1.

---

## Auth

Sign-in is **Tinyauth** (the gateway's login portal) plus **LDAP** (LLDAP) for who is allowed in. The API has no login endpoint and no passwords.
On every request it forwards the browser's `Cookie` header to Tinyauth (`GET /api/context/user`) and believes only the answer; identity headers
sent by a client are ignored. An **LDAP login** is then looked up in LDAP by the **uid** it signed in as (never by its `mail`, which could be edited);
any other provider (Google, ...) by the email Tinyauth returns. Members of the admin / TA group are admins / TAs, anyone else
gets **403** "Your account is not enrolled in Paper Grader". No cookie, or one Tinyauth rejects, is **401**; an unreachable Tinyauth or directory is
**503** (the API logs the reason). The answer is cached for a few seconds per cookie.
**Tinyauth's CSRF guard.** Newer Tinyauth builds (the `nightly` after 5.2.0) answer a bare `GET /api/context/user` or `POST /api/user/logout` with a
**403 "Forbidden"** unless the request carries Tinyauth's CSRF cookie and an `x-csrf-token` header (browsers have both; the API forwarded only the session
cookie). The API therefore retries a 403 once: it calls `GET /api/context/app` with the visitor's cookie, takes the token from `app.csrf` and the
CSRF cookie from `Set-Cookie`, and repeats the call with both. Tinyauth 5.2.0 never answers 403, so nothing changes there. The `users` table is only a cache kept in step with LDAP, so people are added, renamed,
promoted and removed in LLDAP (not through this API).

### `POST /auth/logout`
Public (needs only the Tinyauth cookie, so it also works for someone who is signed in but not enrolled). **Ends the Tinyauth session** (the API calls Tinyauth's logout with the visitor's cookie) and passes on
Tinyauth's `Set-Cookie`, which clears the cookie in the browser. **204**, also without a cookie (nothing to end). **503** if Tinyauth can't be reached. Newer Tinyauth builds also need the CSRF cookie and token on this POST; the API adds them (see [Auth](#auth)), and without that the cookie would never be cleared.

### `GET /auth/me`
Any. **200** → `UserOut`. **401** if not signed in, **403** if signed in but not enrolled, **409** if the person's email is already held by another account that still exists in the directory.

```json
{"id": 1, "email": "admin@example.com", "name": "Admin", "role": "admin", "permissions": ["exams.create", "…"], "password_change": true}
```
`password_change` says whether this server lets people change their own password (`PASSWORD_CHANGE_ENABLED`, default on); the Account page shows its form only then.

### `POST /auth/password`
Any signed-in, enrolled person, for **their own** LDAP password. Body `{"current_password": str, "new_password": str}` (the new one at least 8 characters, at most 1024). The API binds to the
directory **as that person** with `current_password`, which proves it, and sends the standard password-modify request (RFC 3062) on that connection; the read-only account is never used and the
password is not stored or logged. **204** on success.
**400** the current password is wrong. **403** password changes are turned off (`PASSWORD_CHANGE_ENABLED=false`), or not enrolled. **409** the account has no directory login. **422** the new password equals the
current one, is shorter than 8 characters, or was refused by the directory (its own words are in `detail`). **429** after 5 wrong current passwords within 15 minutes for that person (with `Retry-After`; counted per API
process, in memory, and cleared by a successful change). **503** the directory can't be reached. A person who only signs in with Google can use this too if they also have an LDAP password.

### `GET /auth/people`
Needs `tab.papers` (admin and TA). **200** → `UserOut[]` of the **active** people (id, email, name, role, permissions; nothing about
their activity or account state), so the Papers tab can name the TAs assigned to each paper for roles that can't call `GET /auth/users`.

### `GET /auth/users`
Admin. **200** → `UserAdminOut[]` ordered by id: the LDAP directory (enrolled people; the cache is synced first so everyone has an id for TA assignment) with each account's state and activity.

```json
{"id": 2, "email": "ta1@school.edu", "name": "Tess", "role": "ta",
 "active": true, "assigned_papers": 12, "reviewed_grades": 31}
```

---

## Exams and rubrics

### `GET /exams`
Any, **scoped**: admins get every exam; a TA gets only exams in which at least one paper is assigned to them (so their
exam selector never lists exams they don't grade). The list follows assignment changes immediately.
**200** → `ExamOut[]`: `{"id": 1, "name": "Midterm", "model_override": null, "ta_locked": false}`.

### `POST /exams`
Needs `exams.create` (admin). Body `{"name": str, "model_override": str | null}`. **201** → `ExamOut`. `model_override` is a model id used
instead of `CLAUDE_MODEL` for this exam's papers (applies to papers graded from then on).

### `PATCH /exams/{exam_id}`
Needs `tab.advanced` (admin). Body is the same as create and **replaces `name` and `model_override`** (send `name` every time; omitting `model_override`
sets it to `null`). `ta_locked` (bool) is the TA lockout: omit it to leave it unchanged. While `true`, TAs can still view the exam, its
papers and download them, but cannot grade: its papers vanish from their queue (`GET /submissions`, `scope=mine`), and grade edits, approve/reset and
complete are refused with **403**. `GET /submissions/{id}/detail` returns `"locked": true` for them. Admins are unaffected; papers, grades and the
grading queue are kept, and `false` restores grading. **200** → `ExamOut`. **404**.

### `POST /exams/{exam_id}/rubrics`
Needs `rubric.edit` (admin). Creates a **new rubric version** (rubrics are never edited in place; version = previous + 1).
Body:

```json
{"questions": [
  {"number": "1", "text": "Average speed?", "max_points": 2, "expected_answer": "5 m/s",
   "criteria": [{"description": "correct formula", "points": 1}, {"description": "correct result", "points": 1}]},
  {"number": "2a", "max_points": 3}
]}
```

`questions` needs at least one; `number` is a string and unique within the rubric; `max_points` > 0; each criterion
`points` may be negative (a deduction), and the **positive** criteria points of a question must sum to at most its `max_points`.
**201** → `RubricOut` `{id, exam_id, version, questions[{id, number, text, max_points, expected_answer, criteria}]}`.
**404** exam. **422** duplicate numbers, criteria over max, or schema errors.

### `POST /exams/{exam_id}/rubric.pdf`
Needs `rubric.edit` (admin). Generates a **PDF of the rubric on the fly** from the JSON you send, so unsaved editor changes can be printed too.
Nothing is stored. Body: the same as `POST /exams/{id}/rubrics`, plus an optional `"version"` shown in the header
(omit it for a draft): `{"version": 3, "questions": [...]}`. **200** → `application/pdf` (`rubric-exam-{id}-v3.pdf`, or
`…-draft.pdf`): exam name, question count and total marks, then per question its number, marks, text, expected answer and
criteria (with `+`/`-` points). **404** exam. **422** same rules as saving a rubric (no questions, duplicate numbers, criteria above max).

### `GET /exams/{exam_id}/rubric`
Needs `tab.rubric` (admin and TA), scoped like `GET /exams`. **200** → the **latest** `RubricOut`. **404** if the exam has no rubric, and also, for a
TA, if none of its papers are assigned to them (the rubric contains the model answers, and an unassigned exam looks
exactly like a missing one).

### `GET /exams/{exam_id}/rubrics`
Needs `tab.rubric`, scoped like `GET /exams/{id}/rubric`. **200** → every rubric version of the exam, newest first: `[{"version": 2, "created_at": "…", "questions": 12, "total_points": 40, "papers": 3}, …]`.
`papers` counts the papers with at least one question evaluated on that version. **404** exam not found / not yours.

### `GET /exams/{exam_id}/rubrics/{version}`
Needs `tab.rubric`, scoped the same. **200** → that version's `RubricOut`, old ones included (versions are immutable, so this is exactly what the papers were evaluated on). **404** no such version.

### `DELETE /exams/{exam_id}`
Needs `exams.delete` (admin). **Permanently deletes an exam**: every rubric version and every paper in it, with their grades, page images,
grading history, assignments and stored PDFs. **204**. Students are kept (they may have papers in other exams).
Query: `force` (bool, default `false`).

| Status | When |
|---|---|
| 404 | No such exam |
| 409 | The exam has papers and `force` is not set. The message gives the paper count and how many TA-reviewed grades they hold, so you know what a forced delete would discard |
| 409 | A paper in the exam is being graded right now. Wait for it to finish (a stuck job is requeued automatically after a while) |

An exam with no papers deletes without `force`. The web UI asks for confirmation and, when papers exist, makes you type
the exam's name.

```sh
curl -s -b jar -X DELETE $API/exams/3                  # refused if it has papers
curl -s -b jar -X DELETE "$API/exams/3?force=true"     # deletes the exam and all its papers
```

### `GET /exams/{exam_id}/overview`
Needs `tab.overview` (admin and TA). **Scoped** like `GET /exams`: a TA gets **404** for an exam none of whose papers are
assigned to them. The statistics cover **every paper of the exam**, not only the caller's. Query: `bin_width` (number > 0,
marks per histogram bar; default is chosen from the data). **200** → `Overview`:

```json
{"exam_id": 1, "exam_name": "Midterm", "total_papers": 4, "max_score": 10.0,
 "graded":   {"count": 3, "mean": 6.0, "std_dev": 1.63},
 "reviewed": {"count": 2, "mean": 5.5, "std_dev": 1.5},
 "bin_width": 5.0, "auto_bin_width": 2.0,
 "bins": [{"start": 0, "end": 5, "graded": 1, "reviewed": 1}, {"start": 5, "end": 10, "graded": 2, "reviewed": 1}]}
```

- `graded`: papers that are `ready_for_review` or `reviewed`, scored with **Claude's** marks (`ai_score`, summed per paper).
- `reviewed`: papers that are `reviewed` (review completed), scored with the **final** marks (`final_score`, else `ai_score`).
  So "Papers graded x/y" is `graded.count / total_papers` and "Papers reviewed z/y" is `reviewed.count / total_papers`.
- `std_dev` is the population standard deviation; `mean` and `std_dev` are `null` for an empty series.
- Bins start at 0 (lower if negative marking produced a negative total) and run to the larger of `max_score` and the top
  score; both series share the same bins. The default width is the Freedman–Diaconis rule (Sturges' when the spread is zero),
  kept between `max_score/30` and `max_score/5` and rounded to 1, 2, 2.5 or 5 × a power of ten.

**404** exam. **422** `bin_width` ≤ 0 or one that would make more than 200 bars.

### `GET /exams/{exam_id}/overview.csv`
Needs `tab.overview` and `overview.export` (admin and TA). The same numbers as a CSV download
(`exam-{id}-overview.csv`): the exam, total papers and max marks; a `statistic,graded,reviewed` block (papers, mean,
std_dev); a blank line; then `bin_start,bin_end,graded,reviewed` rows. Same `bin_width` query and errors as above.

```sh
curl -s -b jar -o overview.csv "$API/exams/1/overview.csv?bin_width=5"
```

---

## Students

Students are created automatically by import; these endpoints are for managing them directly.

### `POST /students`
Needs `papers.manage` (admin). Body is an **array**: `[{"external_id": "1001", "name": "Ann Lee"}]`. Upserts by `external_id` (an existing
student's name is only updated if you send one). **201** → `StudentOut[]` `{id, external_id, name}`.

### `GET /students`
Needs `papers.manage` (admin). **200** → `StudentOut[]` ordered by `external_id`.

### `PATCH /students/{student_id}`
Needs `papers.manage` (admin). Corrects a student's roll number and/or name. Body `{"external_id": "EE24B001", "name": "Ann Lee"}`; send at
least one. **200** → `StudentOut`. **404** no such student. **409** another student already has that roll number.
**422** nothing to change, or an empty roll number.

---

## Submissions

A submission is one student's paper for one exam.

### `GET /submissions`
Any, **scoped**: admins see all, TAs only submissions they are assigned to (the review queue). Query: `exam_id` (int), `status`
(`SubmissionStatus`), both optional, and `scope`: `mine` (default) or `exam`. `scope=exam` needs `exam_id` and `tab.papers` and returns **every
paper of that exam** (for the read-only Papers tab; **404** for a TA not assigned to the exam, **422** without `exam_id`). Opening, reviewing
or downloading a single paper stays limited to the caller's own papers either way. **200** → `SubmissionOut[]` ordered by id:

```json
{"id": 7, "exam_id": 1,
 "student": {"id": 3, "external_id": "1001", "name": "Ann Lee"},
 "ta_ids": [2, 5], "status": "ready_for_review",
 "overall_confidence": 0.82,
 "grades_total": 4, "grades_reviewed": 1, "min_confidence": 0.55,
 "score_total": 14.5, "max_score": 20.0}
```

`grades_total`/`grades_reviewed` count grades and those no longer `pending`; `min_confidence` is the lowest
per-question AI confidence; `score_total`/`max_score` sum the effective scores (`final_score` when set, else
`ai_score`) and question `max_points`. These five are only filled in by this list endpoint (they are `0`/`null`
elsewhere).

### `GET /submissions/{submission_id}`
Any, scoped. **200** → `SubmissionOut`. **404** if missing or not yours.

### `PUT /submissions/{submission_id}/assignment`
Needs `papers.manage` (admin). Body `{"ta_ids": [2, 5]}`: **replaces** the set of assigned TAs (several are allowed; `[]` unassigns
everyone). **200** → `SubmissionOut`. **404** submission. **422** if any id is unknown or inactive.

### `PUT /submissions/bulk/assignment`
Needs `papers.manage` (admin). Assigns TAs to several papers at once. Body `{"submission_ids": [3, 4], "ta_ids": [2, 5], "mode": "replace"}`.
`mode` is `replace` (default: each paper's TAs become exactly `ta_ids`; `[]` unassigns), `add` (keep the current TAs and
add these), `remove` (take these off) or `round_robin` (deal the papers out in turn, by id, across the chosen TAs, adding each to
that paper's existing TAs). **200** → `{"updated": 2}`. **404** if any submission is unknown.
**422** unknown/inactive TA, or `add`/`remove`/`round_robin` with no TAs.

### `POST /submissions/bulk/delete`
Needs `papers.manage` (admin). Permanently deletes several papers (what `DELETE /submissions/{id}` does for one). Body
`{"submission_ids": [3, 4], "force": false}`. All or nothing. **200** → `{"deleted": 2}`. **404** if any id is unknown.
**409** if any is being graded, or any holds TA-reviewed grades and `force` is false.

### `DELETE /submissions/{submission_id}`
Needs `papers.manage` (admin). **Permanently deletes one paper**: its grades, page images, grading history and assignments, and the stored PDF.
The student record stays. **204**. Query: `force` (bool, default `false`).

| Status | When |
|---|---|
| 404 | No such submission |
| 409 | The paper has TA-reviewed grades and `force` is not set. Deleting it discards that work |
| 409 | The paper is being graded right now. This is refused even with `force`, because the worker would otherwise write results for a paper that no longer exists |

```sh
curl -s -b jar -X DELETE $API/submissions/7
curl -s -b jar -X DELETE "$API/submissions/7?force=true"
```

---

## Import

### `POST /exams/{exam_id}/imports`
Needs `tab.upload` (admin). `multipart/form-data`. Two layouts: **one PDF per student** named `<student_id>.pdf`, or **one combined
PDF** with page ranges in the CSV. Preview with `dry_run=true`, then repeat with `dry_run=false`.
Flow diagram: [workflows.md#3](workflows.md#3-import-decision-flow).

| Field | Type | Notes |
|---|---|---|
| `files` | file, repeated | Required. One PDF per student, or exactly one combined PDF |
| `mapping_csv` | file | Optional unless using page ranges. UTF-8, header row |
| `assign` | `csv` \| `round_robin` \| `none` | Default: `csv` if the CSV has any `ta_emails`, otherwise `none` |
| `reviewers_per_paper` | int ≥ 1, default 1 | `round_robin` only; capped at the number of active TAs |
| `dry_run` | bool, default false | `true` validates and previews, saves nothing |

**CSV columns:** `student_id` (required), `name`, `ta_emails` (several separated by `;`; must be active TAs),
and optionally `first_page` + `last_page` (1-based, inclusive; both or neither). Any row with page ranges makes
it a combined import; pages outside every range are skipped, ranges may not overlap or exceed the PDF.

```sh
curl -s -b jar -F files=@1001.pdf -F files=@1002.pdf -F mapping_csv=@map.csv \
     -F assign=round_robin -F reviewers_per_paper=2 -F dry_run=true $API/exams/1/imports
```

**200** → `ImportResult`:

```json
{"dry_run": true, "created": 0, "items": [
  {"student_external_id": "1001", "filename": "1001.pdf", "pages": 6, "status": "ok",
   "detail": "", "ta_emails": ["ta1@school.edu", "ta2@school.edu"], "submission_id": null},
  {"student_external_id": "1002", "filename": "1002.pdf", "pages": null, "status": "error",
   "detail": "Not a readable PDF: …", "ta_emails": [], "submission_id": null}
]}
```

Per item, `status` is `ok`, `conflict` (that student already has a submission for this exam) or `error`; only
`ok` items are saved, the rest are reported and skipped. With `dry_run=false`, `created` is the number saved and
each saved item carries its `submission_id`. New submissions are always `uploaded`; grading is started
separately (see [Grading control](#grading-control)).

**404** exam. **413** a file over `MAX_UPLOAD_MB`. **422** request-level problems: bad CSV, duplicate
`student_id`, bad or overlapping page ranges, combined import without exactly one PDF, round-robin with no
active TAs.

### `POST /exams/{exam_id}/imports/auto-split`
Needs `tab.upload` (admin). `multipart/form-data` with `file` (one combined PDF) and an optional **roster** `roll_numbers_csv` that limits
Claude to the roll numbers on it. Stages the PDF and queues a background job for the worker (Claude) to propose paper
boundaries (`first_page`, `last_page`) and extract student roll numbers (`student_external_id`) and names. Claude is shown
the top of every page tiled onto a few contact-sheet images, in one request
([how it works](workflows.md#auto-split-of-a-combined-pdf)), so even a 150-page scan takes about half a minute.

**Roster CSV format** (UTF-8, comma-separated; Excel's "CSV UTF-8" is fine):

| Layout | Example |
|---|---|
| one column: roll numbers | `2024CS01` ⏎ `2024CS02` |
| two columns: roll number, name | `2024CS01,Ann Lee` ⏎ `2024CS02,Bo Chen` |

A header row is optional: `roll_number` (also `roll`, `roll_no`, `student_id`, `id`, `registration_number`, `reg_no`), then `name`
(also `student_name`, `full_name`). Blank lines are skipped, values are trimmed, a name may be left empty for some rows, and
quoted values may contain commas. The roster's names help Claude match a paper and are **authoritative afterwards**: a split
whose roll number is on the roster gets the roster's name, and a split with no readable roll number whose name matches exactly
one roster name gets that name's roll number.

Returns `AutoSplitResult` (`split_token`, `filename`, `page_count`, `status`, `error`, `allowed_roll_numbers`, `roll_names`
(roll number → name, only for rows that had one), `splits`, `existing_student_ids`). **404** exam. **413** file over
`MAX_UPLOAD_MB`. **422** invalid PDF, or a roster that fails the format check; the message names the line, for example
`Roster CSV: line 3: roll number '2024CS01' appears twice (first on line 1)`. Checked: empty file, not UTF-8, more than two columns,
an empty roll number, a duplicate roll number, a second-column header that is not a name column, and `;` or tab separators.

### `GET /exams/{exam_id}/imports/auto-split`
Needs `tab.upload` (admin). Lists staged/background auto-split jobs for the exam (`AutoSplitResult[]`, newest first), so the UI can
resume in-progress or completed splits after leaving the page. **404** exam.

### `GET /exams/{exam_id}/imports/auto-split/{split_token}`
Needs `tab.upload` (admin). Polls the status (`queued | processing | ready | failed`) and proposed splits of one auto-split job. **404** missing.

### `DELETE /exams/{exam_id}/imports/auto-split/{split_token}`
Needs `tab.upload` (admin). Discards a staged auto-split job and deletes its temporary PDF. **204**. **404** missing.

### `POST /exams/{exam_id}/imports/auto-split/{split_token}/retry`
Needs `tab.upload` (admin). Requeues a failed (or ready) auto-split job using the already-staged PDF. **200** → `AutoSplitResult`. **404** missing. **409** if already `queued` or `processing`.

### `GET /exams/{exam_id}/imports/auto-split/{split_token}/pages/{index}/thumb`
Needs `tab.upload` (admin). A small preview of 1-based page `index` for the strip of page thumbnails: a **JPEG** rendered at 30 dpi (about
15 KB, against about 770 KB for the full-size `/image`). Kept in server memory after the first request and cached by the
browser for a day (`Cache-Control: private, max-age=86400`). **404** missing token or page out of range. Click-to-zoom uses
`/image`.

### `GET /exams/{exam_id}/imports/auto-split/{split_token}/pages/{index}/image`
Needs `tab.upload` (admin). Returns a PNG preview (`image/png`) of 1-based page `index` from the staged auto-split PDF so the admin
can visually verify the proposed split and roll numbers. **404** invalid token, missing session, or out-of-range page.

### `POST /exams/{exam_id}/imports/auto-split/{split_token}/commit`
Needs `tab.upload` (admin). Body `{"items": [{"student_external_id": str, "student_name": str, "first_page": int, "last_page": int, "ta_ids": [int]}]}`.
Splits the staged PDF into per-student submissions, assigns the specified TAs, deletes the staged PDF, and
returns `ImportResult`. **404** exam or split session. **422** empty/duplicate `student_external_id`, invalid/overlapping page ranges, or unknown/inactive TA.

---

## Grading control

Queueing and regrading need `papers.manage` (admin); `GET /grader/status` and `POST /grader/usage` are admin-only.

Nothing is graded automatically: imported papers stay `uploaded` until an admin starts grading, for one paper
(`regrade`), a selection (`bulk/grade`) or the whole exam (`queue`).

### `POST /exams/{exam_id}/queue`
"Grade everything": queues every `uploaded` or `failed` submission of the exam. **200** → `{"queued": 3}`. **404** exam. **409** if the exam has no rubric.

### `POST /submissions/{submission_id}/regrade`
Sends a finished or failed submission back to the queue; Claude's grades are replaced when it completes.
Body (send `{}` for defaults):

| Field | Default | Meaning |
|---|---|---|
| `rubric_version` | `null` | A specific version; `null` = latest at the time the job runs |
| `force` | `false` | Allow discarding grades a TA already reviewed or edited |

Also starts grading an `uploaded` paper for the first time.

**200** → `{"queued": 1}`. **404** submission. **409** no rubric, already `queued`/`grading`, or TA-reviewed grades
exist and `force` is false. **422** unknown `rubric_version`.

### `POST /grades/{grade_id}/regrade`
Needs `papers.manage` (admin). **Re-evaluates one question** after the paper's first full evaluation, which is what tells the system which pages the question is on:
only those pages (all of them if none were found) and only that question go to the grader. Body (send `{}` for defaults):

| Field | Default | Meaning |
|---|---|---|
| `rubric_version` | `null` | The rubric version to evaluate on (the question with the same number in it); `null` = the latest |
| `force` | `false` | Allow discarding a TA's review of this question |

The job runs on a worker. When it completes the grade moves to the chosen version (`rubric_version`, `max_points` and the question text follow), the AI
result replaces the old one, `final_*` is cleared, `status` is `pending` again and `version` goes up (an open review gets the usual 409); a paper marked `reviewed`
goes back to `ready_for_review`. While it waits or runs, the grade shows `regrade_status` (`queued`/`processing`) and `regrade_rubric_version`; if it fails the grade keeps its
old values and shows `regrade_status: "failed"` with `regrade_error`; ask again to retry.

**200** → `{"queued": 1, "rubric_version": 2}`. **404** grade. **409** the paper is not yet evaluated (or is queued or being graded), the question is already being re-evaluated, or it is TA-reviewed and `force`
is false. **422** unknown `rubric_version`, or the question does not exist in that version.

### `POST /submissions/bulk/regrade-questions`
Needs `papers.manage` (admin). **Re-evaluates the chosen questions in every selected paper**, as `POST /grades/{grade_id}/regrade` does for one. Body:

| Field | Default | Meaning |
|---|---|---|
| `submission_ids` | required | The papers |
| `question_numbers` | required, at least one | The question numbers to re-evaluate in each of them (`["1", "2a"]`) |
| `rubric_version` | `null` | The rubric version to evaluate on; `null` = the latest |
| `force` | `false` | Also re-evaluate questions a TA has reviewed (discards their review) |

A question is **skipped** (counted, not an error) when its paper isn't evaluated yet or is queued or being graded, when the question is already being re-evaluated,
when it does not exist in that rubric version, or, without `force`, when a TA reviewed it. **200** → `{"queued": 3, "skipped": 1, "papers": 2, "rubric_version": 2}`
(`rubric_version` is `null` if the papers belong to exams with different latest versions). **404** if any id is unknown. **422** unknown `rubric_version`, or no question numbers.

### `POST /submissions/bulk/grade`
Starts grading (or regrading) the chosen papers with the latest rubric. Body `{"submission_ids": [3, 4, 9], "force": false}`.
Papers already `queued`/`grading` are skipped, as are papers with TA-reviewed grades unless `force` is true.
**200** → `{"queued": 2, "skipped": 1}`. **404** if any id is unknown. **409** if an exam involved has no rubric.

### `GET /grader/status`
Is the grading backend usable? **200** always:

```json
{"provider": "claude_runner", "ready": false, "auth_method": "none", "plan_quota": true, "detail": "Not logged in"}
```

`plan_quota` is `false` when the backend authenticates with an API key (`ANTHROPIC_API_KEY`): an API key has per-minute rate
limits but no Claude plan quota, so the Admin page hides its **Models** section.

On misconfiguration (e.g. missing runner token) it returns `{"ready": false, "detail": "…"}`.

### `POST /grader/usage`
Admin. **Checks the remaining quota now** by sending one tiny, tool-less Haiku request through the grading backend (so it
uses a sliver of quota, hence `POST`; the web UI calls it only when an admin presses *Check quota* on the Admin page).
**200** → `UsageOut`:

```json
{"source": "subscription", "model": "haiku", "checked_at": "2030-01-01T12:00:00+00:00",
 "windows": [
   {"key": "five_hour", "label": "Session (5-hour)", "used_percent": 23.5, "resets_at": "2030-01-01T17:00:00+00:00", "status": "allowed", "detail": null},
   {"key": "seven_day", "label": "Weekly (7-day)",   "used_percent": 41.0, "resets_at": "2030-01-04T09:00:00+00:00", "status": "allowed", "detail": null}]}
```

- `source: "subscription"` (a Claude Pro/Max login): the plan's **session (5-hour)** and **weekly (7-day)** limits, read from
  the `rate_limit_event` messages the Claude CLI prints. Some plans also report per-model weekly windows (Opus, Sonnet).
- `source: "api_key"` (`ANTHROPIC_API_KEY` set in the `claude` container, or `GRADER_PROVIDER=anthropic_api`): there are no plan
  windows. One 1-token Messages API call returns the `anthropic-ratelimit-*` headers, shown as **requests**, **tokens**,
  **input tokens** and **output tokens per minute**, with `detail` like `"45 of 50 left"` and `resets_at` from the header.
- `used_percent` is 0-100, or `null` if only `status` is known. `status` is `allowed`, `allowed_warning` or `rejected`.

**502** if the check can't run (not signed in, API key rejected, runner unreachable, no limit information returned).

---

## Review and export

### `GET /submissions/{submission_id}/detail`
Any, scoped. Everything the review screen needs. **200** → `SubmissionDetail` (a `SubmissionOut` plus `error`,
`pages`, `grades`). Grades are sorted by question number (numerically, so `2` before `10`, `2a` after `2`).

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

`rubric_version` is the rubric version that question was evaluated on (it can differ per question after single-question re-evaluations), `rubric_versions` the distinct ones for the paper (also in `GET /submissions`).
`ai_*` fields never change after grading, except when that question is re-evaluated; `final_*` are the TA's values (`null` until reviewed).

### `GET /submissions/{submission_id}/pages/{index}/image`
Any, scoped. `index` is 1-based. **200** → `image/png` (`Cache-Control: private, max-age=3600`). **404** page or
submission not found/not yours.

### `PATCH /grades/{grade_id}`
Any, scoped. Save a TA's decision on one question. Body:

| Field | Notes |
|---|---|
| `version` | The `version` you read. Required |
| `final_score` | Number from `-max_points` to `max_points` (negative marking is allowed) |
| `final_feedback` | Text |

`ai_note` is Claude's remark to the reviewing TA (unclear handwriting, an accepted alternative method, …). It is shown in the
review screen only: it is not part of the student-facing feedback and is left out of the CSV and PDF exports.

**Approving** Claude's grade = send its `ai_score` and `ai_feedback` unchanged → `status: "reviewed"`. Any other
values → `"overridden"`. On success `version` increases by 1 and `reviewed_by`/`reviewed_at` are set.
**200** → `GradeOut`.

| Status | When |
|---|---|
| 404 | Grade missing or its submission is not visible to you |
| 409 | Submission is not `ready_for_review`/`reviewed` (`detail` is a string) |
| 409 | **Stale version**: someone saved first. `detail` is `{"message": …, "current": <GradeOut>}`; re-send with `current.version` |
| 422 | Score above `max_points` or below `-max_points` |

Sequence diagram: [workflows.md#5](workflows.md#5-review-and-edit-conflicts).

### `POST /grades/{grade_id}/unapprove`
Any, scoped. Body `{"version": int}`. Takes a reviewed or edited grade back to Claude's suggestion: `final_*` and the reviewer are cleared,
`status` is `pending` again and `version` goes up. A paper marked `reviewed` goes back to `ready_for_review`. **200** → `GradeOut`.
**404**. **409** if the submission is not reviewable, or `version` is stale (body `{"message", "current"}` as for `PATCH /grades/{grade_id}`).

### `POST /submissions/{submission_id}/complete`
Any, scoped. Approves every grade still `pending` as Claude marked it (`final_*` = `ai_*`, reviewer = caller) and marks the paper `reviewed`.
Idempotent. **200** → `SubmissionOut`. **404**. **409** if the submission is not reviewable or has no grades.

A paper's status also follows its grades without this call: saving or approving the last pending grade makes it `reviewed`, and
un-approving any grade makes it `ready_for_review` again.

### `GET /exams/{exam_id}/export.tsv`
Needs `papers.manage` (admin). A **tab-separated** download (`text/tab-separated-values; charset=utf-8`,
`Content-Disposition: attachment; filename="exam-{id}-grades.tsv"`), one line per paper. Columns, in order: `student_id, name`, one
`Q<number>` score column per question (latest rubric), `total, status, ta_names, ta_emails`, then one `Q<number> feedback` column per question.
`ta_names` and `ta_emails` list the paper's assigned TAs, separated by `; ` and in the same order (a TA with no name shows their email in both).
Scores and totals come first so their positions are stable for spreadsheet formulas. A question's score and its feedback each use the
TA's `final_*` value when set, otherwise Claude's `ai_*` value; the paper's `status` tells you whether it was reviewed.
Free text (names, ids, feedback) is made safe for reading by anything: a tab becomes a space and every line break becomes ` | `, so a plain
split on tabs and newlines always gives the right cells (commas are ordinary text; a cell containing a double quote is quoted the usual way).
Text cells that start with `=`, `+`, `-` or `@` are prefixed with `'` to prevent spreadsheet formula injection. **404** exam.
This replaced `export.csv`, which no longer exists.

```sh
curl -s -b jar -o grades.tsv $API/exams/1/export.tsv
```

### `GET /submissions/{submission_id}/raw.pdf`
Any, scoped. The **original scan** exactly as uploaded (`application/pdf`), whether or not the paper is graded.
**404** if missing, not yours, or PDF file not found.

### `GET /submissions/{submission_id}/view.pdf`
Any, scoped. The original scan for the review screen's viewer: `application/pdf`, `Content-Disposition: inline`, `Accept-Ranges: bytes`, cached privately for an hour. It works for
a paper in any status (it is the upload, unannotated). A single `Range: bytes=a-b` (also `a-` and `-n`) answers **206** with `Content-Range`, so the viewer can paint the first page before the
whole file has arrived; a malformed, multi-part or unsatisfiable range answers **416** with `Content-Range: bytes */<size>`. **404** missing paper, file, or out of scope.

### `GET /submissions/{submission_id}/export.pdf`
Any, scoped. The **graded** PDF. If the paper is not graded yet (`uploaded`, `queued`, `grading` or `failed`) it returns
the **original scan** instead, same as `raw.pdf`. Once graded (`ready_for_review` or `reviewed`) it downloads the PDF (`application/pdf`) with each page extended to the right so that
question scores and comments (`final_*` when reviewed/overridden, otherwise `ai_*`) appear beside the pages where
those questions are answered without obscuring the original answer sheet. Any question not matched to a page is
placed on the last page. A **marks summary page** is added in front, the same size as the first page: exam name, student,
total marks obtained out of the maximum, and a breakdown per section (the part of the question number before the first
`.`, so `II.3` is in Section II; numbers without a dot are grouped as one block). **404** if missing, not yours, or PDF file not found.

```sh
curl -s -b jar -o paper.pdf $API/submissions/7/export.pdf
```

### `GET /exams/{exam_id}/export.zip`
Needs `papers.download` (admin, TA). A TA gets only the papers assigned to them (**404** for an exam with none; a locked exam can still be downloaded). Downloads a ZIP archive (`application/zip`, `Content-Disposition: attachment; filename="exam-{id}-papers.zip"`)
containing one PDF (`<student_id>.pdf`) per submission in the exam: graded papers annotated with the marks summary first
page, papers not graded yet as the original scan (the same rule as `export.pdf`). **404** exam.

Query (both optional):

| Param | Meaning |
|---|---|
| `ids` | Comma-separated submission ids: export only those papers (used by the web UI's selection) |
| `raw` | `true`: the **original scans** of every paper (or of `ids`), graded or not: no marks, no summary page |

Bad `ids` → **422**.

```sh
curl -s -b jar -o papers.zip $API/exams/1/export.zip
```

---

## Moodle export

Fills a Moodle assignment's **offline grading worksheet** and builds the **feedback-file ZIPs** to upload back. All four need `papers.manage` (admin) and take the
same `multipart/form-data`. Nothing is stored: each call sends the worksheet and options again.

| Field | Meaning |
|---|---|
| `worksheet` | The CSV downloaded from Moodle (UTF-8, English column names, at most 5 MB). Needs `Identifier` and `Grade` columns |
| `match_column` | Column holding the student ID. Omitted: the column matching the most students of the exam (a whole cell, the part of an address before `@`, or one word of it) |
| `overwrite` | `true`: replace grades and feedback already in the worksheet. Default `false` |
| `include_unreviewed` | `true`: also export papers with grades no TA has reviewed. Default `false` |
| `scale` | `true`: rescale each total to the worksheet's `Maximum Grade`. Default `false` |
| `exclude` | Comma-separated `Identifier` values to leave untouched |

A paper's mark is the sum over its questions of the TA's `final_score`, else Claude's `ai_score`, rounded to 2 decimals; a total below zero becomes 0. Only the `Grade` and
`Feedback comments` cells of rows that get a mark change; every other cell is returned as it was read. Feedback is one line per question, as HTML. With `overwrite` off,
a row with a different grade is left alone, and so is feedback already written on any row. A row gets no mark when it is excluded, has no paper, matches the same paper as another row,
has `Grade can be changed` = `No`, or the paper is not graded, not reviewed, lacks a mark on a question, exceeds the maximum grade, or the existing grade is not a number.

Errors on all four: **404** exam, **413** worksheet too large, **422** not a grading worksheet or unknown `match_column`.

### `POST /exams/{exam_id}/moodle/preview`
**200**: `{columns, match_column, max_grade: {worksheet, exam}, rows, only_in_worksheet, only_in_exam, warnings}`. `match_column` is `null` when no column matches
and `max_grade.worksheet` is `null` without a `Maximum Grade` column. Each of `rows` (every worksheet row) is
`{identifier, name, student_id, submission_id, state, reason, current_grade, new_grade, reviewed}`; `state` is `new` (no grade there yet), `unchanged` (same grade),
`override` (a different grade will be replaced), `kept` (a different grade stays) or `skipped` (see `reason`). `only_in_worksheet` is `[{identifier, name, student_id}]`
and `only_in_exam` is `[{submission_id, student_id, name}]`.

### `POST /exams/{exam_id}/moodle/worksheet`
**200**: the filled CSV (`text/csv`, `exam-{id}-moodle-grades.csv`), for Moodle's *Upload grading worksheet*.

### `POST /exams/{exam_id}/moodle/chunks`
Renders the annotated PDFs and splits them into ZIPs of at most 100 MB (10^8 bytes), in worksheet order. PDFs are made for rows in state `new`, `unchanged` or `override`.
**200**: `{plan, parts: [{part, filename, size_bytes, count}], too_large: [{identifier, name, size_bytes}]}`; `too_large` PDFs fit in no ZIP. **409** a scan file is missing. `size_bytes` of a part is exact: the annotated PDFs are rendered deterministically (no fresh PDF `/ID` per render) and stored in the ZIP uncompressed, so the part you download is that many bytes.

### `POST /exams/{exam_id}/moodle/feedback.zip`
Query `part` (from 1). Optional extra field `plan` (from `/chunks`). **200**: that ZIP, for Moodle's *Upload multiple feedback files in a zip* (the assignment needs
**Feedback files** enabled). Files are named `<Full name>_<participant number>_assignsubmission_file_<student_id>.pdf`; underscores in a name become spaces, and a
row with no number in `Identifier` gets no file. **404** no such part. **409** `plan` no longer matches (marks or papers changed), or a scan file is missing.

```sh
curl -s -b jar -H 'origin: https://localhost:8443' -F worksheet=@grades.csv -F overwrite=false \
     -o part1.zip "$API/exams/1/moodle/feedback.zip?part=1"
```

---

## Health

### `GET /health`
Public. **200** `{"status": "ok"}`. Liveness only.

---

## Appendix: Claude runner (internal)

Served by the `claude` container on port 9000, **internal network only**, called by the worker and the API. It
has no OpenAPI/Swagger. Auth is `Authorization: Bearer <CLAUDE_RUNNER_TOKEN>`; it refuses to start without a token.

| Endpoint | Auth | Purpose |
|---|---|---|
| `GET /health` | none | Liveness |
| `GET /status` | bearer | `{"ready": bool, "auth_method": …, "detail": …}` from `claude auth status` |
| `POST /usage` | bearer | One tiny Haiku request that reports the plan's (or API key's) rate limits; same body as `POST /grader/usage` |
| `POST /run` | bearer | Run `claude -p` on the supplied pages and prompt |

`POST /run` (`multipart/form-data`):

| Field | Rules |
|---|---|
| `model` | `[A-Za-z0-9._:\-\[\]]{1,100}` |
| `prompt` | ≤ 50 000 characters; sent on stdin |
| `timeout` | seconds, 1-3600, default 600 |
| `files` | up to 400, **names must be `page-<n>.png` or `rubric.json`**, unique; total ≤ `CLAUDE_RUNNER_MAX_REQUEST_MB` |

Callers cannot set CLI flags; they are fixed server-side to a read-only configuration. Responses:
**200** `{"returncode": int, "stdout": str, "stderr": str}` (the CLI's own exit status is in `returncode`);
**401** bad token; **413** too large; **422** invalid model or file names; **502** the CLI could not be run;
**504** timed out.
