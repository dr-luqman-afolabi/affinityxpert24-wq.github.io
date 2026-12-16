# B5 milestone report — Scheduler, notifications, analytics

Date: 2026-12-16. Same sandbox as B0–B4 (PostgreSQL 16, Python 3.13; no Docker daemon, no ClamAV, no MinIO, **no mail relay**).

## Exit criterion (plan §B5): "Ladder fires exactly once per step across worker restart (frozen-clock tests); small-cell suppression verified"
| Claim | Status | Evidence |
|---|---|---|
| Each ladder step (T-3, T, T+1, T+3, T+7) fires exactly once, across repeated runs and restarts | **Met** | `tests/test_worker_ladder.py::test_each_step_fires_exactly_once_even_across_restarts`: the clock is set to due-3d-1min, due-3d, due, +1d, +3d, +7d, +30d; at each point the job runs three times, the third time on a brand-new engine (a restart). Editor/EiC mail counts rise exactly as the ladder says and never more; five audit rows; the author gets nothing |
| Real separate worker processes | **Met** | live run: three successive `python -m app.cli worker --once --only reminders` processes against a real server — run 1 sends one reminder (one earlier step skipped), runs 2 and 3 send nothing |
| Concurrent workers | **Met** | 4 threads run the job at the same instant → one reminder; 4 threads × 40 queued messages → each sent exactly once |
| Crash between "recorded" and "queued" | **Met** | a worker killed after the record but before the message rolls both back; the next run sends it once |
| A worker that was down does not flood people | **Met** | first run 8 days late sends the **latest** step only (to the EiC); earlier steps are recorded as skipped (`delivered = false`) |
| Extensions and revision rounds restart the ladder | **Met** | key = item + round + days; test for an extension, and for a second minor-revision round with the same 14 days (the mutation that dropped the round from the key survived my first tests; this test was added and now catches it) |
| Small-cell suppression | **Met** | `tests/test_statsafe.py` (unit + hypothesis properties over random tables: no published count < 5; a published total never leaves exactly one hidden cell; published numbers are the true numbers) and `tests/test_insight_api.py::test_public_statistics_…` over HTTP with a fresh journal (7/3/9 submissions → 2024 *and* 2025 hidden, total 19 shown; rate hidden while any underlying count < 5; median hidden below 5 decisions; no title/id in the payload) |

## Mutation checks (16 run, each file restored afterwards)
All caught: record ignored; catch-up sends the oldest step; T+3 always to the EiC; reviewer reminder shows the tracking number; extension doesn't restart the ladder; **round not part of the key (first NOT caught → test added → caught)**; bounced address not suppressed; claim ignored; no back-off; expiry ignores the injected clock; no complementary suppression; rate published from small counts; public acceptance rate unguarded; author sees reviewer deadlines in the tracker; read someone else's notification; editor sees the whole journal in analytics.

## Delivered (33 new tests; 324 total passing; ruff, format, mypy --strict, authz-matrix, policy-drift clean; migration 0007 up/down)
* **Mail worker** (`app/worker.py`, `app/mailtransport.py`) — request handlers only queue. The worker claims messages (`FOR UPDATE SKIP LOCKED` + a 5-minute claim), sends via SMTP (STARTTLS/login from settings) or, in development, writes `.eml` files; retries with back-off (2^n minutes, max 60) up to `JETED_MAIL_MAX_ATTEMPTS`; blanks the body of anything sent, bounced or failed (it may hold a one-time link); refuses header injection. A refused recipient is a **hard bounce**: the message is marked bounced, the user's address is **suppressed**, the user is told in-app, the audit trail records it (without the address). A 4xx recipient answer (greylisting) is *not* a bounce.
* **Deadline engine / reminder ladder** — the prototype's rules, from `policy.json`: owner at T-3, T, T+1; T+3 the handling editor (or the EiC when the editor is the owner); T+7 the Editor-in-Chief. Record and message are one transaction. A reviewer's reminder carries **no manuscript details** (no tracking number, no title); staff messages name the item and tracking number, **never the reviewer**; authors never hear about reviewers' deadlines.
* **Auto-expiry** — unanswered invitations expire (hand-over to `IN_REVIEW` when nobody is left to wait for), notify the handler, kill the link. The same job also runs lazily inside request handling as before.
* **Other jobs** — `rescan` (files left pending by a scanner outage are scanned again; B2 function now scheduled), `cleanup` (old sessions, tokens, throttle rows, read notifications, delivered mail, job rows; unread notifications and queued mail are never purged).
* **Safety of the loop** — every job runs under a PostgreSQL advisory lock (any number of workers may run; a second one skips), failures are recorded (error class only) and don't stop the loop, `job_runs` ledger (idle runs leave no row), heartbeat.
* **API** — `GET /manuscripts/{id}/tracker` (seven steps with timestamps, next action, review progress counts), `GET /notifications`, `POST /notifications/{id}/read`, `POST /notifications/read-all`, `GET /analytics/summary` (exact; editor = own manuscripts, EiC/admin = journal; overdue list without identities), `GET /public/stats` (suppressed), `GET /admin/jobs` (worker heartbeat, queue counts, recent runs).
* **CLI** — `worker [--once] [--only …]`, `record-bounce`, `clear-bounce`. **Compose** — a `worker` service wired to Mailpit (unverified: no Docker here). **Config** — production/staging now **refuse to start without SMTP**.

## Decisions I took that you should confirm
* **Reminder audience** mirrors the prototype exactly: at T+3 the *handling editor replaces the owner* (the reviewer/author is not reminded again at T+3 or T+7). **Confirmed by the journal owner on 2026-12-16: keep the prototype rule.**
* **Catch-up** sends the latest missed step only (an owner who missed T-3 and T gets T+1, not three emails).
* **Public statistics are deliberately conservative**: the acceptance rate appears only when *both* accepted and rejected counts are at least 5, by-year counts also suppress a second cell to prevent subtraction. A young journal will show almost nothing for a while. Say if you want a softer rule (e.g. rate shown when decided ≥ 5).
* **New contract marker `x-audit-exempt`** (with a written reason) for the two notification "mark read" operations — personal inbox state, not audited. Reviewed and listed in `openapi.yaml`.
* The tracker is visible to author, editor, EiC, office and integrity (same set as deadlines); admin and reviewers get 403/404.

## Honest limits
* **No real mail server was involved.** The SMTP code was tested against an in-process fake SMTP server (accept, 550, 451, unreachable) with STARTTLS off; **STARTTLS, login, and any real relay (DIT) are untested.** SPF/DKIM/DMARC for `uok.ac.rw` is an operations task.
* **Bounces that arrive later** (the relay accepted the message, then a bounce email comes back) have no automatic path: there is no webhook/IMAP reader. They are recorded by hand (`record-bounce`). Choose the provider first, then build the matching ingestion.
* **Delivery is at-least-once**: if the worker dies after the relay accepted a message but before the database says "sent", the message is re-sent after the 5-minute claim lapses.
* **Exactly-once for reminders is application-level** (one transaction + a primary key), not enforced by a database trigger.
* Reminders count calendar days in UTC (no weekends/holidays, no per-user time zone); texts are English only and have not been reviewed by the University.
* Items that exist today are the B3/B4 ones; there is no production-stage deadline until B6. `GET /public/stats` has no server-side cache or rate limit beyond a 5-minute `Cache-Control` header.
* `/ready` does not look at the worker; use `/admin/jobs` (alive = heartbeat < 5 minutes old). No external alerting.
* **Declared in `openapi.yaml` but not built:** `PUT /admin/settings/deadlines` (deadlines can be changed only in the database today), break-glass, production/publish/proofs, `public/articles`, signed file URLs.
* **What was actually run:** the whole suite via the FastAPI test client against real PostgreSQL 16 (324 passed); migration 0007 up/down; the live smoke against a real uvicorn + PostgreSQL with real separate worker processes using the **file** transport (93/93 checks). Docker/compose, real ClamAV, S3/MinIO, ORCID, IIS, the OJS spike, DIT contact and University confirmation of the office/production/integrity permissions remain unverified.
