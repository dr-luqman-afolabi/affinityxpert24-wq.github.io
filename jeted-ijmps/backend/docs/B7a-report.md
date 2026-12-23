# B7a milestone report — Advisory AI gateway

Date: 2026-12-16. B7 in the plan has two halves: the AI-assisted backend (this report) and the Next.js frontend (B7b, not started — see the end). Same sandbox as before: no Docker, no ClamAV, no mail relay, and **no access to crossref.org**.

## What was asked and what exists
Plan §5.6: "Local, advisory-only features first (reviewer matching, scope hint, reference/DOI validation via public Crossref data, bottleneck analytics). Every call → `ai_invocations`. A DB `CHECK` and a code-level guard prevent manuscript text going to an external service. AI has no credentials to call decision endpoints."

| Item | Status | Evidence |
|---|---|---|
| Reviewer matching | Already built in B4 (keyword overlap); now logged through the gateway with its data class | `test_reviewer_matching_is_logged_with_its_data_class` |
| Scope hint | **Built**: `POST /manuscripts/{id}/ai/scope-hint`; also shown, information only, in the technical check | unit + API tests; journal terms overridable (`PUT /admin/settings/ai`) |
| Reference/DOI check | **Built**: DOIs extracted from the latest scanned DOCX/PDF, syntax and repeats; optional registry lookup | API tests with a **fake registry** |
| Bottleneck analytics | Exists from B5 (overdue lists, tracker); no new AI | — |
| Every call logged; human decision recorded | **Built** | `ai_invocations` row + `ai.invoke` audit event; `POST /ai/invocations/{id}/decision` (once) |
| DB check against manuscript content leaving | **Built and tested** (migration 0009) | `tests/test_ai_db.py`: external ⇒ `none`/`identifiers_only` only; rows append-only except one human decision; app role has column-level UPDATE on the three decision columns only |
| Two-switch rule for the external lookup | **Built and tested** | deployment (`JETED_AI_EXTERNAL_ALLOWED`) **and** journal (`ai.referenceLookup`), each alone refused with 409 |

## Checks
* **Tests:** 22 new in `test_ai_unit.py`, `test_ai_api.py`, `test_ai_db.py`; full suite **451 passed** after the migration fix below; ruff, format, mypy --strict, authz matrix and policy drift clean.
* **Mutation checks (16 + 2 reruns):** first run 14 caught, 2 survived — the scope threshold (`<` vs `<=`; the test used 0 and 1 hits but not exactly 2) and history showing other manuscripts' entries; both tests added, both mutations then caught.
* **Bug found by the existing suite:** my first `downgrade()` revoked column privileges after dropping the columns, so migration 0009 would not go down; fixed and the up/down/up tests pass.
* **Live run:** real uvicorn + PostgreSQL, **126/126 checks** (9 new in section 8: scope hint, author refused, local reference check, lookup refused while switches are off, journal switch alone not enough, decision recorded once, history, **no external call logged**, log not rewritable even by the database owner). No tracebacks in the server log.

## Decisions I took that you should confirm
1. **Scope hint never holds a submission.** The prototype held a submission flagged out of scope; the backend technical check shows the hint as information (`pass: null`) and leaves judgement to the editor. Say if you want the prototype's hold.
2. **Scope terms** default to the prototype's 24 terms; at least 2 must match, as in the prototype. The EiC can replace the list in settings.
3. **Who can call it:** the editor handling the manuscript and the EiC (not office, reviewers, authors).
4. **The registry request names the journal's mail address** (`JETED@uok.ac.rw`) in its User-Agent.
5. Everything external is **off** until both the deployment and the EiC switch it on, and the PRD's data-protection agreement point is left to the University.

## Honest limits
* **The real Crossref API was never called.** The client (`CrossrefLookup`) is tested only against fakes; its parsing assumes `message.title[0]`. Expect to adjust once it can reach `api.crossref.org` (DIT must also allow that egress).
* **No retraction detection** and no check that a DOI's metadata matches the citation text. A DOI that exists is not thereby a correct reference.
* DOI extraction is a pattern over the text: references without DOIs are not checked; a DOI broken across a PDF line may be missed or cut; at most 150 DOIs per run and 60 lookups.
* **Reviewer matching is still keyword overlap.** No embeddings or local model were built or evaluated (no model available here and no decision yet from the DPO, D6). **Similarity screening is still not run (D1).**
* The AI log has no retention schedule yet (needs the University's decision D6); `result` holds DOIs and public registry titles.
* The prototype's UI does not call any of this yet (B7b).
