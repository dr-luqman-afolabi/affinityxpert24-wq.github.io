/* End-to-end test of the Next.js app against the REAL API and PostgreSQL (no mocks).
 *
 *   WEB=http://127.0.0.1:3100 SEED=/tmp/web-seed.json node e2e/e2e.js
 *
 * SEED is written by backend/tools/live_smoke.py (JETED_SMOKE_EXPORT): it has a published article and accounts with known
 * passwords, one of them (the Editor-in-Chief) with two-step verification. See e2e/run-local.sh for the whole sequence. */
const { chromium } = require("playwright");
const crypto = require("crypto");
const fs = require("fs");

const WEB = process.env.WEB || "http://127.0.0.1:3100";
const seed = JSON.parse(fs.readFileSync(process.env.SEED || "/tmp/web-seed.json", "utf8"));

function totp(secretB32) {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  let bits = "";
  for (const ch of secretB32.replace(/=+$/, "").toUpperCase()) bits += alphabet.indexOf(ch).toString(2).padStart(5, "0");
  const key = Buffer.from(bits.match(/.{8}/g).map((b) => parseInt(b, 2)));
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30000)));
  const h = crypto.createHmac("sha1", key).update(counter).digest();
  const o = h[19] & 15;
  return String(((h.readUInt32BE(o) & 0x7fffffff) % 1000000)).padStart(6, "0");
}

let pass = 0, fail = 0;
async function check(name, fn) {
  try { await fn(); console.log("  ✓", name); pass++; }
  catch (e) { console.log("  ✗", name, "\n     ", String(e.message || e).split("\n")[0]); fail++; }
}
const ok = (c, m) => { if (!c) throw new Error(m || "assertion failed"); };

(async () => {
  const browser = await chromium.launch();
  const consoleProblems = [], foreign = new Set();
  const origin = new URL(WEB).origin;
  const newPage = async () => {
    const ctx = await browser.newContext();
    const page = await ctx.newPage();
    // The browser logs every 4xx as a console error. The ones from /api/v1 are the deliberate negative checks below (anonymous
    // portal, wrong password/code, missing manuscript); a 4xx anywhere else, or any other console error, fails the run.
    page.on("console", (m) => {
      if (m.type() !== "error") return;
      const url = m.location().url || "";
      if (/status of 4\d\d/.test(m.text()) && url.includes("/api/v1/")) return;
      consoleProblems.push(m.text() + " @ " + url);
    });
    page.on("pageerror", (e) => consoleProblems.push(String(e)));
    page.on("request", (r) => { const u = new URL(r.url()); if (u.origin !== origin && !r.url().startsWith("data:")) foreign.add(u.origin); });
    return { ctx, page };
  };

  console.log("Public pages (server-rendered, no JavaScript needed)");
  const art = seed.article_id;
  let html = "";
  await check("article page HTML carries the Google Scholar tags", async () => {
    const r = await fetch(`${WEB}/articles/${art}`);
    html = await r.text();
    ok(r.status === 200, "status " + r.status);
    for (const t of ["citation_title", "citation_author", "citation_publication_date", "citation_doi", "citation_pdf_url", "citation_journal_title"])
      ok(new RegExp(`<meta name="${t}" content="[^"]+"`).test(html), "missing " + t);
    ok(/name="citation_doi" content="10\.99999\/jeted\.1\.1\.1"/.test(html), "wrong DOI");
  });
  await check("the abstract and title are in the HTML itself", async () => {
    ok(html.includes("Digital adoption among small enterprises in Rwanda"), "title");
    ok(html.includes("We study how small enterprises adopt digital payment tools"), "abstract");
  });
  await check("home page lists the article; list page searches", async () => {
    ok((await (await fetch(WEB + "/")).text()).includes("Digital adoption among small enterprises"), "home");
    ok((await (await fetch(WEB + "/articles?q=payment")).text()).includes("Digital adoption"), "search hit");
    const none = await (await fetch(WEB + "/articles?q=zzzzqqq")).text();
    ok(!none.includes("Digital adoption") && none.includes("No articles found"), "search miss");
  });
  await check("unknown, malformed and hostile article ids give 404, not a crash", async () => {
    for (const id of ["00000000-0000-0000-0000-000000000000", "not-a-uuid", "..%2F..%2Fetc"]) {
      const r = await fetch(`${WEB}/articles/${id}`);
      ok(r.status === 404, id + " -> " + r.status);
    }
  });
  await check("citation exports and the PDF are served through the same origin", async () => {
    const b = await fetch(`${WEB}/api/v1/public/articles/${art}/cite/bibtex`);
    ok(b.status === 200 && (await b.text()).includes("@article"), "bibtex");
    const p = await fetch(`${WEB}/api/v1/public/articles/${art}/galley/pdf`);
    ok(p.status === 200 && (p.headers.get("content-type") || "").includes("pdf"), "pdf");
  });
  await check("security headers on app pages", async () => {
    const r = await fetch(WEB + "/");
    ok(r.headers.get("x-frame-options") === "DENY" && r.headers.get("x-content-type-options") === "nosniff", "headers");
    ok(!r.headers.get("x-powered-by"), "x-powered-by leaks");
  });
  await check("editorial endpoints stay closed to the public through the proxy", async () => {
    ok((await fetch(`${WEB}/api/v1/manuscripts`)).status === 401, "list");
    ok((await fetch(`${WEB}/api/v1/admin/doi-deposits`)).status === 401, "deposits");
  });

  console.log("Browser: article page");
  {
    const { ctx, page } = await newPage();
    await check("article page renders title, DOI link, download buttons, skip link and one h1", async () => {
      await page.goto(`${WEB}/articles/${art}`);
      ok((await page.locator("h1").count()) === 1, "h1 count");
      ok(await page.getByRole("link", { name: "Download PDF" }).isVisible(), "pdf link");
      ok(await page.getByRole("link", { name: "10.99999/jeted.1.1.1" }).isVisible(), "doi link");
      ok((await page.getAttribute("html", "lang")) === "en", "lang");
      ok(await page.locator("a.skip").count() === 1, "skip link");
    });
    await ctx.close();
  }

  console.log("Sign-in");
  {
    const { ctx, page } = await newPage();
    await check("the portal asks an anonymous visitor to sign in", async () => {
      await page.goto(WEB + "/portal");
      await page.getByText("Please").waitFor();
      ok(await page.locator("main").getByRole("link", { name: "sign in" }).isVisible(), "link");
    });
    await check("a wrong password shows an error and does not reveal which part was wrong", async () => {
      await page.goto(WEB + "/login");
      await page.getByLabel("Email address").fill(seed.author);
      await page.getByLabel("Password").fill("not-the-password-123");
      await page.getByRole("button", { name: "Sign in" }).click();
      const t = await page.locator("main [role=alert]").innerText();
      ok(/incorrect/i.test(t) && !/unknown|no such/i.test(t), t);
    });
    await check("the author signs in and sees their manuscript with a tracker", async () => {
      await page.getByLabel("Password").fill(seed.password);
      await page.getByRole("button", { name: "Sign in" }).click();
      await page.waitForURL("**/portal");
      await page.getByText("Manuscripts").first().waitFor();
      const card = page.locator(".card").first();
      ok(/JETED-\d{4}-\d{5}/.test(await card.innerText()), "tracking number");
      await card.getByRole("link").click();
      await page.getByRole("list", { name: "Progress" }).waitFor();
      ok((await page.locator("ol.steps li.done").count()) === 7, "a published manuscript has all 7 steps done");
    });
    await check("the session cookie is HttpOnly (page scripts cannot read it)", async () => {
      ok(!(await page.evaluate(() => document.cookie)).includes("jeted_session"), "readable cookie");
      const c = (await ctx.cookies()).find((x) => x.name === "jeted_session");
      ok(c && c.httpOnly, "not HttpOnly");
    });
    await check("another manuscript id gives a clean 'no such manuscript'", async () => {
      await page.goto(`${WEB}/portal/manuscripts/00000000-0000-0000-0000-000000000000`);
      await page.locator("main [role=alert]").waitFor();
      ok(/no such manuscript/i.test(await page.locator("main [role=alert]").innerText()), "message");
    });
    await check("signing out ends the session", async () => {
      await page.goto(WEB + "/portal");
      await page.getByRole("button", { name: "Sign out" }).click();
      await page.waitForURL(WEB + "/");
      const me = await page.evaluate(async () => (await fetch("/api/v1/me")).status);
      ok(me === 401, "me " + me);
    });
    await ctx.close();
  }
  {
    const { ctx, page } = await newPage();
    await check("the Editor-in-Chief signs in with a one-time code and sees the journal's manuscripts", async () => {
      await page.goto(WEB + "/login");
      await page.getByLabel("Email address").fill(seed.eic);
      await page.getByLabel("Password").fill(seed.password);
      await page.getByRole("button", { name: "Sign in" }).click();
      await page.getByLabel("Code").waitFor();
      // A one-time code cannot be used twice, and the setup run used the current one: wait for the next 30-second step if refused.
      for (let attempt = 0; attempt < 2; attempt++) {
        await page.getByLabel("Code").fill(totp(seed.eic_mfa_secret));
        await page.getByRole("button", { name: "Verify" }).click();
        try { await page.waitForURL("**/portal", { timeout: 5000 }); break; }
        catch { if (attempt) throw new Error("code refused twice"); await new Promise((r) => setTimeout(r, 31000 - (Date.now() % 30000))); }
      }
      await page.getByText("roles:").waitFor();
      ok(/eic/.test(await page.getByText("roles:").innerText()), "role shown");
      await page.locator(".card").first().waitFor();
    });
    await check("a wrong one-time code is refused", async () => {
      const p2 = await newPage();
      await p2.page.goto(WEB + "/login");
      await p2.page.getByLabel("Email address").fill(seed.eic);
      await p2.page.getByLabel("Password").fill(seed.password);
      await p2.page.getByRole("button", { name: "Sign in" }).click();
      await p2.page.getByLabel("Code").fill("000000");
      await p2.page.getByRole("button", { name: "Verify" }).click();
      await p2.page.locator("main [role=alert]").waitFor();
      await p2.ctx.close();
    });
    await ctx.close();
  }

  console.log("Whole run");
  await check("no console or page errors", async () => ok(consoleProblems.length === 0, consoleProblems.slice(0, 3).join(" | ")));
  await check("no requests to other hosts (no CDN, fonts or analytics)", async () => ok(foreign.size === 0, [...foreign].join(", ")));

  await browser.close();
  console.log(`\n${pass} passed, ${fail} failed`);
  process.exit(fail ? 1 : 0);
})();
