#!/usr/bin/env bash
# DEV ONLY. Runs the web end-to-end test against a real API + PostgreSQL on this machine.
# Needs: the backend venv and a PostgreSQL superuser URL as in backend/docs/LOCALHOST.md, Node 22, Playwright (global).
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"; BACK="$HERE/../backend"
PG="${PG:-postgresql://postgres@127.0.0.1:54329}"; DB=jeted_web_e2e; API=8766; WEBP=3100
export PATH="${VENV:-/tmp/jeted-venv}/bin:$PATH"
cleanup() { [ -n "${API_PID:-}" ] && kill "$API_PID" 2>/dev/null; [ -n "${WEB_PID:-}" ] && kill "$WEB_PID" 2>/dev/null; true; }
trap cleanup EXIT
cd "$BACK"
psql "$PG/postgres" -qc "DROP DATABASE IF EXISTS $DB WITH (FORCE)" -c "CREATE DATABASE $DB"
JETED_MIGRATION_URL="postgresql+psycopg://${PG#postgresql://}/$DB" alembic upgrade head >/dev/null 2>&1
psql "$PG/$DB" -qc "ALTER ROLE jeted_app LOGIN PASSWORD 'live-dev-pw'"
export JETED_ENV=dev JETED_COOKIE_SECURE=false JETED_SCANNER=dev-eicar JETED_STORAGE_ROOT=/tmp/jeted-web-e2e-storage
export JETED_DATABASE_URL="postgresql+psycopg://jeted_app:live-dev-pw@${PG#*@}/$DB"
export JETED_PUBLIC_BASE_URL="http://127.0.0.1:$WEBP"
rm -rf "$JETED_STORAGE_ROOT"
python -m app.cli create-journal --code JETED --name "Journal of Enterprise, Technology and Economic Development" >/dev/null
JETED_NEW_PASSWORD='Granite-Lantern-Voyage-2026' python -m app.cli create-admin --email admin.web@example.org --name "Web Admin" >/dev/null
uvicorn app.main:create_app --factory --host 127.0.0.1 --port $API >/tmp/jeted-web-e2e-api.log 2>&1 & API_PID=$!
sleep 4
# the live smoke run creates a published article and accounts with known passwords, and exports them
JETED_SMOKE_BASE="http://127.0.0.1:$API" JETED_SMOKE_DB="$PG/$DB" JETED_SMOKE_ADMIN_EMAIL=admin.web@example.org \
  JETED_SMOKE_ADMIN_PASSWORD='Granite-Lantern-Voyage-2026' JETED_SMOKE_EXPORT=/tmp/web-seed.json python tools/live_smoke.py | tail -3
# a small anonymous .docx for the upload check (generated with the backend's own test helper)
( cd "$BACK" && python -c "import sys; sys.path.insert(0,'.'); from tests.docfiles import make_docx; open('/tmp/web-e2e.docx','wb').write(make_docx())" )
cd "$HERE"
export JETED_API_URL="http://127.0.0.1:$API"
node node_modules/next/dist/bin/next build >/tmp/jeted-web-e2e-build.log 2>&1  # rewrites are baked in at build time, so build with the right API URL
node node_modules/next/dist/bin/next start -p $WEBP >/tmp/jeted-web-e2e-web.log 2>&1 & WEB_PID=$!
sleep 4
WEB="http://127.0.0.1:$WEBP" SEED=/tmp/web-seed.json node e2e/e2e.js
