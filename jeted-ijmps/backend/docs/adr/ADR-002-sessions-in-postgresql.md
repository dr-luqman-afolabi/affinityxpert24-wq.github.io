# ADR-002: Server-side sessions and login throttling live in PostgreSQL (not Redis)

- **Status:** Accepted for B1 (reversible; revisit at B8 load test)
- **Date:** 2026-12-15
- **Deciders:** engineering (no University decision required; no data leaves the database)

## Context
Backend plan §5.1 proposed Redis for sessions. B1 needs: revocation that is atomic with a privilege change,
hash-only storage of session tokens, shared brute-force counters across workers, and a hermetic test suite.

## Options
1. **Redis sessions** — fast; a second stateful system to secure, back up and keep consistent with role changes.
2. **PostgreSQL sessions** (chosen) — one system of record; "revoke all sessions of user X" is the same transaction as
   "change X's roles" (tested); throttle counters use `INSERT … ON CONFLICT` row locks, so they are correct across workers.
3. Signed stateless tokens (JWT) — cannot be revoked server-side; rejected.

## Decision
Sessions (`sessions`), throttling (`login_throttle`) and MFA recovery codes are PostgreSQL tables (migration 0003).
Only SHA-256 of the cookie token is stored. Redis remains in the compose stack for the worker queue (B5).

## Consequences
+ Fewer moving parts; transactional revocation; full test coverage without extra services.
− One small write per authenticated request at most once a minute (sliding idle timeout); acceptable at pilot scale.
− If measured load at B8 shows contention, move sessions to Redis behind the same functions in `app/deps.py` and `app/routers/auth.py`.
