# Running and testing JETED locally (localhost)

Three things run locally. The website in `site/` is the prototype (data in the browser only). The real API in `backend/` (section B) now has a partial web front end in `web/` (section C: public pages, sign-in, author submission). Only the author flow is in the new front end; reviewing, editorial, production and admin are still API-only. Test them side by side.

## A. The prototype website (no install beyond Python or Node)
```bash
cd jeted-ijmps/site
python3 -m http.server 8080 --bind 127.0.0.1      # then open http://127.0.0.1:8080/
```
Automated browser check (needs `npm install --no-save playwright && npx playwright install chromium`): `node tests/e2e.js` (37 checks).
A bare `http.server` sends none of the security headers and serves `web.config`; use the Nginx/Apache configs in `deploy/` when you test header behaviour (`BASE_URL=... node tests/e2e.js` then also checks them).

## B. The real backend API
Needs Python 3.12+ and PostgreSQL 16 (Docker Compose also works: `docker compose up`, untested in the authoring sandbox).
```bash
cd jeted-ijmps/backend
python -m venv .venv && . .venv/bin/activate && pip install -e '.[dev]'
createdb jeted_live                                           # a PostgreSQL superuser account
JETED_MIGRATION_URL=postgresql+psycopg://postgres@127.0.0.1:5432/jeted_live alembic upgrade head
psql jeted_live -c "ALTER ROLE jeted_app LOGIN PASSWORD 'choose-a-dev-password'"   # DEV ONLY
export JETED_ENV=dev JETED_COOKIE_SECURE=false JETED_SCANNER=dev-eicar JETED_STORAGE_ROOT=./var/storage
export JETED_DATABASE_URL=postgresql+psycopg://jeted_app:choose-a-dev-password@127.0.0.1:5432/jeted_live
python -m app.cli create-journal --code JETED --name "Journal of Enterprise, Technology and Economic Development"
JETED_NEW_PASSWORD='a-long-passphrase-of-your-own' python -m app.cli create-admin --email you@example.org --name "Your Name"
uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8765
```
* Interactive API explorer (dev only, hidden in production): http://127.0.0.1:8765/api/docs
* The first admin sign-in forces MFA enrolment (`POST /api/v1/auth/mfa/enroll` returns the TOTP secret).
* Mail is **queued** by the API and **sent by the worker** (B5). In development the worker writes `.eml` files instead of sending (`JETED_MAIL_TRANSPORT=file`, folder `JETED_MAIL_DIR`). Until the worker has run, verification and reset links are readable in the `email_outbox` table (`SELECT to_address, body FROM email_outbox ORDER BY id DESC`); once sent, the body is wiped.
* The worker (reminders, invitation expiry, virus re-scans, mail, cleanup): `python -m app.cli worker` (loops until stopped), or `python -m app.cli worker --once` (every job once, e.g. from cron), or `--once --only mail,reminders`. Health: `GET /api/v1/admin/jobs` (EiC/admin).
* Scripted end-to-end run over real HTTP (register, verify, roles, MFA, submit, upload, screening, assignment, reviewer invitations, decline without login, accept, reports, automatic hand-over, the reminder ladder across worker restarts, tracker, inbox, analytics, public statistics, mail sending and bounces, revision, decision, audit):
```bash
JETED_SMOKE_DB=postgresql://postgres@127.0.0.1:5432/jeted_live JETED_SMOKE_ADMIN_EMAIL=you@example.org \
JETED_SMOKE_ADMIN_PASSWORD='a-long-passphrase-of-your-own' python tools/live_smoke.py
```
It creates new users each run; use a throw-away database. Reviewer links are read from the e-mail outbox table before the worker runs, reviewer profiles are seeded in the database (no API until B7), and the smoke starts real `app.cli worker --once` processes (export the same `JETED_*` variables as the API, including `JETED_DATABASE_URL`).

## C. The new web front end (Next.js) on the real API — author submission, sign-in, public pages
Needs Node 22 and the API from section B running on 127.0.0.1:8765. Use the same terminal-free steps below after section B.
```bash
cd jeted-ijmps/web
npm ci
export JETED_API_URL=http://127.0.0.1:8765      # baked in at build time
npm run build && npm start                       # http://localhost:3000
```
* Open http://localhost:3000/login. Create an author account first: register through the API explorer (`POST /api/v1/auth/register`, then read the verification link from the `email_outbox` table as described above), or run the scripted run in section B once — with `JETED_SMOKE_EXPORT=/tmp/seed.json` it writes the e-mail addresses and the shared password of the accounts it creates (author, editor, Editor-in-Chief with a TOTP secret) and leaves a published article to look at.
* As an author: **My portal → Start a new submission** walks the five steps. For a test upload any small `.docx`/`.pdf` works; `JETED_SCANNER=dev-eicar` accepts everything except the standard EICAR test string.
* The browser talks only to `localhost:3000`; the app forwards `/api/v1/*` to the API, so no CORS setup is needed.
* Automated check of all of this on one machine (DEV ONLY, needs a PostgreSQL superuser URL in `PG` and a global Playwright): `bash web/e2e/run-local.sh` — 30 checks.
* Not covered here: Windows quirks (the scripts are bash), Docker, and any HTTPS setup (`JETED_COOKIE_SECURE=false` is for plain localhost only).

## D. Windows (PowerShell) — same steps as B and C
**Written for Windows but not tested on Windows** (everything else in this guide was run on Linux). Tell us the first command that fails and we will fix the guide.

Install once: [Python 3.12+](https://www.python.org/downloads/) (tick "Add to PATH"), [PostgreSQL 16](https://www.postgresql.org/download/windows/) (remember the `postgres` password you choose), [Node.js 22 LTS](https://nodejs.org/). Open **PowerShell** (not cmd). Replace `PGPASS` with your PostgreSQL password and the e-mail/passphrase with your own.

**1. API** (window 1)
```powershell
$env:Path += ";C:\Program Files\PostgreSQL\16\bin"
cd jeted-ijmps\backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1          # if blocked: Set-ExecutionPolicy -Scope Process Bypass
pip install -e ".[dev]"
$env:PGPASSWORD = "PGPASS"
createdb -U postgres jeted_live
$env:JETED_MIGRATION_URL = "postgresql+psycopg://postgres:PGPASS@127.0.0.1:5432/jeted_live"
alembic upgrade head
psql -U postgres -d jeted_live -c "ALTER ROLE jeted_app LOGIN PASSWORD 'devpass123'"
$env:JETED_ENV = "dev"; $env:JETED_COOKIE_SECURE = "false"; $env:JETED_SCANNER = "dev-eicar"
$env:JETED_STORAGE_ROOT = "$PWD\var\storage"
$env:JETED_DATABASE_URL = "postgresql+psycopg://jeted_app:devpass123@127.0.0.1:5432/jeted_live"
python -m app.cli create-journal --code JETED --name "Journal of Enterprise, Technology and Economic Development"
$env:JETED_NEW_PASSWORD = "a-long-passphrase-of-your-own"
python -m app.cli create-admin --email you@example.org --name "Your Name"
uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8765
```
Check: open http://127.0.0.1:8765/api/docs.

**2. Web app** (window 2)
```powershell
cd jeted-ijmps\web
npm ci
$env:JETED_API_URL = "http://127.0.0.1:8765"
npm run build
npm start
```
Open http://localhost:3000.

**3. An author account to test with.** Open the API explorer, call `POST /api/v1/auth/register` (name, email, password), then read the verification link in the database: `psql -U postgres -d jeted_live -c "SELECT to_address, body FROM email_outbox ORDER BY id DESC LIMIT 1"` copy the `token=` value from the link in that message, and send it to `POST /api/v1/auth/verify-email` in the explorer as `{"token": "..."}`. Then sign in at http://localhost:3000/login and use **Start a new submission**.

Not for Windows: `web/e2e/run-local.sh` and the other `.sh` scripts need bash (Git Bash or WSL). Docker Desktop (`docker compose up` in `backend/`) is a possible shortcut but was never run.
