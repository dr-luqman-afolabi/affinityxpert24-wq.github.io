# Prototype status — what is real, what is stubbed, what is missing

Legend: ✅ working and tested · 🟡 simulated / stub · ❌ not built. PRD IDs refer to `../01-PRD.md`.

## Automation from signup to publication
| Step | Status | How it works here |
|---|---|---|
| Signup, email verification | ✅/🟡 | AUTH-01/03/04: form, ORCID format + ISO 7064 check digit, verify link. Email is simulated (Outbox page). **No password/MFA** (AUTH-02/05 ❌). |
| Draft, autosave, wizard | ✅ | SUB-01/02/04/05 |
| Tracking number + acknowledgement | ✅ | SUB-06 `JETED-YYYY-NNNNN` |
| File checks | ✅/🟡 | Type/size allow-list, SHA-256 checksum, versioning (DOC-02). Virus scan 🟡 stub; file *contents* are not stored (DOC-01 ❌). |
| Automated technical checks → screening | ✅ | Files, declarations, anonymity text check, scope keywords. Clean ⇒ auto-advance; flagged ⇒ held and EiC emailed. Similarity 🟡 stub (INT-01, decision D1). |
| Editorial screening, editor assignment | ✅ human | Editor decides scope; EiC assigns (with suggested editor + conflict guard, EDT-04). |
| Reviewer matching and invitation | ✅ | Local keyword-overlap suggestions (AI-01), COI + workload blocks (REV-03/04), one-click “auto-invite top 2”. |
| Reminders, auto-expiry, escalation | ✅ | PRD §8 ladder T−3/T/T+1/T+3/T+7; idempotent; demo clock buttons. |
| Peer review, double-anonymous | ✅ | PRV-01..05; identity firewall tested. |
| Decision letters | ✅ human | Template drafts; **a human always decides**. |
| Revisions, re-review rounds | ✅ | EDT-08 |
| Production → proofs → schedule → publish | ✅ | Acceptance auto-starts production; copyedit is a human step; proof approval auto-schedules and publishes (EiC-switchable policy). |
| Public article, citation export | ✅ | BibTeX/RIS. PDF/HTML/JATS galleys ❌. |
| DOI via Crossref | 🟡 | Shown as “not registered”. |
| Audit trail | ✅ | Append-only, SHA-256 hash chain, tamper detection. (Prototype log lives in the browser, so it is demonstrative, not legally tamper-proof.) |
| Analytics + public stats | ✅ | With small-cell suppression (TRK-05). |

## Automatic decisions, and what is still human
When every report of a round is in, the system now decides **only where the reviewers agree** (switch: Admin, Automation policy, "Decide automatically"; on by default; ADR-008). Accept needs every report to say accept with a mean score of at least 3.5, reject needs every report to say reject, and a minor or major revision follows when the reports ask for one. A split, fewer than two reports, a low-scoring accept or a third round waits for a handling editor. The letter quotes the reviewers and says it was issued automatically.

Still human: editorial screening judgement, editor assignment, reviewer invitations, sending a revision for re-review, desk rejection, copyediting. This is the Editor-in-Chief's choice to confirm; COPE and DOAJ do not forbid rule-based decisions, but they expect the process to be published and appealable, so the Policies page says so.

## Not built / out of scope for a static prototype
- **Shared data:** state is per-browser (`localStorage`). Real users on different computers cannot see each other's work. A server + database is required.
- **Real authentication & server-side security:** permissions are enforced in the browser; anyone with developer tools can bypass them. The tests prove the *rules*, not a *security boundary*.
- Real email/SMS, similarity service, antivirus, Crossref, OAI-PMH/Google Scholar tags, OJS integration (ADR-001 spike).
- APC/waivers (FIN), appeals, corrections/retractions, CRediT roles, reviewer certificates, multi-language UI, load/security testing, accessibility audit beyond semantic HTML and keyboard focus styles.
- Official University of Kigali branding: colours are a placeholder palette (`js/config.js`).

## Demo autopilot (added in this version)
A switch under Admin, Automation policy ("Demo autopilot"), off by default. When on, a submission that passes the automated technical checks runs by itself through screening, editor assignment, reviewer invitations, two simulated reviewer reports, an acceptance decision, copyediting, proof approval and publication. Each step is written to the audit log as "Demo autopilot acting as ...". If a check holds the paper, or no eligible editor or reviewer exists, it stops and leaves the paper to a person.

This exists so reviewers of the prototype can watch the whole journey without clicking through every role. It is not the intended production behaviour: in the live system people screen, review and decide, and the system only automates the administrative steps (checks, reminders, hand-overs, starting production, publishing after the author approves the proof). The simulated reviewers always recommend acceptance, so the demo never shows a rejection or a revision round. The online preview has the switch turned on; the repository default is off.

## Indexing readiness dashboard (added in this version)
Admin and Editor-in-Chief see an **Indexing** page: eight services (ISSN, Crossref, Google Scholar, OpenAlex, DOAJ, AJOL, Scopus, Web of Science), each with a requirement checklist, documents to prepare and a deadline, plus ten monitored measures. It reads only data the system holds, shows unknowns as unknown, and never says a journal is "eligible". In a fresh prototype most rows are gaps or unknowns, which is the true picture. See `backend/docs/B8-indexing-report.md` for what the live system measures and what is not built yet (citation counts, author country, social posts, subscriber alerts, repository records, performance reports). Articles also offer APA and Harvard citations.

## Author country and ROR (added in this version)
The author step asks for the country of the institution (required to submit) and an optional ROR id, checked for typing slips only (not looked up). The published record keeps both, article pages show the country and a ROR link, and the Indexing page's "International author participation" row now reports a real figure (authors outside Rwanda, number of countries, share with a country on record). Sample articles in the demo data have no country, so that row reads "no author countries recorded yet" until a paper is published through the form.

## Concept note alignment (added in this version)
The concept note was used to tighten the text and the Indexing page. About: what "technology" means for this journal, a longer list of welcome topics, a stricter out-of-scope line, and the proposed publishing pattern (continuous publication, quarterly issues once settled). Author guidelines: the note's article categories, with non-research content (policy brief, invited perspective, book review, editorial) marked. Policies: four new draft cards (ownership and editorial independence, who decides what, authorship and conflicts, special issues and sponsorship). Articles show received, revised, accepted and published dates. The Indexing page covers sixteen services, each with a progress status, a next action and an owner, and the About page names a service only once it is marked as confirmed.

One point needs a decision from the Editor-in-Chief and the University. The concept note asks for an editor to make every formal decision and to approve publication. This prototype, at the project owner's later request, decides automatically when reviewers agree and publishes after the author approves the proof. The "Who decides what" policy card says so plainly, and each automatic step has its own switch under Admin.

## Article type (added in this version)
The details step asks for an article type (eleven choices, non-research ones marked), and a submission cannot be sent without one. Article pages show the type and say plainly when it is not research content. The Indexing page's DOAJ checklist counts only research articles towards the "ten articles" half of the entry rule. Word limits for most types are still to be set by the Editorial Board and nothing enforces them.

## Quarterly report (added in this version)
Admin and Editor-in-Chief see a **Report** page: twenty-four measures in six sections for any calendar quarter, each with its definition, plus the indexing status of every service and a list of what the report does not measure (uptime, downloads, citations, partnerships, satisfaction, preservation, corrections). A figure the system cannot work out says "no data" or "not connected", never a zero. A picker switches between the Editor-in-Chief copy (exact figures) and the University management copy, which withholds any count below 5 (and any rate or median built on one) and leaves out the tracker's free-text actions and owners. Neither copy holds titles or names. The page can be printed or saved as PDF from the browser. Crossref and retractions are marked "not connected" in the prototype, which has no such data.

## Automated alerts (added in this version)
Admin and Editor-in-Chief see an **Alerts** page, and the menu shows how many are open. Eight rules read the Indexing page's data and the task list: an application deadline that has passed, one within 14 days, a service marked "Action required", one with no owner, a monitored measure in the gap state, and a service whose every checkable requirement is met (said as good news, with a reminder to confirm on the service's own page). The first time an alert appears the Editor-in-Chief gets one simulated email and a notification; when an alert clears and later returns it is sent again. Administration has a switch to stop the emails. Crossref deposit failures raise an alert only in the live system, because the prototype has no deposits.

## Assigned tasks (added in this version)
The Editor-in-Chief and admins have a **Tasks** page to give a corrective action to one named staff member (editor, Editor-in-Chief or admin), with a due date and an optional related indexing service; the Alerts page links each service alert to "Assign a task". The assignee gets a simulated email and notification, can mark the task done with a note (the creator is told), and the Editor-in-Chief can hand it to someone else or cancel it with a reason. Closed tasks cannot change again. An open task past its due date is a medium alert, and the assignee is told as well. Editors see only their own tasks, and authors and reviewers cannot open the page. The audit log keeps what kind of change was made, never the text of the task.

## University of Kigali colours (added in this version)
The site now uses the colours of the University of Kigali logo and website: maroon `#70142e` (headers, buttons, headings), gold `#dd9200` (highlights, the "J" mark, the main button on dark backgrounds) and blue `#2e7bf1` (focus ring, information notices), with a darker blue `#1d5bb8` for link text so it stays readable on white. The values were read from the logo image and the home page styles at uok.ac.rw. They are not from an official brand guide, so ask the University's communications office to confirm them. To change them, edit `theme` in `js/config.js` (the main colours) and the `:root` line at the top of `css/styles.css` (the rest). The Next.js app (`web/src/app/globals.css`) uses the same values. The menu now sits on its own full-width row under the logo, because the signed-in menu had grown long.

## Logo and standard layout (added in this version)
The University of Kigali logo now appears in a white identity bar at the top of every page and again in the footer, with a text alternative. The logo file (`img/uok-logo.png`, `web/public/uok-logo.png`) was taken from the University's website and reduced in size. Please confirm with the University that it may be used here and that it is the current logo. The pages now share one set of rules (the "Standard layer" at the end of `css/styles.css`): serif headings with a gold rule, one card, table, button and form-field style, a separate menu bar under the journal name, and a footer with the logo, the journal's contact details and the demo controls. On narrow screens the menu scrolls sideways instead of stacking. The hidden notification bar no longer shows a sliver at the bottom of the page, and the "Assign task" button is now the main button style like the others.
