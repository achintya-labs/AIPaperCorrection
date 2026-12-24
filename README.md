# Paper Grader

Paper Grader helps a teaching team grade scanned, handwritten answer sheets faster—while keeping humans in control of every final mark.

## How it works

1. **Set up the exam.** An admin creates an exam, writes the rubric, and uploads scanned student papers.
2. **AI does the first pass.** Claude reads each paper, grades every question against the rubric, writes feedback, and notes how confident it is.
3. **TAs review.** Each TA sees the scanned pages next to Claude's suggested mark and feedback, then approves or edits it. Claude's original output is always preserved alongside the TA's decision.
4. **Export and return.** The admin downloads the final grades and annotated PDFs to share with students (or import directly into Moodle).

## What you can do with it

- **Flexible uploads.** Upload one PDF per student, a combined PDF with a CSV of page ranges, or a single combined PDF and let Claude split it into individual papers automatically. You can preview everything before saving.
- **Editable rubrics.** Add questions, points, expected answers, and grading criteria in the app (or as JSON). Older versions are saved, and you can re-grade a question if the rubric changes.
- **Built-in TA queues.** Assign papers manually, in bulk, or round robin. Each TA sees only their own queue.
- **Safe teamwork.** If two people edit the same grade at the same time, the app warns you instead of silently overwriting someone's work.
- **Ready-to-share exports.** Export grades as a spreadsheet (TSV) and annotated PDFs (ZIP). You can also upload a Moodle grading worksheet and get it back filled in with marks, feedback, and PDFs ready for Moodle.
- **Built-in accounts.** Admin and TA roles with a built-in login page and optional "Sign in with Google."

## Getting started

### What you need

- **Podman** (version 5 or newer; rootless works fine)
- **OpenSSL** (used to generate a local security certificate)
- **Python 3** (3.12+ if working on the code)
- **About 3 GB of disk space**
- **A Claude subscription or an Anthropic API key** (for a whole course, an Anthropic API key is recommended since personal subscriptions have usage limits)

> Working on the code? See [docs/development.md](docs/development.md) for developer setup (you'll also need Git and Node 26).

### Run it

Download the latest release (`papergrader-vX.Y.Z.tar.gz`) from GitHub Releases and extract it—or clone this repository.

1. **Start the app.** Pick any domain name you want to use in your browser (it doesn't need to be a real, registered domain—something like `lan.internal` works):

   ```sh
   ./run.sh up --domain lan.internal --admin-email me@example.edu
   ```

   This creates a `.env` settings file and starts everything.

2. **Connect Claude.** Run `./run.sh claude-token`, follow the link, and add the token it prints to `.env` as `CLAUDE_CODE_OAUTH_TOKEN=...` (or add `ANTHROPIC_API_KEY=...` instead). Then restart:

   ```sh
   ./run.sh restart
   ```

3. **Make the domain open on your computer.** If you used a made-up local name like `lan.internal`, add this line to `/etc/hosts` on any computer that needs to access the app (replace `127.0.0.1` with the server's IP if connecting from another machine):

   ```
   127.0.0.1  lan.internal  auth.lan.internal  lldap.lan.internal
   ```

4. **Sign in.** Open <https://lan.internal:5904> (accept the browser's self-signed certificate warning for the app and login page). Sign in with username `admin` and the password found in `.env`:

   ```sh
   grep ^LLDAP_ADMIN_PASSWORD .env
   ```

5. **Add your TAs.** Open <https://lldap.lan.internal:5904> and log in as `admin`. Create accounts and add them to:
   - `papergrader_tas` for TAs
   - `papergrader_admins` for admins

6. **Grade an exam.** Create an exam, add its rubric, upload papers, assign TAs, click *Grade*, and start reviewing.

Want to test it out first? Check [`samples/`](samples/README.md) for a small example exam with a question paper, rubric, and answer sheets.

## Common commands

| Command | What it does |
|---|---|
| `./run.sh up` / `down` / `restart` | Start, stop, or restart the app (your data stays safe in `./data`) |
| `./run.sh status` / `logs` | Check what's running or view logs |
| `./run.sh update` | Update to the newest release (if using git: `git pull && ./run.sh up`) |
| `./run.sh backup` / `restore DIR` | Back up or restore your database and uploaded papers |

## Changing settings

All settings live in `.env` (created automatically on first run). After editing it, run `./run.sh restart`.

Common things you might change:
- **Address and port:** `PRIMARY_DOMAIN` and `GATEWAY_PORT` (default `5904`)
- **Claude setup:** `ANTHROPIC_API_KEY` or `CLAUDE_CODE_OAUTH_TOKEN`, and `CLAUDE_MODEL`
- **Google sign-in:** `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, and `OAUTH_WHITELIST`

For the full list of options, see [`.env.example`](.env.example) or the [configuration reference](docs/how-it-runs.md#configuration-reference).

## More documentation

- [docs/how-it-runs.md](docs/how-it-runs.md) — setup, domains, backups, upgrades, and troubleshooting
- [docs/architecture.md](docs/architecture.md) — how Paper Grader is built
- [docs/workflows.md](docs/workflows.md) — visual flowcharts of each process
- [docs/api.md](docs/api.md) — API reference
- [docs/development.md](docs/development.md) — developing, testing, and releases

## License

Paper Grader is released under the [MIT License](LICENSE).
