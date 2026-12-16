# B4 milestone report — Peer review

Date: 2026-12-16. Same sandbox as B0–B3 (PostgreSQL 16, Python 3.13; no Docker daemon, no ClamAV, no MinIO, no mail server).

## Exit criterion (plan §B4): "Leakage suite passes over HTTP; decline-without-login works"
| Claim | Status | Evidence |
|---|---|---|
| Leakage suite passes over HTTP | **Met** | `tests/test_review_leakage.py` (12 tests). One manuscript with two completed reviews is seeded with unique canary strings (author name/institution/funding, reviewer names/e-mails/ids, review comments, confidential notes). ~16 readable endpoints plus every queued e-mail and notification are crawled as author, both reviewers, office, production, integrity, admin and unrelated users — before and after the editor's decision. Positive controls prove editor/EiC *do* see what they should, so the crawl is not vacuous |
| Decline works without logging in | **Met** | `test_decline_needs_no_login_and_the_link_is_single_use` (TestClient, no cookie) **and** live over real HTTP from a bare client with no cookie/CSRF (`tools/live_smoke.py`, 69/69 checks against a real uvicorn + PostgreSQL on localhost) |
| Accepting needs the invited account | **Met** | 401 `login_required` (link stays valid), 403 `wrong_account`, CSRF enforced when a session is used — API tests and live smoke |
| The review rules hold even if the API is bypassed | **Met** | migration `0006` + `tests/test_review_db.py` (38 tests): every one of the 30 status pairs is decided by PostgreSQL itself; identity columns immutable; a submitter, handling editor or listed author can never be made a reviewer; a report is validated, immutable and exists exactly when its assignment is `submitted` (checked at commit); hypothesis random walks keep model and DB in step; the analytics role cannot read free-text reasons or reports |
| Concurrency | **Met** | 8 simultaneous invitations for one reviewer → exactly 3 succeed (the cap); 8 simultaneous reports → one winner; racing accept/decline → one winner |

## Mutation checks (each makes a test fail; files restored afterwards)
author sees comments before the decision; audit log shows reviewer identity to admin; reviewer downloads the ORIGINAL file; funding shown without identity rights; anyone with `queue.view` lists reviewers; open reviews not closed when the paper moves on; report allowed before accepting; invitation skips the conflict check; workload cap ignored; accept without sign-in; **decline token reusable**. The last one initially *survived*: replay was still refused because the assignment had moved on, so single-use was only protected twice-over by accident. I added a direct assertion that `email_tokens.used_at` is set, and the mutation is now caught.

## Delivered (71 new tests; 291 total passing; ruff, format, mypy --strict, authz-matrix, policy-drift clean)
* **Matching** — `GET /manuscripts/{id}/reviewer-suggestions`: keyword-overlap ranking (`keyword-overlap-v1`, no ML, nothing leaves the server) with conflicts, workload and availability shown; every call is logged in `ai_invocations` and the audit trail.
* **Invitations** — `POST /manuscripts/{id}/invitations`: conflict check (submitter, listed author by e-mail/ORCID/name, same institution, handling editor, author-excluded list, self), availability/cooldown, workload cap (min of the reviewer's own limit and the policy cap of 3, serialised with a row lock), requires a clean anonymised reviewer copy; emails a single-use hashed link; first invitation moves the paper to `REVIEWERS_INVITED`. Editors can cancel an invitation.
* **Respond** — public `POST /reviews/invitations/preview` and `/respond` (token in the request **body**, not the URL, so access logs never hold it); per-IP throttling of bad tokens (20 failures / 15 min).
* **Reviewer portal API** — own assignments, assignment view, anonymised reviewer-copy download (audited before the first byte; only while accepted/submitted), report submission (4 scores 1–5, comment ≥ 20 chars, optional confidential note to editor, recommendation).
* **Automatic hand-overs by the `system` actor** — `REVIEWERS_INVITED → IN_REVIEW` (two confirmed, or nobody pending and ≥ 1 confirmed) and `IN_REVIEW → DECISION_PENDING` (nothing open, ≥ 1 report). Expired invitations are swept lazily. Deciding is still a person.
* **Editor view** — `GET /manuscripts/{id}/reviews` (identities + reports + confidential notes) needs `identity.reviewer` (editor, EiC).
* **Closing out** — moving to `DECISION_PENDING` or any terminal state (withdrawal included) cancels open assignments and kills their links.
* **Author feedback** — anonymised comments ("Reviewer 1…") appear only for a round that has an editorial decision; never scores, recommendation, confidential note or identity; reviewer deadlines are hidden from the author.
* **Audit** — reviewer actions are logged without identity/scores/recommendation; `/admin/audit` masks reviewer `actor_id` for anyone without `identity.reviewer` (admin and integrity are masked).
* **Second round** — the same reviewer can be invited again for a revised version.

## Decisions I took that you should confirm
* **Public mutation list widened on purpose.** The contract test keeps a reviewed list of unauthenticated POSTs; I replaced `/reviews/invitations/{token}/respond` with `/reviews/invitations/respond` and added `/reviews/invitations/preview`. Reason: the token must not be in the URL. `openapi.yaml` was changed accordingly (the old path never had an implementation).
* `funding` is now shown only to the submitter or holders of `identity.author`, so office/production no longer see it.
* Open reviews are **auto-cancelled** when the editor moves the paper on or the author withdraws.
* **Same-institution conflict is still a hard block** (as the prototype does). Strict, but at a single-university journal it will exclude many colleagues; whether it should become a warning the EiC can override is **your decision**, not changed here.
* `office` / `production` / `integrity` permissions remain my proposal pending University confirmation.

## Honest limits
* **No mail is sent and nothing nags.** Invitations are queued in `email_outbox`; the worker, reminder ladder, escalation and an expiry *job* are B5 (expiry is a lazy sweep until then).
* **The link target `/review/respond` is a frontend page (B7) that does not exist yet.** Today the flow is API-only; the prototype site is unchanged.
* **Reviewer profiles have no API** (keywords/availability/cap are set in the database; the live smoke seeds them). Needs a B7 screen or an admin endpoint.
* Matching is a keyword-overlap rule, not a model. Conflict checking uses exact-string institution matching ("UoK" ≠ "University of Kigali"); a person must still judge.
* Anonymisation is still metadata-only (B2 limits): a reviewer can learn an author from the text of the paper itself.
* EiC can see reviewer identity in the audit log (needed for oversight).
* **What was actually run:** the full suite through the FastAPI test client against real PostgreSQL 16 (291 passed), migrations up/down, and the live smoke against a real uvicorn + PostgreSQL on localhost (69/69, covering invite → decline without login → accept → reports → automatic DECISION_PENDING → decision → anonymised feedback to the author). The reviewer file download was exercised through the test client only, not in the live run.
* Still unverified anywhere: Docker image/compose, real ClamAV, real S3/MinIO, ORCID against the real service, IIS, the OJS spike, the DIT technical contact, official branding.
