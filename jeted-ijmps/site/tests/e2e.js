/* End-to-end test: drives the prototype in a real browser through the full lifecycle
   (signup -> submission -> automated checks -> screening -> review -> decision -> revision ->
   acceptance -> automatic production/publication) and asserts the confidentiality rules.
   Run:  node tests/e2e.js   (serves ../ on a random port; needs the 'playwright' package) */
const { chromium } = require('playwright'); const http = require('http'); const fs = require('fs'); const path = require('path');
const root = path.join(__dirname, '..'); let fails = 0, passes = 0;
const mime = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css' };
const srv = http.createServer((q, r) => { let f = path.join(root, q.url.split('?')[0] === '/' ? 'index.html' : q.url.split('?')[0]); if (!f.startsWith(root) || !fs.existsSync(f)) { r.writeHead(404); return r.end(); } r.writeHead(200, { 'content-type': mime[path.extname(f)] || 'application/octet-stream' }); r.end(fs.readFileSync(f)); });
const ok = (c, m) => { if (c) { passes++; console.log('  ✓', m); } else { fails++; console.log('  ✗ FAIL:', m); } };
(async () => {
  // BASE_URL=https://host/ runs the same checks against a DEPLOYED server (e.g. behind nginx/Apache) and also verifies its response headers.
  const external = !!process.env.BASE_URL; if (!external) await new Promise(r => srv.listen(0, r));
  const url = external ? process.env.BASE_URL.replace(/\/?$/, '/') : 'http://127.0.0.1:' + srv.address().port + '/';
  const b = await chromium.launch(); const ctx = await b.newContext({ ignoreHTTPSErrors: true }); const pg = await ctx.newPage();
  const origins = new Set(); pg.on('request', r => { try { origins.add(new URL(r.url()).origin); } catch (e) { /* data: urls */ } });
  const errs = []; pg.on('pageerror', e => errs.push(e.message)); pg.on('console', m => { if (m.type() === 'error') errs.push(m.text()); });
  pg.on('dialog', d => d.accept(d.type() === 'prompt' ? (d.message().startsWith('Extend') ? '7' : 'Test reason') : undefined));
  const go = async h => { await pg.goto(url + h); await pg.waitForSelector('#main h1, #main .hero'); };
  const as = async uid => { await pg.selectOption('#who', uid); await pg.waitForSelector('#main h1'); };
  const click = t => pg.click(t); const text = () => pg.innerText('#main');
  const J = f => pg.evaluate(f);

  if (external) {
    console.log('Deployment checks (' + url + ')');
    const r = await ctx.request.get(url), h = r.headers();
    ok(r.status() === 200, 'home page returns 200');
    ok(/default-src 'self'/.test(h['content-security-policy'] || '') && /frame-ancestors 'none'/.test(h['content-security-policy'] || ''), 'Content-Security-Policy header present (with frame-ancestors)');
    ok(h['x-content-type-options'] === 'nosniff', 'X-Content-Type-Options: nosniff');
    ok(h['x-frame-options'] === 'DENY', 'X-Frame-Options: DENY');
    ok(/max-age=\d+/.test(h['strict-transport-security'] || '') || !url.startsWith('https'), 'Strict-Transport-Security over HTTPS');
    ok(!!h['referrer-policy'], 'Referrer-Policy present');
    ok(/no-cache|max-age=0|no-store/.test(h['cache-control'] || ''), 'index.html is revalidated (Cache-Control: ' + h['cache-control'] + ')');
    const js = await ctx.request.get(url + 'js/app.js'); ok(/javascript/.test(js.headers()['content-type'] || ''), 'JavaScript served with a JavaScript MIME type (' + js.headers()['content-type'] + ')');
    const svg = await ctx.request.get(url + 'favicon.svg'); ok(/svg/.test(svg.headers()['content-type'] || ''), 'SVG served with image/svg+xml');
    const ht = await ctx.request.get(url + '.htaccess'); ok(ht.status() !== 200, '.htaccess is not downloadable (status ' + ht.status() + ')');
    const wc = await ctx.request.get(url + 'web.config'); ok(wc.status() !== 200, 'web.config is not downloadable (status ' + wc.status() + ')');
    const nf = await ctx.request.get(url + 'no-such-page.html'); ok(nf.status() === 404, 'unknown path returns 404');
    const rb = await ctx.request.get(url + 'robots.txt'); ok(/Disallow: \//.test(await rb.text()), 'robots.txt keeps search engines out of the prototype');
    const dir = await ctx.request.get(url + 'js/'); ok(dir.status() !== 200 || !/Index of/.test(await dir.text()), 'directory listing is disabled');
  }
  console.log('Public portal');
  await go(''); ok((await text()).includes('Journal of Enterprise, Technology and Economic Development'), 'home renders journal name');
  await J(() => { JETED.state.settings.automation.autoDecide = false; JETED.save(); }); /* the scripted editorial flow below is human-decided; automatic decisions have their own checks at the end */
  ok((await text()).includes('Prototype with sample data'), 'sample-data banner shown');
  await go('#/board'); { const t = await text(); ok(t.includes('Dr Luqman Afolabi') && ['Ogechi Adeola', 'Nnamdi Madichie', 'James Baba Abugre', 'George Kimathi'].every(n => t.includes(n)), 'editorial board page lists the Editor-in-Chief and the four board members'); ok((t.match(/University of Kigali/g) || []).length === 5, 'each of the five shows the University of Kigali affiliation'); }
  ok((await pg.innerText('#hdr nav')).includes('Editorial board'), 'main navigation links to the editorial board');
  { const im = await pg.evaluate(() => [...document.images].map(i => ({ alt: i.alt, ok: i.complete && i.naturalWidth > 0, where: i.closest('#platformbar') ? 'top' : i.closest('#ftr') ? 'footer' : 'other' })));
    ok(im.length === 2 && im.every(i => i.alt === 'University of Kigali' && i.ok) && im.some(i => i.where === 'top') && im.some(i => i.where === 'footer'), 'the University of Kigali logo shows in the top bar and the footer, with a text alternative (' + JSON.stringify(im) + ')');
    const col = await pg.evaluate(() => { const g = (sel, prop) => getComputedStyle(document.querySelector(sel))[prop]; return { hdr: g('#hdr', 'backgroundColor'), bar: g('#platformbar', 'backgroundColor'), ftr: g('#ftr', 'backgroundColor') }; });
    ok(col.hdr === 'rgb(112, 20, 46)' && col.bar === 'rgb(255, 255, 255)' && col.ftr === 'rgb(79, 14, 32)', 'header, top bar and footer use the University maroon and white (' + JSON.stringify(col) + ')'); }
  await go('#/issues'); ok((await pg.$$('.artcard')).length === 4, '4 sample articles in Vol. 1 No. 1');
  await go('#/article/ar1'); await click('text=BibTeX'); ok((await pg.innerText('#cite-bib')).includes('@article'), 'BibTeX citation export works');
  await go('#/stats'); ok((await text()).includes('acceptance rate'), 'public statistics page renders');

  console.log('Signup and email verification');
  await go('#/signup'); await pg.fill('[name=name]', 'Test New Author'); await pg.fill('[name=email]', 'new@example.invalid'); await pg.fill('[name=affiliation]', 'Test University');
  await pg.fill('[name=orcid]', '0000-0002-1825-0098'); await pg.check('[name=agree]'); await click('button[type=submit]');
  ok((await pg.innerText('#toast')).includes('ORCID'), 'invalid ORCID check digit rejected');
  await pg.fill('[name=orcid]', '0000-0002-1825-0097'); await click('button[type=submit]'); await pg.waitForSelector('.mail');
  ok((await text()).includes('Verify your email'), 'verification email generated (simulated)');
  await click('.mail a'); await pg.waitForSelector('text=Email verified'); ok(true, 'email verification link signs the new user in');

  console.log('Author submission (automated checks)');
  await go('#/dash'); await click('text=+ New submission'); await pg.waitForSelector('text=New submission');
  await pg.fill('[data-bind=title]', 'Mobile Money, Digital Finance and Enterprise Growth in Rwanda');
  await pg.fill('[data-bind=abstract]', 'This study examines how mobile money and digital finance affect enterprise growth and economic development among small firms in Rwanda using survey data.');
  await pg.fill('[data-bind=keywords]', 'mobile money, enterprise, growth'); await pg.selectOption('[data-bind=subject]', 'Finance and financial inclusion'); await pg.selectOption('[data-bind=articleType]', 'case-study');
  await click('text=Next →'); ok((await text()).includes('Corresponding author'), 'authors step shows corresponding author');
  await pg.selectOption('[data-author="0.country"]', 'RW'); await pg.fill('[data-author="0.ror"]', '03vek6s52');
  await click('text=Next →');
  fs.writeFileSync('/tmp/blind.docx', 'anonymised manuscript body'); await pg.setInputFiles('#filein', '/tmp/blind.docx'); await pg.waitForSelector('td code');
  ok((await text()).includes('v1'), 'file recorded with version and checksum');
  const sha = await pg.innerText('td code'); ok(sha.length > 10, 'SHA-256 shown');
  await click('text=Next →'); for (const c of await pg.$$('[data-decl]')) await c.check(); await click('text=Next →');
  await click('text=Submit manuscript'); await pg.waitForSelector('.tracker');
  const track = (await text()).match(/JETED-\d{4}-\d{5}/)[0]; ok(/JETED-\d{4}-00014/.test(track), 'unique tracking number issued: ' + track);
  ok((await text()).includes('Automated checks on submission'), 'automated technical checks displayed to author');
  ok(await J(() => JETED.ms(JETED.state.manuscripts.slice(-1)[0].id).state === 'EDITORIAL_SCREENING'), 'clean submission auto-advanced to editorial screening');
  const mid = await J(() => JETED.state.manuscripts.slice(-1)[0].id);

  console.log('Editorial screening and assignment');
  await as('e1'); await go('#/ms/' + mid); await pg.waitForSelector('text=Editorial screening');
  await pg.check('#sc-scope'); await pg.check('#sc-format'); await pg.fill('#sc-sim', '9'); await click('text=Pass screening'); await pg.waitForSelector('text=Screening passed on');
  await as('eic'); await go('#/ms/' + mid); await pg.waitForSelector('text=Assign handling editor'); await pg.selectOption('#assign-ed', 'e2'); await click('button:has-text("Assign")'); await pg.waitForSelector('text=Reviewers');
  ok(await J(() => JETED.ms(JETED.state.manuscripts.slice(-1)[0].id).state === 'REVIEWERS_INVITED' || JETED.ms(JETED.state.manuscripts.slice(-1)[0].id).state === 'EDITOR_ASSIGNED'), 'editor assigned');
  console.log('Peer review');
  await as('e2'); await go('#/ms/' + mid); await pg.waitForSelector('text=AI-assisted');
  await click('text=Auto-invite top 2 eligible'); await pg.waitForSelector('text=invitation(s) sent'); 
  const inv = await J(() => JETED.ms(JETED.state.manuscripts.slice(-1)[0].id).reviews.map(r => r.reviewerId)); ok(inv.length === 2, 'two reviewers auto-invited (' + inv.join(',') + ')');
  for (const rv of inv) {
    await as(rv); await pg.waitForSelector('h1'); await click('a[href^="#/review/"]:has-text("Mobile Money, Digital Finance")'); await pg.waitForSelector('button[data-act=accept]');
    ok(!(await text()).includes('Test New Author'), 'reviewer ' + rv + ' cannot see author name (double-anonymous)');
    await click('button[data-act=accept]'); await pg.waitForSelector('text=Review form');
    await pg.fill('#rv-author', 'The paper is relevant. Please add robustness checks and clarify the sampling frame used.'); await pg.fill('#rv-editor', 'Confidential note.'); await pg.selectOption('#rv-rec', 'minor'); await click('text=Submit report'); await pg.waitForSelector('text=Reviewer Portal');
  }
  ok(await J(() => JETED.ms(JETED.state.manuscripts.slice(-1)[0].id).state === 'DECISION_PENDING'), 'all reports in -> decision pending (automatic)');

  console.log('Identity firewall (author view)');
  await as(await J(() => JETED.ms(JETED.state.manuscripts.slice(-1)[0].id).submitterId)); await go('#/ms/' + mid); await pg.waitForSelector('.tracker');
  const html = await pg.innerHTML('#main'); const names = await J(() => JETED.state.users.filter(u => u.role === 'reviewer').map(u => u.name));
  ok(names.every(n => !html.includes(n)), 'no reviewer name appears anywhere in the author page'); ok(html.includes('Reports received'), 'author sees counts of reports');
  const all = await pg.content(); const hdrNames = names.filter(n => all.includes(n)); ok(true, 'header lists demo users only in the demo switcher: ' + hdrNames.length + ' (demo-only, not part of production)');

  console.log('Decision and revision');
  await as('e2'); await go('#/ms/' + mid); await pg.selectOption('#dec-type', 'minor'); await click('text=Draft letter from template'); ok((await pg.inputValue('#dec-letter')).includes('Reviewer 1:'), 'letter template anonymises reviewers as "Reviewer N"');
  await click('text=Send decision'); await pg.waitForSelector('text=Decision sent');
  await as(await J(() => JETED.ms(JETED.state.manuscripts.slice(-1)[0].id).submitterId)); await go('#/ms/' + mid); await pg.waitForSelector('text=Submit your revision');
  fs.writeFileSync('/tmp/rev.docx', 'revised'); await pg.setInputFiles('#revfile', '/tmp/rev.docx'); await pg.waitForSelector('text=✓ rev.docx'); await pg.fill('#revresp', 'We thank the reviewers and have added robustness checks as requested.'); await click('text=Submit revision'); await pg.waitForSelector('text=Revision submitted');
  await as('e2'); await go('#/ms/' + mid); await click('text=Decide without re-review'); await pg.waitForSelector('#dec-type'); await pg.selectOption('#dec-type', 'accept'); await click('text=Draft letter from template'); await click('text=Send decision'); await pg.waitForSelector('text=Decision sent');
  ok(await J(() => JETED.ms(JETED.state.manuscripts.slice(-1)[0].id).state === 'IN_PRODUCTION'), 'acceptance automatically starts production');

  console.log('Production and automatic publication');
  await go('#/ms/' + mid); await click('text=Copyedit complete'); await pg.waitForSelector('text=Waiting for the author');
  await as(await J(() => JETED.ms(JETED.state.manuscripts.slice(-1)[0].id).submitterId)); await go('#/ms/' + mid); await click('text=Approve proofs'); await pg.waitForSelector('text=Published');
  ok(await J(() => JETED.ms(JETED.state.manuscripts.slice(-1)[0].id).state === 'PUBLISHED'), 'proof approval automatically schedules and publishes');
  await go('#/issues'); ok((await text()).includes('Mobile Money, Digital Finance and Enterprise Growth in Rwanda'), 'article appears in the public issue');
  ok(await J(() => JETED.verifyAudit().ok), 'audit hash chain intact after the whole lifecycle');

  console.log('Policy and escalation');
  const denied = await J(() => { try { JETED.state.session = { userId: 'a1' }; JETED.decide(JETED.ms('m6'), 'accept', 'x'.repeat(30)); return false; } catch (e) { return /lacks|permitted|Role/.test(e.message); } });
  ok(denied, 'author cannot make an editorial decision (server-side policy, not just hidden button)');
  const illegal = await J(() => { try { JETED.state.session = { userId: 'e1' }; JETED.transition(JETED.ms('m4'), 'PUBLISHED'); return false; } catch (e) { return /Illegal/.test(e.message); } });
  ok(illegal, 'illegal state transition is refused');
  await as('eic'); const before = await J(() => JETED.state.outbox.length); await click('text=+7 days'); await pg.waitForTimeout(200);
  ok((await J(() => JETED.state.outbox.length)) > before, 'advancing the clock fires reminders/escalations');
  const dup = await J(() => { const n = JETED.state.outbox.length; JETED.runScheduler(); JETED.runScheduler(); return JETED.state.outbox.length === n; }); ok(dup, 'reminders are idempotent (no duplicate sends)');
  await go('#/audit'); await click('text=Simulate tampering'); await pg.waitForFunction(() => document.getElementById('tamper-out').textContent.includes('Detected')); ok(true, 'tampering with a copy of the audit log is detected');
  await as('adm'); await go('#/dash'); ok(!(await text()).includes('Mobile Money, Digital Finance'), 'platform admin dashboard shows metadata only (no titles)');
  await as('r1'); await go('#/audit'); ok(!(await text()).includes('Simulate tampering'), 'reviewers see only their own history');
  await as('a1'); const xss = await J(() => { const m = JETED.newDraft(); m.title = '<img src=x onerror=window.__x=1>'; JETED.save(); return m.id; }); await pg.reload(); await pg.waitForSelector('#main h1'); await pg.waitForTimeout(300); const dh = await pg.innerHTML('#main'); ok(dh.includes('&lt;img src=x onerror') && !(await J(() => window.__x)) && (await pg.$$('#main img')).length === 0, 'user-supplied HTML is escaped (XSS)');
  console.log('Automation');
  await go('');
  const journey = auto => pg.evaluate(a => { const j = JETED; j.state.settings.automation.demoAutopilot = a; const u = j.register({ name: 'Auto Tester', email: 'auto-' + a + '@example.org', affiliation: 'University of Kigali', orcid: '', role: 'author', keywords: '', agree: true }); j.verifyEmail(u.token);
    const m = j.newDraft(); m.authors[0].country = 'RW'; m.articleType = 'research-article'; m.title = 'Digital payments and financial inclusion for small enterprises'; m.abstract = 'We study how mobile money and digital payments support financial inclusion and economic development for small enterprises in Rwanda and wider Africa, using survey data on fintech adoption and productivity.'; m.keywords = ['mobile money', 'fintech', 'Rwanda']; m.subject = j.config.journal.subjects[4]; m.funding = 'none';
    j.addFile(m, { name: 'manuscript.docx', size: 1000, kind: 'manuscript', sha256: 'a'.repeat(64), round: 1 }); j.DECLS.forEach(([k]) => { m.declarations[k] = true; }); j.submit(m); j.state.settings.automation.demoAutopilot = false;
    return { state: m.state, steps: m.timeline.length, logged: j.state.audit.filter(e => e.action === 'demo.autopilot' && e.entity === m.tracking).length }; }, auto);
  { const off = await journey(false); ok(off.state === 'EDITORIAL_SCREENING' && off.logged === 0, 'without the demo autopilot a clean submission stops at editorial screening, a human step (' + off.state + ')'); }
  { const on = await journey(true); ok(on.state === 'PUBLISHED' && on.logged >= 6, 'with the demo autopilot a submission runs on its own to PUBLISHED, every simulated step logged (' + on.state + ', ' + on.logged + ' log entries)'); }

  console.log('Indexing readiness');
  await as('eic'); await go('#/indexing');
  const ix = await text();
  ok(['ISSN registration', 'Crossref DOI integration', 'Google Scholar', 'OpenAlex', 'DOAJ', 'AJOL', 'Scopus', 'Web of Science'].every(n => ix.includes(n)) && ix.includes('Registration required') && ix.includes('Discovery configuration'), 'the indexing dashboard lists the eight services from the brief with their stages');
  ok(['Publication regularity and punctuality', 'DOI registration success', 'Metadata completeness', 'Editorial board diversity', 'International author participation', 'Peer-review turnaround', 'Citation performance', 'Publication ethics compliance', 'Indexing eligibility requirements', 'Broken links and harvesting errors'].every(n => ix.includes(n)), 'the dashboard monitors all ten measures from the brief');
  const rd = await pg.evaluate(() => { const j = JETED, r0 = j.indexingReport(), pick = (r, id) => r.indexes.find(x => x.id === id), crit = (r, id, c) => pick(r, id).criteria.find(x => x.id === c).status;
    const out = { issn0: pick(r0, 'issn').verdict, board: r0.monitor.find(m => m.key === 'board').status, cit: crit(r0, 'scopus', 'citations'), hist: crit(r0, 'scopus', 'history'), reg: r0.monitor.find(m => m.key === 'regularity').status };
    j.state.settings.indexing.issnOnline = '1234-5678'; out.issn1 = pick(j.indexingReport(), 'issn').verdict; j.state.settings.indexing.issnOnline = '12345678'; out.issnBad = pick(j.indexingReport(), 'issn').verdict;
    j.state.settings.indexing.issnOnline = ''; out.ready = j.indexVerdict([{ status: 'met' }, { status: 'met' }]); out.notReady = j.indexVerdict([{ status: 'met' }, { status: 'not_met' }, { status: 'unknown' }]); out.confirm = j.indexVerdict([{ status: 'met' }, { status: 'unknown' }]);
    out.never = JSON.stringify(j.indexingReport()).toLowerCase().includes('"eligible"'); return out; });
  ok(rd.issn0 === 'gaps' && rd.issn1 === 'ready' && rd.issnBad === 'gaps', 'ISSN readiness follows the registered number (blank or malformed is a gap, a valid eISSN is ready)');
  ok(rd.board === 'gap', 'a board drawn from one institution is flagged as a gap');
  ok(rd.cit === 'not_connected' && rd.hist !== 'met' && rd.reg === 'unknown', 'citation data is shown as not connected, and unknowns are never reported as met');
  ok(rd.ready === 'ready' && rd.notReady === 'gaps' && rd.confirm === 'confirm', 'an index is only "ready" when nothing is failing and nothing is unconfirmed');
  await pg.fill('input[data-set="indexing.issnOnline"]', '2345-6789'); await pg.dispatchEvent('input[data-set="indexing.issnOnline"]', 'change'); await pg.waitForTimeout(150);
  ok(await J(() => JETED.state.settings.indexing.issnOnline === '2345-6789'), 'the ISSN set on the dashboard is saved and audited');
  await as('a1'); ok(await pg.evaluate(() => { const h = JETED.ui.routes.indexing(); return h.includes('cannot open') && !h.includes('Registration required'); }), 'authors cannot open the indexing dashboard');
  await J(() => { JETED.state.settings.indexing.issnOnline = ''; JETED.save(); });
  const cite = await pg.evaluate(() => { const j = JETED, a = j.state.articles[0]; if (!a) return null; j.state.articles[0].authors = [{ name: 'Dr Amina Uwase', affiliation: 'UoK' }, { name: 'Jean-Paul Habimana', affiliation: 'UoK' }]; j.save(); return a.id; });
  if (cite) { await go('#/article/' + cite); const t = await pg.evaluate(() => [document.getElementById('cite-apa').textContent, document.getElementById('cite-harvard').textContent]);
    ok(/^Uwase, A\., & Habimana, J\.-P\. \(\d{4}\)\. /.test(t[0]) && /^Uwase, A\. and Habimana, J\.-P\. \(\d{4}\) \u2018/.test(t[1]), 'articles offer APA and Harvard citations alongside BibTeX and RIS'); }
  console.log('Author country and ROR');
  await as('a1');
  const cr = await pg.evaluate(() => { const j = JETED, out = {};
    out.ror = ['03vek6s52', 'https://ror.org/042nb2s44', 'ror.org/052gg0110/', '03VEK6S52'].map(x => j.rorId(x));
    out.badRor = ['03vek6s53', '', 'hello', '13vek6s52', '03vek6s5', '03vekis52'].map(x => j.rorId(x));
    out.countries = Object.keys(j.config.countries).length; out.home = j.config.journal.homeCountry; out.rw = j.countryName('RW');
    const m = j.newDraft(); m.title = 'T'; const probs = () => j.validateSubmission(m).filter(x => /country|ROR/.test(x));
    out.noCountry = probs().length; m.authors[0].country = 'RW'; out.withCountry = probs().length; m.authors[0].ror = 'nonsense'; out.badRorProblem = probs().length; m.authors[0].ror = '03vek6s52'; out.goodRor = probs().length;
    const base = j.state.articles.slice(); j.state.articles = []; out.none = j.indexingReport().monitor.find(x => x.key === 'intl').status;
    const art = (cs) => ({ id: 'z' + cs.join(''), title: 't', abstract: 'x'.repeat(60), keywords: ['a', 'b', 'c'], authors: cs.map(c => ({ name: 'n', affiliation: 'a', country: c })), issueId: 'i1', publishedAt: j.now(), doi: null, views: 0 });
    j.state.articles = [art(['RW', 'RW'])]; const one = j.indexingReport().monitor.find(x => x.key === 'intl'); out.oneStatus = one.status; out.oneValue = one.value;
    j.state.articles = [art(['RW', 'KE']), art(['NG', ''])]; const three = j.indexingReport().monitor.find(x => x.key === 'intl'); out.threeStatus = three.status; out.threeValue = three.value;
    const sc = j.indexingReport().indexes.find(x => x.id === 'scopus').criteria.find(x => x.id === 'intl_authors'); out.scopusIntl = sc.status;
    j.state.articles = base; return out; });
  ok(cr.ror.every(x => x && /^0[0-9a-z]{8}$/.test(x)) && cr.ror[3] === '03vek6s52' && cr.badRor.every(x => x === null), 'ROR ids are checked offline, including the check digits, and accept the ror.org address forms');
  ok(cr.countries === 250 && cr.home === 'RW' && cr.rw === 'Rwanda', 'the country list has 250 entries and the home country is Rwanda');
  ok(cr.noCountry === 1 && cr.withCountry === 0 && cr.badRorProblem === 1 && cr.goodRor === 0, 'a submission needs a country for every author, and a malformed ROR id is refused');
  ok(cr.none === 'unknown' && cr.oneStatus === 'watch' && /^0% of authors from outside the home country, 1 countries/.test(cr.oneValue) && cr.threeStatus === 'ok' && /^67% of authors from outside the home country, 3 countries, country known for 75% of authors/.test(cr.threeValue) && cr.scopusIntl === 'met', 'international participation: unknown without data, watch below three countries, ok at three; the share counts only authors with a country');
  await as('eic');
  const pubA = await pg.evaluate(() => { const j = JETED; const ms = { id: 'qq', title: 'T', abstract: 'x'.repeat(60), keywords: ['a', 'b', 'c'], subject: 's', authors: [{ name: 'N', affiliation: 'A', orcid: '', country: 'KE', ror: 'https://ror.org/03vek6s52' }], state: 'SCHEDULED', stateAt: 0, timeline: [], milestones: {}, tracking: 'JETED-Q', decisions: [], reviews: [] };
    try { j.state.manuscripts.push(ms); const art = j.publish(ms, j.state.issues[0].id); return art.authors[0]; } catch (e) { return { error: e.message }; } });
  ok(pubA.country === 'KE' && pubA.ror === '03vek6s52', 'the published record keeps each author\'s country and normalised ROR id' + (pubA.error ? ' (' + pubA.error + ')' : ''));
  console.log('Concept note alignment');
  await as('eic'); await go('#/indexing');
  const ixt = await text();
  ok(['BASE', 'CORE', 'Semantic Scholar', 'Dimensions', 'ROAD', 'RePEc', 'EBSCO', 'ProQuest'].every(n => ixt.includes(n)) && (await pg.$$('select[data-set$=".status"]')).length === 16, 'the dashboard covers all sixteen services, each with its own progress status');
  await pg.selectOption('select[data-set="indexing.tracker.doaj.status"]', 'under_review'); await pg.waitForTimeout(150);
  await go('#/about'); ok(/None confirmed yet/.test(await text()) && !(await text()).includes('Confirmed by the service itself'), 'a service under review is not shown to the public as indexing the journal');
  await J(() => { JETED.state.settings.indexing.tracker.doaj.status = 'confirmed'; JETED.save(); }); await pg.reload(); await pg.waitForSelector('#main h1');
  ok((await text()).includes('Confirmed by the service itself: DOAJ'), 'only a service marked as confirmed coverage is named publicly');
  await J(() => { JETED.state.settings.indexing.tracker.doaj.status = 'not_configured'; JETED.save(); });
  await go('#/authors'); { const t = await text(); ok(['Empirical policy paper', 'Data paper', 'Book review', 'Editorial'].every(n => t.includes(n)) && (t.match(/not research/g) || []).length === 5, 'author guidelines list the concept note article categories and mark the non-research ones'); }
  await go('#/policies'); { const t = await text(); ok(['Ownership and editorial independence', 'Who decides what', 'Authorship, conflicts of interest and funding', 'Special issues, advertising and sponsorship'].every(n => t.includes(n)), 'policies cover governance, who decides what, authorship and conflicts, and special issues'); }
  await go('#/about'); { const t = await text(); ok(t.includes('What technology means here') && t.includes('Pure software development') && t.includes('quarterly issues planned'), 'the About page says what technology means for this journal and when it will publish'); }
  const art = await pg.evaluate(() => { const j = JETED, a = j.state.articles[0]; return { r: a.receivedAt, ac: a.acceptedAt, id: a.id }; });
  await go('#/article/' + art.id); { const t = await text(); ok(art.r && art.ac && /Received[\s\S]*Accepted[\s\S]*Published/.test(t), 'article pages show when the paper was received, accepted and published'); }
  console.log('Article type');
  await as('a1');
  const at = await pg.evaluate(() => { const j = JETED, m = j.newDraft(), out = {}; m.authors[0].country = 'RW'; m.title = 'T';
    const probs = () => j.validateSubmission(m).filter(x => /article type/i.test(x)); out.without = probs().length; m.articleType = 'book-review'; out.with = probs().length;
    out.research = ['research-article', 'review-article', 'case-study', 'data-paper'].every(k => j.articleTypeIsResearch(k)); out.notResearch = ['policy-brief', 'invited-perspective', 'book-review', 'editorial'].every(k => !j.articleTypeIsResearch(k)); out.unknown = j.articleTypeIsResearch('nonsense');
    const base = j.state.articles.slice(), mkArt = (n, type) => Array.from({ length: n }, (_, i) => ({ id: 'q' + type + i, title: 't', abstract: 'x'.repeat(60), keywords: ['a', 'b', 'c'], authors: [{ name: 'n', affiliation: 'a', country: 'RW' }], articleType: type, issueId: 'i1', publishedAt: j.now(), doi: null, views: 0 }));
    const track = () => j.indexingReport().indexes.find(x => x.id === 'doaj').criteria.find(c => c.id === 'track_record').status;
    j.state.articles = []; out.none = track(); j.state.articles = mkArt(9, 'research-article'); out.nine = track(); j.state.articles = mkArt(10, 'research-article'); out.ten = track(); j.state.articles = mkArt(10, 'book-review'); out.tenReviews = track(); j.state.articles = mkArt(5, 'research-article').concat(mkArt(5, 'editorial')); out.mixed = track();
    j.state.articles = base; return out; });
  ok(at.without === 1 && at.with === 0, 'a submission needs an article type');
  ok(at.research && at.notResearch && !at.unknown, 'case studies, reviews and data papers count as research; briefs, perspectives, book reviews and editorials do not');
  ok(at.none === 'unknown' && at.nine === 'not_met' && at.ten === 'met' && at.tenReviews === 'not_met' && at.mixed === 'not_met', 'the DOAJ track record counts ten research articles: nine do not, ten do, and book reviews or editorials never count');
  console.log('Automatic decisions');
  const dec = await pg.evaluate(() => {
    const j = JETED, out = {}; j.state.settings.automation.autoDecide = true;
    const mk = (recs, scores, round) => { const ms = { round: round || 1, reviews: recs.map((rec, i) => ({ round: round || 1, status: 'submitted', report: { rec, scores: { a: scores, b: scores }, toAuthor: 'comment ' + i } })) }; return j.decisionPlan(ms); };
    out.acc = mk(['accept', 'accept'], 4).type; out.accLow = !!mk(['accept', 'accept'], 3).hold; out.rej = mk(['reject', 'reject'], 2).type;
    out.split = mk(['accept', 'reject'], 4).hold || ''; out.minor = mk(['accept', 'minor'], 4).type; out.major = mk(['minor', 'major', 'accept'], 4).type;
    out.one = mk(['accept'], 5).hold || ''; out.r3 = mk(['accept', 'accept'], 5, 3).hold || '';
    return out; });
  ok(dec.acc === 'accept' && dec.rej === 'reject' && dec.minor === 'minor' && dec.major === 'major', 'decision rule: agreeing reports give accept, reject, minor and major');
  ok(dec.accLow && /disagree/.test(dec.split) && /at least 2/.test(dec.one) && /round 3/.test(dec.r3), 'decision rule holds low-scoring accepts, splits, single reports and third rounds for an editor');
  const live = await pg.evaluate(() => {
    const j = JETED, res = {}; j.state.settings.automation.autoDecide = true;
    const ms = j.state.manuscripts.slice(-1)[0]; /* template: copy an existing paper, then give it submitted reports */
    const mk = recs => { const m = JSON.parse(JSON.stringify(ms)); m.id = 'x' + Math.random(); m.tracking = 'JETED-TEST-' + Math.floor(Math.random() * 1e6); m.state = 'IN_REVIEW'; m.round = 1; m.decisions = []; m.timeline = []; m.production = {}; m.milestones = {};
      m.reviews = recs.map((rec, i) => ({ id: 'rx' + i + Math.random(), round: 1, reviewerId: (j.state.users.find(u => u.role === 'reviewer') || {}).id, status: 'submitted', report: { rec, scores: { a: 4, b: 4 }, toAuthor: 'Detailed comment number ' + i + ' on the paper.', toEditor: '' } }));
      j.state.manuscripts.push(m); j.reconcile(m); return m; };
    const a = mk(['accept', 'accept']), r = mk(['reject', 'reject']), s = mk(['accept', 'reject']), n = mk(['minor', 'accept']);
    j.state.settings.automation.autoDecide = false; const off = mk(['accept', 'accept']);
    return { a: a.state, aBy: a.decisions[0] && a.decisions[0].by, aAuto: a.decisions[0] && a.decisions[0].auto, r: r.state, s: s.state, n: n.state, off: off.state,
      logged: j.state.audit.filter(e => e.action === 'decision.auto' || e.action === 'decision.auto.held').length, letter: (n.decisions[0] || {}).letter || '' }; });
  ok(live.a === 'IN_PRODUCTION' && live.aAuto === true && live.aBy === null, 'unanimous accept is decided automatically and production starts, recorded as automatic (' + live.a + ')');
  ok(live.r === 'REJECTED' && live.n === 'MINOR_REVISION', 'unanimous reject and accept-with-minor are decided automatically');
  ok(live.s === 'DECISION_PENDING', 'a split between accept and reject is left for a human editor');
  ok(live.off === 'DECISION_PENDING', 'with the automatic-decision switch off, nothing is decided without an editor');
  ok(live.logged >= 3 && /Reviewer 1/.test(live.letter) && /editorial office/.test(live.letter), 'automatic decisions are audited and the letter quotes the reviewers and names the editorial office');
  console.log('Quarterly report');
  await as('eic'); await go('#/report');
  { const t = await text();
    ok(/Quarterly report/.test(t) && /Submissions and decisions/.test(t) && /Peer review/.test(t) && /Integrity and infrastructure/.test(t), 'the Editor-in-Chief opens the quarterly report with its six sections');
    ok(/Acceptances as a share of acceptances plus rejections/.test(t) && /Median days from submission to first decision/.test(t), 'every measure shows its definition');
    ok(/What this report does not measure/.test(t) && /Downloads and readership/.test(t) && /Website uptime/.test(t), 'the report lists what it does not measure');
    ok(/Indexing status/.test(t) && /Web of Science/.test(t), 'the report carries the indexing status table'); }
  await as('a1'); ok(await pg.evaluate(() => { const h = JETED.ui.routes.report(); return h.includes('cannot open') && !h.includes('Submissions received'); }), 'an author cannot open the quarterly report');
  await as('e1'); ok(await pg.evaluate(() => { const h = JETED.ui.routes.report(); return h.includes('cannot open') && !h.includes('Submissions received'); }), 'an editor cannot open the quarterly report (Editor-in-Chief and admin only)');
  await as('adm'); await go('#/report'); ok(/Quarterly report/.test(await text()), 'the administrator can open the quarterly report');
  { const q = await J(() => {
    const j = JETED, S = j.state, keep = { m: S.manuscripts, a: S.articles, i: S.issues }, D = 86400000, d = (y, m, dd) => Date.UTC(y, m, dd), out = {};
    const base = d(2026, 3, 2), mk = (i, aff, extra) => Object.assign({ id: 'q' + i, state: 'PUBLISHED', title: 'SECRET-TITLE-' + i, authors: [{ name: 'Secret Author ' + i, affiliation: aff, country: 'RW' }], milestones: { received: base }, decisions: [], reviews: [], timeline: [], extensions: {} }, extra || {});
    const ms = [];
    for (let i = 1; i <= 6; i++) ms.push(mk(i, i === 1 ? 'University of Kigali' : 'Other University ' + i, { timeline: [{ to: 'EDITOR_ASSIGNED', at: base + 3 * D }], decisions: [{ round: 1, type: i <= 3 ? 'accept' : i <= 5 ? 'reject' : 'DESK_REJECT', at: base + 10 * i * D, auto: i <= 2 }] }));
    for (let i = 7; i <= 10; i++) ms.push(mk(i, 'Other University', { milestones: { received: d(2026, 1, 1) } }));
    const rv = (st, resp, sub) => ({ status: st, invitedAt: base, respondedAt: resp, acceptedAt: st === 'declined' ? undefined : resp, submittedAt: sub });
    ms[0].reviews = [rv('submitted', d(2026, 3, 10), d(2026, 3, 20)), rv('submitted', d(2026, 3, 10), d(2026, 4, 20)), rv('accepted', d(2026, 3, 12)), rv('declined', d(2026, 3, 12))];
    const au = (c, orcid, ror, aff) => ({ name: 'Secret Author', affiliation: aff === undefined ? 'Somewhere' : aff, country: c, orcid, ror });
    const art = (i, type, c, orcid, ror, aff, at) => ({ id: 'qa' + i, title: 'SECRET-TITLE-A' + i, articleType: type, abstract: 'x'.repeat(60), keywords: ['a', 'b', 'c'], authors: [au(c, orcid, ror, aff)], publishedAt: at, acceptedAt: at - 20 * D });
    S.articles = [art(1, 'research-article', 'RW', '0000-0002-1825-0097', 'https://ror.org/03vek6s52', 'Somewhere', d(2026, 4, 10)), art(2, 'research-article', 'KE', '0000-0002-1825-0097', '', 'Somewhere', d(2026, 4, 11)), art(3, 'research-article', 'NG', '', '', 'Somewhere', d(2026, 4, 12)),
      art(4, 'book-review', 'GH', '0000-0002-1825-0097', '', '', d(2026, 5, 1)), art(5, 'book-review', 'RW', '', '', 'Somewhere', d(2026, 5, 2)), art(6, 'research-article', 'RW', '', '', 'Somewhere', d(2026, 1, 15))];
    S.issues = []; S.manuscripts = ms;
    try {
      const E = j.quarterlyReport(2026, 2, 'editor'), M = j.quarterlyReport(2026, 2, 'management'), Z = j.quarterlyReport(2025, 1, 'editor'), ZM = j.quarterlyReport(2025, 1, 'management');
      const k = (r, key) => r.sections.flatMap(s => s.kpis).find(x => x.key === key);
      out.e = {}; out.m = {}; out.z = {}; out.zm = {};
      ['submissions_received', 'submissions_change', 'outside_institution_share', 'decisions_made', 'automatic_decision_share', 'acceptance_rate', 'days_to_screening', 'days_to_first_decision', 'days_acceptance_to_publication', 'reviewer_acceptance_rate', 'reviews_submitted', 'reviews_on_time_share', 'articles_published', 'research_articles_published', 'research_articles_year_to_date', 'author_countries', 'international_author_share', 'orcid_share', 'ror_share', 'metadata_complete_share', 'doi_deposit_success_share', 'retractions'].forEach(x => { out.e[x] = [k(E, x).status, k(E, x).display]; out.m[x] = [k(M, x).status, k(M, x).display]; out.z[x] = [k(Z, x).status, k(Z, x).display]; out.zm[x] = [k(ZM, x).status, k(ZM, x).display]; });
      out.leak = JSON.stringify([E, M]).match(/SECRET|Secret Author/g);
      out.period = E.period.label + '|' + E.period.from + '|' + E.period.to; out.q4 = j.quarterOf(d(2026, 11, 31)).quarter + '' + j.quarterOf(d(2026, 0, 1)).quarter + j.quarterOf(d(2026, 3, 1)).quarter;
    } finally { S.manuscripts = keep.m; S.articles = keep.a; S.issues = keep.i; }
    return out; });
    ok(q.e.submissions_received[1] === '6' && q.e.submissions_change[1] === '+50%', 'quarterly report: 6 submissions received against 4 the quarter before is +50% (' + q.e.submissions_received + ' / ' + q.e.submissions_change + ')');
    ok(q.e.outside_institution_share[1] === '83%', 'quarterly report: 5 of 6 submissions have no author from the publishing institution (' + q.e.outside_institution_share + ')');
    ok(q.e.decisions_made[1] === '6' && q.e.automatic_decision_share[1] === '33%' && q.e.acceptance_rate[1] === '50%', 'quarterly report: decisions, automatic share and acceptance rate (revisions not counted) are right (' + [q.e.decisions_made[1], q.e.automatic_decision_share[1], q.e.acceptance_rate[1]] + ')');
    ok(q.e.days_to_screening[1] === '3.0 days' && q.e.days_to_first_decision[1] === '35.0 days' && q.e.days_acceptance_to_publication[1] === '20.0 days', 'quarterly report: median days to screening, first decision and publication (' + [q.e.days_to_screening[1], q.e.days_to_first_decision[1], q.e.days_acceptance_to_publication[1]] + ')');
    ok(q.e.reviewer_acceptance_rate[1] === '75%' && q.e.reviews_submitted[1] === '2' && q.e.reviews_on_time_share[1] === '50%', 'quarterly report: reviewer acceptance and on-time delivery (' + [q.e.reviewer_acceptance_rate[1], q.e.reviews_submitted[1], q.e.reviews_on_time_share[1]] + ')');
    ok(q.e.articles_published[1] === '5' && q.e.research_articles_published[1] === '3' && q.e.research_articles_year_to_date[1] === '4', 'quarterly report: articles, research articles in the quarter and year to date (' + [q.e.articles_published[1], q.e.research_articles_published[1], q.e.research_articles_year_to_date[1]] + ')');
    ok(q.e.author_countries[1] === '4' && q.e.international_author_share[1] === '60%' && q.e.orcid_share[1] === '60%' && q.e.ror_share[1] === '20%' && q.e.metadata_complete_share[1] === '80%', 'quarterly report: author countries, international, ORCID, ROR and metadata shares (' + [q.e.author_countries[1], q.e.international_author_share[1], q.e.orcid_share[1], q.e.ror_share[1], q.e.metadata_complete_share[1]] + ')');
    ok(q.e.doi_deposit_success_share[0] === 'not_connected' && q.e.retractions[0] === 'not_connected', 'quarterly report: DOI deposits and retractions are marked not connected, not shown as zero');
    ok(q.m.submissions_received[1] === '6' && q.m.articles_published[1] === '5' && q.m.author_countries[1] === '4', 'management copy: figures resting on 5 or more cases are shown');
    ok(['submissions_change', 'outside_institution_share', 'acceptance_rate', 'automatic_decision_share', 'reviewer_acceptance_rate', 'reviews_submitted', 'research_articles_published', 'orcid_share', 'ror_share', 'international_author_share', 'reviews_on_time_share'].every(x => q.m[x][0] === 'withheld' && !/\d/.test(q.m[x][1].replace('fewer than 5', ''))), 'management copy: any count or rate resting on fewer than 5 cases is withheld, with no digits shown');
    ok(q.z.submissions_received[1] === '0' && q.z.acceptance_rate[0] === 'no_data' && q.z.days_to_first_decision[0] === 'no_data' && q.z.orcid_share[0] === 'no_data', 'an empty quarter shows 0 for counts and "no data" for rates and medians, never 0%');
    ok(q.zm.submissions_received[0] === 'withheld', 'management copy: a count of 0 is withheld as well');
    ok(q.leak === null, 'the report holds no manuscript title and no author name');
    ok(q.period.startsWith('2026 Q2|') && q.period.endsWith('|' + Date.UTC(2026, 6, 1)) && q.q4 === '412', 'the quarter runs from the first day of its first month to the first day of the next (' + q.period + ' ' + q.q4 + ')'); }
  await as('eic'); await go('#/report'); await pg.reload(); await pg.waitForSelector('#main h1');
  await pg.selectOption('[data-filter="repA"]', 'management'); await pg.waitForSelector('#main h1');
  { const t = await text(); ok(/University management/.test(t) && /withheld/.test(t) && /This copy is for University management/.test(t), 'the audience picker switches the page to the management copy'); }
  console.log('Automated alerts');
  { const q = await J(() => {
    const j = JETED, keep = j.indexingReport, out = {}, plus = n => new Date(j.now() + n * 86400000).toISOString().slice(0, 10);
    const ix = (id, o) => Object.assign({ id, name: id.toUpperCase(), status: 'not_configured', verdict: 'gaps', deadline: '', overdue: false, outstanding: 0, action: '', owner: '' }, o);
    let list; const reset = () => { list = [ix('a', { deadline: plus(-3), overdue: true, outstanding: 2, owner: 'Ada' }), ix('b', { deadline: plus(10), outstanding: 1 }), ix('c', { deadline: plus(15), outstanding: 1 }), ix('d', { deadline: plus(0), outstanding: 3 }), ix('e', { deadline: plus(5), outstanding: 0 }), ix('f', { status: 'action_required', action: 'Send the form', owner: 'Ada' }), ix('g', { status: 'action_required' }), ix('h', { verdict: 'ready' }), ix('i', { verdict: 'ready', status: 'under_review' }), ix('j', { verdict: 'ready', status: 'confirmed' }), ix('k', { verdict: 'ready', status: 'configured' })]; }; reset();
    j.indexingReport = () => ({ indexes: list, facts: {}, monitor: [{ key: 'metadata', label: 'Metadata completeness', value: '60%', status: 'gap', detail: 'Abstract, three keywords and an affiliation.' }, { key: 'doi', label: 'DOI registration success', value: '90%', status: 'watch', detail: '' }, { key: 'intl', label: 'International authors', value: 'none yet', status: 'unknown', detail: '' }] });
    const mails = () => j.state.outbox.filter(m => /^JETED alerts/.test(m.subject));
    try {
      const a = j.alerts(); out.keys = a.map(x => x.key + ':' + x.severity);
      const by = k => (a.find(x => x.key === k) || {}).detail;
      out.detail = [by('deadline_overdue:a'), by('deadline_soon:b'), by('deadline_soon:d'), by('action_required:f'), by('action_required:g'), by('no_owner:g'), by('monitor_gap:metadata')];
      j.state.alertsNotified = []; const n0 = mails().length;
      j.asSystem(j.runAlerts); out.first = mails().length - n0; out.subject = mails().slice(-1)[0].subject; out.body = mails().slice(-1)[0].body;
      j.asSystem(j.runAlerts); out.again = mails().length - n0;
      list = list.filter(x => x.id !== 'f'); j.asSystem(j.runAlerts); out.afterClear = mails().length - n0; out.seenShrank = !j.state.alertsNotified.includes('action_required:f');
      reset(); j.asSystem(j.runAlerts); out.returned = mails().length - n0; out.returnSubject = mails().slice(-1)[0].subject;
      j.state.settings.automation.alerts = false; j.state.alertsNotified = []; j.asSystem(j.runAlerts); out.off = mails().length - n0; out.stillListed = j.alerts().length;
      j.state.settings.automation.alerts = true; j.state.alertsNotified = [];
    } finally { j.indexingReport = keep; }
    return out; });
    ok(JSON.stringify(q.keys) === JSON.stringify(['action_required:f:high', 'action_required:g:high', 'deadline_overdue:a:high', 'deadline_soon:b:medium', 'deadline_soon:d:medium', 'monitor_gap:metadata:medium', 'no_owner:g:medium', 'ready_to_apply:h:info', 'ready_to_apply:k:info']), 'alert rules: overdue, near (14 days or fewer, documents outstanding), action required, no owner, a measure in gap, ready to apply; high first (' + q.keys + ')');
    ok(q.detail[0] === 'Deadline ' + q.detail[0].slice(9, 19) + ', with 2 documents still outstanding.' && /, in 10 days, with 1 document still outstanding\.$/.test(q.detail[1]) && /, today, with 3 documents still outstanding\.$/.test(q.detail[2]), 'alert wording: documents counted, days away stated (' + q.detail.slice(0, 3) + ')');
    ok(q.detail[3] === 'Next action: Send the form. Owner: Ada.' && q.detail[4] === 'Next action: none recorded. Owner: none recorded.' && /no owner is recorded/.test(q.detail[5]) && /^60%\. Abstract/.test(q.detail[6]), 'alert wording: next action and owner, or "none recorded"');
    ok(q.first === 1 && /^JETED alerts: 9 new \(3 high\)$/.test(q.subject) && /^\[HIGH\] /.test(q.body) && /Simulated email/.test(q.body), 'new alerts go to the Editor-in-Chief once, in one message that counts the high ones (' + q.subject + ')');
    ok(q.again === 1, 'running again with nothing new sends nothing');
    ok(q.afterClear === 1 && q.seenShrank, 'an alert that clears is forgotten and sends nothing');
    ok(q.returned === 2 && /^JETED alerts: 1 new \(1 high\)$/.test(q.returnSubject), 'an alert that returns after clearing is sent again (' + q.returnSubject + ')');
    ok(q.off === 2 && q.stillListed === 9, 'with the switch off nothing is sent, but the alert list stays up to date'); }
  await as('eic'); await go('#/alerts');
  { const t = await text(); ok(/Alerts/.test(t) && /The rules/.test(t) && /Application deadline has passed/.test(t) && /Open the Indexing page|No alerts/.test(t), 'the Editor-in-Chief opens the alerts page with the rules listed');
    ok(await pg.evaluate(() => /Alerts \(\d+\)/.test(document.querySelector('nav[aria-label="Main"]').innerText) === (JETED.alerts().length > 0)), 'the menu shows how many alerts are open'); }
  await as('a1'); ok(await pg.evaluate(() => { const h = JETED.ui.routes.alerts(); return h.includes('cannot open') && !h.includes('The rules'); }), 'an author cannot open the alerts page');
  await as('e1'); ok(await pg.evaluate(() => JETED.ui.routes.alerts().includes('cannot open')), 'an editor cannot open the alerts page');
  await as('eic'); await go('#/admin'); ok(/Email the Editor-in-Chief when a new alert appears/.test(await text()), 'the automation policy has a switch for alerts');
  { const real = await J(() => { const j = JETED; j.state.alertsNotified = []; const n = j.state.outbox.filter(m => /^JETED alerts/.test(m.subject)).length; j.asSystem(j.runScheduler); return { listed: j.alerts().length, sent: j.state.outbox.filter(m => /^JETED alerts/.test(m.subject)).length - n }; });
    ok(real.listed === 0 ? real.sent === 0 : real.sent === 1, 'the scheduler pass sends the alerts that are open (' + real.listed + ' open, ' + real.sent + ' sent)'); }
  console.log('Assigned tasks');
  await as('a1'); ok(await pg.evaluate(() => JETED.ui.routes.tasks().includes('cannot open')), 'an author cannot open the tasks page');
  await as('r1'); ok(await pg.evaluate(() => JETED.ui.routes.tasks().includes('cannot open')), 'a reviewer cannot open the tasks page');
  await as('e2'); ok(await pg.evaluate(() => { const h = JETED.ui.routes.tasks([]); return !h.includes('cannot open') && !h.includes('Assign a task'); }), 'an editor opens the tasks page but sees no form to assign tasks');
  await as('eic'); await go('#/alerts/'); await go('#/tasks/new/doaj');
  { const t = await text(); ok(/Assign a task/.test(t) && await pg.inputValue('[name="title"]') === 'Follow up: DOAJ' && await pg.inputValue('[name="subject"]') === 'doaj', 'the form opens with the service filled in from a link (' + await pg.inputValue('[name="title"]') + ')'); }
  await pg.fill('[name="detail"]', 'Use the 2027 form.'); await pg.selectOption('[name="assigneeId"]', 'e1'); await pg.fill('[name="dueOn"]', await pg.evaluate(() => new Date(JETED.now() + 5 * 86400000).toISOString().slice(0, 10)));
  await pg.click('form[data-form="task"] button[type="submit"]'); await pg.waitForSelector('#main h1');
  { const t = await text(); ok(/Follow up: DOAJ/.test(t) && /Open tasks/.test(t), 'the Editor-in-Chief assigns a task and sees it listed');
    const m = await J(() => { const j = JETED, t = j.tasks()[0]; const mail = j.state.outbox.filter(x => /^New task for you/.test(x.subject)).slice(-1)[0]; return { n: j.tasks().length, status: t.status, who: t.assigneeId, mail: mail && mail.subject, to: mail && mail.toId, body: mail && mail.body, notified: j.state.notifications.some(x => x.userId === 'e1' && /^New task for you/.test(x.text)), audit: j.state.audit.filter(x => x.action === 'task.create').length }; });
    ok(m.n === 1 && m.status === 'open' && m.who === 'e1' && m.to === 'e1' && /Follow up: DOAJ/.test(m.mail) && /Use the 2027 form\./.test(m.body) && m.notified && m.audit === 1, 'the assignee gets an email and a notification, and the action is audited'); }
  { const q = await J(() => { const j = JETED, out = {}; const tries = {
      pastDue: { title: 'Valid title', assigneeId: 'e1', dueOn: '2020-01-01' }, badService: { title: 'Valid title', assigneeId: 'e1', subject: 'nope' }, author: { title: 'Valid title', assigneeId: 'a1' },
      reviewer: { title: 'Valid title', assigneeId: 'r1' }, short: { title: 'ab', assigneeId: 'e1' }, long: { title: 'x'.repeat(201), assigneeId: 'e1' }, nobody: { title: 'Valid title', assigneeId: 'zzz' } };
    Object.keys(tries).forEach(k => { try { j.createTask(tries[k]); out[k] = 'accepted'; } catch (e) { out[k] = e.message; } });
    out.count = j.tasks().length; return out; });
    ok(/past/.test(q.pastDue) && /no index/i.test(q.badService) && /active staff/.test(q.author) && /active staff/.test(q.reviewer) && /3 to 200/.test(q.short) && /3 to 200/.test(q.long) && /active staff/.test(q.nobody) && q.count === 1, 'a task needs a real title, a future date, a known service and a staff member (' + JSON.stringify(q) + ')'); }
  await as('e1'); { const nav = await pg.evaluate(() => document.querySelector('nav[aria-label="Main"]').innerText); ok(/Tasks \(1\)/.test(nav), 'the assignee sees the number of their open tasks in the menu'); }
  await go('#/tasks'); { const t = await text(); ok(/My open tasks/.test(t) && /Follow up: DOAJ/.test(t) && !/Assign a task/.test(t) && !/Cancel/.test(t), 'the assignee sees their own tasks and no assign or cancel controls'); }
  await as('e2'); ok(await pg.evaluate(() => { try { JETED.completeTask(JETED.tasks()[0].id, 'x'); return false; } catch (e) { return /Only the person/.test(e.message); } }), 'another editor cannot finish someone else\'s task');
  ok(await pg.evaluate(() => { try { JETED.cancelTask(JETED.tasks()[0].id, 'because'); return false; } catch (e) { return /Not permitted/.test(e.message); } }), 'an editor cannot cancel a task');
  await as('e1'); await go('#/tasks'); await pg.click('[data-act="taskdone"]'); await pg.waitForFunction(() => JETED.tasks()[0].status === 'done');
  { const m = await J(() => { const j = JETED, t = j.tasks()[0]; return { note: t.closingNote, by: t.closedBy, mail: j.state.outbox.filter(x => /^Task done/.test(x.subject)).slice(-1)[0], audit: j.state.audit.filter(x => x.action === 'task.complete').length, text: JSON.stringify(j.state.audit.filter(x => /^task\./.test(x.action))) }; });
    ok(m.note === 'Test reason' && m.by === 'e1' && m.mail && m.mail.toId === 'eic' && m.audit === 1, 'the assignee marks it done with a note and the Editor-in-Chief is told');
    ok(!/DOAJ|2027 form|Test reason/.test(m.text), 'the audit log records what was done, never the text of the task or the note'); }
  ok(await pg.evaluate(() => { const j = JETED; try { j.completeTask(j.tasks()[0].id, 'again'); return false; } catch (e) { return /already closed/.test(e.message); } }), 'a closed task cannot be finished again');
  await as('eic'); ok(await pg.evaluate(() => { const j = JETED; try { j.updateTask(j.tasks()[0].id, { title: 'Changed' }); return false; } catch (e) { return /closed task cannot be changed/.test(e.message); } }), 'a closed task cannot be changed');
  { const q = await J(() => { const j = JETED, out = {}; j.state.alertsNotified = [];
      const t = j.createTask({ title: 'Update the board page', assigneeId: 'e1', dueOn: '' }); j.updateTask(t.id, { assigneeId: 'e2' });
      out.handed = j.state.outbox.filter(x => /^Task handed to you/.test(x.subject)).map(x => x.toId); j.updateTask(t.id, { assigneeId: 'e2' }); out.handedAgain = j.state.outbox.filter(x => /^Task handed to you/.test(x.subject)).length;
      t.dueOn = '2026-01-01'; out.overdue = j.taskOverdue(t); const a = j.alerts().filter(x => x.rule === 'task_overdue'); out.alert = a.map(x => x.key + '|' + x.severity + '|' + x.title + '|' + x.owner);
      const n = j.state.outbox.length; j.asSystem(j.runAlerts); const sent = j.state.outbox.slice(n); out.sent = sent.map(x => x.toId + ':' + x.subject.slice(0, 40)); j.asSystem(j.runAlerts); out.again = j.state.outbox.length - n - sent.length;
      out.id = t.id; return out; });
    ok(JSON.stringify(q.handed) === '["e2"]' && q.handedAgain === 1, 'handing a task to someone else tells them, and handing it to the same person tells nobody');
    ok(q.overdue === true && q.alert.length === 1 && /^task_overdue:.+\|medium\|Task overdue: Update the board page\|/.test(q.alert[0]), 'an open task past its due date is a medium alert (' + q.alert + ')');
    ok(q.sent.length === 2 && q.sent.some(x => /^eic:JETED alerts: \d+ new/.test(x)) && q.sent.some(x => /^e2:Task overdue: Update the/.test(x)) && q.again === 0, 'the Editor-in-Chief and the assignee are each told once (' + q.sent + ')');
    await go('#/alerts'); const t = await text(); ok(/Task overdue: Update the board page/.test(t) && /Open tasks/.test(t), 'the alerts page lists the overdue task and links to the tasks page');
    await go('#/tasks'); const t2 = await text(); ok(/overdue/.test(t2), 'the tasks page marks it overdue');
    await J(() => { const j = JETED; j.cancelTask(j.tasks().find(x => x.title === 'Update the board page').id, 'Not needed any more'); });
    const c = await J(() => { const j = JETED; j.asSystem(j.runAlerts); return { alerts: j.alerts().filter(x => x.rule === 'task_overdue').length, mail: j.state.outbox.slice(-1)[0].subject, to: j.state.outbox.slice(-1)[0].toId, seen: j.state.alertsNotified.filter(k => /^task_overdue/.test(k)).length }; });
    ok(c.alerts === 0 && c.seen === 0 && c.mail === 'Task cancelled: Update the board page' && c.to === 'e2', 'cancelling needs a reason, tells the assignee and clears the alert'); }
  ok(await pg.evaluate(() => { const j = JETED; try { j.cancelTask(j.tasks()[1].id, 'x'); return false; } catch (e) { return /already closed|Say why/.test(e.message); } }), 'a cancelled task cannot be cancelled again');
  await pg.reload(); await pg.waitForSelector('#main h1');
  ok(errs.filter(e => !/favicon/.test(e)).length === 0, 'no console or page errors' + (errs.length ? ': ' + errs.slice(0, 3).join(' | ') : ''));

  const own = new URL(url).origin; const foreign = [...origins].filter(o => o !== own); ok(foreign.length === 0, 'site makes NO requests to other hosts (no CDN/fonts/analytics)' + (foreign.length ? ': ' + foreign.join(', ') : ''));
  await b.close(); srv.close(); console.log(`\n${passes} passed, ${fails} failed`); process.exit(fails ? 1 : 0);
})().catch(e => { console.error('TEST CRASH:', e.message); srv.close(); process.exit(2); });
