# ADR-007: AI is local, advisory, logged — and the database refuses to let manuscript content leave

Status: accepted (B7a, 2026-12-16). Items marked **needs University decision** are proposals.

## Context
The PRD allows AI assistance for editors but promises that it never accepts or rejects a manuscript, that confidential manuscripts are not sent to external AI services unless the Editor-in-Chief enables it with a data-protection agreement, that every AI-assisted action is logged, and that authors disclose their own AI use. A promise kept only in application code can be undone by a later change or a second code path.

## Decision
1. **Three helpers, all advisory and local by default:** reviewer matching (keyword overlap, B4), a scope hint (journal scope terms found in title/abstract/keywords/subject) and a reference check (DOIs found in the manuscript file: syntax, repeats, optionally registered at the public registry). None changes a state, a decision, a score or an assignment. The scope hint appears in the technical check as information only (`pass: null`); it never holds a submission.
2. **The only external call is a DOI-registry lookup carrying DOI strings only** (`data_class = 'identifiers_only'`). It needs **two switches**: the deployment (`JETED_AI_EXTERNAL_ALLOWED`, default off — DIT can keep outbound traffic closed) and the journal (`settings.ai.referenceLookup`, set by the EiC or administrator, default off). With either off the request is refused (409, `external_lookup_off`) and nothing is logged as external.
3. **Every call is a row in `ai_invocations`** (purpose, model, external, data class, result summary, actor, manuscript) and an `ai.invoke` audit event. The result summary holds no manuscript text; for reference checks it holds the DOIs, their status and the registry's public title.
4. **The database enforces the data rule** (migration 0009): an external row must have data class `none` or `identifiers_only`; log rows cannot be edited or deleted; the only permitted change is the human's decision (`accepted_by_human`, who, when), once. The application role has column-level UPDATE on those three columns only. A code-level guard (`app.ai.log_invocation`) refuses before anything is sent.
5. **A human records whether the hint was used** (`POST /ai/invocations/{id}/decision`), once, only someone who can act on that manuscript editorially. This gives the "accepted/rejected by human" field the PRD asks for.
6. **No credentials:** the gateway module imports nothing from the workflow and has no route to a decision endpoint.

## Consequences
* A later developer who adds an external model must add a data class and a migration; the CHECK stops a quiet shortcut.
* The registry request carries the journal's mail address in the User-Agent (`JETED@uok.ac.rw`, as Crossref's polite-use convention asks); no personal data, no manuscript text.
* Embeddings, similarity screening (decision D1), retraction detection and anything that reads manuscript text in a model are **not** built; each needs a new data class decision with the University's Data Protection Officer (D6).
