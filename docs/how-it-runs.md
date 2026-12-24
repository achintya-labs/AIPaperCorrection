# How it runs

For the overall design, see [architecture.md](architecture.md). For step-by-step diagrams of each flow, see
[workflows.md](workflows.md).

**In this guide:**
- [Prerequisites](#prerequisites) & [Start it](#start-it)
- [Single sign-on](#single-sign-on), [Domains](#domains), and the [First-run checklist](#first-run-checklist)
- [Configuration reference](#configuration-reference)
- [Claude login](#claude-login) & [Telemetry](#telemetry)
- [Operating it](#operating-it) (logs, users, grading, backups, upgrades, data folders, self-destruct)
- [Restarts, reboots and durability](#restarts-reboots-and-durability)
- [Development](#development), [Tests](#tests), and [Troubleshooting](#troubleshooting)

---

## Prerequisites

- **Podman 5.** Rootless Podman works; your user just needs `subuid`/`subgid` ranges configured (`run.sh` prints the one-line fix if they're missing). If `podman-compose` isn't installed already, `run.sh` creates `./.venv` and installs it there automatically.
- **Disk space.** Around 3 GB for container images (the `claude` image alone is ~1.5 GB because it bundles Node and the Claude Code CLI).
- **Claude authentication.** An interactive login (Claude subscription), an OAuth token, or an Anthropic API key.

## Start it

**`run.sh` is the only entry point you need.** Do not call `podman-compose` directly—`run.sh` sets the project name, includes generated domain files, manages `.env` and certificates, and keeps image versions locked together.

A release bundle pulls prebuilt images tagged for its exact version; a git checkout builds them locally.

```sh
./run.sh up --domain lan.internal --admin-email me@example.edu   # first run: writes .env with fresh secrets, then starts everything
./run.sh claude-token                                            # once: prints a token for .env (CLAUDE_CODE_OAUTH_TOKEN)
./run.sh update                                                  # later: install the newest release and restart on it
```

### Common commands

| Command | What it does |
|---|---|
| `./run.sh up` | On first run, creates `.env` and certificates. Runs one-time user-directory setup, then runs `podman-compose up -d --force-recreate` with the project name. |
| `./run.sh down` | Stops and removes containers (including one-shot setup containers and sign-in services of removed domains). Data stays in `./data`. |
| `./run.sh restart` | Runs `down`, then `up`. |
| `./run.sh status`, `logs [service]` | Lists containers, or follows logs (`gateway`, `sso`, `directory`, `database`, `api`, `worker`, `web`, `claude`). |
| `./run.sh update [--check] [VERSION]` | For release bundles: downloads the newest (or specified) release's `run.sh` and compose file, installs them, and restarts. See [Upgrades](#upgrades). |
| `./run.sh self-destruct` | **Permanently** removes Paper Grader and all its data after you type a confirmation sentence. See [Self-destruct](#self-destruct). |
| `./run.sh claude-token`, `claude-status` | Manages [Claude login](#claude-login). (`claude-login` and `claude-logout` were removed.) |
| `./run.sh backup [--db-only\|--files-only] [DIR]` | Backs up the database and uploaded scans to `backups/<time>/`. See [Backups](#backups). |
| `./run.sh restore [--db-only\|--files-only] BACKUP_DIR` | Restores a backup, replacing the database and/or uploaded scans. See [Backups](#backups). |
| `./run.sh migrate-volumes` | One-time, manual command to [move data out of old Podman volumes](#moving-from-podman-volumes-to-data). |
| `./run.sh domains [list\|add D\|remove D\|set A,B]` | Manages [additional domains](#domains). |
| `./run.sh migrate-passwords` | **Manual only** (never run by `up`): copies users from an old password-login install into LLDAP. |
| `./run.sh caddy FILE` | Replaces the live gateway's Caddyfile (see [below](#changing-the-gateways-caddyfile-on-a-live-server)). |
| `./run.sh compose ARGS...` | Passes any command to `podman-compose` with the right project settings, e.g. `./run.sh compose exec -T database psql -U grader grader`. |
| `./run.sh version` | Prints the release version of this `run.sh` (`dev` in a git checkout). |
| `./run.sh dev setup\|test\|test-api\|test-web\|test-pg\|test-claude\|lint\|rebuild` | Developer commands (git checkout only). |

> **Old command names:** `pull` / `pullup` (now `update`), `login` (now `claude-token`), `export-users` (part of `migrate-passwords`), `migrate` (renamed `migrate-passwords`), `env` (use `status`), `--extra-domains` (now `domains`), and `--auth-mode` / `--host` (gone with password login) all print what replaced them and exit.

### First-run `.env` setup and migrations

On the first run, `run.sh` creates `.env` (mode `600`) with fresh secrets: `CLAUDE_RUNNER_TOKEN`, `DB_PASSWORD`, the LLDAP and Tinyauth secrets, and a random LDAP admin password, plus `PRIMARY_DOMAIN` and `GATEWAY_PORT`.

- **Interactive terminal:** prompts for the primary domain, HTTPS port, and first admin's email (unless passed via `--domain`, `--https-port`, `--admin-email`). It also asks for a `PROJECT_NAME` if another folder's stack already uses `papergrader`.
- **Non-interactive:** uses defaults.
- **Hand-written `.env`:** if you wrote `.env` before the first run (no LLDAP secrets and no data yet), `run.sh` fills in the missing fields while keeping your values. Only an install that already has data (or `AUTH_MODE=local`) is treated as a pre-SSO install and asked to run `migrate-passwords`.
- **Subsequent runs:** `run.sh` never overwrites `.env`. It only adds missing settings and strips obsolete ones (`AUTH_MODE`, `JWT_*`, `COOKIE_SECURE`, etc.). Every setting is documented in `.env.example`.

Older variable names are automatically renamed in place on every run:

| Old name | New name |
|---|---|
| `DOMAIN` | `PRIMARY_DOMAIN` |
| `EXTRA_DOMAINS` | `ADDITIONAL_DOMAINS` |
| `HTTPS_PORT` | `GATEWAY_PORT` |
| `PUBLIC_PORT` | `PUBLIC_HTTPS_PORT` |
| `HTTPS_BIND` | `GATEWAY_BIND_ADDRESS` |
| `LDAP_LOGIN_PRIMARY_ONLY=false` | `LDAP_LOGIN_ON_ADDITIONAL_DOMAINS=true` |

`ALLOWED_HOSTS`, `AUTH_URL`, `LDAP_ADMIN_URL`, and `TINYAUTH_INSTANCES` are removed because `run.sh` derives them automatically (see [Domains](#domains)). If you had added a custom host to `ALLOWED_HOSTS` by hand, it moves to `ADDITIONAL_DOMAINS` when it is one level below the primary domain, and is dropped with a warning otherwise.

### Output, container names, and storage layout

- **Readable output:** `run.sh` prints a bold header per step (*Configuration*, *Images*, *Certificates*, *User directory*, *Starting*, *Ready*), one tick line per task (with elapsed seconds for slow steps), and a coloured container list at the end. Verbose Podman and `podman-compose` output goes to `./.run.log` (cleared on each `up`); the tail is printed if a step fails. Colours and symbols appear only on a terminal (`NO_COLOR=1` disables colours; non-UTF-8 locales get plain ASCII). `compose` and `logs` print `run.sh`'s own messages to stderr, so pipes like `./run.sh compose exec -T db pg_dump ... > backup.sql` contain only the dump.
- **Container names:** every container is named for its role:
  - Long-running: `papergrader-gateway` (Caddy), `papergrader-sso` (Tinyauth), `papergrader-directory` (LLDAP), `papergrader-database`, `papergrader-api`, `papergrader-worker`, `papergrader-web`, `papergrader-claude-runner`.
  - One-shot setup: `papergrader-directory-db-init`, `-bootstrap`, and `-import`.
  - Separate additional domains: `papergrader-sso-<domain>` for each.
- **Data folders (no Podman volumes):** all persistent data lives in folders next to `run.sh`: `./data/db`, `./data/storage`, and `./data/caddy` (see [Data folders](#data-folders)). Installs from before this change used volumes named `papergrader_dbdata`, `papergrader_storage`, `papergrader_caddy_data`, `papergrader_caddy_config`, and `papergrader_claude-home`; move them once with [`./run.sh migrate-volumes`](#moving-from-podman-volumes-to-data).

### Changing the gateway's Caddyfile on a live server

The Caddyfile is baked into the `gateway` image, and release bundles don't include a copy to edit directly on disk. You have two options:

- **Permanent:** edit `gateway/Caddyfile` in the repo, push a `v*` tag, and run `./run.sh update` on the server (or `git pull && ./run.sh up` in a git checkout).
- **Live patch (survives restarts, not `up` or `update`):** write your modified Caddyfile anywhere and run `./run.sh caddy path/to/Caddyfile`. It copies the file into the running gateway container, validates it against the container's real `DOMAIN` (`PRIMARY_DOMAIN`), `LLDAP_ADMIN_USERS`, and certificates, installs it, and reloads Caddy with zero downtime. If the reload fails, the previous file is restored automatically.
  - `./run.sh caddy --show` prints the currently active Caddyfile (a good starting point).
  - `./run.sh caddy --revert` undoes the last change.

---

### Single sign-on

Login is handled by a gateway running in the same compose stack on the private network. It is the **only** service published to the host network (`GATEWAY_PORT`, default **5904**):

```text
browser -> gateway (Caddy + Coraza WAF + OWASP CRS) -> tinyauth (login: LDAP users, optional Google) -> web -> api
                                                                 users + groups: LLDAP (stored in the app's Postgres)
```

#### URLs and certificates

- App: `https://<PRIMARY_DOMAIN>:5904`
- Login portal: `https://auth.<PRIMARY_DOMAIN>:5904`
- User admin (LLDAP): `https://lldap.<PRIMARY_DOMAIN>:5904`

`PRIMARY_DOMAIN` defaults to `lan.internal`; pass `--domain school.internal` on the first run to change it. Every machine that browses to the app needs this entry in `/etc/hosts`:

```text
<this machine's IP>  <PRIMARY_DOMAIN> auth.<PRIMARY_DOMAIN> lldap.<PRIMARY_DOMAIN>
```

On first run, `run.sh` generates a **self-signed** wildcard certificate (`gateway/tls/`, valid 365 days) for `<PRIMARY_DOMAIN>` and `*.<PRIMARY_DOMAIN>`. It only regenerates if none exists or if `PRIMARY_DOMAIN` changes. Accept the browser warning once for each hostname—including `auth.<PRIMARY_DOMAIN>`, because signing in redirects there.

> **Why not Caddy's built-in CA?** Every browser would have to trust its root certificate, and any browser that previously met another "Caddy Local Authority" rejects the new one with an "invalid signature" error.

To use a real certificate, replace `wildcard.crt` and `wildcard.key` in `gateway/tls/` (keeping those exact filenames). `run.sh` never overwrites existing certificate files; see the comment at the top of [gateway/Caddyfile](../gateway/Caddyfile) for details.

### Domains

Only two settings in `.env` control where the app lives (see `.env.example` for format examples):

| Setting | Format | What it is |
|---|---|---|
| `PRIMARY_DOMAIN` | Bare hostname with at least two labels, e.g. `grader.school.edu` | App at `<it>`, login portal at `auth.<it>`, user admin at `lldap.<it>`. |
| `ADDITIONAL_DOMAINS` | Comma-separated `name[:port]`, e.g. `grader.lan.internal,grader.other.org,papers.example.com:8443` | Extra names for the same app. Manage with `./run.sh domains add NAME[:port]` (also `remove NAME`, `set A,B`, `list`), which restarts the stack for you. |

Each entry in `ADDITIONAL_DOMAINS` is classified as one of two kinds:

- **Alias** — exactly one label below the primary domain (e.g. `grader.<PRIMARY_DOMAIN>`). It shares the primary site's login session (Tinyauth's cookie covers subdomains) and wildcard certificate (`*.<PRIMARY_DOMAIN>`), and has no port of its own. Add it to `/etc/hosts` next to the primary names. Deeper names (`a.b.<PRIMARY_DOMAIN>`), `auth.`, and `lldap.` are refused.
- **Separate domain** — any other hostname. Because Tinyauth's login cookie is scoped to one domain, each separate domain `X` gets its own login portal (`auth.X`) backed by its own Tinyauth container (`<project>-sso-<domain>`), written to `docker-compose.domains.yml` and `gateway/sites/domains.caddy` (both regenerated on every run and gitignored). Users, the app, and the published port are shared. Keep in mind:
  - People **sign in separately on each separate domain**; "Log out" ends only the session on the domain they're currently using.
  - By default (`LDAP_LOGIN_ON_ADDITIONAL_DOMAINS=false`), these portals offer **Google** (or `TINYAUTH_USERS`) only—no LDAP login. Set it to `true` to allow LDAP login there as well.
  - Each separate domain gets **its own certificate** in `gateway/tls/X/` (`wildcard.crt`, `wildcard.key`, `tls.caddy`; covering `X`, `auth.X`, `*.X`), generated only if the folder doesn't already exist. Drop in a real certificate and `run.sh` leaves it untouched. Removing a domain leaves its folder behind (delete it manually if you like). Add `<this machine's IP>  X auth.X` to `/etc/hosts` and accept the cert warning for both.
  - For Google sign-in, add `https://auth.X:<port>/api/oauth/callback/google` as an authorized redirect URI in the Google console for each separate domain.
  - LLDAP's admin UI remains on `lldap.<PRIMARY_DOMAIN>` only.
  - Removing a domain removes its Tinyauth container (named by domain, so other containers aren't renumbered). `./run.sh compose` automatically includes the generated compose file when it exists.

**Derived automatically (never stored in `.env`):** `run.sh` computes these on every run so they can never go stale:
- Tinyauth's login-portal redirect address
- `LDAP_ADMIN_URL` (the Admin page's LLDAP link in `web`)
- `TINYAUTH_INSTANCES` (which Tinyauth answers for which separate domain in `api`)
- `ALLOWED_HOSTS` (cross-site check allowlist in `web`: `localhost`, `127.0.0.1`, primary domain, and all additional domains)

**Ports and reverse proxies:** `GATEWAY_PORT` is where the gateway listens on this machine. If an nginx (or similar) proxy in front serves users on a different port, set `PUBLIC_HTTPS_PORT` (blank = `GATEWAY_PORT`) for the primary domain and its aliases, and `name:port` for any separate domain that differs (no port = `PUBLIC_HTTPS_PORT`). Port `443` is omitted from URLs. The front proxy must:
- forward the `Host` header including its port (the cross-site check compares it against `Origin`),
- pass the TLS server name (SNI) when connecting over HTTPS to the gateway, and
- skip verifying the self-signed certificate (or use a real certificate).

### How identity, users, and security work

**Two checks, one login.** The gateway's `forward_auth` blocks signed-out visitors from reaching the app at all, while the API performs its own independent check to determine identity. Neither `web` nor `api` publishes a port.

**How the API verifies who is signed in.** On every request, the API forwards the browser's Tinyauth session cookie to Tinyauth (`GET /api/context/user`) and trusts only that response. Expired or forged cookies return `401`, and client-sent identity headers like `Remote-Email` are ignored—so nothing else on the private network can spoof an admin. Responses are cached per cookie for a few seconds.

> **Tinyauth `nightly` CSRF note:** Tinyauth versions newer than 5.2.0 enforce a CSRF guard on API calls (returning `403` without its CSRF cookie and `x-csrf-token`). The API handles this automatically by fetching both from `GET /api/context/app` and retrying for both identity checks and logout (see `api.md` under Auth). Gateway `forward_auth` calls (`/api/auth/caddy`, which Tinyauth exempts) and browser requests are unaffected.

Identity depends on how the person signed in:
- **LDAP login:** identified by their immutable LDAP **`uid`** (login name)—never their `mail` attribute, so editing `mail` cannot impersonate someone else.
- **Google (or other provider):** identified by the email Tinyauth reports from the provider.

The API then looks the person up in LDAP using a read-only bind account. Members of `papergrader_admins` (`LDAP_ADMIN_GROUP`) are admins, members of `papergrader_tas` (`LDAP_TA_GROUP`) are TAs, and everyone else gets `403` ("not enrolled"). Manage accounts in LLDAP at `https://lldap.<PRIMARY_DOMAIN>:5904` (user `admin`, password `LLDAP_ADMIN_PASSWORD` in `.env`).

**The `users` table is just a cache.** Papers, grades, and assignments reference rows in `users`, which mirror LDAP (name, role, enrollment) and are matched by LDAP `uid`.
- A new login takes over an existing row matching their email *only* if that row is unlinked (migrated from before LDAP, preserving their papers) or its `uid` has left the directory.
- Another row with the same email is merged in only if its `uid` has left the directory—never if that user still exists. In that conflict, a new person is refused with **`409`**, and an existing person keeps their old cached email.
- There is no login page inside the app (Tinyauth renders it). The Admin page's Users section is a read-only directory view with a link to LLDAP.
- TAs who haven't signed in yet can still be assigned papers (listing users and importing both sync the directory into the cache first).
- Renames, email updates, and role changes in LLDAP propagate automatically: any authenticated request triggers a full directory sync at most once per minute per API process.

**Logging out.** Clicking **Log out** calls `POST /auth/logout`, which ends the Tinyauth session (`POST /api/user/logout` with the visitor's cookie on that domain's Tinyauth) and forwards the cookie-clearing header. The browser returns to the app, and the gateway redirects it straight to the login screen—no intermediate Tinyauth "Logout" confirmation page.

**The WAF (Coraza + OWASP CRS).** The gateway applies the OWASP Core Rule Set with narrow exclusions (`gateway/Caddyfile`, rule IDs `10001`–`10033`) verified by sending realistic requests and real attack payloads through `scripts/waf-probe.py`:
- `PUT`, `PATCH`, and `DELETE` are permitted (CRS defaults to GET/HEAD/POST/OPTIONS only, which breaks edits, assignments, and deletes).
- The two upload endpoints skip body buffering (CRS rejects bodies over 13 MB, and scanned PDFs only cause false positives; `MAX_UPLOAD_MB` still applies).
- Free-text JSON fields—rubric questions, expected answers, criteria, and TA grade feedback—skip SQL/XSS/command/path rules because code, SQL, shell snippets, HTML, and math like `sqrt(` or `../` are normal course content.
- URLs, headers, cookies, names, and all other fields are still inspected in full (an exam or student name that looks like an attack, `<script>` in a URL, or SQL injection in a query string still gets `403`).

If the WAF blocks a legitimate action (`403` from Caddy), inspect the rule ID with:

```sh
./run.sh logs gateway | grep "Coraza: Warning"
```

and add a narrowly scoped exclusion in `gateway/Caddyfile` (matching the existing pattern used for LLDAP's GraphQL endpoint).

### Migrating from the old password login

The app's legacy password login (`AUTH_MODE=local`) no longer exists. When `./run.sh up` encounters an install from before single sign-on, it updates `.env`, generates gateway secrets, starts the gateway, leaves a `.migrate-pending` reminder (shown by `up` and `status`), and **does not touch your users**.

> [!IMPORTANT]
> Back up the database before migrating (see [Backups](#backups)).

When you're ready to move users into LLDAP, run:

```sh
./run.sh migrate-passwords
```

This is never run automatically by `up`, and it is safe to run again. It starts the directory, upgrades the database schema, exports active users to `ldap-bootstrap/users.jsonl`, and imports them into LLDAP in the group matching their old role. Everyone keeps their papers and grades (rows keep their IDs and match by email on first sign-in).

**Passwords cannot be migrated** (LDAP cannot import the stored hashes). Migrated users must either sign in with Google (configure `OAUTH_WHITELIST` and Google credentials) or have an admin set a password for them in LLDAP. The migration that follows drops the unused `users.password_hash` and `token_version` columns; the export never needed them.

### Podman notes

`run.sh` covers day-to-day usage (`./run.sh compose ...` for anything else). Developers can run `./run.sh dev setup` in a git checkout; see [development.md](development.md).

All image references in the Dockerfiles and compose file are fully qualified (`docker.io/library/...`) because Podman refuses short names when running non-interactively.

### First-run checklist

1. Run `./run.sh status` and confirm `papergrader-database`, `-claude-runner`, and `-directory` are *healthy*, and `api`, `worker`, `web`, `sso`, and `gateway` are up. (One-shot containers `papergrader-directory-db-init` and `-bootstrap` run with `--rm` during `up`, so they won't remain listed.)
2. Add `<PRIMARY_DOMAIN>`, `auth.<PRIMARY_DOMAIN>`, and `lldap.<PRIMARY_DOMAIN>` to `/etc/hosts` on the browsing machine, then open `https://<PRIMARY_DOMAIN>:5904` to reach the login portal.
3. Sign in as `admin` (password is `LLDAP_ADMIN_PASSWORD` in `.env`). Confirm the Exams page does *not* show a "Grading isn't ready" banner (or check that `GET /grader/status` returns `"ready": true`). If it isn't ready, run `./run.sh claude-token` and add the token to `.env`.
4. Open LLDAP, add a TA, and add them to `papergrader_tas`. Verify they appear on the Admin page.
5. Create an exam and a rubric, then import one or two PDFs (using *Preview* first) assigned to your TA.
6. Confirm papers progress `uploaded` → (click Grade) `queued` → `grading` → `ready for review`, then sign in as the TA and review one.

---

# Configuration reference

All settings are environment variables sourced from `.env`—**but only variables wired in `docker-compose.yml` reach the containers** (`x-base-env` for `api` and `worker`, `x-api-env` for the `api` only, and the `claude` service block for the runner). Rows marked *not wired* have defaults in `api/app/config.py` but aren't passed through compose yet; add them to `x-base-env` (or the `claude` service) to override them.

### Domains, gateway & networking

| Variable | Default | Used by | Meaning |
|---|---|---|---|
| `PRIMARY_DOMAIN` | `lan.internal` | caddy, tinyauth, web | Main domain: app at `<it>`, login portal at `auth.<it>`, user admin at `lldap.<it>` (bare hostname, two or more labels). See [Domains](#domains). |
| `ADDITIONAL_DOMAINS` | empty | caddy, web, extra tinyauth | Extra names for the same app, comma-separated `name[:port]`: aliases one level below `PRIMARY_DOMAIN`, or separate domains with their own `auth.<name>` portal. See [Domains](#domains). |
| `GATEWAY_PORT`, `GATEWAY_BIND_ADDRESS` | `5904`, `0.0.0.0` | gateway | The single HTTPS port published on this machine and the interface it binds to. Rootless Podman cannot bind ports below 1024. |
| `PUBLIC_HTTPS_PORT` | `GATEWAY_PORT` | tinyauth, web (derived URLs) | External port users type for the primary domain when a front proxy listens elsewhere (see [Domains](#domains)). |
| `ACME_EMAIL` | `admin@example.com` | caddy | Used only for public domains (Let's Encrypt); unused with self-signed certificates. |
| `ALLOWED_HOSTS` | derived by `run.sh` | web (runtime) | Hostnames accepted by the cross-site check: `localhost`, `127.0.0.1`, and every configured domain. Container setting (not in `.env`); see [ALLOWED_HOSTS](#allowed_hosts). |
| `API_INTERNAL_URL` | `http://api:8000` (compose) | web | Internal URL where the proxy forwards `/api/*`. |
| `CORS_ORIGINS` | `http://localhost:4321` | api | Unused in the same-origin proxy setup. *not wired* (no longer in `.env.example`). |
| `PROJECT_NAME` | `papergrader` | run.sh, compose | Compose project name and prefix for every container (`<name>-api`, ...). Set a different value (plus its own `GATEWAY_PORT`) before the first `up` to run a second stack as the same user. `up`, `down`, `restart`, `domains`, `backup`, and `restore` refuse to touch a stack running from a different folder. |
| `PAPERGRADER_REGISTRY`, `PAPERGRADER_TAG` | `localhost/papergrader`, `local` (release compose bakes in its own tag) | compose | Image registry and tag. **Don't set these in a release bundle**—images are locked to `run.sh`'s version (`run.sh` removes them from `.env`). A git checkout builds locally. |

### Identity, LDAP & login UI

| Variable | Default | Used by | Meaning |
|---|---|---|---|
| `TINYAUTH_URL`, `TINYAUTH_INSTANCES` | `http://tinyauth:3000`, derived by `run.sh` | api | Where the API verifies session cookies (primary Tinyauth; separate additional domains map as `host=url,...`). Container settings, not in `.env`. |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `OAUTH_WHITELIST` | empty | tinyauth | Optional Google sign-in at the gateway; whitelist lists allowed emails or `@domain`s. Redirect URI: `https://auth.<PRIMARY_DOMAIN>:<port>/api/oauth/callback/google` (plus one per separate additional domain). |
| `BOOTSTRAP_ADMIN_EMAIL` | `admin@example.com` | lldap, api | Email of LLDAP's built-in `admin` user (an app admin). `migrate-passwords` skips any old user with this same email. |
| `LDAP_BASE_DN` | `dc=example,dc=com` | lldap, tinyauth, api | Directory base DN. |
| `LDAP_ADMIN_GROUP`, `LDAP_TA_GROUP` | `papergrader_admins`, `papergrader_tas` | api, lldap-bootstrap | Members become admins / TAs; anyone in neither gets "not enrolled". |
| `LDAP_LOGIN_ON_ADDITIONAL_DOMAINS` | `false` | extra tinyauth | `false`: only the primary domain (and its aliases) accepts LDAP passwords; separate domains offer only Google (`GOOGLE_CLIENT_ID/SECRET`, `OAUTH_WHITELIST`) and `TINYAUTH_USERS`. Users still need an LLDAP group to enter. `true` (`1`, `yes`, `on`): separate domains accept LDAP too. Run `./run.sh up` after changing. |
| `PASSWORD_CHANGE_ENABLED` | `true` | api | Allows users to change their own password on the Account page (requires current password). `false` hides the form and returns `403`, leaving password resets to LLDAP admins only. Run `./run.sh up` after changing. |
| `LDAP_OBSERVER_USER`, `LDAP_OBSERVER_PASSWORD` | `tinyauth_observer`, generated | api, tinyauth, lldap-bootstrap | Read-only account used by the app and Tinyauth to bind to LDAP (created by `lldap-bootstrap`). |
| `LLDAP_ADMIN_PASSWORD` | generated | lldap | Password for LLDAP's built-in `admin` user (the first app admin, email `BOOTSTRAP_ADMIN_EMAIL`). |
| `LLDAP_JWT_SECRET`, `LLDAP_KEY_SEED`, `LLDAP_DB_PASSWORD` | generated | lldap | LLDAP's session secret, key seed, and Postgres role password. Changing `LLDAP_JWT_SECRET` logs everyone out of LLDAP. **Never change `LLDAP_KEY_SEED`.** |
| `LLDAP_ADMIN_USERS` | `admin` | caddy | Regex of user IDs allowed to open the LLDAP UI (e.g. `admin\|alice`). List every account in LLDAP's `lldap_admin` group; everyone else gets a `403` page at `lldap.<PRIMARY_DOMAIN>` (see [Managing users](#managing-users)). |
| `LDAP_ADMIN_URL` | derived by `run.sh` | web | The Admin page's "Manage in LLDAP" link (`https://lldap.<PRIMARY_DOMAIN>[:port]`). Container setting, not in `.env`. |
| `TINYAUTH_USERS`, `OAUTH_WHITELIST`, `TINYAUTH_VERSION` | empty, empty, `v5.2.0` | tinyauth | Break-glass local users (`user:bcrypt_hash`, `$` doubled), emails/`@domain`s allowed for Google sign-in, and the Tinyauth image tag. Google also requires `GOOGLE_CLIENT_ID/SECRET`. |
| `LOGIN_TITLE`, `LOGIN_FORGOT_MESSAGE` | `Paper Grader`, `Ask the administrator to reset your password.` | tinyauth | Login screen title and text shown on the "forgot password" page. |
| `LOGIN_BACKGROUND` | `/background.webp` | tinyauth, gateway | Login background image: an `https://` URL, or `/backgrounds/<file>` for a file placed in `./backgrounds/` (mounted and served at `/backgrounds/…` on every login address; `./backgrounds/<file>` is accepted and normalized). A URL the browser fetches, not a container path. Replacing the file takes effect immediately; changing the variable needs `./run.sh up`. |
| *(favicon)* | app icon | gateway | Tinyauth has no icon setting, so the gateway serves `/favicon.svg`, `/favicon.ico`, `/favicon-96x96.png`, and `/apple-touch-icon.png` from `gateway/branding/` (baked into the gateway image). Regenerate from `web/public/favicon.svg` with `uv run --with pymupdf python scripts/make-branding.py` (PyMuPDF is deliberately not a project dependency). |

### Database, storage & worker

| Variable | Default | Used by | Meaning |
|---|---|---|---|
| `DB_PASSWORD` | `grader` | db, api, worker | Postgres password (interpolated into `DATABASE_URL`). |
| `STORAGE_DIR` | `/data/storage` (compose) | api, worker | Directory for PDFs and page PNGs (bind-mounted from host `./data/storage`). |
| `STORAGE_URL` | empty | api, worker | Empty: files live in `STORAGE_DIR`. Else an [fsspec](https://filesystem-spec.readthedocs.io) URL: `file:///dir` or `s3://bucket/prefix`. All file access goes through bytes, so no local path is needed. **`s3://` needs `s3fs`, which the image does not install:** add `"s3fs==2026.*"` to `api/pyproject.toml` dependencies (it is an optional extra `s3`, so `uv sync --extra s3` gives it to a dev venv), run `uv lock && ./scripts/export-requirements.sh` and rebuild. S3 credentials/endpoint use the usual `AWS_*` variables, which you must also add to `x-base-env`. **`./run.sh backup` and `restore` only cover local storage** (`data/storage`); with `STORAGE_URL` back up the bucket yourself (the database dump still works). |
| `WORKER_CONCURRENCY` | `2` | worker, claude | Jobs a worker runs at once (Procrastinate concurrency, one thread each); also sets the runner's concurrent CLI limit. |
| `GRADER_MAX_ATTEMPTS` | `2` | worker | Retry attempts per paper on invalid model output. |
| `RENDER_DPI` | `150` | worker | Page image rendering resolution. |
| `IMAGE_PREPROCESS` | `false` | worker | `true`: the page images sent to Claude are converted to grayscale, deskewed (0.3-10°), contrast-enhanced and downscaled. The images the review screen shows are unchanged. |
| `IMAGE_MAX_EDGE` | `2000` | worker | Longest edge (px) of the images sent to Claude when `IMAGE_PREPROCESS` is on; `0` = no limit. |
| `JOB_POLL_SECONDS` | `2.0` | worker | Fallback poll interval for new Procrastinate jobs (they normally arrive by `LISTEN/NOTIFY` at once); on SQLite, the queue poll interval. |
| `WORKER_ID` | container hostname | worker | Identifies a worker so it can requeue its own interrupted jobs after restart. Must be unique per worker (containers already are). *not wired* |
| `MAX_UPLOAD_MB` | `100` | api | Max uploaded file size (`413` above this). |
| `LOG_FORMAT` | `text` | api, worker | `text`: `key=value` log lines. `json`: one JSON object per line (for log shippers). Job lines carry `job_id`, `submission_id` and `exam_id`. |

### Grading & Claude runner

| Variable | Default | Used by | Meaning |
|---|---|---|---|
| `CLAUDE_RUNNER_TOKEN` | **required** | api, worker, claude | Shared bearer secret between the grader client and the runner. |
| `CLAUDE_RUNNER_URL` | `http://claude:9000` (compose) | api, worker | Internal URL of the Claude runner service. |
| `CLAUDE_RUNNER_MAX_REQUEST_MB` | `300` | claude | Maximum runner request size. *not wired* |
| `GRADER_PROVIDER` | `claude_runner` (compose) | api, worker | `claude_runner` (CLI in the `claude` container), `claude_cli` (CLI in-process), `fake`, or `anthropic_api` (stub). Code default outside compose is `claude_cli`. |
| `CLAUDE_MODEL` | `claude-sonnet-5-5` | api, worker | Default grading model (exams can override it). |
| `CLAUDE_SPLIT_MODEL` | empty (uses `CLAUDE_MODEL`) | api | Optional model used for PDF auto-split analysis (e.g. `haiku`). |
| `SPLIT_TOP_FRACTION` | `0.4` | api, worker | Fraction of each page's top shown to Claude during auto-split (`0.1` to `1.0`). Raise if roll numbers appear lower; fewer pages fit per image. |
| `GRADER_TIMEOUT_SECONDS` | `600` | api, worker | Timeout per attempt; also drives stale-job recovery. |
| `EXPERIMENTAL_OPTIMISATION` | `true` | worker, claude | Cheaper Claude CLI grading: all pages in one message (no per-page Read calls), no page transcription (hides the transcript box on review), shorter prompt, JSON schema output format, and replaces Claude Code's system prompt with a one-line prompt (~3,100 fewer tokens per call, measured). `false` restores the original flow. |
| `CLAUDE_BIN` | `claude` | claude (`claude_cli` mode) | Path/name of the CLI executable. *not wired* |
| `CLAUDE_BARE` | `false` | claude | Passes `--bare`: ignores login and uses API key only. Leave `false` for login/OAuth routes. |
| `ANTHROPIC_API_KEY` | empty | claude only | Pay-per-use API key instead of a login/OAuth token. |
| `CLAUDE_CODE_OAUTH_TOKEN` | empty | claude only | Long-lived token printed by `./run.sh claude-token`. |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | empty (off) | api, worker | OTLP/HTTP collector for traces of the api and worker; see [Telemetry](#telemetry). |
| `CLAUDE_CODE_ENABLE_TELEMETRY`, `OTEL_*` | off | claude only | OpenTelemetry export; see [Telemetry](#telemetry). |

### ALLOWED_HOSTS

The `web` service enforces a cross-site write check: any state-changing request must originate from a page served by the host it was sent to, and that host must appear in `ALLOWED_HOSTS`. `run.sh` derives `ALLOWED_HOSTS` from `PRIMARY_DOMAIN` and `ADDITIONAL_DOMAINS` (plus `localhost,127.0.0.1`) on every run—it is not stored in `.env`.

If users browse via an unlisted hostname, **uploads and body-less POSTs fail with `403 "Cross-site POST form submissions are forbidden"`**. Add that hostname with `./run.sh domains add NAME`.

Because `ALLOWED_HOSTS` is read at **runtime**, a single image (including published releases) works on any hostname. If a reverse proxy rewrites `Host`, make sure it sends `X-Forwarded-Host` (the check prefers it). The gateway terminates TLS (see [Single sign-on](#single-sign-on)); any front proxy must forward `Host` and `X-Forwarded-Proto`.

### Sign in with Google

Google sign-in is optional and runs at the gateway alongside LDAP login. Google only proves *identity*: users still need an LLDAP group membership to enter (otherwise "not enrolled"), and their email must match `OAUTH_WHITELIST`.

1. In Google Cloud Console → **APIs & Services → Credentials**, create an **OAuth client ID** of type *Web application*.
2. Add the authorized redirect URI `https://auth.<PRIMARY_DOMAIN>:<port>/api/oauth/callback/google` (plus one per separate domain if you use [additional domains](#domains)).
3. Add `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, and `OAUTH_WHITELIST` (emails or `@school.edu`) to `.env`, then run `./run.sh up`.

---

## Claude login

Claude credentials live strictly in `.env`; the `claude` container persists nothing (there is no login volume). Configure one of:

- **`CLAUDE_CODE_OAUTH_TOKEN`:** run `./run.sh claude-token` (launches a one-off container: open the URL, sign in, paste the code back), put the printed token in `.env`, then run `./run.sh restart`.
- **`ANTHROPIC_API_KEY`:** pay-per-use API key in `.env`.

| Command | Does |
|---|---|
| `./run.sh claude-token` | Signs in once and prints a long-lived token for `.env`. |
| `./run.sh claude-status` | Reports whether Claude is authenticated with what `.env` provides. |
| `claude-login`, `claude-logout` | **Removed.** To sign out, remove the token or key from `.env` and restart. |

> **Upgrading from `claude-login`:** older installs stored login state in `papergrader_claude-home`, which cannot be converted into a token. Run `./run.sh claude-token` once before [`migrate-volumes`](#moving-from-podman-volumes-to-data) (which keeps that volume until `.env` has a credential).

> **Subscription vs API key:** a Claude subscription login is intended for interactive personal use and has usage limits—check the terms before running a full course on one. An API key is the supported option for automated grading services.

## Telemetry

Disabled by default. To export Claude Code usage metrics (sessions, tokens, cost, active time) over OpenTelemetry to your own collector, add to `.env`:

```sh
CLAUDE_CODE_ENABLE_TELEMETRY=1
OTEL_EXPORTER_OTLP_ENDPOINT=https://your-collector
OTEL_EXPORTER_OTLP_PROTOCOL=http/json
```

Then recreate the runner container:

```sh
./run.sh compose up -d --force-recreate --no-deps claude
```

Key details:
- **No student content is exported:** `OTEL_LOG_USER_PROMPTS` and `OTEL_LOG_TOOL_DETAILS` are deliberately not passed through compose.
- **Account fields are attached by default** (email, account ID, and organization ID).
- Each paper runs in a short `claude -p` process, so the export interval is 1 s and the shutdown flush is 5 s; metrics from a killed process can be lost.
- Do **not** use the `console` exporter—it writes to stdout and corrupts the CLI's JSON output.
- Claude Code's built-in analytics is separate and remains enabled unless you set `DISABLE_TELEMETRY=1`.

### Traces from the api and worker

Also off by default. With `OTEL_EXPORTER_OTLP_ENDPOINT` set in `.env`, the `api` and `worker` send OpenTelemetry traces (OTLP over HTTP, to `<endpoint>/v1/traces`) to the same collector: one span per HTTP request, SQL statement and outgoing HTTP call, plus a `grade_submission`, `regrade_questions` or `split_pdf` span per worker job carrying `submission_id` / `exam_id`. `OTEL_SERVICE_NAME` (default `paper-grader-api` / `paper-grader-worker`), `OTEL_EXPORTER_OTLP_HEADERS` and the sampler variables work as usual; only the endpoint is passed through compose, so add others to `x-base-env` if needed. SQL text is included in spans (statements use bind parameters, so no student data), request bodies are not. Recreate with `./run.sh compose up -d --force-recreate --no-deps api worker`.

---

## Operating it

### Logs and health

```sh
./run.sh logs worker          # "grading submission N" / "-> ready_for_review|failed"
./run.sh logs claude          # runner requests
podman exec papergrader-api python -c "import urllib.request; print(urllib.request.urlopen('http://localhost:8000/health').read())"   # api liveness
```

- `GET /grader/status` (admin) reports whether the grading backend is ready.
- **Admin → Models → Check quota** (`POST /grader/usage`) displays session (5-hour) and weekly usage bars for Claude plans, or per-minute request/token limits for API keys. Each check sends one tiny Haiku request and runs only when clicked.

### Deleting papers and exams

Admins can permanently delete both:

- **A paper** (Papers tab → **Delete**): removes its grades, page images, grading history, assignments, and stored PDF. The student record stays.
- **An exam** (Exams page or exam page → **Delete exam**): removes all rubric versions and every paper in the exam. If it contains papers, the dialog shows how many (and how many TA-reviewed grades they hold) and requires **typing the exam's name**.
- Deleting anything with **TA-reviewed grades** requires a second confirmation.
- Papers currently **being graded cannot be deleted**—wait for grading to finish (or for a stuck job to requeue).
- There is no undo; back up first if unsure (see [Backups](#backups)).

### Searching tables

Every table includes a live search box: **My queue**, **Exams**, the **Admin** page's users, each exam's **Papers** tab, and **import preview**.

- Matches **all words in any order**, ignoring case and accents (`ann bio` finds Ann's Biology paper; `jose` finds José).
- Keyboard shortcuts: **`/`** jumps to the search box, **`Esc`** clears it. Active searches show `"N of M"`.
- On **My queue**, search also matches exam name and status, and combines with the Exam and Status filters.
- TAs only see assigned papers and exams, so searches are naturally scoped to those.

### Managing users

With single sign-on (default), accounts, names, passwords, and roles live in LLDAP at `https://lldap.<PRIMARY_DOMAIN>:5904` (log in as `admin`). The app's Admin page is a read-only roster with a link to LLDAP.

| To | Do this in LLDAP |
|---|---|
| Add a person | **Users → Create a user** (user id, email, name, password), then open them → **Group memberships** → add `papergrader_tas` or `papergrader_admins`. |
| Change their role | Move them between the two groups. |
| Remove access | Remove them from both groups (or delete the user). They see "not enrolled"; their papers, grades, and review history stay. |
| Change name or email | Edit the user. The user id (login name) cannot change; an email change keeps the same app account (matched by LDAP `uid`). |
| Reset a forgotten password | Edit the user and set a new password. Users who still know their current password can change it themselves on the **Account** page (see below). |
| Allow Google sign-in | Add their email (or `@domain`) to `OAUTH_WHITELIST` and configure Google keys in `.env`, then run `./run.sh up`. |

> **Why only administrators can open LLDAP:** LLDAP allows any signed-in user to edit their own profile (including email and display name). To protect identity integrity, the gateway allows `lldap.<PRIMARY_DOMAIN>` *only* for user IDs matching `LLDAP_ADMIN_USERS` (default `admin`; regex like `admin|alice`, listing every account in `lldap_admin`). The check runs against Tinyauth's `Remote-User` after the WAF and before LLDAP's login; everyone else receives `403` (*"User management is for administrators only."*). An app admin in `papergrader_admins` who isn't listed in `LLDAP_ADMIN_USERS` still sees the "Manage in LLDAP" link but gets the `403`.

Changes propagate to the app within about 30 seconds (directory responses are cached), and newly added users appear in the Admin page and TA pickers before their first login so you can assign papers ahead of time. Because LLDAP sits behind the WAF, see [Troubleshooting](#troubleshooting) if an action returns an empty `403`.

**Changing your own password.** Users can change their password on the **Account** page (current password, new password twice). The API binds to LLDAP *as that person* with the current password to verify it, then sends the standard LDAP password-modify request (`POST /auth/password`). The read-only account is never used, and passwords are never stored or logged.
- LLDAP's own password policy applies (e.g. minimum length), and its error message is displayed directly.
- Five failed current-password attempts within 15 minutes lock further attempts for the rest of that window (tracked in memory per API process).
- Passwords travel over HTTPS from browser to gateway, and plain LDAP over the private compose network from API to LLDAP (matching Tinyauth's login).
- Users who sign in only via Google have no password to change unless an admin created one in LLDAP.
- Set `PASSWORD_CHANGE_ENABLED=false` in `.env` and run `./run.sh up` to disable self-service password changes (the Account page then explains that admins handle resets).

There is no in-app user deactivation or "forgot password" flow: removing someone from both groups offboards them (keeping their assignments, grades, and history), and forgotten passwords are reset by an admin in LLDAP.

### Exams, rubrics, grading and exports

- **Rubric versions.** Saving a rubric never edits it in place—it creates a new version, and already-graded papers stay linked to the version they used. The Papers table's *Rubric* column and per-question badges on the review page show which version(s) were used (flagging older versions against the latest). Use the Rubric tab's version buttons (or *Earlier versions* → *Load into editor*) to inspect old versions read-only or branch a new version from one.
- **Re-evaluating one question (admins).** Once a full evaluation records which pages belong to each question, admins can regrade an individual question on any rubric version (latest by default), sending only its pages. The grade moves to that version, resets to *pending*, and the paper can hold mixed versions; the prior TA review is discarded (with a warning).
  - **Bulk re-evaluation:** select papers on the Papers tab → **Re-evaluate questions…**, choose the rubric version, and check the questions to redo. Reviewed questions are skipped unless you explicitly include them. Failed attempts leave existing grades intact and can be retried. A full regrade still replaces all questions with a single version.
- **Renaming an exam.** Available on the **Advanced** tab. The name is purely a label (everything references the exam ID), so papers, rubrics, and grades stay untouched and exports update immediately.
- **Rubric JSON import.** Upload JSON on the Rubric tab (`{"questions": [...]}`; see [api.md](api.md#post-examsexam_idrubrics)). Papers graded earlier keep their old rubric version, so **regrade them after importing a corrected rubric**. See `samples/rubric.json` for a working example.
- **Negative marking.** Scores and criterion points can be negative, ranging from `-max` to `+max`. Claude is instructed to go below zero only when the rubric specifies it, and TAs can enter negative scores directly.
- **Feedback layout.** Claude formats marking as `Score: x/max`, followed by one signed line per criterion (`+1  Correct formula`, ` 0  Missed the unit`, `-1  Wrong option`). Line breaks are preserved on screen and in exports.
- **Reviewer notes.** Claude can attach a separate **note** per question (unclear handwriting, valid alternative methods, suspicious prompt-injection text inside student work). TAs see it in a highlighted box during review; it is never included in student-facing feedback or exports.
- **Roster for auto-split (optional CSV).** One column of roll numbers, or two columns (`roll_number,name`) with an optional header. Claude may only pick roll numbers from the roster, using names to disambiguate handwriting. Afterward, roster names take precedence, and an unreadable roll number whose readable name uniquely matches the roster receives that roll number. Uploads are validated upfront with line-numbered errors (duplicate roll numbers, extra columns, `;` delimiters, non-UTF-8, etc.). The import page offers a template; `samples/roster.csv` is an example.
- **Auto-split of combined PDFs.** Shows Claude the top 40% of each page (`SPLIT_TOP_FRACTION`), six pages per image, sending all images in one tool-free request: a 158-page scan becomes ~27 images and completes in roughly half a minute (previously minutes of round-trips). Very long PDFs are split into overlapping chunks and merged. Raise `SPLIT_TOP_FRACTION` (up to `1.0`) if roll numbers appear lower down. Failed splits report the reason and can be retried.
- **Page thumbnails.** The auto-split proposal serves small JPEGs (30 dpi, ~15 KB each) lazy-loaded as they scroll into view; clicking opens the full-resolution page. Up to 2,000 recent thumbnails are cached in server memory.
- **PDF export (single or ZIP).** Each page is widened to display question comments in the margin, with a **marks summary page** prepended at the same page size: exam name, student, total marks out of maximum, and a per-section breakdown. A section is the prefix before the first `.` (`II.3` belongs to Section `II`). Unreviewed AI suggestions are clearly marked.
- **Display of people.** Top bar, TA pickers, and papers/queue tables show **name first, email below**.

### Scaling and throughput

- `WORKER_CONCURRENCY` controls both worker threads per container and the runner's concurrent CLI limit—raise them together with that single variable.
- Run more workers with `./run.sh compose up -d --scale worker=3`. Procrastinate hands each job to one worker, and a task claims its row with a conditional update, so nothing is graded twice.
- API rate limits and costs scale with concurrency, so start low.
- Typical speed: ~10 s for a short paper on a small model; longer for dense handwriting on larger models.

### Backups

```sh
./run.sh backup                     # backups/<time>/db.sql.gz + storage.tar.gz (database + uploaded scans)
./run.sh backup --db-only           # database only  (--files-only: scans only)
./run.sh backup /mnt/usb/2026-12    # custom target folder (must be new or empty)
```

The stack must be running (backups never start containers). Each backup folder is mode `700` and contains:
- `db.sql.gz`: a `pg_dumpall` from `papergrader-database`—covering both exam/grade data **and** LLDAP users, groups, and password hashes.
- `storage.tar.gz`: uploaded PDFs and page PNGs (`data/storage`), captured **after** the dump so every referenced file is present, with numeric ownership preserved.

Both archives are verified (`gzip -t`, `tar -t`, and the dump's closing line); a failed backup deletes its folder. On installs still using old Podman volumes ([below](#moving-from-podman-volumes-to-data)), scans are read from `papergrader_storage`, so prefer backing up **after** `migrate-volumes` and `up`.

> [!WARNING]
> `.env` and `gateway/tls/` are **not** included in backups—copy them separately. **`LLDAP_KEY_SEED` must stay identical**, or LLDAP cannot decrypt restored password hashes. (There is no Claude login state to back up; it lives in `.env`.)

**Restoring** requires an interactive terminal (you type `yes`):

```sh
./run.sh restore backups/20261218-031307              # database + scans
./run.sh restore --db-only backups/20261218-031307    # (--files-only: scans only)
./run.sh up                                           # restore leaves the stack stopped
```

Restore validates both archives before touching anything, saves existing state to `backups/before-restore-<time>/` (skip with `--no-safety-copy`), stops the stack, replaces `data/db` with a fresh cluster loaded from `db.sql.gz` (the two expected `ERROR: role/database "grader" already exists` messages are filtered out; any other error aborts) and/or replaces `data/storage`, and sets the `grader` role password to match `.env`. Always restore using the `.env` from when the backup was taken (matching `LLDAP_KEY_SEED`). Restore refuses to run while data is still in old Podman volumes (run `migrate-volumes` first).

### Upgrades

```sh
./run.sh update                # release bundle: install newest release (run.sh + compose file) and restart
./run.sh update --check        # check whether a newer release exists without installing
./run.sh update v0.10.1-beta   # specific release (note: DB migrations only move forward; downgrading may fail to start)
git pull && ./run.sh up        # git checkout: rebuild changed images and recreate containers
```

- **Version-locked bundles:** a release's `run.sh` has its version baked in and its compose file pins the exact matching images. `update` downloads the bundle into a temp directory, copies its files (never touching `.env`, certificates, or data), atomically replaces `run.sh` last, and invokes `./run.sh up` from the new script.
- **Image cleanup:** once every container of the new version is running and healthy, `up` removes old `api`, `web`, `claude`, and `gateway` images from other versions. While any container is stopped, starting, or unhealthy, old images are kept. Downgrading simply re-downloads that version's images.
- **Database migrations:** the `api` container runs `alembic upgrade head` on startup. Rubric versions, AI/TA grade columns, and LLDAP users/passwords/groups remain intact.
- **First update from older container names** (`papergrader_api_1`): `up` stops and removes those legacy containers first (giving Postgres 30 s to flush), then starts the new descriptively named containers on the same data. If the install used legacy password login, `up` reminds you to run `./run.sh migrate-passwords`.

### Reset

`./run.sh down` stops the stack while keeping all data. To wipe all data (database, LLDAP users, scans, and Caddy state), run:

```sh
podman unshare rm -rf data
```

(`podman unshare` is required because the files belong to container UIDs.) Delete `.env` as well if you want fresh secrets. Neither a reset nor `up` ever re-imports old users—that only happens if you explicitly run `./run.sh migrate-passwords`.

### Data folders

The database, uploads, and Caddy state are plain host folders next to `run.sh`, bind-mounted into containers:
- `./data/db:/var/lib/postgresql/data`
- `./data/storage:/data/storage`
- `./data/caddy:/data`

There are no named Podman volumes, and neither `claude` nor Caddy's autosaved config stores state (credentials live in `.env`; Caddy rebuilds config from its Caddyfile). `run.sh` creates these folders whenever needed.

Because the LLDAP, Tinyauth, and one-shot Postgres client images declare `VOLUME` directives, compose mounts a `tmpfs:` at those paths so no anonymous volumes are created and `podman volume ls` stays clean. (Older versions left behind empty unnamed volumes on recreate; check `podman volume ls` before removing anything, and **do not** run `podman volume prune` while old `papergrader_*` volumes still exist.)

Under **rootless Podman**, the Postgres user (uid `999`) and app user (uid `1000`) map to subordinate UIDs on your host, so `run.sh` sets ownership via `podman unshare chown`. To inspect, copy, or remove files inside `data/`, enter the same mapping—for example `podman unshare ls data/db`. This is also why [`backup`](#backups) uses `pg_dumpall` instead of copying raw Postgres files. `.dockerignore` skips `data/`, and `.gitignore` ignores both `data/` and `backups/`.

### Moving from Podman volumes to `data`

Older installs stored state in Podman volumes. To avoid accidentally booting an empty database alongside real data, **`./run.sh up` refuses to start** if `papergrader_dbdata` still exists while `data/db` is empty. Move over in one step:

```sh
./run.sh claude-token                # first, if Claude login lived in old claude-home volume (else that volume is kept)
./run.sh migrate-volumes
./run.sh up
```

What `migrate-volumes` does (requires an interactive terminal):
1. Lists the planned actions and waits for you to type `yes`.
2. Stops the stack, then for `papergrader_dbdata`, `papergrader_storage`, and `papergrader_caddy_data`, copies each volume into a staging directory via `cp -a` inside a one-off Postgres container (already pulled).
3. **Verifies the copy** (matching filenames, types, owners, modes, and byte-identical contents), and only then renames it into `data/db`, `data/storage`, or `data/caddy`. Any failure stops before deleting anything.
4. Lists the old volumes (those three plus `papergrader_caddy_config` and `papergrader_claude-home`, which have no replacement) and deletes them only after a **second** `yes`. `claude-home` is preserved while `.env` lacks both `CLAUDE_CODE_OAUTH_TOKEN` and `ANTHROPIC_API_KEY`.

It leaves the stack stopped and is safe to re-run: non-empty target folders are compared against their source volume instead of overwritten, and mismatches delete nothing. `up` and `status` remind you while old volumes remain. Note that Podman removes volumes without wiping disk blocks, so old bytes may linger on SSDs or copy-on-write filesystems until overwritten.

### Self-destruct

`./run.sh self-destruct` permanently removes Paper Grader from the machine with **no backup and no undo** (take a [backup](#backups) first). It prints everything it will remove and requires typing:

```text
permanently delete paper grader and all its data
```

in an interactive terminal (no flag or pipe bypasses this).

- **Podman removed:** project containers, pod, networks, any old volumes ([above](#moving-from-podman-volumes-to-data)), all versions of project images, and the Postgres, LLDAP, and Tinyauth images (plus build base images in a git checkout). Any image used by another container is kept.
- **Files removed:** `.env`, `data/`, certificates, extra-domain files, `backgrounds/`, `.venv`, and logs; in a release folder, also `run.sh`, `docker-compose.yml`, and `.env.example`. The folder itself is deleted only if empty. Git checkouts keep their source files.
- **Untouched:** Podman and `podman-compose`, Podman's build cache (`podman system prune`), `backups/`, and any separate downloads.

It acts only on the Podman store of the user running it. If any container, volume, or network fails to remove, no files are deleted so you can fix the issue and retry.

---

## Restarts, reboots and durability

All persistent state lives in host folders, not inside containers:

| Folder | Holds | Survives |
|---|---|---|
| `data/db` | Postgres: users, exams, rubrics, grades, review history, and LLDAP data | `restart`, `stop`/`start`, `down`, container recreation, rebuilds, upgrades |
| `data/storage` | Uploaded PDFs and page images | same |
| `data/caddy` | Caddy state (ACME account and certificates) | same |

Nothing Podman does (`down -v`, `volume prune`, `system prune --volumes`) touches these folders—only deleting them directly does. See [Backups](#backups) and [Data folders](#data-folders).

### What happens on a restart

See [workflows.md section 8](workflows.md#8-restarts-and-recovery) for the full flowchart. In short:

- **Restart policy:** every service uses `restart: unless-stopped`. Crashed containers—and all containers after an engine restart—come back automatically. Only an explicit `stop` keeps a container down.
- **Clean Postgres shutdowns:** Postgres stops with `SIGINT` (fast shutdown). After an *unclean* stop (power loss, OOM kill), it replays its write-ahead log on startup without losing committed data.
- **Startup ordering:** the API retries its database migration for about a minute while Postgres boots (a real migration error still stops it; check `./run.sh logs api`). `web` waits for a healthy API and runs under an init process so it handles `SIGTERM` promptly.
- **In-flight grading jobs:** a restarted worker immediately requeues the rows it had claimed (matched by its container hostname) and gets a Procrastinate job for each. Any other orphaned row is swept after `GRADER_TIMEOUT_SECONDS × GRADER_MAX_ATTEMPTS + 120 s`. Grading results commit in a single transaction at the end, so nothing is half-written—though an interrupted model call is billed twice.
- **Claude stays signed in** because credentials live in `.env`.

**What *is* lost:** unsaved grade edits in an open browser tab, uploads still in flight, and unflushed OpenTelemetry metrics.

> **Durability ≠ backup:** a failed disk or deleted `data/` folder still loses everything. Back up regularly.

### Verified, and not

Verified on the real stack (Podman 5.8, Postgres 16) with live data:
- Recreating every container on new images (including running a new migration against a populated DB): identical row counts, user fingerprint, and all stored files intact.
- Clean full-stack stop: Postgres logged a *fast shutdown* in under a second (no crash recovery on restart); `web` exited in 0.1 s (previously killed after the grace period).
- `SIGKILL` of Postgres during active committed inserts: crash recovery ran cleanly with every acknowledged row present and no gaps.
- Host-killed `api` and `db` processes: automatically restarted by policy, `api` healthy in ~12 s.
- API wait-for-database loop: stayed up retrying without Postgres, then migrated and became healthy once Postgres started.
- Restarted worker requeued only its own interrupted job, leaving another worker's job untouched.

**Not tested:** an actual host reboot, and running out of disk space.

### Podman (rootless)

Restart policies recover **crashes**, but after a **host reboot** rootless containers only auto-start if your user systemd instance has lingering enabled and `podman-restart.service` is active:

```sh
loginctl show-user "$USER" -p Linger        # Linger=yes is required
systemctl --user is-enabled podman-restart.service
loginctl enable-linger "$USER"
systemctl --user enable --now podman-restart.service
```

Other `podman-compose` notes:
- `podman start` starts a container's dependencies automatically.
- `podman-compose` ignores `stop_grace_period` (containers use Podman's 10 s default, which is enough here).
- Containers stopped with `podman kill` or `podman stop` are deliberately *not* restarted by their policy (only crashes are).

---

## Development

Because sign-in relies on Tinyauth and LDAP, run the app in the full stack: `./run.sh up` builds images in a checkout, and `./run.sh dev rebuild` rebuilds and recreates just `api`, `worker`, `web`, and `claude` after code changes.

The API test suite requires no containers (it fakes Tinyauth and LDAP). Setting `GRADER_PROVIDER=fake` in `.env` grades deterministically (half marks) without calling Claude. See [development.md](development.md).

## Tests

```sh
./run.sh dev test      # API, web unit tests, type check, openapi.json check
./run.sh dev test-pg   # Postgres-only tests against a throwaway container
```

For the commit hook, CI, and publishing images, see [development.md](development.md). API tests run against SQLite with a stand-in `claude` executable so they never call the real model. End-to-end checks (full stack through the proxy and a real browser) aren't in the repo yet; see [libraries.md](libraries.md#testing-and-quality).

---

## Troubleshooting

### Grading & Claude

| Symptom | Cause and fix |
|---|---|
| Papers `failed`: "Claude is not logged in…" | Run `./run.sh claude-token`, set `CLAUDE_CODE_OAUTH_TOKEN` in `.env`, run `./run.sh restart`, then click *Grade all* on the exam's Papers tab. |
| Banner "Grading isn't ready" on Exams page | Same: missing/expired login, or wrong `CLAUDE_RUNNER_URL`/`TOKEN`. The banner displays the reason. |
| "Claude runner rejected CLAUDE_RUNNER_TOKEN" | Token mismatch between `.env` and the running `claude` container. Recreate with `./run.sh up`. |
| "Claude runner unreachable" | `papergrader-claude-runner` is down or unhealthy: check `./run.sh logs claude`. |
| Paper stays `grading` | Worker died mid-job. It requeues automatically after `GRADER_TIMEOUT_SECONDS × GRADER_MAX_ATTEMPTS + 120 s`, or at once when that worker restarts; restart the worker if it isn't running. Look at the job itself with `./run.sh compose exec db psql -U grader -c "select id,task_name,status,attempts,scheduled_at from procrastinate_jobs order by id desc limit 20"`. |
| Paper stays `queued` | A usage-limit pause (job scheduled for when the limit lifts: see `scheduled_at` above; the worker log says "usage limit reached"), or no worker is running. A `queued` row with no waiting job is re-deferred by the worker within a minute. |
| Interactive login hangs or fails in the container | Use `./run.sh claude-token` or an API key instead. |
| Telemetry not arriving | Collector unreachable from the container, `CLAUDE_CODE_ENABLE_TELEMETRY` not `1`, or the process died before flushing. |

### Sign-in, LDAP, gateway & WAF

| Symptom | Cause and fix |
|---|---|
| 403 "Cross-site POST form submissions are forbidden" | Host not in `ALLOWED_HOSTS` (add it via `./run.sh domains add NAME` or update `.env` and recreate `web`), or your client omitted the `Origin` header. |
| 413 on upload | File exceeds `MAX_UPLOAD_MB`, or a reverse proxy body-size limit. |
| Everyone logged out suddenly | Tinyauth restarted without its session store, or its secrets changed; users just sign in again. |
| "The sign-in service is unavailable" (503), or "Temporarily unavailable" after signing in | The API can't reach Tinyauth, or Tinyauth refused the call. `./run.sh compose logs --tail 50 api` shows the reason (`sign-in service ...: ... failed`). A `403` there indicates Tinyauth's CSRF guard: use an API image with CSRF retry (see [How identity, users, and security work](#how-identity-users-and-security-work)). |
| Log out does nothing (you stay signed in) | Same cause: Tinyauth's CSRF guard refused `POST /api/user/logout` and the API returned `503`. Fixed by the same CSRF retry. |
| Browser: "can't connect" to `<PRIMARY_DOMAIN>:5904` | Missing `/etc/hosts` line on that machine, or gateway is down (`./run.sh status`: `gateway`, `sso`, and `directory` must all be up). |
| Browser: certificate warning, or "invalid signature" | Self-signed cert: accept it for `<PRIMARY_DOMAIN>`, `auth.<PRIMARY_DOMAIN>`, and `lldap.<PRIMARY_DOMAIN>`. A *signature* error means the browser cached another CA with the same name (an old Caddy install)—remove "Caddy Local Authority" from its certificate manager. |
| LLDAP page: "Error trying to fetch users [401]: Invalid JWT" | Another LLDAP on the same domain (e.g. an old gateway stack) left a cookie this instance can't verify because cookies ignore ports. Clear cookies for the domain, stop the old stack, or use a different `--domain`. |
| An edit, assignment, or delete returns an empty 403, or rubric/feedback with code is refused | Blocked by the WAF. Cases covered in `scripts/waf-probe.py` shouldn't hit this (test with `.venv/bin/python scripts/waf-probe.py`); otherwise check the rule ID as below and add a narrow exclusion. |
| LLDAP: "Error trying to initiate adding the user to a group [403]", or any empty 403 from `https://…:5904` | Blocked by Coraza + OWASP CRS. Run `./run.sh logs gateway \| grep "Coraza: Warning"` to find the rule ID and matched text. Add the narrowest exclusion in `gateway/Caddyfile` (one rule ID, one field, one path, like IDs `10001` and `10002`), then run `./run.sh up`. |
| `lldap.<PRIMARY_DOMAIN>` shows "User management is for administrators only." (403) | Your user ID isn't in `LLDAP_ADMIN_USERS`. Add it in `.env` (e.g. `admin\|alice`, every LLDAP admin account) and run `./run.sh up`, or sign in as `admin`. |
| "Your account is not enrolled in Paper Grader" (403 page) | User exists in LDAP but belongs to neither group. Add them to `papergrader_tas` or `papergrader_admins` in LLDAP; takes effect in ~30 seconds. |
| "Not signed in" (401 page) | No valid Tinyauth session for this address (expired login, or accessed via a different hostname than where you signed in). Open the app from its normal address. |
| "The user directory is unavailable" (503) | App can't reach LLDAP: check `./run.sh logs directory` and verify `LDAP_OBSERVER_PASSWORD` matches (`lldap-bootstrap` reapplies it on every `up`). |
| "I can't sign in after migrating" | Migrated accounts have **no password**. Set one in LLDAP (**Users → person → Modify password**), or whitelist their email for Google sign-in. |
| `./run.sh up` printed "The LLDAP admin password has been changed from .env: the user directory is already set up, skipping its bootstrap." | Expected after changing `admin`'s password in LLDAP: LLDAP only reads `LLDAP_ADMIN_PASSWORD` when first creating `admin`, so bootstrap can no longer log in and is skipped (it already finished its setup). Older `run.sh` versions crashed here with `jq: parse error: Invalid numeric literal` because LLDAP's `401` body is plain text. |

### Containers, startup & Podman

| Symptom | Cause and fix |
|---|---|
| Compose: "set CLAUDE_RUNNER_TOKEN in .env" | A required variable is empty. |
| Containers don't come back after a host reboot (podman) | Rootless Podman needs lingering and `podman-restart.service`; see [Podman (rootless)](#podman-rootless). |
| `api` log shows "waiting for the database (n/30)" | Normal during startup (~1 min of retries). If it ends with "database never became ready", check `./run.sh logs database`. |
| Podman: "short-name resolution" error | Use fully qualified image names (already done in this repo). |
| `./run.sh up` stalls with directory bootstrap, `sso`, and `gateway` at "Created" | Waiting for `lldap` to turn *healthy*. Check `./run.sh logs directory` (is Postgres reachable? did `db-init` exit `0`?). |
| `./run.sh up` fails or prints after reboot: `Starting some container dependencies … container state improper` | Containers were created by an old version that tied them to one-shot setup containers. Run `./run.sh up` to recreate them properly. |
| Error "missing networks" / "profile" from podman-compose | Always use `./run.sh` (or `./run.sh compose <args>`); plain `podman-compose` skips the project name and generated domains file. |
