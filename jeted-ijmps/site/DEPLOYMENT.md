# Deploying the JETED site

> **For University of Kigali DIT: use the hand-over package and `../deploy/README-FOR-DIT.md`.**
> Build it with `deploy/build-package.sh` (or take the ready-made zip in `../release/`). The package contains the web root, server configs for Nginx/Apache/IIS, a checksum list and a step-by-step guide. It has been tested behind real Nginx and Apache over HTTPS.

The notes below are the earlier, shorter overview and remain valid.

# Deploying the JETED site — where to send the folder

**What to send:** the whole `jeted-ijmps/site/` folder. It is a plain static site: open `index.html`, no build step, no server code, no external CDN or fonts (works on a campus network and on slow connections).

> **Read first:** this is a *prototype*. It stores data in each visitor's own browser, so two people on different computers do **not** see each other's manuscripts, and it has **no real authentication**. It is suitable for demonstrating, reviewing and testing the workflow — **not** for accepting real submissions. See `PROTOTYPE-STATUS.md` and the production path at the bottom.

## Who controls `www.jeted.uok.ac.rw`?
That address is under `uok.ac.rw`, which only **University of Kigali IT** can create DNS records for. Nobody outside the university (including this tooling) can point it at a site. So the folder goes to whichever of these you choose:

### Option 1 — University of Kigali IT / web server (target for the real address)
Give the IT team the `site/` folder and ask them to:
1. Copy it to the web root of any web server (Nginx, Apache or IIS).
2. Create DNS for `www.jeted.uok.ac.rw` (an A record to the server, or a CNAME).
3. Install a TLS certificate covering that hostname (HTTPS is required).
4. Send these security headers (the page also carries a matching CSP `<meta>`):

```nginx
server {
  listen 443 ssl http2;
  server_name www.jeted.uok.ac.rw;
  root /var/www/jeted;            # the contents of site/
  index index.html;
  add_header Strict-Transport-Security "max-age=31536000" always;
  add_header X-Content-Type-Options nosniff always;
  add_header Referrer-Policy strict-origin-when-cross-origin always;
  add_header Content-Security-Policy "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; base-uri 'none'; form-action 'none'" always;
}
```
Branding (colours, names, journals list, domain) is edited only in `js/config.js`.

### Option 2 — GitHub Pages (quick preview, free)
This repository can serve the folder: after the pull request is merged, enable **Settings → Pages → Deploy from branch** on the default branch. The site is then reachable under the repository's Pages address at the path `/jeted-ijmps/site/` (GitHub shows the exact URL in Settings → Pages).
To use `www.jeted.uok.ac.rw` on GitHub Pages, UoK IT must add a DNS `CNAME` record for that name pointing at the GitHub Pages host, and the custom domain must be set in Settings → Pages. Caution: a Pages custom domain applies to the **whole repository site**, which also contains an unrelated project (`sefa_airs`). Prefer a **dedicated repository** for JETED before attaching the university domain.

### Option 3 — Netlify / Cloudflare Pages (preview links)
Drag-and-drop the `site/` folder into the dashboard to get a shareable preview URL in minutes. Good for showing editors and the Vice-Chancellor's office; not for the official address.

## Run it locally
```bash
cd jeted-ijmps/site
python3 -m http.server 8080      # then open http://localhost:8080/
```
(Opening `index.html` directly from disk also works.)

## Test it
```bash
cd jeted-ijmps/site
node tests/e2e.js                # needs: npm i playwright (Chromium)
```
36 browser checks cover signup → submission → automated checks → screening → review → decision → revision → acceptance → automatic production and publication, plus confidentiality rules (no reviewer identity leaks to authors, double-anonymous files, admin metadata-only), policy enforcement, escalation and audit-trail tamper detection.

## From prototype to the real, fully automated system
The prototype proves the workflow and the rules. To accept real submissions you need the production build described in `../01-PRD.md` and `../02-master-development-prompt.md`: server-side accounts (verified email, ORCID, MFA), a database and file storage shared by all users, server-enforced permissions, real email, a similarity service, Crossref DOIs, backups and a security test. That is a hosting project for UoK IT plus a development team; Milestone 0 in the master prompt starts it.
