# B2 milestone report — Submission & files

Date: 2026-12-15. Same sandbox as B0/B1 (PostgreSQL 16.15, Python 3.13). **No Docker daemon, no ClamAV, no MinIO/S3, no Redis, no Word/LibreOffice.**

## Exit criteria (plan §B2)
| Criterion | Status | Evidence |
|---|---|---|
| 50 concurrent submissions → unique sequential numbers | **Met** | `tests/test_submission_concurrency.py`: 50 authors released together by a barrier; numbers are exactly `00001…00050`, no gaps, no duplicates; all 50 reach `EDITORIAL_SCREENING`. Also: two simultaneous submits of one draft → one `200`, one `409`. Mutation check: replacing `next_tracking_no` with `max()+1` made it fail |
| EICAR quarantined | **Met** (with the dev scanner) | EICAR upload → `422 file_infected`, payload deleted from storage, row marked `infected`, author notified (in-app + queued email), audited, not downloadable. Verified over real HTTP against a live `uvicorn`. **The real ClamAV was never run** — see limits |
| Reviewer copy has no author metadata | **Met for DOCX and PDF metadata** | The test creates a DOCX with creator, last-modified-by, company, comment author and a thumbnail, uploads it, reads the stored reviewer copy back from storage and runs `find_identity_leaks` → none. Same for PDF (Info + XMP). Body text and images are **not** scrubbed — see limits |

## Delivered (66 new tests; 186 total, all passing; ruff, ruff-format, mypy --strict, authz-matrix and policy-drift checks clean)
* Migration `0004`: `reviewer_copy` file kind, `derived_from`, scan metadata, `draft_version`; `CHECK` constraints so only a clean, derived reviewer copy can be reviewer-visible; immutability trigger extended.
  Up / down / up verified on a scratch database.
* Draft API: create, role-scoped list, role-serialised detail, autosave with optimistic-concurrency (`if_version`), authors (ORCID checksum, CRediT roles, ≤ 50, one corresponding), versioned declarations.
* File pipeline (ADR-003): content sniffing (DOCX/XLSX structure, macro rejection, ZIP bomb / encrypted / unsafe path / executable-name checks, PDF encryption / JavaScript / launch / embedded-file rejection, UTF-8 text), two-phase scan, anonymised reviewer copy, versions, fail-closed on scanner errors, quarantine.
* Download with per-role rules, audited, attachment-only. Administrator never reads manuscript content; office/integrity see only the anonymised copy.
* Submit: validation mirroring the prototype (title, abstract ≥ 50, ≥ 3 keywords, subject, authors with affiliation, corresponding author, manuscript file, all 7 declarations), race-safe numbering `JETED-YYYY-NNNNN`, central `workflow.transition` (policy-checked, row-locked, timeline + audit in one transaction), automated technical check, automatic move to editorial screening when the journal has `autoScreen` on and nothing is held.
  A failed technical check never loses a submission: the number is already committed and the manuscript waits in `TECHNICAL_CHECK`.
* Object storage abstraction: local disk (dev/pilot) and S3/MinIO (SSE-AES256).

## Defects the tests found and I fixed
* A global search-and-replace of the path parameter name also rewrote f-strings, so audit entries read `manuscript:<built-in function id>` — caught by a test that looks audit rows up by entity. (Lint and mypy did not see it.)
* A `rollback()` after the pre-upload ownership read also discarded the session-level row-level-security scope (`app.journal_id`), so the next query failed. Now a commit.
* The retry job (`rescan_pending`) ran outside any journal scope and would have seen no rows; it now sets the scope and is journal-filtered.
* Several of my own test expectations were wrong (size test used compressible bytes; two error-code names) — the code was right.

## Honest limits — what is NOT verified or NOT done
* **Real ClamAV never run.** The `clamd` client is verified against a protocol-faithful *fake* clamd (clean, FOUND, ERROR, hang-up, unreachable, multi-chunk streams). The dev scanner recognises only the EICAR string and is refused in staging/production. Real signatures, timeouts and `StreamMaxLength` behaviour are unverified.
* **S3/MinIO verified only against the `moto` mock**, never a real service.
* **Resumable / pre-signed direct-to-storage upload is NOT implemented** (plan wording). Uploads are one streamed request (ADR-003). Planned for B8.
* **Scanning is synchronous** inside the request; the retry job exists but nothing calls it on a schedule until the B5 worker.
* **Anonymisation is metadata-only.** Not scrubbed: image EXIF, embedded OLE objects, tracked-change text, names inside the body text, headers/footers text. Body-text names are *detected* (advisory) and hold the submission for an editor; they are not removed. DOCX/PDF outputs were checked structurally (zip + well-formed XML; PDF reopens) and **never opened in Word/LibreOffice/Acrobat**.
* **Similarity screening and journal-scope check are not implemented** and are reported as "NOT RUN" in the technical check, never as passed (decision D1 still open).
* Technical-check holds notify the EiC in-app only; emails are queued but nothing sends them until B5.
* `office`/`production`/`integrity` permissions remain **my proposal** pending University confirmation. In particular, as the policy stands **office cannot see author identity** and **integrity sees only assigned manuscripts** (so currently none) — confirm or amend.
* Revision uploads (a new round) are B4; a submitted manuscript is fully locked in B2.
* Ops needed before use: raise clamd `StreamMaxLength` ≥ 100 MB; reverse-proxy `client_max_body_size` ≥ 105 MB; storage bucket private with lifecycle/backup policy; `JETED_SCANNER=clamd` in staging/production.
* Still not verified anywhere: Docker image/compose, ORCID against the real service, IIS configuration. Frontend integration is B7 — the prototype website does not talk to this API.
