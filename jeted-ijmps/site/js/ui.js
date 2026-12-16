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
    const s = J.stats(), j = C.journal, d = J.state.settings.deadlines;
    return `<section class="hero"><p class="eyebrow">${esc(C.platform.institution)} · ${esc(C.platform.name)}</p><h1>${esc(j.name)}</h1>
      <p class="lead">Research on how enterprises, technology and economic institutions shape development — with a focus on Rwanda, East Africa and the wider continent, and open to studies elsewhere whose findings bear on African enterprise and policy.</p>
      <p class="cta"><a class="btn primary" href="#/portal">Submit or track a manuscript</a> <a class="btn" href="#/issues">Browse issues</a> <a class="btn ghost" href="#/authors">Author guidelines</a></p></section>
      ${U.sampleBanner()}
      <div class="grid3">
        ${U.card('What we publish', `<p>Six subject areas, from firm-level studies of micro, small and medium enterprises to national policy:</p><ul>${j.subjects.map(x => `<li>${esc(x)}</li>`).join('')}</ul><p><a href="#/about">Aims and scope in detail →</a></p>`)}
        ${U.card('Every step is visible to the author', `<p>Each submission gets a tracking number. Authors see the stage and the target date of every step — screening ${d.screening} days, review ${d.review} days, decision ${d.decision} days — and never see reviewer identities.</p><div class="stats mini">${U.stat(s.medianFirstDecision == null ? '—' : Math.round(s.medianFirstDecision) + ' d', 'median days to first decision')}${U.stat(s.acceptRate == null ? '—' : Math.round(s.acceptRate * 100) + '%', 'acceptance rate')}</div><p><a href="#/stats">Public journal statistics →</a></p>`)}
        ${U.card('Who decides', `<p>Editor-in-Chief <strong>${esc(j.editorInChief.name)}</strong>, ${esc(j.editorInChief.affiliation)}, with an editorial board of ${j.board.length}. Decisions are made by editors, never by software, and never depend on payment.</p><p><a href="#/board">Editorial board →</a> · <a href="#/policies">Policies →</a></p>`)}
      </div>
      <h2 class="sec">Latest articles</h2>${arts().slice(0, 4).map(artCard).join('') || '<p class="muted">No articles yet.</p>'}`;
  };

  R.about = function () {
    const j = C.journal, scope = {
      'Enterprise and entrepreneurship': 'growth and survival of micro, small and medium enterprises; start-up finance; cooperatives; informal and family enterprise',
      'Technology and innovation': 'digital adoption by firms; artificial intelligence in business and public services; skills and productivity',
      'Development economics': 'poverty and household welfare; labour markets; remittances; structural change',
      'Trade and regional integration': 'East African Community and African Continental Free Trade Area; cross-border trade; logistics',
      'Finance and financial inclusion': 'mobile money and digital payments; access to credit; financial technology regulation',
      'Public policy and governance': 'enterprise and industrial policy; public procurement; regulation and institutions'
    }, dr = '<span class="chip amber">PROPOSED — Editorial Board to confirm</span>';
    return `<h1>About the journal</h1>
      ${U.card('Aims', `<p>JETED publishes research that explains how enterprises, technologies and economic institutions interact to shape development. It gives particular attention to Rwanda, East Africa and the wider continent. Studies from other regions are welcome where their findings bear on African enterprise or policy.</p><p>Its readers are researchers, policymakers and practitioners, so authors are asked to state the implications of their findings for each group.</p>`)}
      ${U.card('Scope', `<ul>${j.subjects.map(x => `<li><strong>${esc(x)}</strong> — ${esc(scope[x] || '')}</li>`).join('')}</ul>`)}
      ${U.card('Outside scope', `<ul><li>Technical computing or engineering work with no enterprise, economic or policy question.</li><li>Clinical and biomedical research.</li><li>Opinion pieces that present no evidence or method.</li></ul>`)}
      ${U.card('Journal facts', U.table(['Item', 'Detail'], [
        ['Publisher', esc(C.platform.institution)], ['Editor-in-Chief', esc(j.editorInChief.name)], ['Language', 'English'],
        ['Peer review', 'Double-anonymous (default setting)'], ['Access', 'Open access — ' + esc(j.license)], ['Author fees', 'None configured; any future fee and waiver rule will be published here before it applies'],
        ['ISSN', esc(j.issn)], ['Publication frequency', 'To be decided by the Editorial Board'], ['Indexing', 'None yet. Applications follow once the first issues are published.'], ['Editorial office', `<a href="mailto:${esc(C.contact.editorialOffice)}">${esc(C.contact.editorialOffice)}</a>`]
      ].map(r => `<tr><th scope="row">${r[0]}</th><td>${r[1]}</td></tr>`)))}
      ${U.card('How JETED works for authors ' + dr, `<ul><li>A tracking number from submission, and the target date of every stage in the Author Portal.</li><li>Reviewer identities stay hidden; authors see the reports and the decision.</li><li>Public statistics on turnaround and acceptance; counts under 5 are suppressed.</li></ul>`)}`;
  };

  R.issues = function () {
    return `<h1>Issues and archive</h1>${U.sampleBanner()}` + J.state.issues.slice().reverse().map(i => {
      const list = arts().filter(a => a.issueId === i.id);
      return U.card(esc(i.label) + ' ' + U.chip(i.status === 'published' ? 'green' : 'amber', i.status), list.length ? list.map(artCard).join('') : '<p class="muted">No articles yet. Accepted articles are added here automatically when an editor schedules them into this issue.</p>');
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
      ${U.card('How these are calculated', '<ul><li><strong>Counts below 5 are hidden</strong> so that no individual manuscript can be identified.</li><li><strong>Acceptance rate</strong> = accepted ÷ (accepted + rejected), final decisions only.</li><li><strong>Median time to first decision</strong> runs from submission to the first decision of any kind.</li><li>Figures update from the live editorial workflow.</li></ul>')}`;
  };

  R.authors = function () {
    const d = J.state.settings.deadlines, dr = '<span class="chip amber">PROPOSED — Editorial Board to confirm</span>';
    return `<h1>Author guidelines</h1>
      ${U.card('Article types and length ' + dr, `<p>Word counts exclude the abstract, references, tables and appendices. The ranges follow those of established African business and economics journals, whose research articles typically run 5,000–10,000 words.</p>${U.table(['Type', 'Length (words)', 'What it is'], C.journal.articleTypes.map(t => `<tr><td><strong>${esc(t.name)}</strong></td><td>${esc(t.words)}</td><td>${esc(t.note)}</td></tr>`))}`)}
      ${U.card('Preparing the manuscript', `<ul><li><strong>Language:</strong> English, with UK or US spelling used consistently.</li><li><strong>Abstract:</strong> structured — purpose, method and data, findings, implications — of 150 to 250 words (the system requires at least 50 characters).</li><li><strong>Keywords:</strong> 3 to 8. <strong>JEL codes</strong> are asked for economics papers.</li><li><strong>Tables and figures:</strong> numbered, with sources, placed in the text or at the end.</li><li><strong>Authors:</strong> list each author’s affiliation and ORCID iD, and state each person’s contribution using the CRediT roles.</li></ul>`)}
      ${U.card('Anonymising the manuscript', `<ul><li>The manuscript file must carry no author names, affiliations, funders’ names that identify the authors, or acknowledgements.</li><li>Put those details in a separate <strong>title page</strong>; the Editorial Office never sends it to reviewers.</li><li>Refer to your own earlier work in the third person ("Author (2023) found…").</li><li>The system checks Word and PDF properties for author names and removes them from the copy sent to reviewers; it still asks you to check the text yourself.</li></ul>`)}
      ${U.card('Data and code ' + dr, `<p>Every submission needs a <strong>data availability statement</strong> in the manuscript. For quantitative papers, authors are expected to keep the data and code needed to reproduce the results and supply them if the editors or reviewers ask — the practice of leading development-economics journals. Data that cannot be shared (personal or commercial) is described, with the access route.</p>`)}
      ${U.card('Ethics and consent', `<ul><li>Research with people needs ethical approval; the manuscript names the approving body and reference, or says why none was needed.</li><li>Participants’ informed consent is reported. Enterprises and individuals are not identifiable unless they agreed.</li><li>Declare funding and any conflict of interest, including a relationship with an editor or a reviewer you suggest.</li></ul>`)}
      ${U.card('Use of AI tools', `<ul><li>Name the tool, say what you used it for, and state how you checked its output — in a short statement in the manuscript.</li><li>AI tools cannot be authors, and authors remain responsible for all content.</li><li>Generative AI may not be used to create or alter figures or images.</li><li>Spelling and grammar checkers need no disclosure.</li></ul>`)}
      ${U.card('Before you submit', `<ul><li>Register and verify your email; link your ORCID iD (production system).</li><li>Files: ${C.limits.allowedExt.map(e => '.' + e).join(', ')}; up to ${C.limits.maxFileMB} MB each — anonymised manuscript, title page, cover letter, and any data files.</li><li>You will confirm seven declarations: originality, ethics, conflicts of interest, funding, data availability, AI use and authors’ consent.</li></ul>`)}
      ${U.card('What happens next', `<p>You receive a tracking number such as <code>${esc(C.journal.code)}-${new Date(J.now()).getUTCFullYear()}-00001</code> and follow every step in the Author Portal. Reviewers who do not answer or report on time are reminded automatically, and the editor is told when a report is overdue.</p>${U.table(['Stage', 'Target (configurable by the Editor-in-Chief)'], [['Submission acknowledgement', 'Immediate'], ['Initial editorial screening', d.screening + ' days'], ['Editor assignment', d.assign + ' days'], ['Reviewer invitation response', d.invite + ' days'], ['Peer review', d.review + ' days'], ['Final editorial decision', d.decision + ' days'], ['Minor / major revision (author)', d.minor + ' / ' + d.major + ' days'], ['Copyediting and production', d.production + ' days']].map(r => `<tr><td>${r[0]}</td><td>${r[1]}</td></tr>`))}`)}
      ${U.card('Still to be decided by the Editorial Board', `<ul><li>Final word limits for each article type.</li><li>Reference style.</li><li>Policy on preprints.</li><li>Any article fee and waiver rules.</li></ul>`)}
      <p><a class="btn primary" href="#/portal">Go to the Author Portal</a></p>`;
  };

  R.board = function () {
    const j = C.journal, eic = j.editorInChief, board = j.board || [];
    return `<h1>Editorial board</h1><p>${esc(j.name)}</p>
      ${U.card('Editor-in-Chief', `<p><strong>${esc(eic.name)}</strong>${eic.affiliation ? '<br>' + esc(eic.affiliation) : ''}</p>`)}
      ${U.card('Editorial board members', board.length ? `<ul>${board.map(b => `<li><strong>${esc(b.name)}</strong>${b.affiliation ? ', ' + esc(b.affiliation) : ''}</li>`).join('')}</ul>` : '<p class="muted">To be announced.</p>')}
      <p class="muted">Short biographies will be added when the journal supplies them.</p>`;
  };

  R.policies = function () {
    const dr = '<span class="chip amber">DRAFT — requires institutional approval</span>';
    return `<h1>Policies</h1>${U.notice('warn', 'The policy text below is a working draft for the Editor-in-Chief and the University to review. It is not yet an approved policy. Where a rule matches how the system already behaves, it says so.')}
      ${U.card('Peer review ' + dr, `<ul><li><strong>Double-anonymous:</strong> reviewers do not see author identities, and authors never see reviewer identities.</li><li><strong>Who reviews:</strong> reviewers come from outside the editorial team, as DOAJ best practice expects. Editors cannot handle a paper where they have a conflict; a reviewer from the author’s own institution is blocked by the system. Papers by editorial board members are handled by the Editor-in-Chief.</li><li><strong>Workload and timing:</strong> a reviewer is never given more than 3 active reviews. Invitation links expire and work for one reviewer only; a reviewer can decline without signing in. Reminders go out 3 days before the deadline, on the day, and 1, 3 and 7 days after.</li><li><strong>Decisions:</strong> made by the handling editor or the Editor-in-Chief on the reviewers’ reports — never by software. Any editorial or invited commentary that is not externally reviewed will be labelled as such.</li></ul>`)}
      ${U.card('Publication ethics ' + dr, `<p>Procedures follow COPE guidance. Authorship disputes, duplicate submission, plagiarism, fabricated data and reviewer misconduct are handled by the Editor-in-Chief through a logged case.</p><ul><li><strong>Correction:</strong> for an error that does not undermine the findings. The notice is linked to the original article.</li><li><strong>Expression of concern:</strong> when evidence of a problem is inconclusive or an investigation is still running.</li><li><strong>Retraction:</strong> when the findings cannot be relied on. The article stays online, marked as retracted, with a notice that says why. Articles are never silently removed or altered.</li><li><strong>Appeals:</strong> an author may appeal a decision in writing to the Editor-in-Chief; an appeal against the Editor-in-Chief’s own decision goes to a board member who was not involved. The time limit and number of appeals are still to be set.</li></ul>`)}
      ${U.card('Use of artificial intelligence ' + dr, `<p><strong>Authors</strong> disclose the tool, the purpose and how they checked the output; AI cannot be an author; generative AI may not create or alter images.</p><p><strong>Reviewers</strong> must not upload a manuscript, or any part of it, to an AI tool, and must not use AI to assess it.</p><p><strong>The journal’s own use:</strong> AI only assists editors (a scope hint, a reference and DOI check, reviewer suggestions). It never accepts or rejects a paper. Manuscript text is not sent to external services by default; the one optional external call looks up DOI numbers only, and is off unless both the server setting and the journal setting are on. Every AI-assisted action is logged, and an editor records whether they accepted it.</p>`)}
      ${U.card('Fees, licensing and rights ' + dr, `<ul><li><strong>Fees:</strong> no article processing charge is configured. If one is introduced, the amount, the waiver rules and how to apply will be published before it applies, and fees will have no influence on any decision.</li><li><strong>Licence:</strong> ${esc(C.journal.license)}. Authors keep copyright.</li><li><strong>Text and data mining:</strong> permitted under the licence, with attribution.</li><li><strong>Preservation and discovery:</strong> DOIs through Crossref, OAI-PMH harvesting, and Google Scholar metadata are built into the system.</li></ul>`)}
      ${U.card('Privacy ' + dr, `<p>The production system must comply with Rwanda’s Law No. 058/2021 on the protection of personal data and privacy, and with international rules where they apply. Reviewers receive a copy with author-identifying file properties removed, administrators see metadata only, and any access to confidential content is logged. This prototype stores nothing outside your browser.</p>`)}`;
  };

  const ICON = {
    author: '<circle cx="12" cy="7" r="4"/><path d="M4 21c0-4.4 3.6-8 8-8s8 3.6 8 8"/>',
    reviewer: '<rect x="5" y="4" width="14" height="17" rx="2"/><path d="M9 4h6v3H9z"/><path d="M9 14l2 2 4-4"/>',
    editorial: '<path d="M2 5c3-1 7-1 10 1 3-2 7-2 10-1v14c-3-1-7-1-10 1-3-2-7-2-10-1z"/><path d="M12 6v14"/>',
    admin: '<path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/><path d="M9 12l2 2 4-4"/>',
    public: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18"/><path d="M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18"/>',
    analytics: '<path d="M3 20h18"/><path d="M6 20v-5M10 20V9M14 20v-8M18 20V5"/>'
  };
  R.portal = function () {
    const me = J.me();
    // Same six portals, order and wording as the approved concept; each opens a demo user for that portal.
    const P = [
      ['author', 'Author Portal', 'Submit and track manuscripts', 'a1', '#/dash'],
      ['reviewer', 'Reviewer Portal', 'Review and submit reports', 'r1', '#/dash'],
      ['editorial', 'Editorial Portal', 'Manage editorial decisions', 'e1', '#/dash'],
      ['admin', 'Admin Portal', 'Monitor the entire system', 'adm', '#/dash'],
      ['public', 'Public Portal', 'Access published research', null, '#/issues'],
      ['analytics', 'Analytics Portal', 'Monitor journal performance', 'eic', '#/analytics']
    ];
    return `<p class="eyebrow">Digital portals</p><h1>Portals</h1>${U.notice('warn', '<strong>Demo sign-in.</strong> Choose a portal to explore it as a fictional user. The production system uses verified email, ORCID, MFA and role-based access — this prototype does <em>not</em> provide real authentication or security.')}
      <div class="portal-grid">${P.map(([k, name, desc, uid, to]) => `<section class="portal-card"><svg class="picon" viewBox="0 0 24 24" width="30" height="30" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICON[k]}</svg><h2>${esc(name)}</h2><p>${esc(desc)}</p>${uid ? `<button class="btn primary" data-act="signin" data-uid="${uid}" data-go="${to}">Open as ${esc(J.user(uid).name)}</button>` : `<a class="btn primary" href="${to}">Open public portal</a>`}</section>`).join('')}</div>
      ${me ? `<p>Signed in as <strong>${esc(me.name)}</strong> (${esc(me.role)}). <a href="#/dash">Go to dashboard</a></p>` : '<p>New here? <a href="#/signup">Create an account</a>.</p>'}`;
  };

  R.notfound = () => `<h1>Page not found</h1><p><a href="#/">Return to the journal home</a></p>`;
})();
