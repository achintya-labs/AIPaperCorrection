# How it runs

For the design see [architecture.md](architecture.md); for the diagrams of each flow see
[workflows.md](workflows.md).

## Prerequisites

- Podman 5 (rootless works; your user needs subuid/subgid ranges, `run.sh` tells you the fix if not). `podman-compose` is
  installed into `./.venv` by `run.sh` if you don't already have it.
- About 3 GB of disk for images (the `claude` image is ~1.5 GB because it carries Node and the CLI).
- A way to authenticate Claude: an interactive login (Claude subscription), an OAuth token, or an API key.

## Start it

**`run.sh` is the only entry point.** It needs only Podman. It checks that `podman` is installed and that your user has subuid/subgid
ranges (it prints the one-line fix if not), uses `podman-compose` if you already have it, and otherwise creates `./.venv` and installs
`podman-compose` there. A release bundle pulls the images of its own version (the compose file names that exact tag); a git checkout builds them.

```sh
./run.sh up --domain lan.internal --admin-email me@example.edu   # first run: writes .env with fresh secrets, then starts everything
./run.sh claude-token                                            # once: prints a token for .env (CLAUDE_CODE_OAUTH_TOKEN)
./run.sh update                                                  # later: install the newest release and restart on it
```

| Command | Does |
|---|---|
| `./run.sh up` | (first run: `.env` and certificates), the one-time user-directory setup, then `podman-compose up -d --force-recreate` with the project name. **Don't call `podman-compose` directly** |
| `./run.sh down` | stop and remove the containers (also the one-shot ones and the sign-in services of removed domains); data stays in `./data` |
| `./run.sh restart` | `down`, then `up` |
| `./run.sh status`, `logs [service]` | the containers; follow logs (`gateway`, `sso`, `directory`, `database`, `api`, `worker`, `web`, `claude`) |
| `./run.sh update [--check] [VERSION]` | release bundles: download the newest (or the given) release's `run.sh` and compose file, install them, restart. See [Updates](#upgrades) |
| `./run.sh self-destruct` | **permanently** remove the grader from the machine, after you type a confirmation sentence. See [Self-destruct](#self-destruct) |
| `./run.sh claude-token`, `claude-status` | the [Claude login](#claude-login) (`claude-login` and `claude-logout` were removed) |
| `./run.sh backup [--db-only\|--files-only] [DIR]` | back up the database and the uploaded scans to `backups/<time>/` ([Backups](#backups)) |
| `./run.sh restore [--db-only\|--files-only] BACKUP_DIR` | put a backup back, replacing the database and/or the scans ([Backups](#backups)) |
| `./run.sh migrate-volumes` | one-time, manual: [move an install's data out of podman volumes](#moving-from-podman-volumes-to-data) |
| `./run.sh domains [list\|add D\|remove D\|set A,B]` | [more domains](#single-sign-on) |
| `./run.sh migrate-passwords` | **manual only** (never part of `up`): for an install that used the old password login, copy its people into LLDAP |
| `./run.sh caddy FILE` | change the live gateway's Caddyfile (below) |
| `./run.sh compose ARGS...` | any `podman-compose` command for this project, e.g. `./run.sh compose exec -T database psql -U grader grader` |
| `./run.sh version` | the release this `run.sh` belongs to (`dev` in a git checkout) |
| `./run.sh dev setup\|test\|test-api\|test-web\|test-pg\|test-claude\|lint\|rebuild` | developers, in a git checkout only |

The old names still answer: `pull` / `pullup` (now `update`), `login` (now `claude-token`), `export-users` (part of `migrate-passwords`), `migrate` (renamed `migrate-passwords`), `env` (use `status`),
`--extra-domains` (now `domains`), `--auth-mode` and `--host` (gone with the password login) print what replaced them and stop.

The first run writes `.env` (mode 600) with fresh `CLAUDE_RUNNER_TOKEN`, `DB_PASSWORD`, the LLDAP and Tinyauth secrets and a random LDAP admin
password, and sets `DOMAIN`, `HTTPS_PORT` and `ALLOWED_HOSTS`. It never overwrites an existing `.env`; later runs only add what is missing and remove
settings that nothing reads any more (`AUTH_MODE`, `JWT_*`, `COOKIE_SECURE`, ...). Settings are documented in `.env.example`.

**What the output looks like.** `run.sh` prints a bold header per step (Configuration, Images, Certificates, User directory, Starting, Ready), one line per thing done with a tick and, when slow, the seconds,
and a coloured list of the containers at the end. The noisy output of podman and podman-compose is not shown: it goes to `./.run.log` (cleared on each `up`), and the end of it is printed when a step fails.
Colours and symbols appear only on a terminal (`NO_COLOR=1` turns the colours off, and a non-UTF-8 locale gets plain ASCII symbols). `compose` and `logs` print run.sh's own messages to stderr, so
`./run.sh compose exec -T db pg_dump ... > backup.sql` contains only the dump.

**Container names and data folders.** Every container is named for its role: `papergrader-gateway` (Caddy), `papergrader-sso` (Tinyauth),
`papergrader-directory` (LLDAP), `papergrader-database`, `papergrader-api`, `papergrader-worker`, `papergrader-web`, `papergrader-claude-runner`; the one-shot
setup containers are `papergrader-directory-db-init`, `-bootstrap` and `-import`; each extra domain adds `papergrader-sso-<domain>`. There are **no podman volumes**: the data lives in
folders next to `run.sh` (`./data/db`, `./data/storage`, `./data/caddy`; see [Data folders](#data-folders)). An install from before that, which kept its data in
volumes named `papergrader_dbdata`, `papergrader_storage`, `papergrader_caddy_data`, `papergrader_caddy_config` and `papergrader_claude-home`, moves over once with
[`./run.sh migrate-volumes`](#moving-from-podman-volumes-to-data).

### Changing the gateway's Caddyfile on a live server

The Caddyfile is baked into the `gateway` image, and a release bundle doesn't carry it, so there is no file to edit on the server. Two ways:

- **Permanent:** change `gateway/Caddyfile` in the repo, push a `v*` tag, then `./run.sh update` on the server (on a git checkout: `git pull && ./run.sh up`).
- **Right now, on this server only** (survives restarts, not `up` or `update`): write the new file anywhere and run `./run.sh caddy path/to/Caddyfile`. It copies the file
  into the running gateway container, validates it there (so it sees the container's real `DOMAIN`, `LLDAP_ADMIN_USERS` and certificates), installs it and reloads Caddy
  without downtime; if the reload fails the previous file is put back. `./run.sh caddy --show` prints the Caddyfile the container is running now (start from that),
  and `./run.sh caddy --revert` undoes the last change. Needs only `run.sh`, which the bundle has.

### Single sign-on

Login is handled by a gateway that runs in the same compose, on the private network, and is the **only** thing published on
the network (`HTTPS_PORT`, default **5904**):

```
browser -> gateway (Caddy + Coraza WAF + OWASP CRS) -> tinyauth (login: LDAP users, optional Google) -> web -> api
                                                                 users + groups: LLDAP (stored in the app's Postgres)
```

- **URLs:** `https://<DOMAIN>:5904` (the app), `auth.<DOMAIN>:5904` (login portal), `lldap.<DOMAIN>:5904` (user admin).
  `DOMAIN` defaults to `lan.internal`; `./run.sh up --domain school.internal` changes it. Add
  `<this machine's IP>  <DOMAIN> auth.<DOMAIN> lldap.<DOMAIN>` to `/etc/hosts` on every machine that browses to it.
  `run.sh` makes a **self-signed** certificate for the three names (`gateway/tls/`, valid 365 days) only if there is none yet (it is redone only
  when `DOMAIN` itself changes); accept the browser warning once for each name, including `auth.<DOMAIN>` because signing in redirects there. (Caddy's own CA
  isn't used: every browser would have to trust its root, and one that has met another "Caddy Local Authority" rejects the new one with
  "invalid signature".) For a real certificate, replace `wildcard.crt` and `wildcard.key` in `gateway/tls/` (keep the file names; `run.sh` never overwrites
  existing files; see the comment at the top of [gateway/Caddyfile](../gateway/Caddyfile)).
- **More domains (`EXTRA_DOMAINS`).** To serve the same app on other, unrelated domains, with `./run.sh domains add grader.other.org` (also `remove D`, `set A,B`, `list`; stored as `EXTRA_DOMAINS` in `.env`), which restarts the stack for you.
  Tinyauth's login cookie belongs to one domain, so each extra domain `X` gets its own login portal `auth.X` run by its own Tinyauth
  (`papergrader-sso-<domain>` containers, from the generated `docker-compose.domains.yml`; the Caddy sites go in `gateway/sites/domains.caddy`;
  both are rewritten on every run, are gitignored, and the generated services also reach the same LLDAP). By default (`LDAP_LOGIN_PRIMARY_ONLY=true`) the extra domains' portals do **not**
  offer LDAP login: only the base domain's does, and the extra ones accept Google (or `TINYAUTH_USERS`); set it to `false` to allow LDAP there too. Everything else is shared: the users, the
  app, the one published port. What to know:
  - People **sign in separately on each domain**; "Log out" ends the session of the domain they are on.
  - Each extra domain `X` has **its own certificate** in `gateway/tls/X/` (`wildcard.crt`, `wildcard.key`, `tls.caddy`; names `X`, `auth.X`, `*.X`), made
    only if that folder has none: drop a real certificate into it and `run.sh` leaves it alone, and a domain removed from the list keeps its folder
    (delete it yourself if you like). `ALLOWED_HOSTS` gains `X`, and every browsing machine needs
    `<this machine's IP>  X auth.X` in `/etc/hosts`; accept the certificate warning for `X` and `auth.X`. A real certificate must cover them too.
  - With Google sign-in, add `https://auth.X:<port>/api/oauth/callback/google` as a redirect URI in the Google console for each domain.
  - LLDAP's admin UI stays on `lldap.<DOMAIN>` only. A subdomain of `DOMAIN` (say `grader.<DOMAIN>`) shares the primary's cookie, so it isn't an extra
    domain: add it to `ALLOWED_HOSTS` (and the certificate) instead; `run.sh` refuses it.
  - **Different public ports.** `HTTPS_PORT` is where the gateway container is published; if an nginx (or similar) in front of it serves
    people on another port, set `PUBLIC_PORT` for the base domain (blank = `HTTPS_PORT`) and, where it differs, `name:port` on an extra domain
    (`EXTRA_DOMAINS=grader.other.org:443,papers.example.com:8443`; no port = `PUBLIC_PORT`). Port 443 is left out of URLs. `run.sh` then derives
    the login-portal address Tinyauth redirects to (`AUTH_URL`) and `LDAP_ADMIN_URL` from them (while `PUBLIC_PORT` is set it
    rewrites those three on every run) and uses each domain's port for its own portal. The proxy must forward the `Host` header with its port
    (the cross-site check compares it with `Origin`), pass the TLS server name when it connects over HTTPS to the gateway, and not verify the
    self-signed certificate (or use a real one).
  - `./run.sh compose` adds the generated compose file when it exists. Removing a domain removes its sign-in container (named by domain, so the others are not renumbered).
  - The API asks the Tinyauth of the domain the person used: `run.sh` writes `TINYAUTH_INSTANCES` in `.env` (host to instance) for it.
- **Who is signed in, and who may use the app.** The browser holds Tinyauth's session cookie. For every request the API forwards that cookie to
  Tinyauth (`GET /api/context/user`) and believes only the answer: an expired or forged cookie is "not signed in" (401), and a
  `Remote-Email` header (or any identity header) sent by a client is ignored, so nothing else on the private network can pose as an admin. The answer is cached for a
  few seconds per cookie. The `nightly` Tinyauth (newer than 5.2.0) has a CSRF guard that answers such calls with 403 unless they carry its CSRF cookie and `x-csrf-token`;
  the API handles that itself (it fetches both from `GET /api/context/app` and retries, for the identity check and for logout; details in `api.md` under Auth). Calls from the gateway
  (`forward_auth` uses `/api/auth/caddy`, which Tinyauth exempts) and from browsers are not affected. Who the person is depends on how they signed in: an **LDAP login** is the person with the LDAP **uid** they signed in as (their login name, which cannot
  be changed), never their `mail`, so editing a mail attribute cannot make someone become another person; a **Google** (or other provider) login is the email Tinyauth reports, which the
  provider vouches for. That person is looked up in LDAP (a read-only bind account): members of **`papergrader_admins`** are admins,
  members of **`papergrader_tas`** are TAs, anyone in neither gets "not enrolled" (403). Manage people in LLDAP
  (`https://lldap.<DOMAIN>:5904`, user `admin`, password `LLDAP_ADMIN_PASSWORD` in `.env`). Group names are `LDAP_ADMIN_GROUP` / `LDAP_TA_GROUP`.
- **The `users` table is only a cache** that papers, grades and assignments point at. Rows follow LDAP (name, role, enrolled or not)
  and are matched by LDAP uid. A person with no row yet takes over the row of their email only if that row is unlinked (a user migrated from before LDAP, who keeps their papers) or its uid has left the
  directory; another row with the same email is merged in only when its uid has left the directory, and never when it belongs to someone who still exists (the sign-in is refused with **409**
  for a new person, and an existing person simply keeps their old cached email). There is no login page in the
  app (Tinyauth shows it); the Admin page's Users section is a read-only directory list with a link to LLDAP. TAs who never signed in can still be assigned
  (listing users and importing sync the directory into the cache first). Renames, email and role changes made in LLDAP reach the cache by themselves: any authenticated request triggers a full directory sync at most once a minute per API process, so names shown in the app lag LLDAP by about a minute.
- **Two checks, one login.** The gateway's `forward_auth` keeps signed-out people from reaching the app at all; the API's own check (above) is the
  one that decides identity. `web` and `api` publish no port.
- **Moving an install that used the old password login:** the app's own login (`AUTH_MODE=local`) no longer exists. `./run.sh up` brings such an
  `.env` up to date (generates the gateway secrets, starts the gateway) and **does not touch your users**; it also leaves a reminder (`.migrate-pending`,
  shown by `up` and `status`). When you want them in LDAP, run **`./run.sh migrate-passwords`** yourself: it starts the directory, upgrades the database schema, exports
  the active users (`ldap-bootstrap/users.jsonl`) and imports them into LLDAP, each in the group matching their old role. It is never run by `up`, and it is
  safe to run again. Everyone keeps their papers and grades (rows keep their ids; on first sign-in they are matched by email). **Passwords cannot be
  carried over** (LDAP can't import the stored hashes): people sign in with Google (set `OAUTH_WHITELIST` and the Google keys) or an admin sets their password in
  LLDAP. The database migration that follows drops the unused `users.password_hash` and `token_version` columns; the export never needed them.
  **Back up the database first** ([Backups](#backups)).
- **The WAF** is the OWASP Core Rule Set plus a few narrow exclusions for how this app works (`gateway/Caddyfile`, rule ids 10001 to 10033), found by
  sending realistic requests for every endpoint through it (`scripts/waf-probe.py`, which also checks that real attacks stay blocked):
  `PUT`, `PATCH` and `DELETE` are allowed (CRS permits only GET/HEAD/POST/OPTIONS, which broke every edit, assignment and delete); the two upload routes
  skip body buffering (CRS rejects bodies over 13 MB and a scan can only give false positives; the app's own `MAX_UPLOAD_MB` still applies); and only
  the free-text JSON fields skip the SQL/XSS/command/path rules: rubric questions, expected answers and criteria, and a TA's grade feedback (code, SQL, shell,
  HTML and maths like `sqrt(` or `../` are normal course content). URLs, headers, cookies, names and every other field are still inspected in full:
  an exam or student name that looks like an attack, `<script>` in a URL, or a SQL-injection query string is still a 403. If the WAF blocks something
  else legitimate (403 from Caddy), find the rule id (`./run.sh logs gateway | grep "Coraza: Warning"`) and add a narrowly
  scoped exclusion there, as is already done for LLDAP's GraphQL endpoint.
- **Logging out** is one click: the **Log out** button calls `POST /auth/logout`, which ends the Tinyauth session (`POST /api/user/logout` with the visitor's cookie, on the Tinyauth of the domain they used) and passes on the cookie-clearing header, then the browser goes back to the app. The gateway sees a signed-out visitor and sends them to the login screen with the app as the place to return to, so signing in again lands in the app (there is no Tinyauth "Logout" confirmation page in between).

### Podman

`run.sh` is all you need (`./run.sh compose ...` for anything else). Developers: `./run.sh dev setup` installs the tooling in a checkout; see
[development.md](development.md).

Image names in the Dockerfiles and compose file are fully qualified (`docker.io/library/...`) because podman
refuses short names when it can't prompt.

### First-run checklist

1. `./run.sh status`: `papergrader-database`, `-claude-runner` and `-directory` show *healthy*; the api, worker, web, sso and gateway containers are up. The one-shot setup
   containers (`papergrader-directory-db-init`, `-bootstrap`) run with `--rm` during `up`, so none are left over in `status`.
2. The hosts file on the browsing machine has `<DOMAIN>`, `auth.<DOMAIN>` and `lldap.<DOMAIN>`; `https://<DOMAIN>:5904` shows the login portal.
3. Sign in as `admin` (password `LLDAP_ADMIN_PASSWORD`). The Exams page shows no "Grading isn't ready" banner (or `GET /grader/status`
   returns `"ready": true`); if it does, run `./run.sh claude-token` and put the token in `.env`.
4. In LLDAP add a TA and put them in `papergrader_tas`; check they appear on the Admin page.
5. Create an exam and a rubric, import one or two PDFs with *Preview* first, assigned to your TA.
6. The papers go `uploaded` → (you press Grade) `queued` → `grading` → `ready for review`; sign in as the TA and review one.

## Configuration reference

All settings are environment variables. In compose they come from `.env`, **but only the ones listed in
`docker-compose.yml` reach the containers** (`x-app-env` for api/worker, the `claude` block for the runner).
Rows marked *not wired* have a default in `api/app/config.py` but are not passed through compose; add them to
`x-app-env` (or the `claude` service) to change them.

| Variable | Default | Used by | Meaning |
|---|---|---|---|
| `CLAUDE_RUNNER_TOKEN` | **required** | api, worker, claude | Shared bearer secret between the grader client and the runner |
| `TINYAUTH_URL`, `TINYAUTH_INSTANCES` | `http://tinyauth:3000`, set by `run.sh` | api, worker | Where the API asks who the visitor is (the base domain's Tinyauth; extra domains each have one, `host=url,...`). Not meant to be edited |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `OAUTH_WHITELIST` | empty | tinyauth | Optional Google sign-in at the gateway; the whitelist names the emails (or `@domain`s) allowed in. Redirect URI `https://auth.<DOMAIN>:<port>/api/oauth/callback/google` |
| `BOOTSTRAP_ADMIN_EMAIL` | `admin@example.com` | lldap, api | The email of LLDAP's built-in `admin` user (an app admin). `migrate-passwords` skips an old user with the same email |
| `DB_PASSWORD` | `grader` | db, api, worker | Postgres password (built into `DATABASE_URL`) |
| `GRADER_PROVIDER` | `claude_runner` (compose) | api, worker | `claude_runner` (CLI in the `claude` container), `claude_cli` (CLI in the same process), `fake`, `anthropic_api` (stub). The code default outside compose is `claude_cli` |
| `CLAUDE_MODEL` | `claude-sonnet-5-5` | api, worker | Model used unless the exam sets an override |
| `CLAUDE_SPLIT_MODEL` | empty (uses `CLAUDE_MODEL`) | api | Optional model used for PDF auto-split analysis (e.g. `haiku`) |
| `SPLIT_TOP_FRACTION` | `0.4` | api, worker | How much of each page's top the auto-split shows Claude (0.1 to 1.0). Raise it if your papers put the roll number lower; fewer pages then fit on each image |
| `GRADER_TIMEOUT_SECONDS` | `600` | api, worker | Per attempt; also drives stale-job recovery |
| `EXPERIMENTAL_OPTIMISATION` | `true` | worker, claude | Cheaper grading with the Claude CLI: all pages in one message (no per-page Read calls), no page transcription (the review page then has no transcript box), a shorter prompt, the output format given as a JSON schema, and Claude Code's own system prompt replaced by a one-line one on those calls (about 3,100 fewer tokens each, measured). `false` restores the original flow |
| `WORKER_CONCURRENCY` | `2` | worker, claude | Worker grading threads; also the runner's concurrent CLI limit |
| `GRADER_MAX_ATTEMPTS` | `2` | worker | Attempts per paper for invalid model output. *not wired* |
| `RENDER_DPI` | `150` | worker | Page image resolution. *not wired* |
| `JOB_POLL_SECONDS` | `2.0` | worker | Idle poll interval. *not wired* |
| `WORKER_ID` | container hostname | worker | Identifies a worker so it can requeue its own interrupted jobs after a restart. Must be unique per running worker; containers already are. *not wired* |
| `MAX_UPLOAD_MB` | `100` | api | Per uploaded file (413 above). *not wired* |
| `CORS_ORIGINS` | `http://localhost:4321` | api | Unused in the proxy design (browser is same-origin). *not wired* |
| `STORAGE_DIR` | `/data/storage` (compose) | api, worker | Where PDFs and page PNGs live (the host folder `data/storage`) |
| `CLAUDE_RUNNER_URL` | `http://claude:9000` (compose) | api, worker | Where the runner is |
| `CLAUDE_RUNNER_MAX_REQUEST_MB` | `300` | claude | Largest runner request. *not wired* |
| `CLAUDE_BIN` | `claude` | claude (`claude_cli` mode) | CLI executable. *not wired* |
| `CLAUDE_BARE` | `false` | claude | `--bare`: ignores the login, API key only. Leave `false` for the login/OAuth routes |
| `ANTHROPIC_API_KEY` | empty | claude only | Pay-per-use API auth instead of a login |
| `CLAUDE_CODE_OAUTH_TOKEN` | empty | claude only | Long-lived token from `./run.sh claude-token` |
| `CLAUDE_CODE_ENABLE_TELEMETRY`, `OTEL_*` | off | claude only | See [Telemetry](#telemetry) |
| `ALLOWED_HOSTS` | `localhost,127.0.0.1` | web (runtime) | Hostnames users browse to; see below |
| `PAPERGRADER_REGISTRY`, `PAPERGRADER_TAG` | `localhost/papergrader`, `local` (a bundle's compose file has its own release tag baked in) | compose | Which images to use. **Don't set these in a release bundle**: its images are locked to its `run.sh` version (`run.sh` removes them from `.env`). A checkout builds locally |
| `API_INTERNAL_URL` | `http://api:8000` (compose) | web | Where the proxy forwards `/api/*` |
| `DOMAIN` | `lan.internal` | caddy, tinyauth | Base domain: the app is `<DOMAIN>`, the login portal `auth.<DOMAIN>`, user admin `lldap.<DOMAIN>` (two or more labels) |
| `PROJECT_NAME` | `papergrader` | run.sh, compose | The compose project and the prefix of every container name (`<name>-api` ...). Set a different one, with its own `HTTPS_PORT`, in a second checkout to run two stacks on one server as one user. Set before the first `up`. `up`, `down`, `restart`, `domains`, `backup` and `restore` refuse (before pulling or touching anything) when a stack of that name already runs from another folder |
| `PUBLIC_PORT` | `HTTPS_PORT` | caddy-side URLs, tinyauth, web | The port people use for the base domain when a proxy in front of the gateway listens elsewhere (see "Different public ports") |
| `EXTRA_DOMAINS` | empty | caddy, web, extra tinyauth | More unrelated domains serving the same app, comma-separated, each with its own login portal `auth.<name>` (see "More domains" above) |
| `HTTPS_PORT`, `HTTPS_BIND` | `5904`, `0.0.0.0` | gateway | The one published HTTPS port and the interface it listens on. Rootless Podman can't bind below 1024 |
| `ACME_EMAIL` | `admin@example.com` | caddy | Only for public domains (Let's Encrypt); unused with the self-signed certificate |
| `LDAP_BASE_DN` | `dc=example,dc=com` | lldap, tinyauth, api | The directory's base DN |
| `LDAP_ADMIN_GROUP`, `LDAP_TA_GROUP` | `papergrader_admins`, `papergrader_tas` | api, lldap-bootstrap | Members are admins / TAs; anyone in neither is "not enrolled" |
| `LDAP_LOGIN_PRIMARY_ONLY` | `true` | extra tinyauth | `true`: only the base domain's login accepts LDAP (LLDAP) passwords; the sign-in services of the `EXTRA_DOMAINS` are generated without LDAP settings, so they offer only Google (`GOOGLE_CLIENT_ID/SECRET`, `OAUTH_WHITELIST`) and `TINYAUTH_USERS`. People still need their LLDAP group to be let in, whichever way they sign in. `false` (or `0`, `no`, `off`): every domain accepts LDAP logins. Run `./run.sh up` after changing it |
| `PASSWORD_CHANGE_ENABLED` | `true` | api | Whether people may change their own password on the Account page (needs their current password). `false` hides the form and makes the endpoint answer 403, so only an administrator changes passwords, in LLDAP. Run `./run.sh up` after changing it |
| `LDAP_OBSERVER_USER`, `LDAP_OBSERVER_PASSWORD` | `tinyauth_observer`, generated | api, tinyauth, lldap-bootstrap | The read-only account the app and Tinyauth bind with (created by `lldap-bootstrap`) |
| `LLDAP_ADMIN_PASSWORD` | generated | lldap | Password of LLDAP's built-in `admin`, the first app admin. Its email is `BOOTSTRAP_ADMIN_EMAIL` |
| `LLDAP_JWT_SECRET`, `LLDAP_KEY_SEED`, `LLDAP_DB_PASSWORD` | generated | lldap | LLDAP's session secret, key seed and its Postgres role password. Changing the first logs everyone out of LLDAP; **don't change the seed** |
| `TINYAUTH_USERS`, `OAUTH_WHITELIST`, `TINYAUTH_VERSION` | empty, empty, `v5.2.0` | tinyauth | Optional break-glass local users (`user:bcrypt_hash`, `$` doubled), emails/`@domain`s allowed to sign in with Google, image tag. Google also needs `GOOGLE_CLIENT_ID/SECRET` |
| `LLDAP_ADMIN_USERS` | `admin` | caddy | Regex of the user ids that may open the LLDAP UI at all (e.g. `admin\|alice`): list every account in LLDAP's `lldap_admin` group. Everyone else gets a 403 page at `lldap.<DOMAIN>` (see [People](#managing-users)) |
| *(favicon)* | the app's icon | gateway | The login screens show the app's icon, not Tinyauth's: Tinyauth has no setting for it, so the gateway serves the four icon URLs its page links (`/favicon.svg`, `/favicon.ico`, `/favicon-96x96.png`, `/apple-touch-icon.png`) from `gateway/branding/`, which is baked into the gateway image. Regenerate it from `web/public/favicon.svg` with `.venv/bin/python scripts/make-branding.py` |
| `LOGIN_TITLE`, `LOGIN_FORGOT_MESSAGE` | `Paper Grader`, `Ask the administrator to reset your password.` | tinyauth | The login screen's title and the text of its "forgot password" page |
| `LOGIN_BACKGROUND` | `/background.webp` | tinyauth, gateway | The login screen's background image: an `https://` URL, or `/backgrounds/<file>` for an image you put in `./backgrounds/` (the gateway mounts that folder and serves it at `/backgrounds/…` on every login address; `./backgrounds/<file>` is accepted and made absolute). It is a web address the browser fetches, not a path inside a container. Changing the file needs nothing; changing the setting needs `./run.sh up` |
| `LDAP_ADMIN_URL` | set by `run.sh` | web | The Admin page's "Manage in LLDAP" link |

### ALLOWED_HOSTS

The web service refuses cross-site writes: a request that changes data must come from a page served by the host
it was sent to, and that host must be in `ALLOWED_HOSTS` (comma-separated; `*.example.com` allows any subdomain).
If the hostname people browse to is not listed, **uploads and body-less POSTs fail with 403 "Cross-site POST form
submissions are forbidden"**. `localhost,127.0.0.1` is the default.

It is read at **runtime**, so one image (including the published one) works on any hostname. Change it in `.env`
and restart only the web container: `./run.sh compose up -d --force-recreate --no-deps web`. Behind a reverse
proxy that rewrites `Host`, make sure it sends `X-Forwarded-Host` (the check prefers it).

The gateway terminates TLS (see [Single sign-on](#single-sign-on)). A reverse proxy in front of it must forward `Host` and `X-Forwarded-Proto`.

### Sign in with Google

Optional, and at the gateway: Tinyauth offers it next to the LDAP password. Google only proves *who* someone is; the person still has to be in an LLDAP group
to get in (otherwise "not enrolled"), and their email must be in `OAUTH_WHITELIST`.

1. In Google Cloud Console → APIs & Services → Credentials, create an **OAuth client ID** of type *Web application*.
2. Add the authorized redirect URI `https://auth.<DOMAIN>:<port>/api/oauth/callback/google` (one per domain if you use [extra domains](#single-sign-on)).
3. Put `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` and `OAUTH_WHITELIST` (emails or `@school.edu`) in `.env`, then `./run.sh up`.

## Claude login

Claude signs in with credentials from `.env`; the `claude` container stores nothing (no login volume). Set one of:

- `CLAUDE_CODE_OAUTH_TOKEN`: run `./run.sh claude-token` (a one-off container: open the printed URL, sign in, paste the code back), put the token it prints in
  `.env`, then `./run.sh restart`.
- `ANTHROPIC_API_KEY`: pay-per-use API key.

| Command | Does |
|---|---|
| `./run.sh claude-token` | Signs in once and prints a long-lived token for `.env` |
| `./run.sh claude-status` | Shows whether Claude is signed in with what `.env` provides |
| `claude-login`, `claude-logout` | **Removed.** To sign out, delete the token or key from `.env` and restart |

An install that used `claude-login` has its login in the old `papergrader_claude-home` volume, which cannot be turned into a token: run `claude-token` once
before [`migrate-volumes`](#moving-from-podman-volumes-to-data) (which keeps that volume until `.env` has a credential).

Or set `ANTHROPIC_API_KEY` in `.env` instead.

A subscription login is intended for interactive personal use and has usage limits; check the terms before
running a whole course on one. An API key is the supported route for an automated service.

## Telemetry

Off by default. To export Claude Code's usage metrics (sessions, tokens, cost, active time) over OpenTelemetry
to your own collector, set in `.env`:

```
CLAUDE_CODE_ENABLE_TELEMETRY=1
OTEL_EXPORTER_OTLP_ENDPOINT=https://your-collector
OTEL_EXPORTER_OTLP_PROTOCOL=http/json
```

then recreate the container: `./run.sh compose up -d --force-recreate --no-deps claude`.

- Prompt text is not exported (it contains student work). `OTEL_LOG_USER_PROMPTS` and
  `OTEL_LOG_TOOL_DETAILS` are deliberately not passed through compose.
- Account fields (email, account and organisation id) are attached by default.
- Each paper is a short `claude -p` process, so the export interval is 1 s and the shutdown flush 5 s; metrics
  from a process killed mid-run can be lost.
- Do not use the `console` exporter: it writes to stdout and corrupts the CLI's JSON output.
- Claude Code's own standard analytics is separate and on unless `DISABLE_TELEMETRY=1` is set.

## Operating it

### Logs and health

```sh
./run.sh logs worker          # "grading submission N" / "-> ready_for_review|failed"
./run.sh logs claude             # runner requests
podman exec papergrader-api python -c "import urllib.request; print(urllib.request.urlopen('http://localhost:8000/health').read())"   # api liveness
```

`GET /grader/status` (admin) reports whether the grading backend is usable. **Admin → Models → Check quota** (`POST /grader/usage`)
shows how much of the Claude plan's session (5-hour) and weekly limits are used, as bars; with an API key it shows the per-minute
request and token limits instead. Each check is one tiny Haiku request, and it runs only when you press the button.

### Deleting papers and exams

Admins can delete both, permanently:

- **A paper** (Papers tab → **Delete**): removes its grades, page images, grading history and assignments, and the stored
  PDF. The student record stays.
- **An exam** (Exams page or the exam's page → **Delete exam**): removes all its rubric versions and every paper in it.
  If it has papers you are shown how many (and how many TA-reviewed grades they hold) and must **type the exam's name**.
- Anything with **TA-reviewed grades** asks for a second confirmation first.
- A paper that is **being graded right now cannot be deleted**; wait for it to finish (or for a stuck job to be requeued).
- There is no undo. Back up first if in doubt (see [Backups](#backups)).

### Searching tables

Every table has a search box: **My queue**, **Exams**, the **Admin** page's users, each exam's **Papers** tab, and the **import preview**.
Type to filter as you go: every word must match (in any order), ignoring case and accents, so `ann bio` finds Ann's
Biology paper and `jose` finds José. Press **/** to jump to the box and **Esc** to clear it; while searching it shows
"N of M". On **My queue** it also searches the exam name and status, and combines with the Exam and Status filters.
TAs only see papers and exams assigned to them, so they only ever search within those.

### Managing users

**Single sign-on (default).** Accounts, names, passwords and roles are managed in LLDAP at `https://lldap.<DOMAIN>:5904` (log in as `admin`); the app's
Admin page only lists who is enrolled and links there.

| To | In LLDAP |
|---|---|
| Add a person | Users → *Create a user* (user id, email, name, password), then open them → *Group memberships* → add `papergrader_tas` or `papergrader_admins` |
| Change their role | Move them between the two groups |
| Remove access | Remove them from both groups (or delete the user). They see "not enrolled"; their papers, grades and review history stay |
| Change name, email | Edit the user. The user id (the login name) can't change; an email change keeps the same app account (matched by LDAP uid) |
| Reset a forgotten password | Edit the user and set a new one. People who still know theirs change it themselves on the app's **Account** page (see below) |
| Let someone sign in with Google | Put their email (or `@domain`) in `OAUTH_WHITELIST` and set the Google keys in `.env`, then `./run.sh up` |

**Only administrators can open LLDAP.** The app treats the email as the person's identity, and LLDAP lets every user edit their own profile (email and
display name included), so ordinary users get no access to it: the gateway lets `lldap.<DOMAIN>` through only for the user ids in `LLDAP_ADMIN_USERS`
(default `admin`; a regex such as `admin|alice`, which must name every account in LLDAP's `lldap_admin` group), and shows everyone else
"User management is for administrators only." (403). The check uses the user signed in at the *gateway* (Tinyauth's `Remote-User`), after the WAF
and before LLDAP's own login. Consequence: ordinary users can't use LLDAP to change their own password, so the app does it instead (next paragraph). An
app admin (member of `papergrader_admins`) who is not in `LLDAP_ADMIN_USERS` sees the Admin page's "Manage in LLDAP" link but gets the 403.

Changes show up in the app within about 30 seconds (the directory answers are cached). A newly added person appears on the Admin page and in the TA
pickers before they ever sign in, so you can assign papers first. LLDAP's UI sits behind the WAF; if an action returns an empty 403, see
[Troubleshooting](#troubleshooting).

**Changing your own password.** The **Account** page has a *Change password* form (current password, new password twice). The API binds to LLDAP **as that person** with the
current password, which proves it, and sends the standard LDAP password-modify request on that connection (`POST /auth/password`); the read-only account is not involved and the password is
neither stored nor logged. LLDAP's own rules apply (it refuses short passwords) and its message is shown. Five wrong current passwords within 15 minutes lock that person's attempts for the rest of the
window (counted in memory, per API process). To turn the form off, so passwords are only changed by an administrator in LLDAP, set `PASSWORD_CHANGE_ENABLED=false` in `.env` and run `./run.sh up`;
the Account page then says so. The default is on. The password travels from the API to LLDAP over the private compose network (plain LDAP, like Tinyauth's own login), and from the browser over HTTPS. A
person who only signs in with Google has no password to change unless an administrator gave them one in LLDAP.

Deactivating isn't a thing in the app any more: removing someone from both groups is the offboarding step. Their assignments, grades and review history stay
(papers keep pointing at their cached row), and they see "not enrolled". There is no "forgot password" flow in the app: someone who has forgotten their password asks an administrator to set a new one in LLDAP.

### Exams, rubrics, grading and exports

- **Rubric versions.** Saving the rubric never edits it: it makes a new version, and a paper keeps the version it was graded on. The Papers table's *Rubric* column and the badge on each
  question of the review page show which version(s) were used (an older one is flagged against the latest). The Rubric tab's version buttons (and *Earlier versions* in the editor, with *Load into
  editor* to start a new version from an old one) show any version read-only.
- **Re-evaluate one question** (admins, review page): after the first full evaluation the pages each question is on are known, so a question can be graded again on its own, on any rubric version
  (the latest by default), sending only its pages. The grade then moves to that version, goes back to *pending* review and the paper can mix versions; a TA's earlier review of it is discarded
  (the button warns first). **In bulk:** tick papers on the Papers tab, press *Re-evaluate questions…*, choose the rubric version and tick which of its questions to redo (all selected papers get the same ones); reviewed questions are skipped unless you tick the box that includes them. A failed attempt leaves the grade unchanged and can be retried. A full regrade of the paper still replaces everything with a single version.

- **Rename an exam** on its **Advanced** tab. The name is only a label (everything refers to the exam by id), so papers,
  rubric and grades are unaffected and exports pick up the new name immediately.
- **Rubric JSON** can be imported on the Rubric tab (`{"questions": [...]}`, see [api.md](api.md#post-examsexam_idrubrics)).
  A rubric is saved as a new version; papers graded earlier keep the version they used, so **regrade them after
  importing a corrected rubric**. `samples/rubric.json` is a working example.
- **Negative marking.** Scores and criterion points may be negative. A score can range from minus the question's maximum
  to the maximum. Claude is told to go below 0 only where the rubric says so, and TAs can enter negative scores too.
- **Claude's feedback layout.** The marking comes back as `Score: x/max`, then one signed line per criterion
  (`+1  Correct formula`, ` 0  Missed the unit`, `-1  Wrong option`). Line breaks are kept on screen and in exports.
- **Reviewer notes.** Claude can add a separate **note** per question (unclear handwriting, an accepted alternative
  method, an instruction hidden in the student's work). TAs see it in a highlighted box while reviewing. It is *not*
  part of the student-facing feedback and is never exported.
- **Roster for auto-split (optional CSV):** one column of roll numbers, or two columns, roll number and name, with an
  optional header (`roll_number,name`). Claude may only use roll numbers on it, and the names help it match handwriting. After
  Claude answers, the roster's names win and a paper with an unreadable roll number but a readable name that matches one roster
  name gets that roll number. The upload is checked first, and a mistake (duplicate roll number, a third column, `;` separators,
  not UTF-8, ...) is reported with its line number. The import page offers a template; `samples/roster.csv` is an example.
- **Auto-split of a combined PDF** shows Claude the top 40% of every page (`SPLIT_TOP_FRACTION`), six pages per image, and
  sends all the images in one request with no tool calls: a 158-page scan is about 27 images and finishes in roughly half
  a minute (it used to take one model round-trip per page, minutes). Very long PDFs go in overlapping chunks that are
  merged. If roll numbers sit low on your pages, raise `SPLIT_TOP_FRACTION` (up to 1.0). If a split fails, the job shows
  the reason and can be retried.
- **Page thumbnails** in the auto-split proposal are small JPEGs (30 dpi, about 15 KB each) that the browser loads only as they
  scroll into view; the full-resolution page loads when you click one to zoom. The server keeps up to 2000 recent
  thumbnails in memory.
- **PDF export** (one paper, or all as a ZIP): each page is widened to carry the question comments in the margin, and a
  **marks summary page** is inserted first, the same size as the pages after it: exam name, student, total marks
  obtained out of the maximum, and a breakdown per section. A section is the part of the question number before the
  first `.` (`II.3` is in Section II). It says so when some marks are still Claude's unreviewed suggestions.
- **People are shown as name first, email below** in the top bar, TA pickers and the papers and queue tables.

### Scaling and throughput

- `WORKER_CONCURRENCY` threads per worker container, and the runner allows the same number of concurrent CLI
  calls. Raise both together via that one variable.
- More workers: `./run.sh compose up -d --scale worker=3`. `SKIP LOCKED` keeps them from claiming the same paper.
- Rate limits and cost scale with concurrency; start low.
- A paper takes roughly 10 s for a few pages on a small model, longer for real handwriting on larger models.

### Backups

```sh
./run.sh backup                     # backups/<time>/db.sql.gz + storage.tar.gz (the whole database, and the uploaded scans)
./run.sh backup --db-only           # just the database   (--files-only: just the scans)
./run.sh backup /mnt/usb/2026-12    # into a folder of your choice (must be new or empty)
```

The stack must be running (a backup never starts anything). The folder is private (mode 700) and holds:

- `db.sql.gz`: a `pg_dumpall` of the `papergrader-database` container, so it has the grades **and** the LLDAP people, groups and hashed passwords (same Postgres).
- `storage.tar.gz`: the uploaded PDFs and page images (`data/storage`), taken **after** the dump so every file the dump refers to is in it, with numeric owners kept.

Both are checked (`gzip -t`, `tar -t`, the dump's closing line) and a failed run deletes its folder. On an install that has not been moved to `./data` yet
(see [below](#moving-from-podman-volumes-to-data)) the scans are read from the old `papergrader_storage` volume, but the database must be running, so back up
**after** `migrate-volumes` and `up`. `.env` and `gateway/tls/` are not included: **copy them yourself** (`LLDAP_KEY_SEED` must never change).

**Restore** with one command (it needs a terminal; you type `yes`):

```sh
./run.sh restore backups/20261218-031307              # the database and the scans
./run.sh restore --db-only backups/20261218-031307    # (--files-only: just the scans)
./run.sh up                                           # restore leaves the stack stopped
```

It checks both archives first (nothing is touched if either is damaged), saves what is there now to `backups/before-restore-<time>/` (skip with
`--no-safety-copy`), stops the stack, then replaces `data/db` with a new cluster loaded from `db.sql.gz` (`ERROR: role/database "grader" already exists`
for the two objects every new cluster has is expected and filtered out; any other error stops it) and/or `data/storage` with the archive, and gives the
`grader` role the password in `.env`. Restore with the same `.env` the backup was made under: `LLDAP_KEY_SEED` must match or LLDAP cannot read the
restored password hashes. It refuses while the data is still in the old podman volumes (run `migrate-volumes` first).

There is no Claude login to back up (it is in `.env`). Also keep `.env` (all secrets: **`LLDAP_KEY_SEED` must stay the same** or LLDAP can no
longer read its stored password hashes) and `gateway/tls/` if you installed your own certificate.

### Upgrades

```sh
./run.sh update                # a release bundle: install the newest release (run.sh + compose file), restart on it
./run.sh update --check        # only say whether a newer release exists
./run.sh update v0.10.1-beta   # a specific release (the database only migrates forward: going back may not start)
git pull && ./run.sh up        # a git checkout: rebuilds the changed images, then recreates the containers
```

**Run.sh and images are version-locked.** A release's `run.sh` has its version baked in and its compose file names the images of exactly that
release, so the two can't drift apart. `update` downloads the release's bundle into a temporary folder, copies in its files (never `.env`,
certificates or data), replaces `run.sh` last (as a new file, so the running shell isn't disturbed) and runs `./run.sh up` from the new one.

Once every container of the new version is up, `up` on a release install removes the `api`, `web`, `claude` and `gateway` images of other versions. While any
container is stopped, starting or unhealthy they are all kept. Going back to an older release downloads its images again.

The `api` container runs `alembic upgrade head` on start. Rubric versions and AI/TA grade columns are kept; the users, passwords and groups
in LLDAP are untouched.

**The first update from a version that let podman-compose pick container names** (`papergrader_api_1`): `up` first stops and removes those containers
(the database gets 30 s to flush), then starts the new, descriptively named ones on the same data. Nothing in it is touched, so the data is
all still there. If this install used the old password login, `up` also tells you to run `./run.sh migrate-passwords`.

### Reset

`./run.sh down` stops the stack and keeps data. Deleting `./data` (`podman unshare rm -rf data`: its files belong to container uids) **deletes** the database
(grades **and** the LLDAP users), the stored scans and Caddy's state. Delete `.env` as well to get new secrets. Neither a reset nor `up` ever re-imports old users: that is only ever `./run.sh migrate-passwords`, run by you.

### Data folders

The database, the uploads and Caddy's state are plain folders next to `run.sh`, bind-mounted into the containers (compose: `./data/db:/var/lib/postgresql/data`,
`./data/storage:/data/storage`, `./data/caddy:/data`). There are no named volumes, and `claude` and Caddy's autosaved config keep nothing (Claude's credentials
are in `.env`, Caddy rebuilds its config from the Caddyfile). `run.sh` creates the folders on every run that needs them. The images of LLDAP, Tinyauth and the one-shot Postgres client declare `/data` (or Postgres's data path) as a VOLUME, so those containers get a `tmpfs` there instead (compose `tmpfs:`): nothing creates an anonymous volume, and `podman volume ls` stays empty. (Earlier versions left one unnamed volume behind per recreate, from those two images. They hold nothing you need, but check `podman volume ls` before removing any: do not `podman volume prune` while old `papergrader_*` volumes still exist.) Under **rootless podman** the
postgres user (uid 999) and the app (uid 1000) are other uids than yours, so `data/db` and `data/storage` are owned by uids from your subuid range:
`run.sh` sets that up (`podman unshare chown`), and to look inside, copy or delete them you enter the same mapping with `podman unshare` (for example
`podman unshare ls data/db`). That is also why [`backup`](#backups) dumps the database instead of copying its files. The image builds skip `data/`
(`.dockerignore`), and git ignores `data/` and `backups/`.

### Moving from podman volumes to `data`

Installs older than this kept everything in podman volumes. **Starting is refused until they are moved**: `./run.sh up` stops with a message when
`papergrader_dbdata` still exists and `data/db` is empty, because it would otherwise start an empty database beside the real one. The move is one command, run by you:

```sh
./run.sh claude-token                # first, if the Claude login was in the old claude-home volume: put the token in .env (else that volume is kept)
./run.sh migrate-volumes
./run.sh up
```

`migrate-volumes` needs a terminal. It lists what it will do, then (after you type `yes`) stops the stack and, for `papergrader_dbdata`, `papergrader_storage` and
`papergrader_caddy_data`, copies the volume into a staging folder with `cp -a` in a one-off container of the Postgres image (already on the machine),
**checks the copy** (same file names, types, owners and modes, and byte-identical contents) and only then renames it to `data/db`, `data/storage` or `data/caddy`.
Any failure stops it before anything is deleted. Finally it lists the old volumes (those three, plus `papergrader_caddy_config` and `papergrader_claude-home`,
which have no replacement) and deletes them only after you type `yes` a second time (the prompt says it deletes). `claude-home` is kept while `.env` has no
`CLAUDE_CODE_OAUTH_TOKEN` or `ANTHROPIC_API_KEY`. It does not start the stack again. It is safe to run again: a folder that already has files is compared with its volume
rather than overwritten, and a mismatch (for instance after the stack has run on `data/` since) deletes nothing. `up` and `status` remind you while old volumes exist.
Podman can only remove a volume, not wipe its blocks: on an SSD or copy-on-write disk the old bytes may linger on the device until overwritten.

### Self-destruct

`./run.sh self-destruct` removes the grader from the machine for good: **there is no backup and no undo** (take one first, see [Backups](#backups)). It lists what it
will delete, then needs you to type `permanently delete paper grader and all its data` in a terminal (no flag or pipe replaces that).

- **Podman:** the project's containers, pod, networks and any old volumes (see [below](#moving-from-podman-volumes-to-data)), its images of every version, and the Postgres, LLDAP and Tinyauth images (plus the build
  base images in a git checkout). An image another container uses is kept.
- **Files:** `.env`, `data/` (the database, uploads and Caddy state), certificates, extra-domain files, `backgrounds/`, `.venv` and logs; in a release folder also `run.sh`, `docker-compose.yml` and `.env.example`.
  The folder itself is removed only if nothing else is in it. A git checkout keeps its source.
- **Not touched:** podman and podman-compose, podman's build cache (`podman system prune`), and your `backups/` and any downloads you made.

It acts on the podman of the user who runs it. If any container, old volume or network can't be removed, no files are deleted, so you can fix it and run it again.

## Restarts, reboots and durability

**Your data survives restarts.** Everything that matters lives in folders on the host, not inside containers:

| Folder | Holds | Survives |
|---|---|---|
| `data/db` | Postgres: users, exams, rubrics, grades, review history, and the LLDAP people | `restart`, `stop`/`start`, `down`, container recreation, rebuilds, upgrades |
| `data/storage` | Uploaded PDFs and page images | same |
| `data/caddy` | Caddy's state (ACME account and certificates) | same |

Nothing podman does (`down -v`, `volume prune`, `system prune --volumes`) touches them: only deleting the folders does. See [Backups](#backups) and
[Data folders](#data-folders).

### What happens on a restart

[workflows.md section 8](workflows.md#8-restarts-and-recovery) has the flowchart. In short:

- **Every service has `restart: unless-stopped`**, so a crashed container, or all of them after the container engine
  restarts, come back on their own. Only an explicit `stop` keeps one down.
- **Postgres** is stopped with `SIGINT` (fast shutdown) so a normal stop is clean and quick. After an *unclean* death
  (power loss, OOM kill) it replays its write-ahead log on the next start and loses no committed data.
- **The API waits for the database.** On start it retries its migration for about a minute, so starting everything at
  once after a reboot is fine. A real migration error still stops it, with the message in `./run.sh logs api`.
- **`web` waits for a healthy API**, and runs under an init process so it stops promptly on `SIGTERM`.
- **Papers being graded when the stack stopped are graded again.** A restarted worker requeues the jobs it had claimed
  (identified by its container hostname) immediately; any other orphaned job is requeued by the periodic sweep after
  `GRADER_TIMEOUT_SECONDS × GRADER_MAX_ATTEMPTS + 120 s`. Results are saved in a single transaction at the end of a
  grade, so nothing is ever half-written. The interrupted model call is paid for twice.
- **Claude stays signed in**, because the credentials are in `.env`.

What *is* lost: a grade edit typed in a browser but not yet saved, an upload that was in flight, and
OpenTelemetry metrics not yet flushed.

Durability is not a backup: a failed disk or a deleted `data` folder still loses everything. Back up regularly.

### Verified, and not

Tested on the real stack (podman 5.8, Postgres 16) with live data:

- Recreating every container on new images, including applying a new migration to a populated database: identical row
  counts and user fingerprint, all stored files present.
- Clean stop of the whole stack: Postgres logged a *fast shutdown* and stopped in under a second; the next start needed
  no crash recovery. `web` stops in 0.1 s (it previously took the full grace period and was killed).
- `SIGKILL` of Postgres in the middle of a stream of committed inserts: it ran crash recovery on restart and every
  acknowledged row was present, with no gaps.
- A crashed `api` and `db` process (killed from the host) were restarted by their restart policy, `api` healthy within
  about 12 s.
- The API's wait-for-database loop: with no database it retried and stayed up, then migrated and became healthy once
  Postgres appeared.
- A restarted worker requeued only its own interrupted job and left another worker's untouched.

**Not tested:** an actual host reboot, and running out of disk.

### Podman (rootless)

Restart policies recover **crashes**, but after a **host reboot** rootless containers only return if your user systemd
instance is running and the boot service is enabled. Check, and enable if needed:

```sh
loginctl show-user "$USER" -p Linger        # Linger=yes is required
systemctl --user is-enabled podman-restart.service
loginctl enable-linger "$USER"
systemctl --user enable --now podman-restart.service
```

Other podman-compose notes: it starts a container's dependencies when you `podman start` it; it does not apply
`stop_grace_period` (containers keep podman's 10 s default, which is enough for everything here); and a container
stopped with `podman kill` or `podman stop` is deliberately *not* restarted by its policy (only crashes are).

## Development

Sign-in needs Tinyauth and LDAP, so run the app in the stack: `./run.sh up` in a checkout builds the images, and `./run.sh dev rebuild` rebuilds and recreates just
api, worker, web and claude after a code change. The API tests need no containers (they fake Tinyauth and LDAP). `GRADER_PROVIDER=fake` in `.env` grades
deterministically (half marks) without calling Claude. See [development.md](development.md).

## Tests

```sh
./run.sh dev test      # API, web unit tests, type check, openapi.json check
./run.sh dev test-pg   # Postgres-only tests against a throwaway container
```

More in [development.md](development.md): the commit hook that requires these to pass, CI, and publishing images.

The API tests run on SQLite and use a stand-in `claude` executable, so they never call the real model. The
end-to-end checks used during development (full stack through the proxy, and a real browser) are not part of
the repository yet; see [libraries.md](libraries.md#testing-and-quality).

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| Papers `failed`: "Claude is not logged in…" | Run `./run.sh claude-token`, put the token in `.env` (`CLAUDE_CODE_OAUTH_TOKEN`), `./run.sh restart`, then *Grade all* on the exam's Papers tab |
| Banner "Grading isn't ready" on Exams page | Same: not logged in, or `CLAUDE_RUNNER_URL/TOKEN` wrong; the banner shows the reason |
| "Claude runner rejected CLAUDE_RUNNER_TOKEN" | Token differs between `.env` and the running `claude` container. Recreate it: `./run.sh up` |
| "Claude runner unreachable" | `papergrader-claude-runner` is down or unhealthy: `./run.sh logs claude` |
| Paper stays `grading` | Worker died mid-job. It is requeued automatically after `GRADER_TIMEOUT_SECONDS × GRADER_MAX_ATTEMPTS + 120 s`; restart the worker if it is not running |
| 403 "Cross-site POST form submissions are forbidden" | Host not in `ALLOWED_HOSTS` (edit `.env`, recreate `web`), or your own client is not sending an `Origin` header |
| 413 on upload | File over `MAX_UPLOAD_MB`, or a reverse proxy body-size limit |
| Everyone logged out suddenly | Tinyauth restarted without its session store, or its secrets changed; people just sign in again |
| "The sign-in service is unavailable" (503), or "Temporarily unavailable" after signing in | The API can't reach Tinyauth, or Tinyauth refused its call. `./run.sh compose logs --tail 50 api` names the cause (`sign-in service ...: ... failed`). A 403 there is Tinyauth's CSRF guard: use an API image with the CSRF retry (see "Who is signed in" above) |
| Log out does nothing (you stay signed in) | Same cause: Tinyauth's CSRF guard refused `POST /api/user/logout` and the API answered 503; fixed by the same retry |
| Compose: "set CLAUDE_RUNNER_TOKEN in .env" | A required variable is empty |
| Interactive login hangs or fails in the container | Use `./run.sh claude-token` or an API key |
| Containers don't come back after a host reboot (podman) | Rootless podman needs lingering and `podman-restart.service`; see [Podman (rootless)](#podman-rootless) |
| `api` log shows "waiting for the database (n/30)" | Normal during start-up; it retries for about a minute. If it ends with "database never became ready", check `./run.sh logs database` |
| Telemetry not arriving | Endpoint unreachable from the container, `CLAUDE_CODE_ENABLE_TELEMETRY` not `1`, or the process was killed before flushing |
| Podman: "short-name resolution" error | Use fully qualified image names (already done in this repo) |
| Browser: "can't connect" to `<DOMAIN>:5904` | The hosts-file line is missing on that machine, or the gateway is down (`./run.sh status`: the gateway, sso and directory containers must be up) |
| Browser: certificate warning, or "invalid signature" | The certificate is self-signed: accept it for each of `<DOMAIN>`, `auth.<DOMAIN>` and `lldap.<DOMAIN>`. A *signature* error means the browser cached another CA with the same name (an old Caddy install): remove "Caddy Local Authority" from its certificate manager |
| LLDAP page: "Error trying to fetch users [401]: Invalid JWT" | Another LLDAP on the same domain (an old gateway project) left a login cookie that this one can't verify, because cookies ignore ports. Clear cookies for the domain, stop the old stack, or use another `--domain` |
| An edit, assignment or delete returns an empty 403, or a rubric/feedback with code in it is refused | The WAF blocked it. It should not happen for the cases in `scripts/waf-probe.py` (run it: `.venv/bin/python scripts/waf-probe.py`); otherwise see the rule id as in the next row and add a narrow exclusion |
| LLDAP: "Error trying to initiate adding the user to a group [403]", or any empty 403 from `https://…:5904` | The WAF (Coraza + OWASP CRS) blocked the request. Find the rule: `./run.sh logs gateway \| grep "Coraza: Warning"` shows the rule id and what matched. Add the narrowest exclusion to `gateway/Caddyfile` (one rule id, one field, one path, as for ids 10001 and 10002 there), then `./run.sh up` |
| `lldap.<DOMAIN>` shows "User management is for administrators only." (403) | You are signed in as a user that is not in `LLDAP_ADMIN_USERS`. Add the id to `.env` (`admin\|alice`, every LLDAP admin account) and `./run.sh up`, or sign in as `admin` |
| "Your account is not enrolled in Paper Grader" (403 page) | The person is in LDAP but in neither group. Add them to `papergrader_tas` or `papergrader_admins` in LLDAP; it applies within about 30 seconds |
| "Not signed in" (401 page) | Your browser has no valid Tinyauth session for this address (an expired login, or the app was reached by a different address than the one you signed in on). Open the app from its normal address |
| "The user directory is unavailable" (503) | The app can't reach LLDAP: `./run.sh logs directory`; check `LDAP_OBSERVER_PASSWORD` matches (it is applied by `lldap-bootstrap` on every `up`) |
| `./run.sh up` stalls with the directory bootstrap, sso and gateway at "Created" | They wait for `lldap` to be *healthy*. Check `./run.sh logs directory` (Postgres reachable? the db-init step exited 0?) |
| Someone's password: "I can't sign in after migrating" | Migrated accounts have **no password**. Set one in LLDAP (Users, the person, Modify password), or whitelist their email for Google sign-in |
| `./run.sh up` printed "The LLDAP admin password has been changed from .env: the user directory is already set up, skipping its bootstrap." | Expected after someone changed the `admin` password in LLDAP: LLDAP reads `LLDAP_ADMIN_PASSWORD` only when it first creates `admin`, so the bootstrap (read-only account, groups) can no longer log in and is skipped; it had already done its work. Older `run.sh` versions died here with `jq: parse error: Invalid numeric literal` because LLDAP's 401 answer is plain text |
| After a reboot or `podman restart`: `Starting some container dependencies … container state improper` | The containers were created by an old version that tied them to the one-shot setup containers. `./run.sh up` recreates them correctly |
| Error "missing networks" / "profile" from podman-compose | Use `./run.sh` (or `./run.sh compose <args>`); a plain `podman-compose` call skips the project name and the generated domains file |
