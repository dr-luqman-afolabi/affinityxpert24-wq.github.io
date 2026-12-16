# Running and testing JETED locally (localhost)

Two separate things run locally today. **They are not connected yet**: the website in `site/` is the prototype (data in the browser only); the real API in `backend/` has no web front end until B7. Test them side by side.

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
* No mail worker exists until B5: verification and reset links are written to the `email_outbox` table (`SELECT to_address, body FROM email_outbox ORDER BY id DESC`).
* Scripted end-to-end run over real HTTP (register, verify, roles, MFA, submit, upload, screening, assignment, reviewer invitations, decline without login, accept, reports, automatic hand-over, revision, decision, audit):
```bash
JETED_SMOKE_DB=postgresql://postgres@127.0.0.1:5432/jeted_live JETED_SMOKE_ADMIN_EMAIL=you@example.org \
JETED_SMOKE_ADMIN_PASSWORD='a-long-passphrase-of-your-own' python tools/live_smoke.py
```
It creates new users each run; use a throw-away database. Reviewer links are read from the e-mail outbox table (no mail worker until B5), and reviewer profiles are seeded in the database (no API until B7).
