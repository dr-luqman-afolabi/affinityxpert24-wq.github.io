# ADR-005: One worker for mail and the clock; reminders exactly once by construction

Status: accepted (B5, 2026-12-16).

## Context
Reminders, expiry and mail must happen once, on time, across restarts and with more than one worker running. Request handlers must never send mail or wait on a mail server.

## Decision
1. **Handlers queue, the worker sends.** `email_outbox` is the queue. A worker claims rows (`FOR UPDATE SKIP LOCKED`, 5-minute claim), sends, then marks `sent` and blanks the body. Failures retry with back-off then stop; a refused recipient is a hard bounce and suppresses the address. Delivery is at-least-once.
2. **Reminders are idempotent by key, not by timing.** Primary key `(manuscript, item_key, ladder_step)` in `reminders_sent`; the key contains item, round and the current number of days (so an extension or a new round starts a fresh ladder). The record and the queued message are written in **one transaction**; a lost race inserts nothing. A late worker sends the latest missed step only and records the rest as skipped.
3. **Time is a parameter.** Every job takes `now`; tests freeze it; a "restart" is just calling again on a new engine.
4. **PostgreSQL advisory locks** serialise each job across workers; no Redis or message broker is needed for this volume. (Redis stays in the compose file for later; nothing depends on it.)
5. **No personal data in the job ledger**; failures record the exception class only.

## Consequences
* Adding a worker for availability is safe. Adding a deadline type means adding a `due_items` entry (it inherits the ladder).
* Changing a ladder step's *name* in policy changes the audience rules (they key on T+3 / T+7) — a test covers the shipped names.
* At-least-once mail: a crash after the relay accepts a message can duplicate it once.
