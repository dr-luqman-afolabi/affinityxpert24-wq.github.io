# ADR-003 — Uploads: raw streamed body, synchronous scan, fail closed

Status: **Accepted for B2** (revisit in B5/B8)  ·  Date: 2026-12-15

## Context
The plan (B2) lists "resumable upload". Files carry unpublished research and, until anonymised, author identity. Three risks matter most:
an infected file reaching an editor or reviewer, an author-identifying file reaching a reviewer, and an upload exhausting memory or disk.

## Decision
1. **Raw request body, streamed to a temporary file** (`POST /manuscripts/{id}/files?kind=&filename=`), not multipart. Authorisation and ownership
   are checked *before* the first byte is read. The size limit (`policy.max_file_mb`, 100) is enforced twice: against `Content-Length` and while streaming
   (chunked transfers carry no length). SHA-256 is computed on the way in.
2. **Two database transactions** per upload so a slow scan never holds a lock: (1) lock the manuscript row, allocate the version number, store the object,
   insert the row as `scan = 'pending'`; (2) scan, then mark `clean` (and derive the reviewer copy) or `infected`.
3. **Fail closed.** Only an explicit `clean` verdict makes a file usable. Scanner down or erroring → the file stays `pending`, cannot be downloaded,
   and blocks submission (`409 scan_pending`) until `rescan_pending` (called by the B5 worker; callable by hand now) clears it.
4. **Infected → the payload is deleted from storage**; the row (name, sha256, signature) stays as evidence; the author is notified; audited.
5. **Reviewers never see an original.** Only a derived `reviewer_copy` file, itself scanned, can be `reviewer_visible`. This is enforced by `CHECK` constraints
   in the database (visible ⇒ kind is reviewer_copy ∧ scan clean ∧ derived), not just by application code; `storage_key`, `derived_from` and `manuscript_id` are immutable by trigger.
6. The user's file name is display-only; storage keys are server-generated UUID paths and re-validated on every use.
7. Downloads are `application/octet-stream` attachments, audited before the first byte, and 404 (not 403) when the caller may not know the file exists.

## Consequences / deliberately not done
* **No resumable or pre-signed direct-to-storage upload yet.** A 100 MB upload is a single request through the API; a dropped connection restarts it.
  Reason: a pre-signed upload bypasses the API, so scan-before-use and size enforcement would have to move into storage events — worth doing, but only
  once the worker (B5) exists and MinIO/S3 can be tested for real. Planned for B8 hardening.
* **The scan is synchronous in the request**, so a very large file makes the request slow. Acceptable for a pilot; moves to the worker with B5.
* **clamd's `StreamMaxLength` (default 25 MB) must be raised to ≥ 100 MB**, otherwise large files report `ERROR` and stay `pending` (safe, but unusable).
* A reverse proxy in front of the API must allow bodies of that size (e.g. Nginx `client_max_body_size 105m;`) and must not buffer to a small tmpfs.
* Zip entry sizes are read from the archive headers, which an attacker controls; the real defence against a lying header is the AV engine's own archive limits.
