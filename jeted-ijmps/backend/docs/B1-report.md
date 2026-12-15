# B1 milestone report — Identity & policy

Date: 2026-12-15. Same sandbox as B0 (PostgreSQL 16.15, Python 3.13; **no Docker daemon**, no Redis used).

## Exit criteria (plan §B1)
| Criterion | Status | Evidence |
|---|---|---|
| Generated role × endpoint matrix passes | **Met** | `tests/test_authz_matrix.py`: every implemented non-public operation × 8 roles × anonymous, driven by `x-roles` in `openapi.yaml`; plus "every exposed route is declared in the OpenAPI" guard. Mutation check: loosening one permission made the matrix fail |
| Audit chain verified by trigger | **Met** | every mutating endpoint writes `audit_events` in the same transaction; chain intact after the suite (`/admin/audit` reports it); atomicity test: a failure mid-registration leaves no user |
| Brute-force protection works | **Met** | 5 failures lock an account (even the correct password is refused, `Retry-After` set), exponential back-off, per-IP spray limit, MFA-guessing limit, registration limit; unlocks after expiry |

## Delivered (all exercised by 99 passing tests, plus a real `uvicorn` + `curl` smoke)
Register (enumeration-safe, equal timing), email verification (single-use, hashed, expiring tokens), login (argon2id with rehash,
dummy-hash for unknown users), server-side sessions (hash-only, absolute + idle expiry, rotation on login/MFA/role change, logout),
CSRF (HMAC token, required on every cookie-authenticated write), TOTP MFA (enrol, confirm, verify; AES-256-GCM at rest; replay-proof;
10 hashed one-time recovery codes; mandatory for editor/eic/admin/office/production/integrity), ORCID OAuth (state bound to the session,
single use, uniqueness, `orcid_verified` only from the callback), RBAC engine (`require(permission)`, deny by default, per-journal roles),
admin role management (revokes the target's sessions, cannot change own roles), audit service with credential redaction,
problem+json errors that never echo submitted values, CLI to create the journal and first admin, production config refuses dev secrets.

## Defects the tests found and I fixed
- `jeted_app` lacked `DELETE` on `journal_roles` (only visible because tests run the API as the least-privilege role).
- `/api/v1/meta` (B0) was undeclared in `openapi.yaml` — caught by the new undeclared-route guard.
- FastAPI wraps included routers lazily; my first route-discovery returned nothing and two guards passed vacuously. Now asserts a minimum.

## NOT verified / NOT done — read before relying on this
- **ORCID against the real ORCID service** — never called; tested with a fake client only. Needs University-registered credentials.
- **Password reset / change** — not built (needed before any pilot). **Account recovery without MFA device** is by recovery code only.
- **Breached-password check** is a small *local* common-password list, not a HIBP-style lookup (needs a University privacy decision).
- **Email is queued, not sent** (worker is B5). Verification/reset tokens sit in `email_outbox.body` until then; the B5 worker must blank bodies after sending.
- **Proxy/IP**: behind Nginx set `FORWARDED_ALLOW_IPS`, otherwise all users share one IP and the per-IP limit can lock everyone out. A campus NAT shares one IP too: the 30-failures/15-min IP limit is a tunable guess, not tested at scale.
- Locking by email lets an attacker deny a victim sign-in for up to 15 minutes (accepted trade-off; back-off is capped).
- Cookie lacks the `__Host-` prefix; no SSO (OIDC/SAML, decision D3); no session-list/"sign out everywhere" UI.
- `/admin/audit` verifies the whole chain per request (O(n)); fine for a pilot, needs a scheduled job later (B8).
- **Proposed roles** `office`, `production`, `integrity` have conservative permissions invented by me (`tools/export_policy.js`): the University must confirm them.
- Docker image/compose and the GitHub Actions run for B1 are still unverified until their first run.
