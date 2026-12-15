# B3 milestone report — Editorial workflow

Date: 2026-12-15. Same sandbox as B0–B2 (PostgreSQL 16.15, Python 3.13; no Docker daemon, no ClamAV, no MinIO).

## Exit criterion (plan §B3): "no illegal transition reachable; every transition = timeline + audit atomically"
| Claim | Status | Evidence (`tests/test_workflow_properties.py`) |
|---|---|---|
| Engine behaves exactly as `policy.json` says | **Met** | all 18 × 18 states × 10 roles (3,188 refused attempts + 52 allowed ones): a refusal is `403` (edge exists, role not allowed) or `409` (no edge) and leaves **no** trace; an allowed move leaves exactly one timeline row (right from/to/role) and one audit row |
| Illegal transitions unreachable **even bypassing the engine** | **Met** | migration `0005`: `state_transitions` table + `BEFORE UPDATE` guard — every one of the 274 non-edges is refused by PostgreSQL itself |
| Timeline + audit are atomic with the state change | **Met** | deferred constraint trigger: a state change commits only if the same transaction wrote a matching timeline row **and** a `state.transition` audit row for that manuscript (tested: each of the 32 legal edges without records is refused; timeline-only, audit-only, wrong target, wrong manuscript, wrong action all refused; all-three accepted). A forced audit failure after the state update rolls everything back |
| Random sequences stay consistent | **Met** | hypothesis random walks (40 examples × up to 30 steps): model state = DB state, timeline == the successful walk in order, audit count = timeline count, tracking number never changes, terminal states never left |
| Concurrent double-actions | **Met** | 8 simultaneous identical transitions → exactly 1 winner, 7 `illegal_transition`, one timeline row |
Mutation checks (each made tests fail): engine ignoring the role; engine omitting the timeline row (DB still refused); assignment without conflict check; decision in any state; revision without its file.

## Delivered (34 new tests + migration/DB guards; 220 total passing; ruff, format, mypy --strict, authz-matrix, policy-drift clean)
* **Screening** — a person confirms scope + format and records the similarity result; releases a *held* submission (editor/EiC only, office cannot); gates assignment.
* **Return to author** — a held submission goes back for correction; the tracking number is kept on resubmission.
* **Desk rejection** — reasoned letter, human only, recorded as a decision, emailed to the author.
* **Assignment** — EiC assigns/reassigns a handling editor; refuses submitter, listed author (email/ORCID), same-name, same-institution (reasons returned); editors must hold an active editor/EiC role. Editors see only their assigned manuscripts.
* **Decisions** — accept / minor / major / reject from `DECISION_PENDING`, letter ≥ 20 characters, immutable record, author notified with the revision allowance; acceptance → production only if the journal's `autoProduction` is on (the one mechanical follow-up automation may do). Automation has no edge into any decision.
* **Revisions & rounds** — files uploaded while a revision is awaited belong to round N+1 and get their own anonymised copy; submitting requires a clean revised manuscript and a written response; round increments; technical check re-runs.
* **Withdrawal**, **correspondence** (author ↔ editorial office; reviewers are never part of it; rate-limited; audited without the text), **deadlines** (screening / assignment / decision / revision, computed from the stage start) and **extensions** (reason mandatory, ≤ 60 days each, ≤ 90 in total per item, append-only, audited).
* Conflict rule for the *actor*: anyone listed as an author (by email/ORCID) cannot act editorially on that manuscript.

## Honest limits
* **Peer review is B4.** There are no reviewer invitations yet, so the path `EDITOR_ASSIGNED → REVIEWERS_INVITED → IN_REVIEW` has no API; the tests drive those two steps through the real workflow engine (legal edges, timeline + audit) as a stand-in. Until B4, a manuscript cannot reach a decision through the API alone except via a revision.
* **Reminders, escalation and overdue e-mails are B5.** Deadlines are *computed and shown*, nothing nags yet. Emails are queued; nothing sends them until B5.
* The edge table in migration `0005` is a **snapshot** of `policy.json`; changing the state machine needs a new migration (a test fails on drift, by design).
* An EiC who is themselves an author of a manuscript is refused (409) and there is no override/second-EiC route yet.
* Conflict checking uses exact-string institution matching (as the prototype does): "UoK" vs "University of Kigali" is **not** detected; a person still has to judge.
* Not verified over a real network: B3 was tested through the FastAPI test client against real PostgreSQL, not a live `uvicorn` (B2's live smoke covered the shared stack).
* `office` can record screening but cannot release a held submission or assign; `integrity` sees only assigned manuscripts (none). Both remain **my proposal** pending University confirmation.
* Still unverified anywhere: Docker image/compose, real ClamAV, real S3/MinIO, ORCID against the real service, IIS.
