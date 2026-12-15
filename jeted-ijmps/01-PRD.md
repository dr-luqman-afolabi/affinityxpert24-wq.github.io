# JETED Integrated Journal Management and Publishing System (IJMPS)
## Product Requirements Document (PRD) — v0.1 DRAFT

| | |
|---|---|
| **Product** | IJMPS for the *Journal of Enterprise, Technology and Economic Development* (JETED), University of Kigali |
| **Platform brand (proposed)** | UoK Journals — Scholarly Publishing Platform (`journals.uok.ac.rw`, proposed) |
| **Status** | Draft for institutional review. Nothing here is approved or built. |
| **Owner** | Editor-in-Chief, JETED (to be confirmed) |
| **Companion document** | `02-master-development-prompt.md` |

> **How to read this document.** Requirements carry IDs (e.g. `SUB-03`) so they can be traced into tickets and tests. Priority: **P0** = required for launch, **P1** = required within 3 months of launch, **P2** = later. Items marked **[DECISION]** need an institutional answer before the affected phase starts (collected in §17). Deadlines, domains, timelines and technology choices are *proposals*, not commitments.

---

## 1. Purpose and vision

JETED needs more than a journal website. It needs a manuscript management and publishing system comparable in function to Editorial Manager or Springer Nature's submission systems, with two differentiators:

1. **Real-time transparency** — authors, reviewers and editors can see where a manuscript is and how long it has been there, without emailing the editorial office.
2. **Editorial accountability** — every action is attributable, timestamped and auditable; delays escalate automatically.

The platform is built so that other University of Kigali journals can be added later without rebuilding infrastructure (multi-journal from day one).

### 1.1 Goals
| ID | Goal | Measure of success (proposed targets) |
|---|---|---|
| G1 | Fully digital manuscript lifecycle, submission → publication | 100% of JETED manuscripts handled in-system |
| G2 | Eliminate status-chasing email | ≥ 60% reduction in "where is my manuscript" emails within 6 months |
| G3 | Faster, predictable turnaround | Median submission-to-first-decision ≤ 45 days |
| G4 | Defensible research integrity | 100% of manuscripts pass integrity checks before review |
| G5 | Reusable institutional platform | Second journal onboarded with configuration only (no code changes) |

### 1.2 Non-goals (v1)
- AI making or recommending *final* accept/reject outcomes (AI assists humans only — §10).
- Replacing OJS's public reading experience wholesale (see §13 architecture decision).
- A general-purpose CMS or institutional repository.
- Full typesetting automation (production in v1 is a managed workflow with file uploads, not automated layout).

---

## 2. Users and personas

| Persona | Description | Primary needs |
|---|---|---|
| **Author** | Researcher (often early-career, possibly low bandwidth) submitting work | Simple submission, clear status, revision handling, no repeated emails |
| **Corresponding author** | Author with submission authority for a manuscript | All author needs + co-author consent management |
| **Reviewer** | Subject expert, volunteer | Low-friction accept/decline, clear deadline, secure access to files, recognition |
| **Handling (Associate) Editor** | Manages manuscripts in a subject area | Screening, reviewer matching, decisions, correspondence |
| **Editor-in-Chief (EiC)** | Journal head | Oversight, configuration, final authority, escalations |
| **Editorial Office / Managing Editor** | Operational staff | Triage, chasing, production coordination |
| **Production Editor / Copyeditor** | Prepares accepted papers | Files, queries to author, proofs |
| **Journal Admin** | Journal-level administrator | Users, roles, templates, deadlines |
| **Platform (Super) Admin** | University-level IT | Tenants, infrastructure, system health; **restricted** access to confidential content |
| **Public reader** | Anyone | Find, read, cite published work; see aggregate journal statistics |
| **Integrity Officer** (optional role) | Publication ethics lead | Handles integrity flags, complaints, retractions |

---

## 3. Scope — portals

The system presents role-appropriate portals over one backend:

| Portal | Audience | Core purpose |
|---|---|---|
| Author Portal | Authors | Submit and track manuscripts |
| Reviewer Portal | Reviewers | Respond to invitations, review, submit reports |
| Editorial Portal | Editors, EiC, Editorial Office | Screen, assign, decide, correspond |
| Admin Portal | Journal & platform admins | Configure and monitor the system |
| Public Portal | Everyone | Published articles, issues, aggregate statistics |
| Analytics Portal | EiC, editors, admins | Journal performance and bottlenecks |

---

## 4. Manuscript lifecycle (core domain model)

Every manuscript receives an immutable tracking number on submission, format **`JETED-YYYY-NNNNN`** (e.g. `JETED-2027-00001`); the year is the submission year and the sequence resets annually. Journal code is a per-journal setting (multi-journal).

### 4.1 State machine

```
DRAFT ──submit──▶ SUBMITTED ──▶ TECHNICAL_CHECK ──▶ EDITORIAL_SCREENING
                                   │                       │
                          (returned to author)       (desk reject) ──▶ REJECTED
                                                           │
                                                   EDITOR_ASSIGNED
                                                           │
                                                  REVIEWERS_INVITED
                                                           │
                                                      IN_REVIEW  ◀─────────────┐
                                                           │                   │
                                                  DECISION_PENDING             │
                       ┌───────────────┬────────────┬──────┴────────┐          │
                    ACCEPTED   MINOR_REVISION  MAJOR_REVISION    REJECTED      │
                       │             └──────┬───────┘                          │
                       │             REVISION_SUBMITTED ───▶ (re-review or editor-only) ─┘
                       ▼
                  IN_PRODUCTION ──▶ PROOFING ──▶ SCHEDULED ──▶ PUBLISHED
        (any state) ──▶ WITHDRAWN        PUBLISHED ──▶ CORRECTED / RETRACTED
```

Rules:
- Transitions are **explicit, role-guarded and logged** (§9 audit). No direct status edits.
- Each transition writes an immutable **timeline event** (actor role, timestamp, from→to, reason).
- Rounds are tracked (`round = 1, 2, …`); each round has its own review assignments and decision.
- The author-facing tracker maps internal states to the 7-step public tracker below.

### 4.2 Author-facing tracker (7 steps)
1. Submission received → 2. Initial screening completed → 3. Editor assigned → 4. Reviewers invited → 5. Peer review → 6. Editorial decision → 7. Publication

Each step shows: status (done/current/pending), entered-at timestamp, and elapsed days vs. the configured target.

---

## 5. Functional requirements

### 5.1 Registration & identity (AUTH)
| ID | Requirement | Pri |
|---|---|---|
| AUTH-01 | Self-registration with email verification | P0 |
| AUTH-02 | Password recovery; strong-password policy; breached-password check | P0 |
| AUTH-03 | ORCID iD linking via OAuth (verified iD, not free text) | P0 |
| AUTH-04 | Institutional affiliation with ROR lookup; free-text fallback | P0 |
| AUTH-05 | MFA (TOTP) — mandatory for editors/admins, optional for others | P0 |
| AUTH-06 | One account across all UoK journals; journal-scoped roles | P0 |
| AUTH-07 | SSO (OIDC/SAML) for UoK staff **[DECISION D3]** | P1 |
| AUTH-08 | Account deletion/anonymisation request flow consistent with data-protection law | P1 |

### 5.2 Author management (AUT)
| ID | Requirement | Pri |
|---|---|---|
| AUT-01 | Profile: name variants, affiliation, ORCID, research interests/keywords, country | P0 |
| AUT-02 | Co-author records on a manuscript; co-author consent/notification by email | P0 |
| AUT-03 | CRediT contributor roles per author | P1 |
| AUT-04 | Submission history and statistics per author | P0 |

### 5.3 Manuscript submission (SUB)
| ID | Requirement | Pri |
|---|---|---|
| SUB-01 | Multi-step wizard with autosave drafts (resume later) | P0 |
| SUB-02 | Metadata: title, abstract, keywords, subject areas, authors/order/corresponding flag, funding, JEL codes (economics-relevant) | P0 |
| SUB-03 | File types: Word (.docx), PDF, datasets (CSV/XLSX/other), supplementary files, cover letter, anonymised manuscript copy, title page | P0 |
| SUB-04 | Required declarations: originality, ethics approval, conflict of interest, funding, data availability, AI-use disclosure, authorship consent | P0 |
| SUB-05 | Suggested / excluded reviewers (optional, advisory only) | P0 |
| SUB-06 | Unique tracking number issued on submit; immediate acknowledgement email | P0 |
| SUB-07 | Metadata auto-extraction from uploaded manuscript (assistive; author confirms) | P1 |
| SUB-08 | Double-anonymous check: warn when anonymised file appears to contain author names/affiliations in text/metadata | P0 |
| SUB-09 | Author can withdraw before decision (reason required) | P0 |

### 5.4 Document management (DOC)
| ID | Requirement | Pri |
|---|---|---|
| DOC-01 | Object storage (S3-compatible), private bucket, per-object access via short-lived signed URLs | P0 |
| DOC-02 | Version control: every upload is a new immutable version with uploader, timestamp, SHA-256 checksum | P0 |
| DOC-03 | Upload history visible to authorised roles; download events audited | P0 |
| DOC-04 | Antivirus scan on upload; type/size validation; reject executables/macros | P0 |
| DOC-05 | Reviewer copies served stripped of author-identifying metadata (docx/pdf properties) | P0 |
| DOC-06 | Retention and deletion rules per file class **[DECISION D6]** | P1 |

### 5.5 Tracking & transparency (TRK)
| ID | Requirement | Pri |
|---|---|---|
| TRK-01 | Real-time status, timestamps and full progress history for each manuscript | P0 |
| TRK-02 | Author sees: number of reviewers assigned, number of reports received, days in review, current step, next expected action and due date — **never reviewer identity** (double-anonymous) | P0 |
| TRK-03 | Shareable read-only tracking link for co-authors (authenticated) | P1 |
| TRK-04 | "Delay explanation" field: editor may add a short public-to-author note when a deadline is exceeded | P1 |
| TRK-05 | Public aggregate statistics (acceptance rate, median days to first decision, submissions/year) — no manuscript- or person-level data; small-cell suppression (n<5 suppressed) | P1 |

### 5.6 Reviewer management (REV)
| ID | Requirement | Pri |
|---|---|---|
| REV-01 | Reviewer database: expertise keywords, ORCID, affiliation, language, availability, workload, history | P0 |
| REV-02 | Invitation by email with one-click accept/decline (tokenised link, no login to decline); reason capture | P0 |
| REV-03 | Conflict-of-interest check at invitation: same institution, co-authorship (via ORCID/Crossref), declared conflicts | P0 |
| REV-04 | Reviewer workload cap and cool-down period (configurable) | P1 |
| REV-05 | Reviewer performance metrics (response time, timeliness, quality rating by editor) — visible to editors only | P1 |
| REV-06 | Reviewer recognition: downloadable certificate; optional ORCID review-activity push (opt-in) | P2 |

### 5.7 Peer review (PRV)
| ID | Requirement | Pri |
|---|---|---|
| PRV-01 | Configurable review mode per journal: **double-anonymous (default)**, single-anonymous, open **[DECISION D4]** | P0 |
| PRV-02 | Structured evaluation form (configurable criteria + scores), comments to author, **confidential comments to editor**, recommendation | P0 |
| PRV-03 | Attach annotated file(s) to review | P0 |
| PRV-04 | Reviewer sees only their own assignment and the anonymised files | P0 |
| PRV-05 | Reviewers cannot see other reviewers' identities or (until decision) their reports | P0 |
| PRV-06 | After decision, optionally show reviewers the decision and other reports (anonymous) | P1 |

### 5.8 Editorial management (EDT)
| ID | Requirement | Pri |
|---|---|---|
| EDT-01 | Editorial queue with filters (status, age, editor, subject area, overdue) | P0 |
| EDT-02 | Technical/initial screening checklist (scope, format, declarations, plagiarism result) | P0 |
| EDT-03 | Desk reject with templated reason; return-to-author for fixes | P0 |
| EDT-04 | Assign handling editor (manual or suggested); **editor conflict-of-interest guard** — editors cannot handle manuscripts where they have a declared conflict, and EiC handles those authored by editorial board members | P0 |
| EDT-05 | Reviewer allocation with COI warnings and workload view | P0 |
| EDT-06 | Decisions: accept, minor revision, major revision, reject; decision letter composed from templates, sent in-system and by email | P0 |
| EDT-07 | Correspondence log (threaded) tied to manuscript; templates with merge fields | P0 |
| EDT-08 | Revision round management; compare versions; author response-to-reviewers upload | P0 |
| EDT-09 | EiC override and reassignment with mandatory reason | P0 |
| EDT-10 | Appeals workflow (author appeals a rejection; EiC-only handling) | P1 |

### 5.9 Notifications (NTF)
| ID | Requirement | Pri |
|---|---|---|
| NTF-01 | Transactional email for every workflow event, templated, editable by journal admin | P0 |
| NTF-02 | In-app notification centre and dashboard alerts | P0 |
| NTF-03 | Deadline reminders: before due date, on due date, after missed (§8) | P0 |
| NTF-04 | Optional SMS (provider TBD, opt-in, rate-limited) **[DECISION D5]** | P2 |
| NTF-05 | Per-user notification preferences (except mandatory legal/workflow notices) | P1 |
| NTF-06 | Email delivery tracking (sent/bounced) visible to editorial office | P1 |

### 5.10 Production & publication (PUB)
| ID | Requirement | Pri |
|---|---|---|
| PUB-01 | Production workflow: copyedit → author query → typeset/galley → proof → approval | P0 |
| PUB-02 | Galleys: PDF (required), HTML (P1), JATS XML (P1) | P0/P1 |
| PUB-03 | Volumes and issues; issue scheduling; article ordering | P0 |
| PUB-04 | Article landing page: abstract, keywords, authors+ORCID, citation export (BibTeX/RIS), license, metrics | P0 |
| PUB-05 | DOI registration via Crossref (deposit XML, status tracking) **[DECISION D2: UoK DOI prefix/membership]** | P0 |
| PUB-06 | Indexing/discovery metadata: Google Scholar tags, OAI-PMH, Crossref, DOAJ-ready metadata | P1 |
| PUB-07 | Licensing (CC BY default, configurable); copyright/licence agreement captured at acceptance | P0 |
| PUB-08 | Corrections, errata and retractions with visible notices linked to the original (COPE-aligned) | P1 |
| PUB-09 | Long-term preservation hook (e.g., archive deposit) **[DECISION D7]** | P2 |

### 5.11 Research integrity (INT)
| ID | Requirement | Pri |
|---|---|---|
| INT-01 | Plagiarism/similarity screening via an institutionally licensed service (e.g., iThenticate/Turnitin) **[DECISION D1]**; report stored and attached to screening | P0 |
| INT-02 | Ethical declarations and COI declarations captured, versioned, visible to editors | P0 |
| INT-03 | Integrity flags raised by humans or AI-assisted checks; flag → investigation case with owner, notes, outcome | P1 |
| INT-04 | COPE-aligned procedures documented and linked from the system (retraction, misconduct, appeals) | P0 |
| INT-05 | Reference validation (DOI resolution, retraction-status lookup) producing advisory flags | P1 |

### 5.12 Financial management (FIN) — optional module
| ID | Requirement | Pri |
|---|---|---|
| FIN-01 | Feature flag: APCs on/off per journal; **default off** **[DECISION D8]** | P2 |
| FIN-02 | If on: invoice at acceptance (never before peer-review decision), waivers/discounts with reason, payment status, receipts | P2 |
| FIN-03 | Payment via third-party gateway (card/mobile money); the platform stores **no card data** | P2 |
| FIN-04 | Editorial decisions must be technically independent of payment/waiver status | P2 |

### 5.13 Analytics (ANL)
| ID | Requirement | Pri |
|---|---|---|
| ANL-01 | Submission volume and trends; by subject area/country | P0 |
| ANL-02 | Acceptance/rejection rates; desk-reject rate | P0 |
| ANL-03 | Time metrics per stage: screening, assignment, invitation response, review, decision, production | P0 |
| ANL-04 | Overdue items and bottleneck detection; per-editor workload | P0 |
| ANL-05 | Reviewer pool health: response rates, timeliness | P1 |
| ANL-06 | Article metrics: views, downloads, citations (Crossref cited-by) | P1 |
| ANL-07 | Equity/diversity indicators by country (aggregate only) | P2 |
| ANL-08 | CSV export of aggregate data | P1 |

---

## 6. Role-based access control (RBAC)

Roles are **journal-scoped** (a user may be Author on JETED and Editor on another journal). Principle: *least privilege; deny by default; object-level checks on every request*.

| Capability | Author | Reviewer | Handling Editor | EiC | Editorial Office | Production | Journal Admin | Platform Admin |
|---|---|---|---|---|---|---|---|---|
| Submit manuscript | ✓ | — | ✓ (not own-conflict) | ✓ | — | — | — | — |
| Track **own** manuscript | ✓ | — | — | — | — | — | — | — |
| Track manuscripts in their queue | — | Own assignment | ✓ (assigned) | ✓ (all) | ✓ (all, no confidential comments) | ✓ (accepted) | Metadata only | Metadata only |
| View review progress | ✓ (counts/status only) | Own | ✓ | ✓ | ✓ | — | — | — |
| View reviewer identity | ✗ | Own | ✓ | ✓ | ✓ (configurable) | ✗ | ✗ | **Restricted** (break-glass, logged, reason required) |
| View author identity (double-anonymous) | n/a | ✗ | ✓ | ✓ | ✓ | ✓ | ✗ | Restricted |
| Upload revised manuscript | ✓ | — | on behalf (logged) | ✓ | — | — | — | — |
| Submit review report | — | ✓ | — | — | — | — | — | — |
| Read confidential comments to editor | — | Author of them | ✓ | ✓ | ✗ | ✗ | ✗ | ✗ |
| Make editorial decision | — | — | ✓ (recommend or decide per config) | ✓ | — | — | — | — |
| Override / reassign | — | — | — | ✓ | — | — | — | — |
| Configure deadlines/templates | — | — | — | ✓ | — | — | ✓ | — |
| Manage users/roles | — | — | — | ✓ | — | — | ✓ | ✓ (tenants) |
| Monitor overall performance | — | — | ✓ (own) | ✓ | ✓ | — | ✓ | ✓ |
| Access audit logs | Own history | Own history | Own actions + assigned manuscripts | ✓ | ✓ (read) | — | ✓ | ✓ |
| Break-glass content access | — | — | — | — | — | — | — | Logged, reason, EiC notified |

Implementation requirement: the matrix above must be encoded as data/policy (not scattered `if` statements) and covered by an automated authorisation test matrix (every role × every endpoint).

---

## 7. Transparency vs. confidentiality

Transparency is the headline feature; it must never leak identities.

- Authors see **counts and timing**, never reviewer names, affiliations, or identifiable timestamps of individual reviewers where this would deanonymise (e.g., show "2 of 3 reports received", not per-reviewer submit times).
- Reviewers see their own assignment and deadline only.
- The public sees only **aggregates** with small-cell suppression.
- Platform Admins cannot browse manuscript content by default; break-glass access requires a reason, is audit-logged, and notifies the EiC.
- Double-anonymous integrity: reviewer-facing files are generated from the anonymised manuscript, with file metadata stripped.
- API responses are filtered by role at the serialiser layer; tests assert that forbidden fields are absent (not merely hidden in the UI).

---

## 8. Workflow automation, deadlines and escalation

### 8.1 Default deadlines (all configurable by EiC, per journal)

| Activity | Default | 
|---|---|
| Submission acknowledgement | Immediate |
| Technical check / initial editorial screening | 3 days |
| Editor assignment | 2 days |
| Reviewer invitation response | 5 days |
| Peer review completion | 21 days |
| Minor revision (author) | 14 days |
| Major revision (author) | 30 days |
| Final editorial decision (after reports in) | 7 days |
| Copyediting and production | 14 days |

### 8.2 Reminder & escalation ladder (configurable template)

| When | Action |
|---|---|
| T−3 days | Gentle reminder to responsible person |
| T (due date) | Due-today reminder |
| T+1 day | Overdue notice to responsible person; flagged amber in editor queue |
| T+3 days | Notice to handling editor (if the owner is a reviewer/author) |
| T+7 days | Escalate to EiC; flagged red; suggested action (reassign reviewer, extend, withdraw) |
| Reviewer invite unanswered at T | Auto-expire invitation; prompt editor to invite next-ranked candidate |

Requirements: deadlines pause/stop on defined states; extensions require a reason and are logged; reminders are idempotent (never double-send); the scheduler is restart-safe; time zone is Africa/Kigali (CAT) with UTC storage.

---

## 9. Audit trail

- **Append-only** event log: `who` (user id + role), `what` (action, entity, before/after diff for changed fields), `when` (UTC), `where` (IP/user-agent for security-relevant events), `why` (reason where required).
- Covers: auth events, role changes, state transitions, file uploads/downloads, decisions, deadline changes, break-glass access, configuration changes, AI-assisted actions (prompt class, model, accepted/rejected by human).
- Tamper-evidence: hash-chained entries or write-once storage; DB role used by the app cannot UPDATE/DELETE audit rows.
- Views: authors/reviewers see **own history**; editors/admins see **authorised** scope; exportable for investigations.
- Retention: ≥ 7 years **[DECISION D6]**.

---

## 10. Artificial intelligence — responsible use policy and features

### 10.1 Principles (binding requirements)
1. **Human decides.** AI never accepts, rejects, or recommends a final decision. AI outputs are labelled *advisory*.
2. **Confidentiality first.** Manuscript text/files must **not** be sent to any external AI service unless the EiC has enabled it per journal *and* a data-processing agreement exists. Default: **external AI off**. Prefer institutionally hosted or approved models **[DECISION D9]**.
3. **Disclosure & logging.** Every AI call is logged (purpose, model, input class, timestamp, acting human, whether accepted).
4. **No training on manuscripts.** Contractual and technical.
5. **Bias awareness.** Reviewer matching must not use protected attributes; show *why* a suggestion was made; allow editors to disregard.
6. **Fail safe.** If AI is unavailable the workflow continues unaffected.

### 10.2 Features

| ID | Feature | Output | Pri | Data sent outside system? |
|---|---|---|---|---|
| AI-01 | Reviewer matching | Ranked suggestions with matched keywords/papers; COI warnings | P1 | No (uses internal reviewer DB + local embeddings) |
| AI-02 | Subject classification | Suggested subject areas/JEL codes | P1 | Local model preferred |
| AI-03 | Scope screening | Flag + rationale for possible out-of-scope | P1 | Local/approved only |
| AI-04 | Reference validation | DOI resolution, retraction lookups, duplicate refs | P1 | Only DOIs/titles to Crossref (public data) |
| AI-05 | Metadata extraction | Title/abstract/keywords/affiliations draft | P1 | Local parser first |
| AI-06 | Editorial correspondence drafting | Draft letters from templates + context | P2 | Approved model only, human edits/sends |
| AI-07 | Integrity inconsistency flags | e.g., statistics/figure/text inconsistencies, citation anomalies — flag for human investigation, never accuse | P2 | Approved only |
| AI-08 | Language/readability feedback | Suggestions to author | P2 | Approved only; opt-in by author |
| AI-09 | Bottleneck analytics | Insights on delays from workflow data (no manuscript text) | P1 | No |

---

## 11. Non-functional requirements

| Area | Requirement |
|---|---|
| **Security** | HTTPS/HSTS everywhere; OWASP ASVS L2 target; MFA for privileged roles; CSRF/XSS/SQLi protections; rate limiting; secrets in a vault/secret manager; encryption at rest (DB, object storage) and in transit; signed URLs for files; dependency scanning; annual external penetration test and pre-launch test |
| **Privacy** | Compliance with Rwanda's data-protection law (Law No. 058/2021) and GDPR where applicable to EU authors/reviewers; data-minimisation; DPIA; consent records; export/erase workflows **[DECISION D6]** |
| **Availability** | 99.5% monthly (business hours emphasis); daily backups, tested restore; RPO ≤ 24h, RTO ≤ 8h (targets, to be validated) |
| **Performance** | p95 page response < 1s for dashboards under 100 concurrent users; uploads up to 100 MB per file (configurable) with resumable upload; public pages cacheable |
| **Scalability** | Multi-tenant (journal-scoped) data model; horizontal app scaling; background workers |
| **Accessibility** | WCAG 2.2 AA; keyboard-navigable; screen-reader tested |
| **Low-bandwidth** | Core flows usable on slow mobile connections: lightweight pages, resumable uploads, no required heavy client JS on public pages |
| **Internationalisation** | English at launch; i18n-ready (French and Kinyarwanda UI strings later) |
| **Observability** | Structured logs, metrics, tracing, error tracking, health checks, alerting on queue/scheduler failure |
| **Maintainability** | Typed APIs (OpenAPI), migrations, ≥ 80% coverage on domain/authorisation logic, CI gate, documented runbooks |
| **Interoperability** | OJS (via supported APIs/plugins), ORCID, ROR, Crossref, OAI-PMH, JATS, COUNTER-ready logging |

---

## 12. Data model (conceptual)

Core entities (full ERD to be produced as a separate deliverable):

`Tenant/Journal` · `User` · `UserRoleAssignment(user, journal, role)` · `Profile` · `Affiliation` · `Manuscript(tracking_no, journal, state, round)` · `ManuscriptAuthor` · `ManuscriptVersion` · `FileObject(version, sha256, class, visibility)` · `Declaration` · `TimelineEvent` · `Deadline` · `ReviewAssignment(round, reviewer, status, due)` · `ReviewReport` · `EditorialDecision` · `Correspondence/Message` · `Notification` · `EmailLog` · `IntegrityCase` · `IntegrityFlag` · `Issue` · `Volume` · `Article` · `DoiDeposit` · `Invoice/Payment/Waiver` (optional) · `AuditEvent` · `AiInvocation` · `Setting`.

Key invariants:
- `tracking_no` unique, immutable, never reused.
- `FileObject` immutable once written; new upload ⇒ new version row.
- `AuditEvent` insert-only.
- Reviewer ↔ manuscript linkage is stored so it is filterable in a single place (the "identity firewall" policy).

---

## 13. Architecture (proposed) and the OJS boundary

### 13.1 Proposed stack (from the approved concept)
Publishing engine **OJS**; frontend **Next.js/React/Tailwind**; backend **FastAPI (Python)**; DB **PostgreSQL**; storage **S3-compatible**; email via SMTP/transactional provider; DOI via **Crossref**; deploy **Docker on Linux cloud**; source on **GitHub**; HTTPS, MFA, RBAC, automated backups.

### 13.2 Approach: hybrid — with a mandatory feasibility gate

The hybrid model (OJS as the publishing engine + custom tracking/analytics/AI layer integrated via APIs, never direct DB writes) is the working recommendation. It carries one real risk that must be resolved **before** the build commits to it:

> **OJS REST-API coverage for write operations on the editorial workflow (assigning editors, inviting reviewers, recording decisions, state transitions) is partial and version-dependent.** If a custom portal must drive these actions, either the OJS API/plugin surface covers them, or the custom system becomes the workflow system of record and OJS is used only for public publishing/OAI-PMH/DOI.

**Milestone 0 (spike, ≤ 1–2 weeks)** produces a written decision, `ADR-001`, choosing one of:

| Option | System of record for workflow | OJS role | When chosen |
|---|---|---|---|
| **A. OJS-led hybrid** | OJS | Full engine; custom layer = read-model, tracker, analytics, AI, UI shell | API/plugin coverage verified for all P0 workflow actions |
| **B. Custom-led hybrid** | Custom FastAPI/Postgres | Public site, galley hosting, OAI-PMH, imports of accepted articles | Coverage gaps would force fragile workarounds |
| **C. Fully custom** | Custom | None | Neither A nor B is viable |

All requirements in this PRD are written to be satisfiable under A or B; the master prompt instructs the builder to run the spike and record the decision before building workflow features.

### 13.3 Logical components
```
 Next.js (Author | Reviewer | Editorial | Admin | Public | Analytics portals)
                         │  (OpenAPI, role-filtered serialisers)
                  FastAPI backend ── Policy/RBAC engine ── Audit service
        ┌────────────┬───────┴────────┬────────────┬──────────────┐
   Workflow/Tracker  Scheduler/Workers  Notification  AI gateway   Integrations
   (state machine,   (deadlines,        (email, in-   (policy-     (OJS, ORCID,
    timeline)         reminders)         app, SMS)     gated)       ROR, Crossref,
        │                  │                                          similarity svc)
   PostgreSQL ──── Redis (queue) ──── S3 object storage ──── AV scanner
```

---

## 14. API architecture (outline)

REST + OpenAPI 3.1, versioned `/api/v1`, JSON, cursor pagination, idempotency keys on mutating POSTs, RFC 7807 problem details. Representative resource groups:

| Group | Examples |
|---|---|
| Auth | `POST /auth/register`, `/auth/verify-email`, `/auth/login`, `/auth/mfa/*`, `/auth/orcid/callback` |
| Manuscripts | `POST /manuscripts` (draft), `PATCH /manuscripts/{id}`, `POST /manuscripts/{id}/submit`, `GET /manuscripts/{id}/tracker`, `POST /manuscripts/{id}/withdraw` |
| Files | `POST /manuscripts/{id}/files` (resumable), `GET /files/{id}/download-url` |
| Editorial | `POST /manuscripts/{id}/screening`, `/assign-editor`, `/reviewers/invite`, `/decision`, `/messages` |
| Reviews | `GET /reviews/assignments`, `POST /reviews/{id}/respond`, `POST /reviews/{id}/report` |
| Publication | `POST /manuscripts/{id}/production/*`, `/issues`, `/articles`, `/doi/deposit` |
| Analytics | `GET /analytics/summary`, `/analytics/stage-times`, `/analytics/overdue` |
| Public | `GET /public/articles`, `/public/issues`, `/public/stats` |
| Admin | `/admin/users`, `/admin/roles`, `/admin/deadlines`, `/admin/templates`, `/admin/audit` |
| AI | `POST /ai/reviewer-suggestions`, `/ai/classify` (policy-gated; logged) |

Every endpoint declares: allowed roles, object-level rule, audit event emitted, and fields redacted per role.

---

## 15. UX principles and key screens

- Role-aware dashboards (illustrated in the concept: Author / Reviewer / Editor / Admin views with status counts: Submitted, Under review, Revision required, Published).
- **Tracker component** (7 steps) reused across portals; always shows "what's next, who owns it, due when".
- Plain-language statuses; no jargon codes on author-facing screens.
- Mobile-first for reviewer invitation response and author status checks.
- Designs (wireframes → hi-fi) to be produced as a separate deliverable and reviewed with real authors/editors.

Key screens (P0): registration/profile; submission wizard; author dashboard + tracker; reviewer invitation + review form; editor queue; manuscript workspace (files, timeline, reviewers, messages, decision); admin deadlines/templates/users; public journal home, issue, article; analytics overview.

---

## 16. Delivery plan (proposed)

| Phase | Scope | Duration |
|---|---|---|
| **0** | **Feasibility spike & ADR-001 (OJS boundary)**, requirements sign-off | 1 week (inside Phase 1 window) |
| 1 | Requirements & architecture, ERD, RBAC, designs | 1–2 weeks |
| 2 | Public site, registration, authentication (ORCID, MFA) | 2 weeks |
| 3 | Submission & document management | 2 weeks |
| 4 | Reviewer & editorial workflows | 2–3 weeks |
| 5 | Tracking, analytics, notifications, deadlines/escalation | 2 weeks |
| 6 | External integrations (Crossref, similarity) & AI | 2–3 weeks |
| 7 | Security testing, UAT, deployment, training | 2 weeks |

**Estimated total: 13–16 weeks**, assuming an experienced team and timely approvals. This estimate is unvalidated; re-baseline after Phase 0.

Launch definition (P0 complete): a manuscript can be submitted, screened, reviewed double-anonymously, decided, revised, accepted, produced, DOI-registered and published, with the tracker, deadlines, notifications and audit trail working throughout.

---

## 17. Open decisions (need institutional answers)

| ID | Decision | Needed by |
|---|---|---|
| D1 | Which plagiarism/similarity service is licensed? | Phase 3 |
| D2 | Does UoK hold a Crossref membership/DOI prefix? Who owns it? | Phase 6 |
| D3 | SSO provider for UoK staff (Microsoft/Google/other)? | Phase 2 |
| D4 | Peer-review mode(s): double-anonymous default confirmed? | Phase 1 |
| D5 | SMS provider, budget, and whether SMS is needed at all | Phase 5 |
| D6 | Data-protection retention periods; DPO sign-off; hosting location (in-country vs. cloud region) | Phase 1 |
| D7 | Preservation/archiving service | Post-launch |
| D8 | APC policy: will JETED charge fees? Waiver policy? | Phase 1 |
| D9 | Approved AI models/hosting; DPA with any external provider | Phase 6 |
| D10 | Journal licence (CC BY default?), copyright policy | Phase 1 |
| D11 | Hosting/domain (`journals.uok.ac.rw`) and who administers DNS/servers | Phase 1 |
| D12 | Editorial board composition and role mapping (who is EiC, associate editors, office) | Phase 1 |
| D13 | Governance: who owns the platform long-term and funds maintenance | Phase 1 |

---

## 18. Risks

| Risk | Impact | Mitigation |
|---|---|---|
| OJS API cannot support required workflow control | Rework/schedule slip | Milestone 0 spike + ADR-001 before building workflow |
| Reviewer identity leak via API/files/metadata | Loss of trust, integrity breach | Identity firewall at serialiser layer; metadata stripping; automated negative tests |
| Reviewer fatigue / unresponsive reviewers | Delays | Matching, workload caps, reminders, escalation, recognition |
| External AI sends confidential manuscripts out | Confidentiality/legal breach | Default off, policy gate, DPA, logging |
| Scope creep (APCs, SMS, AI) delaying core | Late launch | Strict P0/P1/P2 staging; APC/SMS behind flags |
| Limited bandwidth for African authors | Poor adoption | Low-bandwidth design, resumable uploads, mobile-first |
| Single maintainer / bus factor | Sustainability | Docs, ADRs, runbooks, institutional ownership (D13) |
| Data-protection non-compliance | Legal exposure | DPIA, minimisation, retention rules, DPO review |

---

## 19. Companion deliverables (next documents)

1. Software Requirements Specification (SRS) — expands §5 into testable statements
2. ERD and database schema
3. API specification (OpenAPI)
4. UI/UX designs
5. RBAC matrix (machine-readable policy file) — seeded from §6
6. Security and publication-ethics framework (COPE-aligned)
7. Development and deployment plan, runbooks
8. **Master development prompt** → `02-master-development-prompt.md`

---

*This PRD is a proposal prepared from the JETED concept brief. The dashboards in the concept are illustrative prototypes; the stack, domain, deadlines, timeline and policies above require institutional approval and technical validation.*
