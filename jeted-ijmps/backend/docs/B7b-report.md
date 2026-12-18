# B7b milestone report — Next.js foundation (first slice)

Date: 2026-12-16. **B7 is not finished.** The plan's exit criterion for B7 is "Prototype e2e suite passes against the real stack" (the prototype's 37 checks, all six portals). This milestone is the foundation and a first vertical slice; most portals are not ported.

## What exists (`jeted-ijmps/web/`)
* **Stack:** Next.js 16.5 (App Router), React 19, TypeScript (strict), no UI library, no CSS framework; request/path types generated from `openapi.yaml` (`openapi-typescript`) and called through `openapi-fetch`.
* **Public (server-rendered):** home, article list (search, paging), article page. The article page's HTML carries `citation_title`, `citation_author` (one per author), `citation_publication_date`, `citation_doi`, `citation_pdf_url`, … **in the server response** — the test reads the raw HTML without running JavaScript. PDF, JATS XML, BibTeX and RIS links work through the same origin.
* **Sign-in:** password, then a one-time or recovery code when the account has two-step verification; sign-out. Errors do not reveal which part was wrong.
* **Portal (read-only):** the caller's manuscripts as the API scopes them (author: own; EiC: the journal's), and the seven-step tracker for one manuscript.
* **Plumbing:** one-origin proxy to the API (cookie stays first-party, no CORS), security headers, skip link, language attribute, accessible form labels, graceful degradation when the API is down, a CI job.

## Evidence
| Check | Result |
|---|---|
| `tsc --noEmit` (strict, `noUncheckedIndexedAccess`) | clean |
| `npm run check:api` (generated types equal the committed ones) | clean |
| `next build` | succeeds; public pages are rendered per request so a build never needs the API |
| **End-to-end, real stack** (`web/e2e/run-local.sh`): real uvicorn + PostgreSQL 16, the B1–B7a live smoke run (126/126) as seed, then Playwright/Chromium against the built app | **18/18** |
| What the 18 cover | Scholar tags and abstract in server HTML; DOI value; search hit/miss; 404 (not crash) for unknown, malformed and path-traversal ids; BibTeX and PDF through the proxy; security headers and no `X-Powered-By`; editorial endpoints closed to the public through the proxy; one `h1`, skip link, `lang`; anonymous portal prompt; wrong password; author sign-in → manuscript → 7 of 7 steps done; **session cookie HttpOnly**; missing manuscript message; sign-out ends the session; **EiC sign-in with a real TOTP code** and a wrong code refused; no console errors other than the deliberate 4xx API checks; no request to any other host |

Problems found and fixed while doing this: the build tried to render the home page while the API was down (made per-request); my first runner left an orphaned Next server that served a stale build (the script now runs the real server process and the cleanup works — verified by checking the ports after a run); the browser logged a 401 on every public page because the header asked who was signed in (now only asks if this browser has signed in).

## Not done — please read
* **The B7 exit criterion is NOT met.** Not ported: registration, e-mail verification, password reset, MFA enrolment, the whole submission wizard and file upload, the reviewer portal and invitation pages (`/review/respond` is still missing, so the emailed review links lead nowhere), editorial/EiC actions, production and proofs, the administrator and analytics portals, notifications, the AI helpers' UI, issue pages and the OAI/citation pages beyond links. The prototype site remains the only complete interface.
* **Hosting:** this app needs a Node 22 server (or container) at the University; static hosting is not enough. Not agreed with DIT. The prototype remains deployable as static files.
* **Typed responses are hand-written** (the OpenAPI file mostly lacks response schemas); a wrong guess shows up only in the end-to-end test or at run time. Improving the contract is the proper fix.
* No unit or component tests, no mutation checks and no accessibility audit beyond the basics above; no visual design review; **placeholder palette** until University brand assets arrive (decision 9).
* Public URLs: the article page lives at `/articles/{id}` and its `citation_*` URLs and DOI landing links come from the API (`public_base_url`/`article_url_template`); set both to this app's real origin and path before any DOI is registered.
* The CI `web` job runs the same script I ran locally; its first run on GitHub (commit `0f12fd6`) passed, together with the other three jobs.
* Not verified: IIS/Nginx fronting, a real browser other than Chromium, production build behind HTTPS, Docker.
