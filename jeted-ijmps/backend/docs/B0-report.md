# B0 milestone report — Foundations

Date: 2026-12-15. Branch `claude/clever-meitner-9f3ara`. Authoring sandbox: Linux, PostgreSQL 16.15, Python 3.13, Node, **no Docker daemon**.

## Done and verified (commands were actually run)
| Deliverable | Evidence |
|---|---|
| `schema.sql` executes on real PostgreSQL 16 | via Alembic `0001`; 26 tables + 1 view + 7 enums |
| Alembic migrations up/down | `upgrade → downgrade base → upgrade → downgrade base → upgrade` clean; `downgrade` to base leaves only `alembic_version`; baseline downgrade refused when `JETED_ENV=production` |
| Least-privilege roles (`0002`) | `jeted_app` cannot UPDATE/DELETE audit/timeline, cannot run DDL; `jeted_readonly` cannot read review reports or write |
| FastAPI skeleton | `/health`, `/ready` (503 when DB down), `/api/v1/meta`, security headers, request-id, docs disabled in production |
| Policy loader (`app/policy.py`) | deny-by-default; `system` actor limited to an explicit allow-list |
| `policy.json` drift check | `node tools/export_policy.js --check` passes |
| Authorisation matrix | `tools/authz_matrix.py` → `docs/authz-matrix.md`; test fails if stale |
| Tests | **55 passed** (pytest): policy/state machine (incl. property tests), OpenAPI contract, DB invariants, migrations, API |
| Test strength | mutation check: removing the tracking-number trigger and making the audit hash timezone-dependent made 9 tests fail |
| Static checks | `ruff check`, `ruff format --check`, `mypy --strict` (app) all clean |
| Bug found & fixed by the DB tests/migration | `schema.sql` `%` characters broke psycopg parameter parsing (migration escapes them); downgrade originally destroyed `alembic_version` |
| `dev_bootstrap.py` | run against real PostgreSQL: refuses in production; `jeted_app` can log in and is denied DDL |

## Written but NOT verified
| Item | Why | What verifies it |
|---|---|---|
| `Dockerfile`, `docker-compose.yml` | no Docker daemon here; only `docker compose config` (syntax) passed | first `docker compose up` on a machine with Docker |
| `.github/workflows/jeted-backend.yml` | cannot run GitHub Actions; YAML parses and each command was run locally | first run on GitHub |
| MinIO / ClamAV / Mailpit / Redis services | defined, not exercised (no code uses them until B2–B4) | B3 (uploads), B4 (mail) |

## Not done
- **ADR-001 spike not executed.** ADR is `Proposed` with a spike protocol; the decision needs named University deciders.
- No authentication, users API, submission API or workers yet (B1+).
- Role `production` (and `office`, `integrity` in the DB enum) not yet in `policy.json` — B1.

## Honest findings for the plan
1. The prototype's `system` actor could perform any transition including decisions; now restricted by `system_transitions` (prototype + `policy.json` + backend).
2. Audit hashing must not depend on session time zone (fixed: epoch-based, tested under four zones).

## Exit criteria (plan §B0) — status
- `docker compose up` healthy — **unverified** (no Docker daemon).
- CI green incl. `export_policy.js --check` — **commands pass locally; Actions run pending**.
- ADR-001 merged — **merged as Proposed; not decided**.
