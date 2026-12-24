# Paper Grader Documentation

Welcome to the Paper Grader docs. The short version of the app: admins upload scanned answer sheets and write a rubric, Claude (via the Claude Code CLI) reads each page and proposes a grade with feedback and a confidence score, and TAs review and approve or adjust each mark. Claude's original output is always kept untouched next to the TA's final decision.

Here is how a request moves through the system:

```
browser ─► caddy (WAF) ─► tinyauth (login) ─► web (Astro) ─► api (FastAPI) ─► db (Postgres)
                              │                                   │              ▲
                         lldap (users, groups)         worker ────┘──► claude container ─► Claude Code CLI ─► Anthropic
```

## Where to start

If you're reading these docs from scratch, this order works well:

| Document | What it covers |
|---|---|
| [how-it-runs.md](how-it-runs.md) | Starting the stack, setting up login and LDAP users, configuring `.env`, connecting Claude, backups, upgrades, and troubleshooting |
| [architecture.md](architecture.md) | The moving parts, database schema, security boundaries, and the reasoning behind the design |
| [workflows.md](workflows.md) | Step-by-step Mermaid flowcharts for exams, submission states, imports, grading, review conflicts, login, restarts, roles, and user migration |
| [api.md](api.md) | Every API endpoint with conventions, request/response shapes, error cases, and `curl` examples |
| [openapi.json](openapi.json) | The generated, machine-readable OpenAPI spec |
| [development.md](development.md) | Local dev setup, test suites, the pre-commit gate, CI, and how releases and container images are published |
| [libraries.md](libraries.md) | Optional standard libraries worth considering if you want to replace hand-written code or reduce risk |

## Keeping the docs in sync

A few automated checks make sure these docs don't drift from the code:

- `docs/openapi.json` is generated from the FastAPI app—regenerate it with `python scripts/export-openapi.py` (CI runs it with `--check`).
- `api/tests/test_docs.py` fails if an endpoint is missing from `api.md`, if `api.md` mentions a removed endpoint, if `openapi.json` is stale, or if a relative link breaks.
- Diagrams are written as plain Mermaid blocks inside the Markdown files, so you can edit them right in place.
