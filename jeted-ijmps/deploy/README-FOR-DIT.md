# JETED website — deployment guide for DIT

**Site:** Journal of Enterprise, Technology and Economic Development (University of Kigali)
**Address requested:** `https://www.jeted.uok.ac.rw`
**What you are deploying:** a **static website** — plain HTML, CSS and JavaScript files. Everything the site needs is inside the `public/` folder.

## Good news: very little is required
| Needed | Not needed |
|---|---|
| Any web server that can serve files: **Nginx, Apache 2.4 or IIS 7.5+** (or shared hosting / cPanel) | PHP, Python, Node.js, Java, .NET |
| A DNS record and an HTTPS certificate for `www.jeted.uok.ac.rw` | A database |
| About 1 MB of disk space | Any outbound internet access from the server or from visitors' browsers — the site loads **nothing** from external services (no CDN, fonts, analytics) |
| | URL rewriting rules (the site uses `#` links, so every page is served by `index.html`) |

## 1. Verify the package (1 minute)
Check the zip against the checksum you were sent, then unzip. Inside the folder:
```bash
sha256sum -c SHA256SUMS        # every line must say OK
```

## 2. Put the files on the server
Copy the **contents of `public/`** into the web root for the site (examples use `/var/www/jeted/public` or `C:\inetpub\jeted`). The web root must contain `index.html`, `css/`, `js/`, `favicon.svg`, `404.html`, `robots.txt`, `.htaccess` and `web.config`. Make sure hidden files (`.htaccess`) were copied.

### Nginx
```bash
sudo mkdir -p /var/www/jeted && sudo cp -r public /var/www/jeted/
sudo cp server-configs/nginx/jeted.conf /etc/nginx/conf.d/jeted.conf   # edit the two certificate paths
sudo nginx -t && sudo systemctl reload nginx
```
### Apache 2.4
```bash
sudo mkdir -p /var/www/jeted && sudo cp -r public /var/www/jeted/
sudo cp server-configs/apache/jeted.conf /etc/apache2/sites-available/jeted.conf   # edit certificate paths
sudo a2enmod ssl headers deflate && sudo a2ensite jeted
sudo apachectl configtest && sudo systemctl reload apache2
```
`AllowOverride All` (already in the sample) lets Apache read `public/.htaccess`, which sets the security headers.
### IIS (Windows Server)
Create a site pointing at the `public` folder, bind `www.jeted.uok.ac.rw` with your HTTPS certificate, and keep the supplied `web.config` (it sets headers, MIME types and the default document). No extra IIS modules are needed. For HTTP→HTTPS redirection use IIS's built-in binding/redirect settings.
### Shared hosting / cPanel
Upload the contents of `public/` to the domain's document root (include `.htaccess`). Enable HTTPS for the domain in the control panel.

## 3. DNS and HTTPS
Create the DNS record for `www.jeted.uok.ac.rw` (A or CNAME) pointing to the web server, and install a certificate that covers that exact name. HTTPS is required: the site uses browser features that only work on secure origins, and the security headers assume it.

## 4. Check that it works (2 minutes)
```bash
curl -sI https://www.jeted.uok.ac.rw/ | head -20
```
Expect: `HTTP/2 200` (or 1.1), and the headers `content-security-policy`, `x-content-type-options: nosniff`, `x-frame-options: DENY`, `strict-transport-security`, `referrer-policy`.
```bash
curl -sI https://www.jeted.uok.ac.rw/js/app.js | grep -i content-type     # must be javascript, not text/plain
curl -sI https://www.jeted.uok.ac.rw/.htaccess | head -1                    # must NOT be 200 (403/404 expected)
curl -sI https://www.jeted.uok.ac.rw/nothing-here | head -1                 # 404
```
In a browser: the page "Journal of Enterprise, Technology and Economic Development" loads; the **Portals** page opens; signing in as a demo user works.

## 5. Please note — this is a prototype
* It contains **only fictional sample data** and shows a "Prototype with sample data" banner. Nothing is stored on your server: visitors' data stays in their own browser, and "emails" are simulated. **It must not be used to collect real submissions.**
* `robots.txt` and a `noindex` tag keep search engines away. They are removed only at go-live, when the real system replaces this prototype.
* The real, server-backed system (database, accounts, file storage, email) is a separate project; its hosting needs are described in `03-backend-plan.md` (section 6 and 11).

## 6. Updating and rolling back
Keep the previous folder (e.g., `public.bak`). To update, replace the files and hard-refresh (files are served with `no-cache`, so users get changes immediately). To roll back, restore the old folder.

## 7. Troubleshooting
| Symptom | Likely cause | Fix |
|---|---|---|
| Blank page | JavaScript served with the wrong type, or blocked | `curl -sI .../js/app.js` must show a JavaScript content-type; check the CSP header was not altered |
| Page works but headers missing (Apache) | `.htaccess` ignored | Set `AllowOverride All`; enable `mod_headers` |
| 403 on everything | Wrong file permissions or `Require` rules | Web server user must be able to read `public/` |
| "Browser not supported" message | Very old browser | Use a current Chrome, Edge, Firefox or Safari |
| Security scanner complains about `style-src 'unsafe-inline'` | Small inline styles are used for chart bars | Accepted risk for the prototype; no inline scripts are allowed |

## 8. Supported browsers
Current Chrome and Edge (tested); current Firefox and Safari are expected to work but have not been tested. Internet Explorer is not supported.

## 9. What has and has not been tested
| Platform | Status |
|---|---|
| **Nginx 1.24** (packaged `jeted.conf`, HTTPS, HTTP→HTTPS redirect) | ✅ Tested: the full 51-check browser suite passed against the unzipped package (security headers, MIME types, `.htaccess`/`web.config` not downloadable, 404 page, no directory listing, no external requests) |
| **Apache 2.4** (packaged vhost + `.htaccess`, HTTPS, redirect) | ✅ Tested: same 51 checks passed |
| Hosting under a sub-folder (e.g. `/jeted/`) | ✅ Tested: loads, signs in, no failed requests |
| **IIS** (`web.config`) | ⚠️ **Not tested** — no Windows server was available. The file is well-formed XML and uses only built-in IIS features, but please run the step-4 checks and report any difference |
| cPanel / shared hosting | ⚠️ Not tested (uses the same `.htaccess` as Apache) |
| Browsers | Chromium tested. Firefox/Safari not tested |
Tests used a self-signed certificate on a test machine; the real certificate and DNS were not available to the tester.

## 10. Support contact
Editorial office email: **JETED@uok.ac.rw**. The University still needs to add a named technical contact (name, phone) for DIT before hand-over.
