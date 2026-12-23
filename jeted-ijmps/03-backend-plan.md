# JETED IJMPS — Real Backend Plan (v0.1 DRAFT)

Turns the working prototype (`site/`) into a production system that many people can use at the same time, securely, at `www.jeted.uok.ac.rw` (address requested; provisioning is a University of Kigali IT task).
Companion files: `01-PRD.md` (requirements), `02-master-development-prompt.md` (agent brief), `backend/policy.json`, `backend/schema.sql`, `backend/openapi.yaml`.

> Estimates in this document (time, team, server size) are planning ranges, not quotes. They should be re-baselined after milestone B0.

---

## 1. Recommendation in one page

| Topic | Recommendation | Why |
|---|---|---|
| **Shape** | One **modular monolith** (FastAPI) + PostgreSQL + Redis worker + S3-compatible storage. Not microservices. | One small team, one journal now; modules can be split later. Simpler to secure, test and run. |
| **Workflow engine** | **Custom, authoritative backend** ("Option B" in PRD §13.2). Use OJS only if the B0 spike shows it adds value (public site/OAI-PMH), otherwise skip it. | The prototype proves the rules we need — 7-step tracker, escalation ladder, identity firewall, automation policy. OJS does not model these natively, and driving its workflow through APIs is the risk the PRD flagged. **This is a recommendation, confirmed or reversed by the B0 spike.** |
| **Rules** | `backend/policy.json` is the single source of truth (states, transitions, permissions, deadlines, ladder). It is *generated from the prototype* and drift-checked in CI. | Prevents the backend and the approved behaviour from diverging. |
| **Security boundary** | Server-side only. The browser is never trusted. Authentication, MFA, RBAC, identity firewall and audit all enforced on the server and in the database. | The prototype enforces rules client-side; that is the biggest gap to close. |
| **Frontend** | Keep the prototype's UX; rebuild as Next.js/React against the OpenAPI client. Public pages server-rendered. | Concept stack; SEO and low-bandwidth public reading. |
| **Hosting** | Decide **where data lives** first (UoK data centre vs cloud region) — it drives everything else. Docker on Linux either way. | Data-protection law and DPO sign-off; see §11. |
| **Automation** | Administrative steps automated end to end; **accept/reject and editorial screening stay human**; copyediting stays human. | Research integrity (COPE); already encoded in `policy.json`. |
| **Timeline** | ~14–18 weeks to a closed pilot with a real, small group, then a go-live gate. | Prototype removes requirements/UX risk; auth, infra, security and integrations are the long poles. |

---

## 2. What the prototype already gives us (reuse, don't redo)

The prototype is an **executable specification**. Each part maps to a backend module:

| Prototype (`site/js/core.js` etc.) | Becomes in the backend | Notes |
|---|---|---|
| `TRANS`, `transition()` | `workflow` service: state machine loaded from `policy.json`; one function changes state, in one DB transaction with timeline + audit | Property-based tests prove no illegal path |
| `PERMS`, `require()` | `policy` module (FastAPI dependency per route + object-level rules) | `policy.json` → generated authz test matrix |
| `dueItems`, `itemStatus`, `runScheduler` | `scheduler` worker; `reminders_sent` table gives idempotency | Restart-safe; clock injected for tests |
| `audit()`, `verifyAudit()` | `audit_events` table with DB-trigger hash chain; app role cannot UPDATE/DELETE | See `schema.sql` |
| `authorView()` | Serialisers per role + `v_author_review_progress` view | Identity firewall (§5.2) |
| `autoTechCheck`, `autoPublish`, `suggestEditor`, `autoInvite` | `automation` module; per-journal policy in `journals.settings` | Same defaults as prototype |
| `suggestReviewers`, `scopeCheck` | `ai_gateway` (local model; external off) | Keyword overlap first, embeddings later |
| `register`, `verifyEmail`, `orcidValid` | `auth` module (+ password, MFA, real ORCID OAuth) | ORCID checksum logic reused |
| Views/pages | Next.js app | Copy copy, flows, labels |
| `tests/e2e.js` (36 checks) | Run unchanged *in spirit* against the real stack (Playwright) | Same assertions, real server |

Roles added beyond the prototype: `office` (editorial office), `production` (copyeditor), `integrity` (ethics officer) — already in `schema.sql`'s `journal_role`; add them to `policy.json` in B1.

---

## 3. Target architecture

```
                         Internet ── HTTPS ──▶ Reverse proxy / WAF (Nginx or Caddy; TLS, HSTS, rate limits)
                                                  │
                    ┌─────────────────────────────┼─────────────────────────────┐
                    ▼                             ▼                             ▼
          Next.js web (SSR public,        FastAPI API  (/api/v1)         Static/CDN assets
          portals for signed-in users)    ├ auth      ├ workflow   ├ files      ├ publication
                                          ├ policy    ├ review     ├ notify     ├ analytics
                                          ├ audit     ├ automation ├ ai_gateway ├ integrations
                                          └─ OpenAPI contract (backend/openapi.yaml)
                                                  │
        ┌──────────────┬──────────────┬───────────┴──┬────────────────┬──────────────────┐
        ▼              ▼              ▼              ▼                ▼                  ▼
   PostgreSQL 16   Redis (queue)   Worker(s):      Object storage   ClamAV daemon    Mail relay / API
   (RLS, triggers) + locks         scheduler,      (private bucket, (virus scan)     (SMTP of UoK or
   primary + PITR                  mail, scans,    signed URLs)                      transactional)
                                   DOI, AI
```
Everything runs as containers (Docker Compose to start; Kubernetes is not needed at this scale). Staging mirrors production.

---

## 4. ADR-001 — OJS: decision gate (milestone B0)

Run a **time-boxed 1-week spike**. Stand up OJS, and test whether each action below can be driven *only through documented APIs/plugins*: create submission with files; assign editor; invite reviewer and record response; record review; record decision; start revision round; publish issue/article; OAI-PMH export; read workflow events.

| Outcome | Decision |
|---|---|
| Any P0 workflow action not possible via supported API | **Option B (recommended default):** custom backend is system of record; skip OJS or use it only for public site/OAI-PMH. |
| All P0 actions possible *and* OJS's reviewer/identity model can enforce our firewall | Option A (OJS-led) — reconsider only if it saves real effort; the tracker, escalation and automation still need custom code. |
| Neither adequate | Option C: fully custom (still the same backend design). |

The plan below assumes **B**. If A is chosen, modules `review`, `files` and parts of `publication` shrink; `auth`, `policy`, `audit`, `automation`, `analytics`, `ai_gateway` do not.

---

## 5. Security design

### 5.1 Authentication and sessions
- Email + password: **argon2id**, minimum length 12, breached-password check (k-anonymity API or local list), account-enumeration-safe responses, rate limiting and lockout back-off.
- **TOTP MFA** mandatory for `editor`, `eic`, `admin`, `office`, `production`, `integrity`; optional for authors/reviewers (recommended). Recovery codes.
- **ORCID** via OAuth; `orcid_verified` is set only after the ORCID callback — never from typed text.
- Optional **OIDC/SAML SSO** for UoK staff (decision D3), mapped to roles by admin.
- Server-side sessions in PostgreSQL (see ADR-002; Redis stays for the worker queue); cookie `HttpOnly; Secure; SameSite=Lax`; rotation on login/privilege change; CSRF token header on mutating calls.
- Reviewer invitation links: random token, **store only the hash**, short expiry, single use; decline works without login, accept requires account creation/login.

### 5.2 Identity firewall (defence in depth)
1. **Policy layer:** one `can(role, action, object)` function; deny by default.
2. **Serialiser layer:** author-facing schemas physically lack reviewer fields (`AuthorReviewProgress` in `openapi.yaml`).
3. **Database layer:** authors read review progress only through `v_author_review_progress` (counts, no identities).
4. **File layer:** reviewer copies are generated from the anonymised manuscript; docx core properties and PDF info/XMP stripped (`python-docx`, `pikepdf`); `reviewer_visible` flag; names/URLs never contain identities.
5. **Notification layer:** email templates tested against a deny-list of identity fields.
6. **Test layer:** automated leakage suite scans author/reviewer/public API responses, emails, filenames, headers and logs (port of the prototype's leakage check, but over the wire).
7. **Admin layer:** platform admins see metadata only; content via **break-glass** (`break_glass_access`: reason ≥ 10 chars, time-limited, EiC notified, audited).

### 5.3 Data protection and encryption
TLS 1.2+ everywhere; disk/volume encryption; object-store encryption; TOTP secrets envelope-encrypted (key in secret manager/KMS or sealed file with restricted access); DB roles: `jeted_app` (no DDL, no UPDATE/DELETE on audit/timeline), `jeted_migrator`, `jeted_readonly`; **row-level security** by `journal_id` (sample in `schema.sql`); secrets never in the repo; log redaction (no tokens, passwords, manuscript text, reviewer identities).
Privacy: DPIA, retention schedule, export/erase/anonymise workflows (`users.status='anonymised'`), consent records. Applicable law and any restriction on storing/transferring personal data outside Rwanda must be **confirmed by the University's Data Protection Officer** before choosing hosting (decision D6).

### 5.4 Files
Direct-to-storage **resumable upload** via pre-signed URL (large files, weak networks); on completion a worker verifies SHA-256, type (magic bytes, allow-list), size, **ClamAV** scan, then marks `scan=clean`; infected files quarantined, author notified. Versions immutable (trigger in `schema.sql`); downloads via 60-second signed URLs, each audited. Macro-enabled/executable types rejected.

### 5.5 Audit
`audit_events`: sequence + `prev_hash`/`hash` computed **in the database** by trigger under an advisory lock (no forks); `forbid_mutation()` blocks UPDATE/DELETE; nightly job verifies the chain and alerts on a break; daily signed digest of the head hash stored off-box so tampering by a DB admin is also detectable. Retention ≥ 7 years (D6).

### 5.6 AI gateway
Default **external AI off**. Local, advisory-only features first (reviewer matching, scope hint, reference/DOI validation via public Crossref data, bottleneck analytics). Every call → `ai_invocations`. A DB `CHECK` and a code-level guard prevent manuscript text going to an external service. AI has **no credentials to call decision endpoints**.

### 5.7 Threat model (top items → control → test)
| Threat | Control | Test |
|---|---|---|
| Reviewer/author identity leak | §5.2 layers | Leakage suite in CI |
| Broken access control (IDOR) | Object-level policy on every route | Generated role × endpoint matrix; fuzz with other users' IDs |
| Account takeover | MFA, rate limits, breached-password check | Auth abuse tests; pen test |
| Malicious upload | Allow-list, AV, sandboxed processing | Upload fuzz corpus, EICAR test |
| Tampering with the editorial record | Hash-chained audit + off-box head digest | Tamper test in CI |
| XSS/CSRF/SQLi | Output encoding, CSP, parameterised queries, CSRF token | ZAP baseline, SAST |
| Data loss | Encrypted backups, PITR, restore drills | Quarterly restore test |
| Phishing as the journal | SPF/DKIM/DMARC on the sending domain | Mail-tester checks |

---

## 6. Hosting and operations

**Environments:** `dev` (compose on laptop), `staging` (mirror), `production`. Infrastructure as code (Terraform/Ansible) kept in the repo.
**Starting footprint (planning estimate only):** 2 application VMs (API+web, worker) + managed or self-run PostgreSQL with a replica/PITR + object storage + a small VM for ClamAV; roughly 4 vCPU / 8 GB per app VM, 200 GB+ storage. Re-size after load testing; the workload (a few thousand manuscripts/year) is small.
**DNS/TLS/mail:** UoK IT creates `www.jeted.uok.ac.rw`, certificate (renewal automated), and the outbound mail path (UoK SMTP relay or a transactional provider) with SPF/DKIM/DMARC.
**Backups:** nightly full + continuous WAL (point-in-time recovery); object-store versioning; encrypted copy off-site; targets **RPO ≤ 24 h (aim lower), RTO ≤ 8 h**; restore drill before go-live and quarterly.
**Observability:** structured JSON logs, metrics (request latency, queue depth, scheduler lag, mail failures), error tracking, uptime checks, alerts (scheduler stopped, audit chain broken, queue stuck, disk > 80%).
**Runbooks:** deploy, rollback, restore, key rotation, incident response, **reviewer-identity-leak response**, user-support playbooks.
**Support model:** named UoK owner + on-call contact during pilot; monthly patching window; dependency updates via automated PRs.

---

## 7. Integrations

| Integration | Purpose | Needs from UoK | Fallback if not ready |
|---|---|---|---|
| ORCID | Verified author/reviewer iD | Register an ORCID API client (public API is free) | Typed iD with checksum only, flagged "unverified" |
| ROR | Affiliation lookup | None (public) | Free text |
| Crossref | DOIs, cited-by | Crossref membership + DOI prefix (D2) | DOI shown "pending"; deposit XML generated and validated, uploaded later |
| Similarity service | Plagiarism screening (INT-01) | Licence (D1) | Manual score entry (as prototype) |
| Mail | All notifications | SMTP relay/provider, domain DNS (SPF/DKIM) | None — mandatory |
| SMS (optional) | Alerts | Provider + budget (D5) | Off |
| OAI-PMH / Google Scholar | Discovery | None | Added in B6 |
| SSO (optional) | UoK staff login | OIDC/SAML endpoint (D3) | Password + MFA |

All sit behind adapter interfaces with a real implementation and a fake (as the prototype already does for mail).

---

## 8. Delivery plan

Team (planning assumption): 1 tech lead/backend, 1 backend, 1 frontend, 0.5 DevOps/security, 0.5 QA, plus a **UoK product owner** (editorial) available weekly. Estimates in weeks of calendar time.

| Milestone | Scope | Weeks | Exit criteria (all must be demonstrated) |
|---|---|---|---|
| **B0 Foundations + ADR-001** | Repo, CI, compose stack, Postgres/Redis/MinIO/ClamAV/Mailpit; apply `schema.sql` via Alembic; load `policy.json`; OJS spike | 1–2 | `docker compose up` healthy; CI green incl. `export_policy.js --check`; ADR-001 merged |
| **B1 Identity & policy** | Register/verify, login, argon2id, MFA, ORCID OAuth, sessions, RBAC engine, audit service | 2–3 | Generated role × endpoint matrix passes; audit chain verified by trigger; brute-force protection works |
| **B2 Submission & files** *(built; resumable/pre-signed upload deferred to B8 — see ADR-003)* | Draft/autosave, wizard API, numbering, resumable upload, AV scan, versions, metadata stripping, automated technical checks | 2–3 | 50 concurrent submissions → unique sequential numbers; EICAR quarantined; reviewer copy has no author metadata |
| **B3 Editorial workflow** *(built; reminders/escalation are B5, reviewer steps B4)* | Screening, assignment (+COI), decisions, revisions/rounds, correspondence, deadlines + extensions | 2–3 | Property tests: no illegal transition reachable; every transition = timeline + audit atomically |
| **B4 Peer review** *(built; mail sending, reminders and expiry job are B5, reviewer pages B7)* | Reviewer DB, invitations/tokens, conflict & workload checks, reports, reviewer portal | 2 | **Leakage suite passes** over HTTP; decline-without-login works |
| **B5 Scheduler, notifications, analytics** *(built; real mail relay, async bounce intake and the deadline-settings API are not)* | Deadline engine, reminder ladder, auto-expiry, mail queue + bounces, tracker API, analytics, public stats | 2 | Ladder fires exactly once per step across worker restart (frozen-clock tests); small-cell suppression verified |
| **B6 Production & publication** *(built; Crossref XSD validation, Crossref submission, OAI validator run and corrections/retractions are not)* | Production flow, galleys, issues, article pages, citation export, Crossref XML, OAI-PMH, automatic publish policy | 2 | Accepted → published end to end; DOI XML validates; Google Scholar tags present |
| **B7 Frontend + AI-assisted** *(B7a AI gateway built; B7b Next.js foundation + public/sign-in/portal-read slice built; B7c author submission wizard built — the other portals and the prototype-e2e exit criterion are not)* | Next.js portals on the API client; local reviewer matching, DOI validation | 3 (parallel with B3–B6) | Prototype e2e suite passes against the real stack |
| **B8 Hardening & pilot readiness** | Pen test + fixes, load test, accessibility audit, backup/restore drill, runbooks, training, DPIA sign-off | 2–3 | ASVS L2 checklist with evidence; restore drill done; UAT passed by non-developers |

**Estimated total ≈ 14–18 weeks** to a *closed pilot* (e.g., 1 journal, invited authors/reviewers, no public call). Then a **go-live gate** (§10).

---

## 9. Test strategy

- **Rules:** property-based tests on the state machine generated from `policy.json`; deadline calculators with a frozen clock.
- **Authorisation:** matrix generated from `policy.json` × `openapi.yaml` (`x-roles`); any undeclared endpoint fails CI.
- **Leakage:** described in §5.2; also scans emails and logs.
- **Integration:** DB triggers (audit/immutability), storage, scheduler, adapters with contract tests.
- **E2E:** port `site/tests/e2e.js` to the real stack — same journeys: signup → submit → automated checks → screen → review → decide → revise → accept → publish; plus admin and public journeys.
- **Non-functional:** load test (uploads, dashboards), accessibility (axe + manual keyboard/screen reader), security (SAST, dependency scan, ZAP baseline each build, external pen test before pilot).
- **Coverage floor:** ≥ 80% on workflow, policy, audit and automation modules.

---

## 10. Cutover and go-live gates

1. **Staging soak** with seeded fake data (never in production: guarded by an environment flag).
2. **Closed pilot**: a small set of real users on production, weekly review with the Editor-in-Chief; feedback loop.
3. **Data migration**: import any existing manuscripts/reviewers from current records (CSV/OJS export) with a dry-run and reconciliation report.
4. **Go-live gate (all required):** pen-test criticals/highs fixed; restore drill passed; DPO sign-off; policies approved (peer review, ethics, AI, privacy); mail deliverability verified; runbooks rehearsed; named support owner; rollback plan tested.
5. **Rollback:** previous release image + database restore point; communicated cut-off.

---

## 11. Inputs needed from the University (these gate the work)

| # | Need | Owner | Needed by |
|---|---|---|---|
| 1 | Hosting decision: UoK data centre vs cloud region; named infrastructure contact | UoK IT + DPO | Before B0 ends |
| 2 | DNS for `www.jeted.uok.ac.rw`, TLS certificate, outbound mail path (SPF/DKIM/DMARC) | UoK IT | Before B2 (mail) / B8 (cutover) |
| 3 | Data-protection review: retention, residency, DPIA owner | DPO | Before B1 |
| 4 | Editorial roles named: Editor-in-Chief, associate editors, office, production | EiC | Before B3 |
| 5 | Approved policies (peer review, ethics/COPE, AI use, fees, licence) | EiC / Senate | Before pilot |
| 6 | Similarity-service licence (D1) | Library/ICT | Before B3 or use manual fallback |
| 7 | Crossref membership/DOI prefix (D2) | Library | Before B6 or use "pending DOI" |
| 8 | SSO provider details (D3) | UoK IT | Optional |
| 9 | Official branding assets (logo, colours) | Communications | Before B7 |
| 10 | Ownership and funding for maintenance after launch (D13) | Management | Before go-live |

---

## 12. Risks

| Risk | Impact | Mitigation |
|---|---|---|
| Hosting/DNS/mail not provisioned in time | Pilot slips | Raise items 1–2 now; run staging elsewhere meanwhile |
| Team unavailable or too small | Schedule | Keep scope to P0; defer SMS, APC, appeals, multilingual |
| Identity leak | Trust, ethics | §5.2 layers + CI leakage suite + incident runbook |
| Over-automation of editorial judgement | Integrity | Decisions/screening human by policy; AI cannot call decision endpoints |
| Low connectivity for authors | Adoption | Resumable uploads, lean pages, SSR public site |
| OJS path chosen then proves painful | Rework | B0 spike with explicit criteria; default to B |
| Single-maintainer dependency | Sustainability | ADRs, runbooks, IaC, institutional ownership (item 10) |

---

## 13. Artifacts in `backend/` and how they are used

| File | What it is | How it is checked |
|---|---|---|
| `policy.json` | States, transitions, RBAC, deadlines, reminder ladder, limits — **generated from the prototype** | `node backend/tools/export_policy.js --check` (fails if it drifts from `site/js/core.js`) |
| `schema.sql` | PostgreSQL 16 DDL: 26 tables, enums, append-only audit chain, immutability triggers, identity-firewall view, tenant RLS | Executed on real PostgreSQL 16 through Alembic (B0) and covered by 25 database tests (audit chain incl. tamper/time-zone, immutability, RLS, least-privilege, 50-way concurrent numbering); state enum cross-checked with `policy.json`. See `backend/docs/B0-report.md` |
| `openapi.yaml` | 31 paths / 33 operations, role-annotated (`x-roles`), audit-annotated (`x-audit`), role-filtered schemas | Validated as OpenAPI 3.0.3; every `x-roles` role exists in `policy.json` except new backend-only role `production` (added in B1) |

## 14. Recommended next step
Approve this plan's assumptions (modular monolith, custom-led workflow, server-enforced security), send the §11 requests to the University, and start **B0**. I can begin B0 in this repository now: scaffold `backend/` (FastAPI project, Docker Compose, Alembic migration from `schema.sql`, CI with the policy drift check and the generated authorisation matrix).
