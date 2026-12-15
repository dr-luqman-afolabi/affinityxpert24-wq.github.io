# ADR-001: Relationship between the custom backend and OJS

- **Status:** **Proposed** — default recommendation only. The OJS spike below has **not been executed**.
- **Date:** 2026-12-15
- **Deciders:** to be named by the University (suggested: Editor-in-Chief, UoK IT lead, DPO). Not decided by the developer alone.

## Context
PRD §13.2 offered three paths. The prototype proves rules that OJS does not model natively: the 7-step author tracker,
the T−3/T/T+1/T+3/T+7 escalation ladder, the identity firewall (authors see counts only), the EiC-switchable automation
policy, and a hash-chained audit trail. `schema.sql`, `policy.json` and `openapi.yaml` already encode these for a custom backend.

## Options
- **A — OJS-led:** OJS is the system of record; custom code wraps it through plugins/APIs.
- **B — Custom-led (default):** this backend is the system of record; OJS is skipped, or used only for public site / OAI-PMH.
- **C — Fully custom:** B without any OJS component.

## Decision (proposed)
**Option B.** Switch to A only if the spike below passes **every** P0 criterion; otherwise stay on B or C.

## Spike protocol (time-box: 1 week, one engineer, throw-away OJS instance — **not yet run**)
Pass requires doing each of these **only via documented APIs/plugins**, with no core patches and no direct DB writes:

| # | P0 action | Evidence to record |
|---|---|---|
| 1 | Create a submission with files | request/response, version of OJS |
| 2 | Assign a handling editor | |
| 3 | Invite a reviewer and record accept/decline | |
| 4 | Record a review report with scores | |
| 5 | Record an editorial decision | |
| 6 | Start a revision round | |
| 7 | Publish an article into an issue | |
| 8 | OAI-PMH export of the published article | |
| 9 | Read workflow events (for our audit trail) | |
| 10 | **Identity firewall:** author-facing API never exposes reviewer identity or per-reviewer timestamps | negative test |
| 11 | **Admin cannot read decisions/reviewer identities** without a logged break-glass | negative test |

Record results in this file, change Status to Accepted, and name the decider. Any failed P0 ⇒ Option B/C.

## Consequences (if B is accepted)
No dependency on OJS release cycles or plugin compatibility; we own correctness of the review workflow and must
build public pages, DOI deposit and OAI-PMH ourselves (milestone B6). Reversible: the data model keeps standard
identifiers (ORCID, ROR, DOI) so a later OJS import/export is possible.
