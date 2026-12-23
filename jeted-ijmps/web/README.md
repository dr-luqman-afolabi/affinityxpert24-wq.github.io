# JETED web (Next.js) — B7b foundation + B7c author submission

The new web interface, built on the IJMPS API (`../backend`). **This is a first slice, not a replacement for the prototype site
(`../site`) yet** — see `../backend/docs/B7b-report.md` and `B7c-report.md` for exactly what is and is not ported.

| Area | Status |
|---|---|
| Public: home, article list with search and paging, article page with Google Scholar tags in the server-sent HTML, PDF/XML/BibTeX/RIS | Built (server-rendered) |
| Sign-in with two-step verification (code or recovery code), sign-out | Built |
| Portal: your manuscripts (role-scoped by the API) and the seven-step tracker | Built (read-only) |
| **Author submission wizard** (details, authors, files with scan result, declarations, review and submit) | Built (first submission only; **revision resubmission not built**) |
| Registration, e-mail verification, password reset, MFA enrolment | **Not built** (use the prototype/API) |
| Reviewing, editorial actions, production, admin, analytics | **Not built** |

## How it talks to the API
The browser only ever talks to this app. `next.config.mjs` forwards `/api/v1/*` to the API (`JETED_API_URL`, default
`http://127.0.0.1:8000`), so the HttpOnly session cookie is first-party and no CORS is needed. In production the University's web server
does that forwarding instead. Rewrites are fixed **at build time**, so build with the right `JETED_API_URL`.

* `src/api/schema.d.ts` is generated from `../backend/openapi.yaml` (`npm run gen:api`); CI fails if it is out of date (`npm run check:api`).
  Most responses in the OpenAPI file are described in words only, so response shapes the pages rely on are written by hand in
  `src/api/types.ts`; the end-to-end test is what keeps them honest.
* Public pages are server-rendered and fetch with a 60-second cache; if the API is down the page degrades instead of failing.
* The CSRF token is kept in memory only. `jeted_hint` is a non-HttpOnly marker that avoids calling `/me` for anonymous readers;
  it carries no authority.

## Run
```bash
npm ci
JETED_API_URL=http://127.0.0.1:8000 npm run build && npm start      # needs the API running
npm run typecheck
bash e2e/run-local.sh      # DEV ONLY: real API + PostgreSQL + the live smoke run as seed + Playwright (30 checks)
```
Hosting this needs a Node 22 runtime at the University (a static folder is not enough for the server-rendered pages) — **not yet agreed with DIT**.
