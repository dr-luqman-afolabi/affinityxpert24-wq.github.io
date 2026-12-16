/* UI helpers and PUBLIC portal views. All user-supplied text is escaped via U.esc. */
(function () {
  'use strict';
  const J = window.JETED, U = (J.ui = { routes: {} }), C = J.config;
  U.esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const esc = U.esc;
  U.fd = t => (t ? new Date(t).toLocaleDateString('en-GB', { timeZone: 'Africa/Kigali', day: '2-digit', month: 'short', year: 'numeric' }) : 'n/a');
  U.fdt = t => (t ? new Date(t).toLocaleString('en-GB', { timeZone: 'Africa/Kigali', day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' }) + ' CAT' : 'n/a');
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
      <p class="lead">We publish research on how enterprises, technology and economic institutions shape development. Our focus is Rwanda, East Africa and the rest of the continent. We also welcome studies from elsewhere when the findings matter for African enterprise and policy.</p>
      <p class="cta"><a class="btn primary" href="#/portal">Submit or track a manuscript</a> <a class="btn" href="#/issues">Browse issues</a> <a class="btn ghost" href="#/authors">Author guidelines</a></p></section>
      ${U.sampleBanner()}
      <div class="grid3">
        ${U.card('What we publish', `<p>Six subject areas, from studies of small firms to national policy:</p><ul>${j.subjects.map(x => `<li>${esc(x)}</li>`).join('')}</ul><p><a href="#/about">More on our aims and scope →</a></p>`)}
        ${U.card('Follow your paper', `<p>Every submission gets a tracking number. In the Author Portal you can see which stage your paper has reached and when that stage is due: screening within ${d.screening} days, review within ${d.review}, a decision within ${d.decision}. You will see the reviewers' reports but not their names.</p><div class="stats mini">${U.stat(s.medianFirstDecision == null ? 'n/a' : Math.round(s.medianFirstDecision) + ' d', 'median days to first decision')}${U.stat(s.acceptRate == null ? 'n/a' : Math.round(s.acceptRate * 100) + '%', 'acceptance rate')}</div><p><a href="#/stats">Our public statistics →</a></p>`)}
        ${U.card('Who runs the journal', `<p>${esc(j.editorInChief.name)} of the ${esc(j.editorInChief.affiliation)} is the Editor-in-Chief, working with a board of ${j.board.length}. Editors make every decision, and the ability to pay plays no part in it.</p><p><a href="#/board">The editorial board →</a> · <a href="#/policies">Our policies →</a></p>`)}
      </div>
      <h2 class="sec">Latest articles</h2>${arts().slice(0, 4).map(artCard).join('') || '<p class="muted">No articles yet.</p>'}`;
  };

  R.about = function () {
    const j = C.journal, scope = {
      'Enterprise and entrepreneurship': 'how micro, small and medium enterprises grow and survive, start-up finance, cooperatives, and informal and family firms',
      'Technology and innovation': 'how firms adopt digital tools, artificial intelligence in business and public services, skills and productivity',
      'Development economics': 'poverty and household welfare, labour markets, remittances and structural change',
      'Trade and regional integration': 'the East African Community and the African Continental Free Trade Area, cross-border trade and logistics',
      'Finance and financial inclusion': 'mobile money and digital payments, access to credit, and the regulation of financial technology',
      'Public policy and governance': 'enterprise and industrial policy, public procurement, regulation and institutions'
    }, dr = '<span class="chip amber">Proposed: the Editorial Board has yet to confirm</span>';
    return `<h1>About the journal</h1>
      ${U.card('Aims', `<p>JETED publishes research on how enterprises, technologies and economic institutions interact to shape development. We pay particular attention to Rwanda, East Africa and the wider continent. Studies from other regions are welcome if their findings bear on African enterprise or policy.</p><p>Our readers are researchers, policymakers and practitioners, so we ask authors to say what their findings mean for each of those groups.</p>`)}
      ${U.card('What technology means here', `<p>JETED is a journal about enterprise, finance and economic development. Technology belongs in it when the paper asks what technology does for firms, markets, finance, institutions or people's livelihoods. A submission about technology needs a clear link to enterprise, economic organisation, markets, finance, entrepreneurship, productivity, public policy or development, or it will be returned at screening.</p>`)}
      ${U.card('Scope', `<ul>${j.subjects.map(x => `<li><strong>${esc(x)}</strong>: ${esc(scope[x] || '')}.</li>`).join('')}</ul><p>Within these areas we welcome work on ${esc(C.journal.topics.slice(0, -1).join(', '))} and ${esc(C.journal.topics[C.journal.topics.length - 1])}.</p>`)}
      ${U.card('What we do not publish', `<ul><li>Pure software development, hardware engineering or computing studies, unless they study the enterprise, economic or development consequences.</li><li>Clinical and biomedical research.</li><li>Opinion pieces that offer no evidence or method.</li></ul>`)}
      ${U.card('Journal facts', U.table(['Item', 'Detail'], [
        ['Publisher', esc(C.platform.institution)], ['Editor-in-Chief', esc(j.editorInChief.name)], ['Language', 'English'],
        ['Peer review', 'Double-anonymous by default'], ['Access', 'Open access, ' + esc(j.license)], ['Author fees', 'None at present. If we ever introduce one, the amount and the waiver rules will be published before they apply.'],
        ['ISSN', esc(j.issn)], ['How often we publish', 'Proposed: articles go online as soon as they are ready, collected into volumes and issues, with quarterly issues planned once the journal has settled. The Editorial Board has yet to confirm.'], ['Indexing', J.confirmedIndexes().length ? 'Confirmed by the service itself: ' + esc(J.confirmedIndexes().join(', ')) + '.' : 'None confirmed yet. We will apply to each service only when the journal meets its published requirements, and we will list a service here only after it has confirmed coverage.'], ['Editorial office', `<a href="mailto:${esc(C.contact.editorialOffice)}">${esc(C.contact.editorialOffice)}</a>`]
      ].map(r => `<tr><th scope="row">${r[0]}</th><td>${r[1]}</td></tr>`)))}
      ${U.card('What authors can expect ' + dr, `<ul><li>A tracking number when you submit, and a target date for every stage in the Author Portal.</li><li>Reviewers stay anonymous. You receive their reports and the decision.</li><li>Public statistics on turnaround and acceptance. Counts below 5 are hidden.</li></ul>`)}`;
  };

  R.issues = function () {
    return `<h1>Issues and archive</h1>${U.sampleBanner()}` + J.state.issues.slice().reverse().map(i => {
      const list = arts().filter(a => a.issueId === i.id);
      return U.card(esc(i.label) + ' ' + U.chip(i.status === 'published' ? 'green' : 'amber', i.status), list.length ? list.map(artCard).join('') : '<p class="muted">No articles yet. Accepted articles are added here automatically when an editor schedules them into this issue.</p>');
    }).join('');
  };

  const bibtex = a => { const sn = a.authors[0].name.split(' ').pop().replace(/\W/g, ''), y = new Date(a.publishedAt).getUTCFullYear(), is = J.state.issues.find(i => i.id === a.issueId); return `@article{${sn}${y},\n  author  = {${a.authors.map(x => x.name).join(' and ')}},\n  title   = {${a.title}},\n  journal = {${C.journal.name}},\n  year    = {${y}},\n  volume  = {${is.volume}},\n  number  = {${is.number}},\n  note    = {Sample record from a prototype; not a real publication}\n}`; };
  const ris = a => { const y = new Date(a.publishedAt).getUTCFullYear(), is = J.state.issues.find(i => i.id === a.issueId); return ['TY  - JOUR', ...a.authors.map(x => 'AU  - ' + x.name), 'TI  - ' + a.title, 'JO  - ' + C.journal.name, 'PY  - ' + y, 'VL  - ' + is.volume, 'IS  - ' + is.number, ...a.keywords.map(k => 'KW  - ' + k), 'N1  - Sample record from a prototype', 'ER  - '].join('\n'); };
  /* Reference-list entries (APA 7 and Harvard), same rules as backend/app/pubmeta/citation.py: the last word of a name is the surname, honorifics are dropped. */
  const HON = ['dr', 'prof', 'professor', 'mr', 'mrs', 'ms', 'miss', 'mx', 'sir', 'eng', 'rev'];
  const initials = g => g.split(/\s+/).filter(w => w && !HON.includes(w.toLowerCase().replace(/\.$/, ''))).map(w => w.split('-').filter(Boolean).map(p => p[0].toUpperCase() + '.').join('-')).join(' ');
  const refNames = a => a.authors.map(x => { const p = x.name.trim().split(/\s+/), sn = p.pop(), ini = initials(p.join(' ')); return ini ? sn + ', ' + ini : sn; });
  const refBits = a => { const is = J.state.issues.find(i => i.id === a.issueId), y = new Date(a.publishedAt).getUTCFullYear(); return { y, vol: is.volume + '(' + is.number + ')', url: 'https://' + C.journal.host + '/#/article/' + a.id, title: a.title.replace(/\s+/g, ' ').replace(/\.$/, '') }; };
  const apa = a => { const n = refNames(a), b = refBits(a), who = n.length > 1 ? n.slice(0, -1).join(', ') + ', & ' + n[n.length - 1] : n[0]; return who + ' (' + b.y + '). ' + b.title + '. ' + C.journal.name + ', ' + b.vol + '. ' + b.url; };
  const harvard = a => { const n = refNames(a), b = refBits(a), who = n.length > 1 ? n.slice(0, -1).join(', ') + ' and ' + n[n.length - 1] : n[0]; return who + ' (' + b.y + ') \u2018' + b.title + '\u2019, ' + C.journal.name + ', ' + b.vol + '. Available at: ' + b.url; };
  R.article = function ([id]) {
    const a = J.state.articles.find(x => x.id === id); if (!a) return R.notfound();
    const is = J.state.issues.find(i => i.id === a.issueId);
    return `<p><a href="#/issues">← Issues</a></p><article class="article"><p class="eyebrow">${esc(is.label)} · ${esc(a.subject)}${J.articleType(a.articleType) ? ' · ' + esc(J.articleType(a.articleType).name) + (J.articleType(a.articleType).research ? '' : ' (not research content)') : ''}</p><h1>${esc(a.title)}</h1>
      <p class="authors">${a.authors.map(x => `<span>${esc(x.name)}<small>${esc(x.affiliation)}${x.country ? ', ' + esc(J.countryName(x.country)) : ''}${x.ror ? ' · <a href="https://ror.org/' + esc(x.ror) + '" rel="noopener">ROR</a>' : ''}</small></span>`).join('')}</p>
      ${U.notice('info', 'Sample record. This is not a real publication.')}
      <h2>Abstract</h2><p>${esc(a.abstract)}</p><p>${a.keywords.map(k => `<span class="tag">${esc(k)}</span>`).join('')}</p>
      <dl class="facts">${[['Received', a.receivedAt], ['Revised', a.revisedAt], ['Accepted', a.acceptedAt]].filter(r => r[1]).map(r => `<dt>${r[0]}</dt><dd>${esc(U.fd(r[1]))}</dd>`).join('')}<dt>Published</dt><dd>${esc(U.fd(a.publishedAt))}</dd><dt>DOI</dt><dd>Not registered. Crossref is not connected in this prototype (decision D2)</dd><dt>Licence</dt><dd>${esc(C.journal.license)}</dd><dt>Views (sample)</dt><dd>${a.views}</dd></dl>
      <h2>Cite this article</h2><p><button class="btn" data-act="toggle" data-target="cite-bib">BibTeX</button> <button class="btn" data-act="toggle" data-target="cite-ris">RIS</button> <button class="btn" data-act="toggle" data-target="cite-apa">APA</button> <button class="btn" data-act="toggle" data-target="cite-harvard">Harvard</button></p>
      <pre id="cite-bib" hidden>${esc(bibtex(a))}</pre><pre id="cite-ris" hidden>${esc(ris(a))}</pre><pre id="cite-apa" hidden>${esc(apa(a))}</pre><pre id="cite-harvard" hidden>${esc(harvard(a))}</pre>
      <p class="muted">A PDF galley is not attached to sample records. In production, PDF/HTML/JATS galleys, Google Scholar meta tags and OAI-PMH are generated at publication (see PRD PUB-02/06).</p></article>`;
  };

  R.stats = function () {
    const s = J.stats(), sup = J.suppress;
    const v = (x, f) => (x == null ? 'n/a' : typeof sup(x === +x ? 99 : x) === 'string' ? x : f ? f(x) : x);
    const total = s.total >= 5 ? s.total : 'suppressed (n<5)', rate = s.decided >= 5 ? Math.round(s.acceptRate * 100) + '%' : 'suppressed (n<5)', med = s.nFirstDecision >= 5 ? Math.round(s.medianFirstDecision) + ' days' : 'suppressed (n<5)';
    return `<h1>Journal performance</h1><p>Aggregate, public statistics. No manuscript or personal data is exposed, and small counts are suppressed to protect confidentiality.</p>${U.sampleBanner()}
      <div class="stats">${U.stat(total, 'manuscripts received')}${U.stat(s.published, 'articles published')}${U.stat(rate, 'acceptance rate')}${U.stat(med, 'median time to first decision')}${U.stat(s.deskRate == null ? 'n/a' : Math.round(s.deskRate * 100) + '%', 'desk-rejection rate')}</div>
      ${U.card('How these are calculated', '<ul><li><strong>Counts below 5 are hidden</strong> so that no individual manuscript can be identified.</li><li><strong>Acceptance rate</strong> = accepted ÷ (accepted + rejected), final decisions only.</li><li><strong>Median time to first decision</strong> runs from submission to the first decision of any kind.</li><li>Figures update from the live editorial workflow.</li></ul>')}`;
  };

  R.authors = function () {
    const d = J.state.settings.deadlines, dr = '<span class="chip amber">Proposed: the Editorial Board has yet to confirm</span>';
    return `<h1>Author guidelines</h1>
      ${U.card('Article types and length ' + dr, `<p>Word counts leave out the abstract, references, tables and appendices. The ranges are based on established African business and economics journals, where a research article usually runs between 5,000 and 10,000 words.</p>${U.table(['Type', 'Length (words)', 'What it is'], C.journal.articleTypes.map(t => `<tr><td><strong>${esc(t.name)}</strong>${t.research ? '' : ' ' + U.chip('grey', 'not research')}</td><td>${esc(t.words)}</td><td>${esc(t.note)}</td></tr>`))}<p class="muted">Content marked "not research" is labelled as such on the article page. Services that ask for research articles are shown only the research content.</p>`)}
      ${U.card('Preparing your manuscript', `<ul><li><strong>Language.</strong> Write in English and keep to either UK or US spelling.</li><li><strong>Abstract.</strong> Use four short parts (purpose, method and data, findings, implications), 150 to 250 words in all. The system only insists on 50 characters.</li><li><strong>Keywords.</strong> Give 3 to 8. For economics papers, add JEL codes.</li><li><strong>Tables and figures.</strong> Number them and give their sources.</li><li><strong>Authors.</strong> Give each author's affiliation and ORCID iD, and describe each person's contribution using the CRediT roles.</li></ul>`)}
      ${U.card('Keeping the manuscript anonymous', `<ul><li>The manuscript file must not contain author names, affiliations or acknowledgements, or a funder's name if it would give you away.</li><li>Put those details on a separate title page. Reviewers never receive it.</li><li>Cite your own earlier work in the third person, for example "Author (2023) found".</li><li>When you upload a Word or PDF file, the system removes author names from its properties in the copy sent to reviewers. Please still read through the text yourself.</li></ul>`)}
      ${U.card('Data and code ' + dr, `<p>Every submission needs a data availability statement inside the manuscript. If your paper is quantitative, keep the data and code needed to reproduce your results and be ready to hand them over when an editor or reviewer asks. Leading development economics journals work this way. If some data cannot be shared, for instance because it is personal or commercial, describe it and explain how others could apply for access.</p>`)}
      ${U.card('Ethics and consent', `<ul><li>Research with people needs ethical approval. Name the approving body and the reference number, or say why approval was not needed.</li><li>Report how participants gave informed consent. Do not identify people or businesses unless they agreed to it.</li><li>Declare your funding and any conflict of interest. That includes a link to an editor or to a reviewer you suggest.</li></ul>`)}
      ${U.card('Using AI tools', `<ul><li>Add a short statement to the manuscript that names the tool, says what you used it for and explains how you checked what it produced.</li><li>An AI tool cannot be an author. You remain responsible for everything in the paper.</li><li>Do not use generative AI to create or change figures or images.</li><li>Spelling and grammar checkers do not need to be mentioned.</li></ul>`)}
      ${U.card('Before you submit', `<ul><li>Register, verify your email and, in the live system, link your ORCID iD.</li><li>Have your files ready: ${C.limits.allowedExt.map(e => '.' + e).join(', ')}, up to ${C.limits.maxFileMB} MB each. You will need the anonymised manuscript, a title page, a cover letter and any data files.</li><li>You will tick seven declarations: originality, ethics, conflicts of interest, funding, data availability, AI use and the consent of all authors.</li></ul>`)}
      ${U.card('What happens next', `<p>You get a tracking number, for example <code>${esc(C.journal.code)}-${new Date(J.now()).getUTCFullYear()}-00001</code>, and you can follow each step in the Author Portal. Reviewers who have not replied or reported on time are reminded automatically, and the editor is told when a report is overdue.</p>${U.table(['Stage', 'Target (the Editor-in-Chief can change these)'], [['Submission acknowledgement', 'Immediately'], ['Initial editorial screening', d.screening + ' days'], ['Editor assignment', d.assign + ' days'], ['Reviewer invitation response', d.invite + ' days'], ['Peer review', d.review + ' days'], ['Final editorial decision', d.decision + ' days'], ['Minor / major revision (author)', d.minor + ' / ' + d.major + ' days'], ['Copyediting and production', d.production + ' days']].map(r => `<tr><td>${r[0]}</td><td>${r[1]}</td></tr>`))}`)}
      ${U.card('Still to be decided by the Editorial Board', `<ul><li>The final word limit for each article type</li><li>The reference style</li><li>Whether authors may post preprints</li><li>Any article fee and the rules for waiving it</li></ul>`)}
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
    const dr = '<span class="chip amber">Draft: needs approval from the University</span>';
    return `<h1>Policies</h1>${U.notice('warn', 'This text is a working draft for the Editor-in-Chief and the University to review. It is not yet an approved policy. Where a rule describes something the system already does, we say so.')}
      ${U.card('Ownership and editorial independence ' + dr, `<p>The University of Kigali owns the journal and provides its infrastructure, legal identity, funding and accountability. It does not take part in any decision to accept or reject a particular paper. The Editor-in-Chief carries final academic responsibility, advised by the editorial board.</p><ul><li>A paper written by the Editor-in-Chief, by senior University management or by an editorial board member is handled by an independent editor who has no conflict of interest.</li><li>University management sees aggregate figures only. It never sees reviewer reports or the editors' deliberations.</li><li>Reviewer identities are not shown to authors, and no one outside the editorial office can read the review trail of a paper.</li></ul>`)}
      ${U.card('Who decides what ' + dr, `<p>Some steps are always taken by a person. Others the system does by itself, and the Editor-in-Chief can switch each of them off under Admin.</p><p><strong>Always a person:</strong> whether a paper fits the journal and goes to review, which reviewers are invited, any decision where the reviewers disagree or the evidence is thin, a third round, misconduct findings, and corrections, expressions of concern and retractions.</p><p><strong>The system, unless switched off:</strong> technical checks, reminders and escalations, a decision when the reviewers agree, starting production after acceptance, and publication once the author has approved the proof.</p><p>The original concept note asked for an editor to make every formal decision and to approve publication. The automatic decision and publication steps go further than that, so the Editor-in-Chief and the University need to confirm that they should stay on.</p>`)}
      ${U.card('Authorship, conflicts of interest and funding ' + dr, `<ul><li><strong>Authorship.</strong> Everyone listed made a substantial contribution and agrees to the submission. Each author's role is recorded using the CRediT roles. Changes to the author list after submission are made in writing and approved by the editor.</li><li><strong>Conflicts.</strong> Authors, reviewers and editors declare anything that could look like a bias, including a link to an editor or to a reviewer an author suggests. The system blocks a reviewer from an author's own institution.</li><li><strong>Funding.</strong> Every submission states its funding, or says there is none. A funder's name appears in the published paper and is not used to choose reviewers.</li><li><strong>Citation manipulation and duplicate submission.</strong> Citations added only to raise someone's numbers, and papers sent to more than one journal at once, are treated as misconduct.</li></ul>`)}
      ${U.card('Special issues, advertising and sponsorship ' + dr, `<ul><li><strong>Special issues.</strong> Guest editors are appointed by the Editor-in-Chief, and every paper in a special issue goes through the same review as any other. A guest editor does not handle their own paper.</li><li><strong>Advertising and sponsorship.</strong> The journal carries no advertising at present. Any sponsor is named, and sponsorship never buys a place for a paper or a say in a decision.</li></ul>`)}
      ${U.card('Peer review ' + dr, `<ul><li><strong>Double-anonymous.</strong> Reviewers do not see who wrote the paper, and authors never see who reviewed it.</li><li><strong>Who reviews.</strong> Reviewers come from outside the editorial team, as DOAJ best practice expects. Editors cannot handle a paper when they have a conflict of interest, and the system blocks a reviewer from the author's own institution. The Editor-in-Chief handles papers written by editorial board members.</li><li><strong>Workload and timing.</strong> No reviewer is given more than 3 active reviews. Invitation links expire and work for one reviewer only, and a reviewer can decline without signing in. Reminders go out 3 days before the deadline, on the day, and again 1, 3 and 7 days after it.</li><li><strong>Decisions.</strong> When the reviewers agree, the system issues the decision straight away by a fixed, published rule: accept if every report says accept and the average score is at least 3.5, reject if every report says reject, and a minor or major revision when the reports ask for one. The letter quotes the reviewers' comments and says it was issued automatically. Anything else waits for the handling editor or the Editor-in-Chief: a split between accept and reject, fewer than two reports, a low-scoring accept, or a third round. Authors can write to the editorial office to have a human editor look again. This rule is proposed and needs the Editor-in-Chief's sign-off. If we publish editorials or invited commentary without outside review, we will label them clearly.</li></ul>`)}
      ${U.card('Publication ethics ' + dr, `<p>We follow COPE guidance. The Editor-in-Chief handles authorship disputes, duplicate submission, plagiarism, fabricated data and reviewer misconduct as logged cases.</p><ul><li><strong>Correction.</strong> Used when there is an error that does not undermine the findings. The notice is linked to the original article.</li><li><strong>Expression of concern.</strong> Used when the evidence of a problem is not conclusive, or while an investigation is still running.</li><li><strong>Retraction.</strong> Used when the findings can no longer be relied on. The article stays online, marked as retracted, with a notice that explains why. We never remove or change a published article quietly.</li><li><strong>Appeals.</strong> An author may appeal a decision in writing to the Editor-in-Chief. An appeal against the Editor-in-Chief's own decision goes to a board member who was not involved. The time limit and the number of appeals are still to be set.</li></ul>`)}
      ${U.card('Use of artificial intelligence ' + dr, `<p><strong>Authors</strong> name the tool, say what they used it for and explain how they checked the output. AI cannot be an author, and generative AI may not create or change images.</p><p><strong>Reviewers</strong> must not upload a manuscript, or any part of one, to an AI tool, and must not use AI to judge it.</p><p><strong>The journal itself</strong> uses AI only to help editors, with a scope hint, a check of references and DOIs, and suggestions for reviewers. It never accepts or rejects a paper. By default no manuscript text leaves our server. The one optional outside call looks up DOI numbers only, and it stays off unless both the server setting and the journal setting are switched on. Each AI-assisted action is logged, and the editor records whether they accepted it.</p>`)}
      ${U.card('Fees, licensing and rights ' + dr, `<ul><li><strong>Fees.</strong> There is no article processing charge at present. If one is introduced, we will publish the amount, the waiver rules and how to apply before it takes effect, and fees will not influence any decision.</li><li><strong>Licence.</strong> ${esc(C.journal.license)}. Authors keep their copyright.</li><li><strong>Text and data mining.</strong> Allowed under the licence, with credit to the source.</li><li><strong>Preservation and discovery.</strong> The live system registers DOIs with Crossref and supports OAI-PMH harvesting and Google Scholar metadata.</li></ul>`)}
      ${U.card('Privacy ' + dr, `<p>The live system has to comply with Rwanda's Law No. 058/2021 on the protection of personal data and privacy, and with international rules where they apply. Reviewers receive a copy of each file with author-identifying properties removed. Administrators see metadata only, and any access to confidential content is logged. This prototype stores nothing outside your browser.</p>`)}`;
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
    return `<p class="eyebrow">Digital portals</p><h1>Portals</h1>${U.notice('warn', '<strong>Demo sign-in.</strong> Choose a portal to explore it as a fictional user. The production system uses verified email, ORCID, MFA and role-based access. This prototype does <em>not</em> provide real authentication or security.')}
      <div class="portal-grid">${P.map(([k, name, desc, uid, to]) => `<section class="portal-card"><svg class="picon" viewBox="0 0 24 24" width="30" height="30" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICON[k]}</svg><h2>${esc(name)}</h2><p>${esc(desc)}</p>${uid ? `<button class="btn primary" data-act="signin" data-uid="${uid}" data-go="${to}">Open as ${esc(J.user(uid).name)}</button>` : `<a class="btn primary" href="${to}">Open public portal</a>`}</section>`).join('')}</div>
      ${me ? `<p>Signed in as <strong>${esc(me.name)}</strong> (${esc(me.role)}). <a href="#/dash">Go to dashboard</a></p>` : '<p>New here? <a href="#/signup">Create an account</a>.</p>'}`;
  };

  R.notfound = () => `<h1>Page not found</h1><p><a href="#/">Return to the journal home</a></p>`;
})();
