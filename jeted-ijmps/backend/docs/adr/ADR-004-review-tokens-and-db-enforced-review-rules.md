# ADR-004: Invitation tokens travel in the body; review rules are enforced by the database

Status: accepted (B4, 2026-12-16) — public-endpoint change needs University security sign-off.

## Context
Reviewers answer an emailed invitation, sometimes without an account session (declining must work from the link alone). Double-blind review means a leak of reviewer identity, author identity or report content is a serious integrity failure.

## Decision
1. **Token in the request body.** `POST /reviews/invitations/{preview,respond}` take `{token, accept, reason?}`; the original contract had the token in the path. URLs end up in access logs, proxies and browser history; bodies do not. The emailed link is a frontend URL (`/review/respond?token=…`) that posts the token. Tokens are random, stored only as hashes, single-use, tied to one assignment, and bad guesses are throttled per IP.
2. **Decline needs only the link; accept needs the invited account** (signed in, CSRF-checked). An accept link never works for another account.
3. **The database enforces the review rules** (migration 0006): assignment status graph, immutable identity columns, who may never be a reviewer, report shape and immutability, "report exists exactly when submitted" (deferred, at commit), token↔assignment, and column-level privileges for the analytics role. The API is not the only line of defence.
4. **Identity firewall** is tested end to end by a canary crawl (`tests/test_review_leakage.py`), not by reading code.

## Consequences
* Two new unauthenticated POSTs are on the reviewed public-mutation list; both are rate-limited and audited.
* Changing the status graph needs a migration (same as ADR for the manuscript state machine).
* Same-institution conflict remains a hard block (confirmed by the journal owner, 2026-12-16).
