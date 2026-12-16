# JETED IJMPS — planning documents and working prototype

Integrated Journal Management and Publishing System for the *Journal of Enterprise, Technology and Economic Development* (University of Kigali), designed as a multi-journal platform ("UoK Journals").

| File | Purpose |
|---|---|
| `01-PRD.md` | Product Requirements Document: personas, lifecycle state machine, ID-tagged requirements, RBAC matrix, deadlines/escalation, audit, AI policy, NFRs, architecture, API outline, risks, open decisions |
| `02-master-development-prompt.md` | Self-contained prompt for an AI coding agent (Claude Code / Codex): rules, stack, milestones M0–M8 with acceptance criteria, testing/security/ethics requirements, report template |
| `03-backend-plan.md` | Plan for the real, server-backed system: architecture, security design, hosting/ops, milestones B0–B8, go-live gates, inputs needed from the University |
| `web/` | **B7b–B7c (partial)** Next.js app on the API: server-rendered public articles with Google Scholar tags, sign-in with MFA, portal and tracker, and the **author submission wizard** (upload, scan, declarations, submit); 30 end-to-end checks against the real API. Most other portals are NOT ported yet — [B7b](backend/docs/B7b-report.md), [B7c](backend/docs/B7c-report.md). Needs a Node server, unlike `site/` |
| `backend/` | B0 foundation + B1 identity (register/verify, login, sessions, CSRF, TOTP MFA, ORCID link, RBAC, audit) + B2 submission & files (drafts, authors, declarations, scanned/anonymised uploads, numbering, technical check) + B3 editorial workflow + B4 peer review (reviewer matching, single-use invitation links, decline without login, double-blind reviewer portal API, reports, automatic hand-overs) + B5 scheduler (mail worker, reminder ladder, invitation expiry, tracker, inbox, analytics, small-cell-suppressed public statistics) + B6 production & publication (galleys, proofs approved by the author, automatic publication policy, issues, DOI/Crossref deposit XML, public article pages with Google Scholar tags, BibTeX/RIS, OAI-PMH) + B7a advisory AI gateway (scope hint, reference/DOI check, human decision log, two-switch external lookup, DB-enforced data rule), Alembic migrations, `policy.json` (drift-checked), `openapi.yaml`, generated authz matrix, 451 tests. Reports: [B0](backend/docs/B0-report.md), [B1](backend/docs/B1-report.md), [B2](backend/docs/B2-report.md), [B3](backend/docs/B3-report.md), [B4](backend/docs/B4-report.md), [B5](backend/docs/B5-report.md), [B6](backend/docs/B6-report.md), [B7a](backend/docs/B7a-report.md), [B7b](backend/docs/B7b-report.md), [B7c](backend/docs/B7c-report.md); ADRs in `backend/docs/adr/` |
| `deploy/` | **Hand-over to University of Kigali DIT:** `README-FOR-DIT.md` (step-by-step guide), Nginx and Apache configs, `build-package.sh` |
| `release/` | Ready-to-send package `jeted-site-<version>.zip` + checksum |
| `site/` | **Working prototype website** (static, no build): all portals, signup → publication workflow, sample data. Start with `site/DEPLOYMENT.md` |
| `site/PROTOTYPE-STATUS.md` | Honest list of what is real, simulated, or not built |

**Status:** planning documents are drafts for institutional review; `site/` is a working front-end prototype with fictional data (not a production system); stack, domain, deadlines and timeline need approval and technical validation.

**Still to produce (per concept §11):** SRS, ERD/schema, OpenAPI spec, UI/UX designs, machine-readable RBAC policy, security & publication-ethics framework, deployment plan.
