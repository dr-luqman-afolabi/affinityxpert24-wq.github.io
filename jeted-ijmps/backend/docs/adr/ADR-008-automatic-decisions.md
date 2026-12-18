# ADR-008: Automatic decisions when the reviewers agree

Status: accepted by the product owner (University of Kigali / JETED), to be confirmed by the Editor-in-Chief before go-live.

## Context
The brief asked for sign-up to publication to be fully automated. Until now the system moved every state mechanically except the editorial decision, which a named editor made. The owner chose to automate decisions too.

## Decision
When all reports of a round are in, the system issues the decision itself, but only where the reviewers agree:

| Outcome | Rule |
| --- | --- |
| Accept | every report says accept and the mean score is at least 3.5 |
| Reject | every report says reject |
| Minor revision | every report says accept or minor, at least one says minor |
| Major revision | reports say accept, minor or major, at least one says major |
| Held for a human editor | fewer than 2 reports; a reject mixed with any other recommendation; an accept with a mean score below 3.5; round 3 or later |

The rule is deterministic (no model, no manuscript text). The letter quotes each reviewer's comments to the author and says it was issued automatically; authors can write to the editorial office to have a human editor look again.

## Safeguards
* Per-journal switch `automation.autoDecide`; the Editor-in-Chief or an admin can turn it off at any time. Off means every decision is by a named editor, as before.
* The `system` role may reach a decision state only from `DECISION_PENDING` and can never withdraw (policy.json, enforced in `policy.can_transition`, tested).
* `editorial_decisions` records who decided: a named person, or `automatic = true` with no person (migration 0010, CHECK constraint; rows stay append-only).
* Every automatic decision and every held case is audit-logged; the handling editor is told either way.
* Contested cases are never decided: a reject is issued only if every reviewer says reject.

## Consequences
* A paper can be rejected without an editor reading it. If the Editor-in-Chief is not comfortable with that, switch off `autoDecide` (or change the rule in `app/autodecide.py` and `J.decisionPlan`, which must stay in step).
* The thresholds (2 reports, 3.5, round limit 2) are proposals taken from common practice, not from University of Kigali policy.
* The "appeal" sentence in the letter promises a human look; the editorial office needs a process to honour it.
* Revisions, re-review, screening, editor assignment and reviewer invitation remain human steps.
