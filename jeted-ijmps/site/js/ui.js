/* UI helpers and PUBLIC portal views. All user-supplied text is escaped via U.esc. */
(function () {
  'use strict';
  const J = window.JETED, U = (J.ui = { routes: {} }), C = J.config;
  U.esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const esc = U.esc;
  U.fd = t => (t ? new Date(t).toLocaleDateString('en-GB', { timeZone: 'Africa/Kigali', day: '2-digit', month: 'short', year: 'numeric' }) : '—');
  U.fdt = t => (t ? new Date(t).toLocaleString('en-GB', { timeZone: 'Africa/Kigali', day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' }) + ' CAT' : '—');
  U.days = ms => Math.floor(ms / J.DAY);
  U.size = b => (b > 1048576 ? (b / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(b / 1024)) + ' KB');
  const GROUP = { DRAFT: 'grey', SUBMITTED: 'blue', TECHNICAL_CHECK: 'blue', EDITORIAL_SCREENING: 'blue', EDITOR_ASSIGNED: 'blue', REVIEWERS_INVITED: 'blue', IN_REVIEW: 'blue', DECISION_PENDING: 'blue', REVISION_SUBMITTED: 'blue', MINOR_REVISION: 'amber', MAJOR_REVISION: 'amber', ACCEPTED: 'green', IN_PRODUCTION: 'green', PROOFING: 'green', SCHEDULED: 'green', PUBLISHED: 'green', REJECTED: 'red', WITHDRAWN: 'grey' };
  U.pill = st => `<span class="pill ${GROUP[st] || 'grey'}">${esc(J.STATE_LABEL[st] || st)}</span>`;
  U.chip = (level, text) => `<span class="chip ${level}">${esc(text)}</span>`;
  U.card = (title, body, cls) => `<section class="card ${cls || ''}">${title ? `<h2>${title}</h2>` : ''}${body}</section>`;
  U.stat = (n, label, cls) => `<div class="stat ${cls || ''}"><strong>${esc(n)}</strong><span>${esc(label)}</span></div>`;
  U.table = (head, rows, cls) => `<div class="tablewrap"><table class="${cls || ''}"><thead><tr>${head.map(h => `<th scope="col">${h}</th>`).join('')}</tr></thead><tbody>${rows.length ? rows.join('') : `<tr><td colspan="${head.length}" class="muted">Nothing to show.</td></tr>`}</tbody></table></div>`;
  U.tracker = function (ms) {
    const steps = J.stepInfo(ms);
    return `<ol class="tracker" aria-label="Manuscript progress">${steps.map((s, i) => `<li class="${s.status}"${s.status === 'current' ? ' aria-current="step"' : ''}><span class="dot" aria-hidden="true">${s.status === 'done' ? '✓' : i + 1}</span><span class="lbl">${esc(s.label)}</span><span class="when">${s.status === 'done' ? esc(U.fd(s.at)) : s.status === 'current' ? 'In progress' : 'Pending'}</span></li>`).join('')}</ol>`;
  };
  U.authorsLine = a => a.map(x => esc(x.name)).join(', ');
  U.notice = (cls, html) => `<div class="notice ${cls}" role="note">${html}</div>`;
  U.sampleBanner = () => U.notice('info', '<strong>Prototype with sample data.</strong> Every person, manuscript and article here is fictional. Nothing is sent to anyone; “emails” are simulated and data stays in this browser.');

  /* ---------- public portal ---------- */
  const R = U.routes;
  const arts = () => J.state.articles.slice().sort((a, b) => b.publishedAt - a.publishedAt);
  const artCard = a => `<article class="artcard"><h3><a href="#/article/${a.id}">${esc(a.title)}</a></h3><p class="meta">${U.authorsLine(a.authors)} · ${esc(U.fd(a.publishedAt))}</p><p class="clip">${esc(a.abstract)}</p><p>${a.keywords.map(k => `<span class="tag">${esc(k)}</span>`).join('')}</p></article>`;

  R.home = function () {
    const s = J.stats(), j = C.journal;
    return `<section class="hero"><p class="eyebrow">${esc(C.platform.institution)} · ${esc(C.platform.name)}</p><h1>${esc(j.name)}</h1>
      <p class="lead">A peer-reviewed journal for research on enterprise, technology and economic development, with a transparent, fully tracked editorial process.</p>
      <p class="cta"><a class="btn primary" href="#/portal">Submit or track a manuscript</a> <a class="btn" href="#/issues">Browse issues</a> <a class="btn ghost" href="#/authors">Author guidelines</a></p></section>
      ${U.sampleBanner()}
      <div class="grid3">
        ${U.card('Aims and scope', `<p>JETED publishes empirical and conceptual research on:</p><ul>${j.subjects.map(x => `<li>${esc(x)}</li>`).join('')}</ul>`)}
        ${U.card('Transparent by design', `<p>Authors follow every step of their manuscript in real time — without ever seeing reviewer identities. Journal-level statistics are public.</p><div class="stats mini">${U.stat(s.medianFirstDecision == null ? '—' : Math.round(s.medianFirstDecision) + ' d', 'median days to first decision')}${U.stat(s.acceptRate == null ? '—' : Math.round(s.acceptRate * 100) + '%', 'acceptance rate')}</div><p><a href="#/stats">See all journal statistics →</a></p>`)}
        ${U.card('Peer review you can trust', `<p>Double-anonymous peer review, COPE-aligned ethics, similarity screening and an auditable editorial record.</p><p><a href="#/policies">Read our policies →</a></p>`)}
      </div>
      <h2 class="sec">Latest articles</h2>${arts().slice(0, 4).map(artCard).join('') || '<p class="muted">No articles yet.</p>'}`;
  };

  R.issues = function () {
    return `<h1>Issues and archive</h1>${U.sampleBanner()}` + J.state.issues.slice().reverse().map(i => {
      const list = arts().filter(a => a.issueId === i.id);
      return U.card(esc(i.label) + ' ' + U.chip(i.status === 'published' ? 'green' : 'amber', i.status), list.length ? list.map(artCard).join('') : '<p class="muted">Articles are added here as they are scheduled.</p>');
    }).join('');
  };

  const bibtex = a => { const sn = a.authors[0].name.split(' ').pop().replace(/\W/g, ''), y = new Date(a.publishedAt).getUTCFullYear(), is = J.state.issues.find(i => i.id === a.issueId); return `@article{${sn}${y},\n  author  = {${a.authors.map(x => x.name).join(' and ')}},\n  title   = {${a.title}},\n  journal = {${C.journal.name}},\n  year    = {${y}},\n  volume  = {${is.volume}},\n  number  = {${is.number}},\n  note    = {Sample record from a prototype; not a real publication}\n}`; };
  const ris = a => { const y = new Date(a.publishedAt).getUTCFullYear(), is = J.state.issues.find(i => i.id === a.issueId); return ['TY  - JOUR', ...a.authors.map(x => 'AU  - ' + x.name), 'TI  - ' + a.title, 'JO  - ' + C.journal.name, 'PY  - ' + y, 'VL  - ' + is.volume, 'IS  - ' + is.number, ...a.keywords.map(k => 'KW  - ' + k), 'N1  - Sample record from a prototype', 'ER  - '].join('\n'); };
  R.article = function ([id]) {
    const a = J.state.articles.find(x => x.id === id); if (!a) return R.notfound();
    const is = J.state.issues.find(i => i.id === a.issueId);
    return `<p><a href="#/issues">← Issues</a></p><article class="article"><p class="eyebrow">${esc(is.label)} · ${esc(a.subject)}</p><h1>${esc(a.title)}</h1>
      <p class="authors">${a.authors.map(x => `<span>${esc(x.name)}<small>${esc(x.affiliation)}</small></span>`).join('')}</p>
      ${U.notice('info', 'Sample record — not a real publication.')}
      <h2>Abstract</h2><p>${esc(a.abstract)}</p><p>${a.keywords.map(k => `<span class="tag">${esc(k)}</span>`).join('')}</p>
      <dl class="facts"><dt>Published</dt><dd>${esc(U.fd(a.publishedAt))}</dd><dt>DOI</dt><dd>Not registered — Crossref integration is a stub in this prototype (decision D2)</dd><dt>Licence</dt><dd>${esc(C.journal.license)}</dd><dt>Views (sample)</dt><dd>${a.views}</dd></dl>
      <h2>Cite this article</h2><p><button class="btn" data-act="toggle" data-target="cite-bib">BibTeX</button> <button class="btn" data-act="toggle" data-target="cite-ris">RIS</button></p>
      <pre id="cite-bib" hidden>${esc(bibtex(a))}</pre><pre id="cite-ris" hidden>${esc(ris(a))}</pre>
      <p class="muted">A PDF galley is not attached to sample records. In production, PDF/HTML/JATS galleys, Google Scholar meta tags and OAI-PMH are generated at publication (see PRD PUB-02/06).</p></article>`;
  };

  R.stats = function () {
    const s = J.stats(), sup = J.suppress;
    const v = (x, f) => (x == null ? '—' : typeof sup(x === +x ? 99 : x) === 'string' ? x : f ? f(x) : x);
    const total = s.total >= 5 ? s.total : 'suppressed (n<5)', rate = s.decided >= 5 ? Math.round(s.acceptRate * 100) + '%' : 'suppressed (n<5)', med = s.nFirstDecision >= 5 ? Math.round(s.medianFirstDecision) + ' days' : 'suppressed (n<5)';
    return `<h1>Journal performance</h1><p>Aggregate, public statistics. No manuscript or personal data is exposed, and small counts are suppressed to protect confidentiality.</p>${U.sampleBanner()}
      <div class="stats">${U.stat(total, 'manuscripts received')}${U.stat(s.published, 'articles published')}${U.stat(rate, 'acceptance rate')}${U.stat(med, 'median time to first decision')}${U.stat(s.deskRate == null ? '—' : Math.round(s.deskRate * 100) + '%', 'desk-rejection rate')}</div>
      ${U.card('How these are calculated', '<ul><li><strong>Acceptance rate</strong> = accepted ÷ (accepted + rejected), final decisions only.</li><li><strong>Median time to first decision</strong> runs from submission to the first decision of any kind.</li><li>Figures update from the live editorial workflow.</li></ul>')}`;
  };

  R.authors = function () {
    const d = J.state.settings.deadlines;
    return `<h1>Author guidelines</h1>${U.card('Before you submit', `<ul><li>Register and verify your email; link your ORCID iD (production system).</li><li>Prepare an <strong>anonymised manuscript</strong> (no author names, affiliations or identifying acknowledgements) plus a separate title page and cover letter.</li><li>Allowed file types: ${C.limits.allowedExt.map(e => '.' + e).join(', ')}; up to ${C.limits.maxFileMB} MB each.</li><li>You will confirm declarations on originality, ethics, conflicts of interest, funding, data availability, AI use and authorship consent.</li></ul>`)}
      ${U.card('What happens next', `<p>You receive a unique tracking number such as <code>${esc(C.journal.code)}-${new Date(J.now()).getUTCFullYear()}-00001</code> and can follow every step in the Author Portal.</p>${U.table(['Stage', 'Target (configurable by the Editor-in-Chief)'], [['Submission acknowledgement', 'Immediate'], ['Initial editorial screening', d.screening + ' days'], ['Editor assignment', d.assign + ' days'], ['Reviewer invitation response', d.invite + ' days'], ['Peer review', d.review + ' days'], ['Final editorial decision', d.decision + ' days'], ['Minor / major revision (author)', d.minor + ' / ' + d.major + ' days'], ['Copyediting and production', d.production + ' days']].map(r => `<tr><td>${r[0]}</td><td>${r[1]}</td></tr>`))}`)}
      <p><a class="btn primary" href="#/portal">Go to the Author Portal</a></p>`;
  };

  R.policies = function () {
    const dr = '<span class="chip amber">DRAFT — requires institutional approval</span>';
    return `<h1>Policies</h1>${U.notice('warn', 'The policy text below is a working draft for the Editor-in-Chief and the University to review. It is not yet an approved policy.')}
      ${U.card('Peer review ' + dr, `<p>JETED uses <strong>double-anonymous</strong> peer review by default: reviewers do not see author identities and authors never see reviewer identities. Review mode is a journal setting. Reviewers declare conflicts of interest and keep manuscripts confidential.</p>`)}
      ${U.card('Publication ethics ' + dr, `<p>Procedures follow COPE guidance: conflicts of interest, authorship disputes, duplicate submission and plagiarism, appeals, corrections and retractions. Editorial decisions are independent of any payment.</p>`)}
      ${U.card('Use of artificial intelligence ' + dr, `<ul><li>AI <strong>assists</strong> editors (e.g., reviewer suggestions, scope flags). It never accepts or rejects a manuscript.</li><li>Confidential manuscripts are <strong>not sent to external AI services</strong> unless the Editor-in-Chief enables it and a data-protection agreement exists. Default: off.</li><li>Every AI-assisted action is logged.</li><li>Authors disclose AI tools used in preparing their work.</li></ul>`)}
      ${U.card('Fees and licensing ' + dr, `<p>No article processing charges are configured in this prototype. Default licence: ${esc(C.journal.license)}.</p>`)}
      ${U.card('Privacy ' + dr, `<p>The production system must comply with Rwanda’s data-protection law and applicable international rules. This prototype stores nothing outside your browser.</p>`)}`;
  };

  R.portal = function () {
    const me = J.me();
    const P = [['author', 'a1', 'Author Portal', 'Submit and track manuscripts'], ['reviewer', 'r1', 'Reviewer Portal', 'Review and submit reports'], ['editor', 'e1', 'Editorial Portal', 'Manage editorial decisions'], ['eic', 'eic', 'Editor-in-Chief (Editorial + Analytics)', 'Oversight, configuration, escalations'], ['admin', 'adm', 'Admin Portal', 'Monitor the entire system'], ['public', null, 'Public Portal', 'Access published research']];
    return `<h1>Portals</h1>${U.notice('warn', '<strong>Demo sign-in.</strong> Choose a fictional user to explore each portal. The production system uses verified email, ORCID, MFA and role-based access — this prototype does <em>not</em> provide real authentication or security.')}
      <div class="grid3">${P.map(([role, uid, name, desc]) => U.card(esc(name), `<p>${esc(desc)}</p>` + (uid ? `<p><button class="btn primary" data-act="signin" data-uid="${uid}">Enter as ${esc(J.user(uid).name)}</button></p>` : '<p><a class="btn primary" href="#/issues">Open public portal</a></p>'))).join('')}</div>
      ${me ? `<p>Signed in as <strong>${esc(me.name)}</strong> (${esc(me.role)}). <a href="#/dash">Go to dashboard</a></p>` : ''}`;
  };

  R.notfound = () => `<h1>Page not found</h1><p><a href="#/">Return to the journal home</a></p>`;
})();
