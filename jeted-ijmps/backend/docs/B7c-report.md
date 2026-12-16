# B7c milestone report — author submission in the Next.js app

Date: 2026-12-16. **B7 is still not finished** (its exit criterion — the prototype's 37 end-to-end checks passing against the real stack, all six portals — is not met). This slice ports the **author submission flow** only.

## What exists
* **Portal:** authors see "Start a new submission"; their drafts appear in the list and reopen in the wizard; submitted manuscripts open the tracker.
* **Wizard** (`/portal/submissions/{id}`, five steps): **Details** (title, abstract, keywords, subject, JEL, funding, suggested/excluded reviewers; saved with the draft version so a change made in another window is reported, not overwritten) → **Authors** (add, remove, reorder; one corresponding author; ORCID; CRediT roles; the signed-in author is prefilled) → **Files** (type, raw upload, scan result, list with download links; unsupported type and oversize stopped before upload; the server's refusals — infected, wrong type for that kind, too large — are shown in plain words) → **Declarations** (the seven statements, taken from the server's policy, not copied into the app) → **Review and submit** (a checklist of what is missing with a "Go to …" link per item; the server's `incomplete_submission` problems are shown the same way; success shows the tracking number and technical-check result).
* **Rules come from the server:** `GET /api/v1/meta` now carries a `submission` block (declaration texts, minimum abstract length and keyword count, maximum file size, allowed extensions, CRediT roles, subjects, file kinds). Test added; OpenAPI text updated.
* A draft is created only when the author presses the button (`POST /manuscripts`), not on page load of the wizard.

## Evidence
| Check | Result |
|---|---|
| `tsc --noEmit` strict, `npm run check:api` | clean |
| Backend gate: `ruff`, `ruff format --check`, `mypy --strict app`, authz-matrix check, policy-drift check | clean |
| **End-to-end on the real stack** (`web/e2e/run-local.sh`: real API + PostgreSQL + Chromium): previous 18 + 12 new | **30/30** |
| What the 12 cover | author starts a draft; empty draft listed as missing on screen **and** refused by the server (HTTP 422 `incomplete_submission` asserted); short abstract flagged; saved values survive a reload; second author, ORCID refused when malformed; unsupported extension stopped; **EICAR test file rejected by the scanner**; real `.docx` uploaded, scanned clean, downloadable; one unticked declaration blocks submission; last tick + submit gives `JETED-YYYY-NNNNN`; a submitted manuscript can no longer be opened for editing |

Found while testing: my first portal edit left an unbraced conditional that rendered as literal text (the type checker cannot see this; the end-to-end test did); the allowed file types depend on the file kind (a `.txt` is refused as a manuscript) — the server's message is already shown, the test now uses the right kind.

## Not done — please read
* **Revision resubmission** (uploading a revised manuscript and response to reviewers after a decision) is not in this app. Drafts of a first submission only.
* No unit/component tests, no mutation checks, no accessibility audit beyond labels, live regions and keyboard-reachable controls.
* The allowed extensions in the rules are the global list; per-kind limits are enforced by the server and shown after upload, not predicted in the form.
* Still not ported: registration/verification/reset/MFA enrolment, reviewer pages (emailed review links still lead nowhere), editorial/EiC, production and proofs, administrator and analytics, notifications, AI helper UI.
* Still unverified: official Crossref XSD, real ClamAV (the test uses the EICAR-only development scanner), IIS/Nginx fronting of the Node server, DIT agreement on hosting, Docker, real SMTP.
