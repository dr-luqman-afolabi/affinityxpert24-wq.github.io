/* Signed-in portals: Author, Reviewer, Editorial, Admin, Analytics. DEMO ONLY (no real authentication). */
(function () {
  'use strict';
  const J = window.JETED, U = J.ui, R = U.routes, esc = U.esc, C = J.config;
  const me = () => J.me();
  const need = (...roles) => { const u = me(); if (!u) return U.notice('warn', 'Please <a href="#/portal">sign in with a demo account</a> or <a href="#/signup">create an account</a>.'); if (roles.length && !roles.includes(u.role)) return U.notice('err', 'Your role (' + esc(u.role) + ') cannot open this page.'); return null; };
  const nameOf = id => (J.user(id) || { name: 'Unassigned' }).name;
  const GROUPS = { review: ['EDITORIAL_SCREENING', 'TECHNICAL_CHECK', 'EDITOR_ASSIGNED', 'REVIEWERS_INVITED', 'IN_REVIEW', 'DECISION_PENDING', 'REVISION_SUBMITTED'] };
  const ui = U.state = { filter: 'all', q: '', overdueOnly: false };

  /* ---------- sign up / verify ---------- */
  R.signup = function () {
    return `<h1>Create an account</h1>${U.notice('info', '<strong>Prototype signup.</strong> No password is collected or stored here. In the production system you will also set a password (with a breached-password check) and ORCID will be linked through ORCID’s own sign-in. The verification email is <em>simulated</em>: open the <a href="#/outbox">Outbox</a> after signing up.')}
      <form class="card form" data-form="signup" novalidate>
        <label>Full name<input name="name" required autocomplete="name"></label>
        <label>Email address<input name="email" type="email" required autocomplete="email"></label>
        <label>Institutional affiliation<input name="affiliation" required placeholder="e.g. University of Kigali"></label>
        <label>ORCID iD (optional)<input name="orcid" placeholder="0000-0002-1825-0097" inputmode="numeric"></label>
        <fieldset><legend>I am registering as</legend>
          <label class="inline"><input type="radio" name="role" value="author" checked> Author (submit manuscripts)</label>
          <label class="inline"><input type="radio" name="role" value="reviewer"> Reviewer volunteer (expertise below; editors decide on invitations)</label></fieldset>
        <label>Expertise keywords (reviewers; comma-separated)<input name="keywords" placeholder="fintech, trade, productivity"></label>
        <label class="inline"><input type="checkbox" name="agree"> I accept the <a href="#/policies">privacy and publication-ethics terms</a>.</label>
        <p><button class="btn primary" type="submit">Create account</button></p></form>`;
  };
  R.verify = function ([token]) {
    try { const u = J.verifyEmail(token); return `<h1>Email verified</h1><p>Welcome, ${esc(u.name)}. You are signed in.</p><p><a class="btn primary" href="#/dash">Go to your dashboard</a></p>`; }
    catch (e) { return `<h1>Verification failed</h1>${U.notice('err', esc(e.message))}`; }
  };

  /* ---------- dashboards ---------- */
  const grp = m => (m.state === 'PUBLISHED' ? 'pub' : ['MINOR_REVISION', 'MAJOR_REVISION'].includes(m.state) ? 'rev' : ['REJECTED', 'WITHDRAWN', 'DRAFT'].includes(m.state) ? 'x' : ['ACCEPTED', 'IN_PRODUCTION', 'PROOFING', 'SCHEDULED'].includes(m.state) ? 'acc' : 'review');
  function nextLine(m) {
    const it = J.dueItems(m).filter(i => i.ownerRole === 'author').concat(J.dueItems(m).filter(i => i.ownerRole !== 'reviewer' && i.ownerRole !== 'author'))[0];
    if (m.state === 'DRAFT') return 'Finish and submit your draft';
    if (['MINOR_REVISION', 'MAJOR_REVISION'].includes(m.state)) return 'Your action: submit revision by ' + U.fd(it && it.dueAt);
    if (m.state === 'PROOFING') return 'Your action: approve proofs';
    if (J.TERMINAL.includes(m.state)) return 'n/a';
    return 'With the journal' + (it ? ' · target ' + U.fd(it.dueAt) : '');
  }
  function authorDash(u) {
    const mine = J.visibleMs(u), c = k => mine.filter(m => grp(m) === k).length;
    return `<h1>Author Portal</h1><div class="stats">${U.stat(mine.filter(m => m.state !== 'DRAFT').length, 'Submitted')}${U.stat(c('review'), 'Under review')}${U.stat(c('rev'), 'Revision required', c('rev') ? 'warn' : '')}${U.stat(c('pub'), 'Published')}</div>
      <p><button class="btn primary" data-act="newdraft">+ New submission</button></p>
      ${U.card('My manuscripts', U.table(['Tracking no.', 'Title', 'Status', 'Next'], mine.map(m => `<tr><td>${esc(m.tracking || 'Draft')}</td><td><a href="#/${m.state === 'DRAFT' ? 'submit' : 'ms'}/${m.id}">${esc(m.title || '(untitled draft)')}</a></td><td>${U.pill(m.state)}</td><td>${esc(nextLine(m))}</td></tr>`)))}`;
  }
  function reviewerDash(u) {
    const mine = J.state.manuscripts.flatMap(m => m.reviews.filter(r => r.reviewerId === u.id).map(r => ({ m, r })));
    const row = ({ m, r }) => { const it = J.dueItems(m).find(i => i.short.endsWith(r.id)); const st = it ? J.itemStatus(it) : null; return `<tr><td>${esc(m.tracking)}</td><td><a href="#/review/${r.id}">${esc(m.title)}</a></td><td>${esc(r.status)}</td><td>${it ? esc(U.fd(it.dueAt)) + ' ' + U.chip(st.level, st.label) : 'n/a'}</td></tr>`; };
    const act = mine.filter(x => ['invited', 'accepted'].includes(x.r.status) && !J.TERMINAL.includes(x.m.state)), done = mine.filter(x => !act.includes(x));
    return `<h1>Reviewer Portal</h1><div class="stats">${U.stat(act.filter(x => x.r.status === 'invited').length, 'Invitations awaiting reply')}${U.stat(act.filter(x => x.r.status === 'accepted').length, 'Reviews in progress')}${U.stat(done.filter(x => x.r.status === 'submitted').length, 'Reports submitted')}</div>
      ${U.card('Active', U.table(['Tracking no.', 'Manuscript', 'Status', 'Due'], act.map(row)))}${U.card('History', U.table(['Tracking no.', 'Manuscript', 'Status', 'Due'], done.map(row)))}`;
  }
  function filtered(u) {
    let list = J.visibleMs(u); const st = J.stats(); const od = new Set(st.overdue.map(i => i.msId));
    if (ui.filter !== 'all') list = list.filter(m => (ui.filter === 'unassigned' ? !m.editorId : ui.filter === 'terminal' ? J.TERMINAL.includes(m.state) : m.state === ui.filter));
    if (ui.q) list = list.filter(m => (m.title + m.tracking + m.keywords.join(' ')).toLowerCase().includes(ui.q.toLowerCase()));
    if (ui.overdueOnly) list = list.filter(m => od.has(m.id));
    return { list, od };
  }
  function editorDash(u) {
    const all = J.visibleMs(u), s = J.stats(), { list, od } = filtered(u), mineOver = s.overdue.filter(i => all.some(m => m.id === i.msId));
    const opts = [['all', 'All statuses'], ['unassigned', 'Unassigned'], ['EDITORIAL_SCREENING', 'Screening'], ['REVIEWERS_INVITED', 'Reviewers invited'], ['IN_REVIEW', 'Under review'], ['DECISION_PENDING', 'Decision pending'], ['REVISION_SUBMITTED', 'Revision submitted'], ['IN_PRODUCTION', 'In production'], ['terminal', 'Closed']];
    return `<h1>${u.role === 'eic' ? 'Editor-in-Chief' : 'Editorial'} Portal</h1><div class="stats">${U.stat(all.filter(m => !J.TERMINAL.includes(m.state)).length, 'Active manuscripts')}${U.stat(all.filter(m => m.state === 'DECISION_PENDING').length, 'Awaiting decision')}${U.stat(mineOver.length, 'Overdue items', mineOver.length ? 'warn' : '')}${U.stat(all.filter(m => ['TECHNICAL_CHECK', 'EDITORIAL_SCREENING'].includes(m.state)).length, 'In screening')}</div>
      ${mineOver.length ? U.card('Needs attention', U.table(['Manuscript', 'Item', 'Owner', 'Status'], mineOver.map(i => `<tr><td><a href="#/ms/${i.msId}">${esc(i.ms.tracking)}</a></td><td>${esc(i.label)}</td><td>${esc(i.ownerId ? nameOf(i.ownerId) : i.ownerRole)}</td><td>${U.chip(i.st.level, i.st.label)}</td></tr>`)), 'attn') : ''}
      ${U.card('Editorial queue', `<div class="filters"><label>Status <select data-filter="filter">${opts.map(([v, l]) => `<option value="${v}"${ui.filter === v ? ' selected' : ''}>${l}</option>`).join('')}</select></label><label>Search <input data-filter="q" value="${esc(ui.q)}" placeholder="title, number, keyword"></label><label class="inline"><input type="checkbox" data-filter="overdueOnly"${ui.overdueOnly ? ' checked' : ''}> Overdue only</label></div>` + U.table(['Tracking no.', 'Title', 'Status', 'Editor', 'Age', ''], list.map(m => `<tr><td>${esc(m.tracking)}</td><td><a href="#/ms/${m.id}">${esc(m.title)}</a></td><td>${U.pill(m.state)}</td><td>${esc(m.editorId ? nameOf(m.editorId) : 'Unassigned')}</td><td>${U.days(J.now() - (m.milestones.received || m.stateAt))}d</td><td>${od.has(m.id) ? U.chip('red', 'overdue') : ''}</td></tr>`)))}`;
  }
  function adminDash(u) {
    const ms = J.visibleMs(u), a = J.verifyAudit();
    return `<h1>Admin Portal</h1><div class="stats">${U.stat(J.state.users.length, 'Users')}${U.stat(ms.length, 'Manuscripts (metadata only)')}${U.stat(J.state.audit.length, 'Audit entries')}${U.stat(a.ok ? 'Intact' : 'BROKEN', 'Audit chain', a.ok ? '' : 'warn')}</div>
      ${U.notice('info', 'Platform administrators see <strong>metadata only</strong>. Manuscript content and reviewer/author identities require a logged “break-glass” request with a reason; the Editor-in-Chief is notified.')}
      ${U.card('Manuscripts (metadata)', U.table(['Tracking no.', 'Status', 'Received', 'Round', ''], ms.map(m => `<tr><td>${esc(m.tracking)}</td><td>${U.pill(m.state)}</td><td>${esc(U.fd(m.milestones.received))}</td><td>${m.round}</td><td><a href="#/ms/${m.id}">Open</a></td></tr>`)))}
      <p><a class="btn" href="#/admin">Settings and users</a> <a class="btn" href="#/audit">Audit log</a> <a class="btn" href="#/analytics">Analytics</a></p>`;
  }
  R.dash = function () { const bad = need(); if (bad) return bad; const u = me(); return { author: authorDash, reviewer: reviewerDash, editor: editorDash, eic: editorDash, admin: adminDash }[u.role](u); };

  /* ---------- submission wizard ---------- */
  R.submit = function ([id]) {
    const bad = need('author'); if (bad) return bad; const ms = J.ms(id); if (!ms || ms.submitterId !== me().id || ms.state !== 'DRAFT') return U.notice('err', 'This draft is not available.');
    const st = ms.wizardStep || 1, steps = ['Details', 'Authors', 'Files', 'Declarations', 'Review & submit'];
    const nav = `<ol class="wiz">${steps.map((s, i) => `<li class="${i + 1 === st ? 'cur' : i + 1 < st ? 'done' : ''}"><button type="button" data-act="wizgo" data-step="${i + 1}">${i + 1}. ${s}</button></li>`).join('')}</ol>`;
    let body = '';
    if (st === 1) body = `<label>Title<input data-bind="title" value="${esc(ms.title)}"></label><label>Abstract (min. 50 characters)<textarea data-bind="abstract" rows="7">${esc(ms.abstract)}</textarea></label><label>Keywords (comma-separated, at least 3)<input data-bind="keywords" value="${esc(ms.keywords.join(', '))}"></label><label>Subject area<select data-bind="subject"><option value="">Choose…</option>${C.journal.subjects.map(s => `<option${ms.subject === s ? ' selected' : ''}>${esc(s)}</option>`).join('')}</select></label><label>Article type<select data-bind="articleType"><option value="">Choose…</option>${C.journal.articleTypes.map(t => `<option value="${t.key}"${ms.articleType === t.key ? ' selected' : ''}>${esc(t.name)}${t.research ? '' : ' (not research)'}</option>`).join('')}</select></label><label>JEL codes (optional)<input data-bind="jel" value="${esc(ms.jel)}" placeholder="O12, L26"></label><label>Funding (or “none”)<input data-bind="funding" value="${esc(ms.funding)}"></label>`;
    if (st === 2) body = ms.authors.map((a, i) => `<fieldset class="author"><legend>Author ${i + 1}</legend><label>Name<input data-author="${i}.name" value="${esc(a.name)}"></label><label>Affiliation<input data-author="${i}.affiliation" value="${esc(a.affiliation)}"></label><label>Email<input data-author="${i}.email" value="${esc(a.email)}"></label><label>ORCID<input data-author="${i}.orcid" value="${esc(a.orcid)}"></label><label>Country of the institution<select data-author="${i}.country"><option value="">Choose a country</option>${Object.entries(C.countries).map(([k, n]) => `<option value="${k}"${a.country === k ? ' selected' : ''}>${esc(n)}</option>`).join('')}</select></label><label>ROR id (optional)<input data-author="${i}.ror" value="${esc(a.ror || '')}" placeholder="e.g. 03vek6s52" aria-describedby="ror-help-${i}"><small id="ror-help-${i}" class="muted">The Research Organization Registry id of your institution, from ror.org. Leave blank if you do not know it.</small></label><label class="inline"><input type="radio" name="corr" data-act="corr" data-i="${i}"${a.corresponding ? ' checked' : ''}> Corresponding author</label>${i ? `<button class="btn ghost" data-act="rmauthor" data-i="${i}">Remove</button>` : ''}</fieldset>`).join('') + `<p><button class="btn" data-act="addauthor">+ Add co-author</button></p><label>Suggested reviewers (advisory; optional)<input data-bind="suggestedReviewers" value="${esc(ms.suggestedReviewers)}"></label><label>Reviewers to exclude (optional)<input data-bind="excludedReviewers" value="${esc(ms.excludedReviewers)}"></label>`;
    if (st === 3) { const aw = J.anonymityWarnings(ms); body = `<p>Allowed: ${C.limits.allowedExt.map(e => '.' + e).join(', ')} · max ${C.limits.maxFileMB} MB. A SHA-256 checksum is computed in your browser; file contents are <strong>not</strong> uploaded or stored in this prototype.</p><div class="uploadrow"><label>File type<select id="filekind"><option value="manuscript">Anonymised manuscript (required)</option><option value="titlepage">Title page</option><option value="cover">Cover letter</option><option value="dataset">Dataset</option><option value="supplementary">Supplementary file</option></select></label><label>Choose file<input type="file" id="filein" data-act-change="upload"></label></div>${U.table(['Type', 'Name', 'Ver.', 'Size', 'SHA-256', 'Scan'], ms.files.map(f => `<tr><td>${esc(f.kind)}</td><td>${esc(f.name)}</td><td>v${f.version}</td><td>${U.size(f.size)}</td><td><code>${esc(f.sha256.slice(0, 16))}…</code></td><td>${U.chip('grey', 'not scanned (stub)')}</td></tr>`))}${aw.length ? U.notice('warn', '<strong>Anonymisation check:</strong><ul>' + aw.map(w => `<li>${esc(w)}</li>`).join('') + '</ul>The reviewer copy must not reveal author identity.') : ''}`; }
    if (st === 4) body = J.DECLS.map(([k, t]) => `<label class="inline"><input type="checkbox" data-decl="${k}"${ms.declarations[k] ? ' checked' : ''}> ${esc(t)}</label>`).join('');
    if (st === 5) { const p = J.validateSubmission(ms), aw = J.anonymityWarnings(ms), sc = J.scopeCheck(ms); body = (p.length ? U.notice('warn', '<strong>Before you can submit:</strong><ul>' + p.map(x => `<li>${esc(x)}</li>`).join('') + '</ul>') : U.notice('ok', 'Everything required is complete.')) + (aw.length ? U.notice('warn', 'Anonymity warnings: ' + esc(aw.join(' '))) : '') + (sc.flag ? U.notice('warn', 'Scope hint: few JETED scope terms matched. This is advisory; the editor decides.') : '') + `<p><button class="btn primary" data-act="submitms" data-id="${ms.id}">Submit manuscript</button></p><p class="muted">On submission you receive a tracking number and an immediate acknowledgement. Automated technical checks run straight away.</p>`; }
    return `<h1>New submission</h1>${ms.returnedReason ? U.notice('warn', '<strong>Returned by the editor:</strong> ' + esc(ms.returnedReason)) : ''}${nav}<form class="card form" data-noop>${body}</form><p><button class="btn" data-act="wizgo" data-step="${Math.max(1, st - 1)}">← Back</button> <button class="btn primary" data-act="wizgo" data-step="${Math.min(5, st + 1)}">Next →</button> <span class="muted">Drafts autosave.</span></p>`;
  };

  /* ---------- manuscript workspace ---------- */
  const filesTable = (ms, ids) => U.table(['Type', 'Name', 'Ver.', 'Round', 'Uploaded', 'SHA-256'], ms.files.filter(f => !ids || ids.includes(f.kind)).map(f => `<tr><td>${esc(f.kind)}</td><td>${esc(f.name)}</td><td>v${f.version}</td><td>${f.round}</td><td>${esc(U.fd(f.uploadedAt))}</td><td><code>${esc(f.sha256.slice(0, 12))}…</code></td></tr>`));
  const timeline = (ms, full) => `<ol class="tl">${ms.timeline.slice().reverse().map(e => `<li><time>${esc(U.fdt(e.at))}</time> ${esc(J.STATE_LABEL[e.from] || e.from)} → <strong>${esc(J.STATE_LABEL[e.to])}</strong>${full ? ` <span class="muted">by ${esc(e.role)}${e.actorId ? ' (' + esc(nameOf(e.actorId)) + ')' : ''}${e.note ? ': ' + esc(e.note) : ''}</span>` : ''}</li>`).join('')}</ol>`;
  const dueTable = (ms, canExtend) => U.table(['Item', 'Owner', 'Due', 'Status', ''], J.dueItems(ms).map(i => { const st = J.itemStatus(i); return `<tr><td>${esc(i.label)}</td><td>${esc(i.ownerId ? nameOf(i.ownerId) : i.ownerRole)}</td><td>${esc(U.fd(i.dueAt))}</td><td>${U.chip(st.level, st.label)}</td><td>${canExtend ? `<button class="btn ghost" data-act="extend" data-id="${ms.id}" data-short="${esc(i.short)}">Extend…</button>` : ''}</td></tr>`; }));

  function msAuthor(ms) {
    const v = J.authorView(ms), due = J.dueItems(ms), decisions = ms.decisions.filter(d => d.type !== 'DESK_REJECT' || true);
    const revising = ['MINOR_REVISION', 'MAJOR_REVISION'].includes(ms.state), revFiles = ms.files.filter(f => f.round === ms.round + 1);
    const revDue = due.find(i => i.short === 'revision');
    return `<p><a href="#/dash">← Dashboard</a></p><h1>${esc(ms.title)}</h1><p><strong>${esc(ms.tracking)}</strong> ${U.pill(ms.state)}</p>
      ${U.card('Progress', U.tracker(ms) + (ms.state === 'WITHDRAWN' ? U.notice('warn', 'You withdrew this manuscript.') : '') + (['IN_REVIEW', 'REVIEWERS_INVITED', 'DECISION_PENDING', 'REVISION_SUBMITTED'].includes(ms.state) ? `<p class="progress">Reviewers confirmed: <strong>${v.reviewersAssigned}</strong> · Invitations pending: <strong>${v.invitationsPending}</strong> · Reports received: <strong>${v.reportsReceived}</strong>${v.daysInReview != null ? ' · Days in review: <strong>' + v.daysInReview + '</strong>' : ''}</p><p class="muted">Reviewer identities are never shown to authors (double-anonymous review).</p>` : ''))}
      ${ms.techCheck && ms.state !== 'DRAFT' ? U.card('Automated checks on submission', `<ul class="checks">${ms.techCheck.checks.map(c => `<li class="${c.pass === true ? 'ok' : c.pass === false ? 'bad' : 'na'}">${c.pass === true ? '✓' : c.pass === false ? '✗' : '•'} ${esc(c.label)}${c.detail ? ': ' + esc(c.detail) : ''}</li>`).join('')}</ul>`) : ''}
      ${decisions.length ? U.card('Editorial decisions', decisions.map(d => `<div class="letter"><p class="muted">${esc(U.fd(d.at))} · ${esc(d.type === 'DESK_REJECT' ? 'Desk rejection' : d.type)}${d.auto ? ' (automatic, from the reviewers\' recommendations)' : ''}</p><pre>${esc(d.letter)}</pre></div>`).join('')) : ''}
      ${revising ? U.card('Submit your revision' + (revDue ? ', due ' + esc(U.fd(revDue.dueAt)) : ''), `<p>Upload the revised manuscript, then write a point-by-point response.</p><label>Revised manuscript<input type="file" id="revfile" data-act-change="uploadrev"></label>${revFiles.length ? '<p>' + revFiles.map(f => '✓ ' + esc(f.name) + ' (v' + f.version + ')').join('<br>') + '</p>' : ''}<label>Response to reviewers and editor<textarea id="revresp" rows="6"></textarea></label><p><button class="btn primary" data-act="submitrev" data-id="${ms.id}">Submit revision</button></p>`, 'attn') : ''}
      ${ms.state === 'PROOFING' ? U.card('Proofs', ms.production.proofApproved ? '<p>You approved the proofs. Thank you.</p>' : `<p>Please check your proofs.</p><p><button class="btn primary" data-act="approveproof" data-id="${ms.id}">Approve proofs</button></p>`, 'attn') : ''}
      ${ms.state === 'PUBLISHED' ? U.card('Published', `<p><a class="btn primary" href="#/article/${ms.articleId}">View your article</a></p>`) : ''}
      ${U.card('Files and versions', filesTable(ms))}${ms.messages.length ? U.card('Messages from the editorial office', ms.messages.map(m => `<p><span class="muted">${esc(U.fd(m.at))}</span><br>${esc(m.text)}</p>`).join('')) : ''}
      ${U.card('History', timeline(ms, false))}
      ${J.TRANS[ms.state] && J.TRANS[ms.state].WITHDRAWN ? U.card('Withdraw', `<label>Reason<input id="wdreason"></label><p><button class="btn danger" data-act="withdraw" data-id="${ms.id}">Withdraw manuscript</button></p>`) : ''}`;
  }

  function letterTemplate(ms, type) {
    const rs = ms.reviews.filter(r => r.round === ms.round && r.status === 'submitted'), u = J.me();
    const head = { accept: 'we are pleased to accept your manuscript for publication', minor: 'we invite you to submit a minor revision', major: 'we invite you to submit a major revision', reject: 'we regret that we cannot accept your manuscript for publication' }[type];
    const next = { accept: 'The production team will contact you with proofs.', minor: 'Please submit within ' + J.state.settings.deadlines.minor + ' days.', major: 'Please submit within ' + J.state.settings.deadlines.major + ' days with a point-by-point response.', reject: 'Thank you for considering ' + C.journal.short + '.' }[type];
    return `Dear ${ms.authors.find(a => a.corresponding).name},\n\nThank you for submitting "${ms.title}" (${ms.tracking}). Following peer review, ${head}.\n\n` + rs.map((r, i) => `Reviewer ${i + 1}: ${r.report.toAuthor}`).join('\n\n') + `\n\n${next}\n\nKind regards,\n${u.name}\n${C.journal.short}`;
  }

  function reviewsTable(ms, canSee) {
    return U.table(['Reviewer', 'Round', 'Status', 'Due', 'Recommendation', ''], ms.reviews.map(r => { const it = J.dueItems(ms).find(i => i.short.endsWith(r.id)), st = it && J.itemStatus(it); return `<tr><td>${esc(canSee ? nameOf(r.reviewerId) : 'Reviewer')}<br><small class="muted">${esc(J.user(r.reviewerId).affiliation)}</small></td><td>${r.round}</td><td>${esc(r.status)}</td><td>${it ? esc(U.fd(it.dueAt)) + ' ' + U.chip(st.level, st.label) : 'n/a'}</td><td>${r.report ? esc(r.report.rec) : 'n/a'}</td><td>${r.report ? `<button class="btn ghost" data-act="toggle" data-target="rep-${r.id}">Read</button>` : ''}</td></tr>${r.report ? `<tr id="rep-${r.id}" hidden><td colspan="6"><p><strong>Scores:</strong> ${Object.entries(r.report.scores || {}).map(([k, v]) => esc(k) + ' ' + v + '/5').join(' · ')}</p><p><strong>To author:</strong> ${esc(r.report.toAuthor)}</p><p><strong>Confidential to editor:</strong> ${esc(r.report.toEditor || 'nothing')}</p></td></tr>` : ''}`; }));
  }

  function msEditor(ms, u) {
    const can = p => J.can(u.role, p), a = ms.authors.map(x => `${esc(x.name)} (${esc(x.affiliation)})`).join('; ');
    let work = '';
    if (['TECHNICAL_CHECK', 'EDITORIAL_SCREENING'].includes(ms.state)) {
      const sc = J.scopeCheck(ms), passed = ms.screening && ms.screening.passedAt;
      work = U.card('Editorial screening', (ms.techCheck ? `<ul class="checks">${ms.techCheck.checks.map(c => `<li class="${c.pass === true ? 'ok' : c.pass === false ? 'bad' : 'na'}">${c.pass === true ? '✓' : c.pass === false ? '✗' : '•'} ${esc(c.label)}${c.detail ? ': ' + esc(c.detail) : ''}</li>`).join('')}</ul>` : '') +
        U.notice('info', '<strong>AI-assisted scope hint (advisory, local):</strong> ' + (sc.flag ? 'few scope terms matched' : 'matched ' + esc(sc.hits.join(', '))) + '. You decide.') +
        (passed ? '<p>✓ Screening passed on ' + esc(U.fd(ms.screening.passedAt)) + '.</p>' : `<div class="form"><label class="inline"><input type="checkbox" id="sc-scope"> Within scope</label><label class="inline"><input type="checkbox" id="sc-format"> Format acceptable</label><label>Similarity score % (recorded manually because no service is connected)<input id="sc-sim" type="number" min="0" max="100"></label><p><button class="btn primary" data-act="screenpass" data-id="${ms.id}">Pass screening</button></p><label>Reason (desk reject or return to author)<input id="sc-reason"></label><p><button class="btn danger" data-act="deskreject" data-id="${ms.id}">Desk reject</button> <button class="btn" data-act="returnauthor" data-id="${ms.id}">Return to author</button></p></div>`) +
        (passed && ms.state === 'EDITORIAL_SCREENING' ? (can('assign') ? `<div class="form"><h3>Assign handling editor</h3>${(() => { const sug = J.suggestEditor(ms); return sug ? '<p class="muted">Suggested (lowest workload, no conflict): <strong>' + esc(sug.name) + '</strong></p>' : ''; })()}<label>Editor<select id="assign-ed">${J.state.users.filter(x => x.role === 'editor').map(x => `<option value="${x.id}">${esc(x.name)} (${esc(x.affiliation)})</option>`).join('')}</select></label><p><button class="btn primary" data-act="assign" data-id="${ms.id}">Assign</button></p></div>` : '<p class="muted">Waiting for the Editor-in-Chief to assign a handling editor.</p>') : ''));
    }
    if (['EDITOR_ASSIGNED', 'REVIEWERS_INVITED', 'IN_REVIEW'].includes(ms.state)) {
      const sug = J.suggestReviewers(ms).slice(0, 5);
      work = U.card('Reviewers', reviewsTable(ms, can('identity.reviewer'))) + U.card('Invite reviewers <span class="chip grey">AI-assisted · advisory · local</span>', U.table(['Candidate', 'Match', 'Load', 'Conflicts', ''], sug.map(s => `<tr><td>${esc(s.rv.name)}<br><small class="muted">${esc(s.rv.affiliation)}</small></td><td>${s.matched.length ? esc(s.matched.join(', ')) : 'n/a'}</td><td>${s.load}/${C.limits.reviewerCap}</td><td>${s.coi.length ? U.chip('red', s.coi.join('; ')) : U.chip('green', 'none found')}</td><td><button class="btn" data-act="invite" data-id="${ms.id}" data-rv="${s.rv.id}"${s.coi.length ? ' disabled' : ''}>Invite</button></td></tr>`)) + `<p><button class="btn primary" data-act="autoinvite" data-id="${ms.id}">Auto-invite top 2 eligible</button> <span class="muted">Suggestions use keyword overlap only; no manuscript text leaves this browser.</span></p>`);
    }
    if (ms.state === 'DECISION_PENDING') work = U.card('Reviewer reports', reviewsTable(ms, true)) + U.card('Editorial decision', `<div class="form"><label>Decision<select id="dec-type"><option value="accept">Accept</option><option value="minor">Minor revision</option><option value="major">Major revision</option><option value="reject">Reject</option></select></label><p><button class="btn ghost" data-act="draftletter" data-id="${ms.id}">Draft letter from template</button></p><label>Decision letter (sent to the author)<textarea id="dec-letter" rows="10"></textarea></label><p><button class="btn primary" data-act="decide" data-id="${ms.id}">Send decision</button></p><p class="muted">Decisions are always made by a human editor. AI never accepts or rejects.</p></div>`);
    if (ms.state === 'REVISION_SUBMITTED') work = U.card('Revision received', `<p>${esc(((ms.responses || []).slice(-1)[0] || {}).text || '')}</p>${filesTable(ms)}<p><button class="btn primary" data-act="rereview" data-id="${ms.id}">Send for re-review</button> <button class="btn" data-act="todecision" data-id="${ms.id}">Decide without re-review</button></p>`);
    if (ms.state === 'ACCEPTED') work = U.card('Production', `<p><button class="btn primary" data-act="prod" data-id="${ms.id}" data-step="start">Start production</button></p>`);
    if (ms.state === 'IN_PRODUCTION') work = U.card('Production', `<p>Copyediting is a human task (target ${J.state.settings.deadlines.production} days).</p><p><button class="btn primary" data-act="prod" data-id="${ms.id}" data-step="proof">Copyedit complete, send proofs to author</button></p>`);
    if (ms.state === 'PROOFING') work = U.card('Production', ms.production.proofApproved ? `<p>Author approved proofs.</p><p><button class="btn primary" data-act="prod" data-id="${ms.id}" data-step="schedule">Schedule for publication</button></p>` : '<p>Waiting for the author to approve proofs. Publication happens automatically after approval when the automatic-publication policy is on.</p>');
    if (ms.state === 'SCHEDULED') work = U.card('Publish', can('publish') ? `<label>Issue<select id="pub-issue">${J.state.issues.map(i => `<option value="${i.id}">${esc(i.label)}</option>`).join('')}</select></label><p><button class="btn primary" data-act="publish" data-id="${ms.id}">Publish</button></p>` : '<p>Waiting for the Editor-in-Chief.</p>');
    const flagged = ms.techCheck && ms.techCheck.hold.length ? U.notice('warn', '<strong>Automated checks flagged:</strong> ' + esc(ms.techCheck.hold.join('; '))) : '';
    return `<p><a href="#/dash">← Queue</a></p><h1>${esc(ms.title)}</h1><p><strong>${esc(ms.tracking)}</strong> ${U.pill(ms.state)} · Round ${ms.round} · Handling editor: ${esc(ms.editorId ? nameOf(ms.editorId) : 'unassigned')}</p>
      ${U.card('Progress', U.tracker(ms))}${flagged}${work}
      ${U.card('Deadlines', dueTable(ms, can('extend')))}
      ${U.card('Manuscript', `<p><strong>Authors:</strong> ${a}</p><p><strong>Subject:</strong> ${esc(ms.subject || 'not given')} · <strong>Funding:</strong> ${esc(ms.funding || 'not given')}</p><p>${esc(ms.abstract)}</p><p>${ms.keywords.map(k => `<span class="tag">${esc(k)}</span>`).join('')}</p>${filesTable(ms)}`)}
      ${U.card('Correspondence', ms.messages.map(m => `<p><span class="muted">${esc(U.fd(m.at))} · ${esc(nameOf(m.by))}</span><br>${esc(m.text)}</p>`).join('') + (can('message') ? `<label>Message to author<textarea id="msg-text" rows="3"></textarea></label><p><button class="btn" data-act="message" data-id="${ms.id}">Send</button></p>` : ''))}
      ${U.card('Timeline', timeline(ms, true))}
      ${U.card('Audit trail (this manuscript)', U.table(['#', 'When', 'Actor', 'Action', 'Detail'], J.state.audit.filter(e => e.entity === ms.tracking).slice(-15).reverse().map(e => `<tr><td>${e.seq}</td><td>${esc(U.fdt(e.at))}</td><td>${esc(e.role)}</td><td>${esc(e.action)}</td><td>${esc(e.detail)}</td></tr>`)))}`;
  }

  function msAdmin(ms) {
    const bg = ui.breakglass === ms.id;
    return `<p><a href="#/dash">← Admin</a></p><h1>${esc(ms.tracking)} ${U.pill(ms.state)}</h1>${U.card('Metadata only', `<p>Received ${esc(U.fd(ms.milestones.received))} · Round ${ms.round} · Editor: ${esc(ms.editorId ? nameOf(ms.editorId) : 'unassigned')}</p>${U.tracker(ms)}${dueTable(ms, false)}`)}
      ${bg ? U.card('Break-glass content (logged)', `<p><strong>${esc(ms.title)}</strong></p><p>${esc(ms.abstract)}</p><p class="muted">This access was recorded and the Editor-in-Chief was notified.</p>`) : U.card('Restricted content', `<p>Title, abstract and identities are hidden from platform administrators.</p><label>Reason for access<input id="bg-reason"></label><p><button class="btn danger" data-act="breakglass" data-id="${ms.id}">Break glass</button></p>`)}`;
  }

  R.ms = function ([id]) {
    const bad = need(); if (bad) return bad; const u = me(), ms = J.ms(id);
    if (!ms || !J.visibleMs(u).includes(ms)) return U.notice('err', 'Manuscript not found or not available to your role.');
    if (u.role === 'author') return msAuthor(ms); if (u.role === 'admin') return msAdmin(ms); if (u.role === 'reviewer') return R.dash();
    return msEditor(ms, u);
  };

  /* ---------- reviewer assignment page ---------- */
  R.review = function ([rid]) {
    const bad = need('reviewer'); if (bad) return bad; const u = me();
    const ms = J.state.manuscripts.find(m => m.reviews.some(r => r.id === rid)); const r = ms && ms.reviews.find(x => x.id === rid);
    if (!r || r.reviewerId !== u.id) return U.notice('err', 'Assignment not found.');
    const showAuthors = J.state.settings.reviewMode !== 'double';
    const files = ms.files.filter(f => ['manuscript', 'dataset', 'supplementary'].includes(f.kind) && f.round <= ms.round);
    const it = J.dueItems(ms).find(i => i.short.endsWith(r.id));
    let body;
    if (r.status === 'invited') body = U.card('Invitation', `<p><strong>${esc(ms.title)}</strong></p><p>${esc(ms.abstract)}</p><p>${ms.keywords.map(k => `<span class="tag">${esc(k)}</span>`).join('')}</p><p>Please reply by <strong>${esc(U.fd(it && it.dueAt))}</strong>. You will have ${J.state.settings.deadlines.review} days after accepting.</p><label>Reason for declining (optional)<input id="decline-reason"></label><p><button class="btn primary" data-act="accept" data-id="${r.id}">Accept</button> <button class="btn" data-act="decline" data-id="${r.id}">Decline</button></p>`);
    else if (r.status === 'accepted') body = U.card('Anonymised files', filesTable({ files }, ['manuscript', 'dataset', 'supplementary'])) + U.card('Review form' + (it ? ', due ' + esc(U.fd(it.dueAt)) : ''), `<div class="form">${['originality', 'methodology', 'significance', 'clarity'].map(k => `<label>${k[0].toUpperCase() + k.slice(1)} (1 is weak, 5 is strong)<select id="sc-${k}">${[1, 2, 3, 4, 5].map(n => `<option${n === 3 ? ' selected' : ''}>${n}</option>`).join('')}</select></label>`).join('')}<label>Comments to the author<textarea id="rv-author" rows="8"></textarea></label><label>Confidential comments to the editor<textarea id="rv-editor" rows="3"></textarea></label><label>Recommendation<select id="rv-rec"><option value="">Choose…</option><option value="accept">Accept</option><option value="minor">Minor revision</option><option value="major">Major revision</option><option value="reject">Reject</option></select></label><p><button class="btn primary" data-act="sendreview" data-id="${r.id}">Submit report</button></p></div>`);
    else body = U.card('Your assignment', `<p>Status: <strong>${esc(r.status)}</strong>.</p>` + (r.report ? `<p><strong>Your recommendation:</strong> ${esc(r.report.rec)}</p><pre>${esc(r.report.toAuthor)}</pre>` : ''));
    return `<p><a href="#/dash">← Reviewer Portal</a></p><h1>${esc(ms.title)}</h1><p>${esc(ms.tracking)} · ${showAuthors ? 'Authors: ' + U.authorsLine(ms.authors) : 'Author identities are hidden (double-anonymous review)'}</p>${body}`;
  };

  /* ---------- analytics ---------- */
  const bars = (data, fmt) => { const max = Math.max(1, ...data.map(d => d[1])); return `<div class="bars">${data.map(([l, v]) => `<div class="bar"><span class="bl">${esc(l)}</span><span class="bt"><i style="width:${Math.round((v / max) * 100)}%"></i></span><span class="bv">${esc(fmt ? fmt(v) : v)}</span></div>`).join('') || '<p class="muted">No data.</p>'}</div>`; };
  R.analytics = function () {
    const bad = need('editor', 'eic', 'admin'); if (bad) return bad; const s = J.stats();
    return `<h1>Analytics Portal</h1><div class="stats">${U.stat(s.total, 'Manuscripts')}${U.stat(s.acceptRate == null ? 'n/a' : Math.round(s.acceptRate * 100) + '%', 'Acceptance rate')}${U.stat(s.deskRate == null ? 'n/a' : Math.round(s.deskRate * 100) + '%', 'Desk-reject rate')}${U.stat(s.medianFirstDecision == null ? 'n/a' : Math.round(s.medianFirstDecision) + ' d', 'Median to first decision')}${U.stat(s.overdue.length, 'Overdue items', s.overdue.length ? 'warn' : '')}</div>
      ${U.card('Average days in each stage (bottlenecks)', bars(s.stageAvg.sort((a, b) => b.avg - a.avg).map(x => [J.STATE_LABEL[x.state], x.avg]), v => v.toFixed(1) + ' d'))}
      ${U.card('Submissions by month', bars(Object.entries(s.byMonth).sort()))}${U.card('By subject area', bars(Object.entries(s.bySubject)))}${U.card('Active manuscripts per handling editor', bars(Object.entries(s.byEditor).map(([id, n]) => [nameOf(id), n])))}
      ${U.card('Overdue items', U.table(['Manuscript', 'Item', 'Owner', 'Status'], s.overdue.map(i => `<tr><td><a href="#/ms/${i.msId}">${esc(i.ms.tracking)}</a></td><td>${esc(i.label)}</td><td>${esc(i.ownerId ? nameOf(i.ownerId) : i.ownerRole)}</td><td>${U.chip(i.st.level, i.st.label)}</td></tr>`)))}`;
  };

  /* ---------- admin: settings, users, AI log ---------- */

  /* Indexing readiness dashboard: monitors the measures indexes care about and checks each index's published criteria. It never contacts an index. */
  const LEVEL = { ok: ['green', 'On track'], watch: ['amber', 'Watch'], gap: ['red', 'Gap'], unknown: ['grey', 'Unknown'], not_connected: ['grey', 'Not connected'], met: ['green', 'Met'], not_met: ['red', 'Not met'] };
  const lv = k => U.chip(LEVEL[k][0], LEVEL[k][1]);
  const VCHIP = { gaps: ['red', 'Not ready'], confirm: ['amber', 'To confirm'], ready: ['green', 'Ready to apply'] };
  R.indexing = function () {
    const bad = need('eic', 'admin'); if (bad) return bad; const rep = J.indexingReport(), I = J.state.settings.indexing || {};
    const head = U.card('JETED indexing readiness', '<p>This dashboard checks the journal against the published requirements of each index, using data the system already holds. It does not contact any index and it cannot say a journal <em>will</em> be accepted: only the index decides. The requirements are summarised from public guidance and need re-checking against each index\'s own page before applying.</p>' + U.table(['Index', 'Stage', 'Readiness', 'Our progress', 'Open documents', 'Deadline'], rep.indexes.map(x => `<tr><td><strong>${esc(x.name)}</strong></td><td>${esc(x.stage)}</td><td>${U.chip(VCHIP[x.verdict][0], VCHIP[x.verdict][1])}</td><td>${esc(J.INDEX_STATUS[x.status])}${x.action ? '<br><span class="muted">' + esc(x.action) + (x.owner ? ' (' + esc(x.owner) + ')' : '') + '</span>' : ''}</td><td>${x.docs.length ? x.outstanding + ' of ' + x.docs.length : 'n/a'}</td><td>${x.deadline ? esc(x.deadline) + (x.overdue ? ' ' + U.chip('red', 'overdue') : '') : 'not set'}</td></tr>`)));
    const mon = U.card('What the system monitors', U.table(['Measure', 'Now', 'Status', 'How it is worked out'], rep.monitor.map(m => `<tr><td>${esc(m.label)}</td><td>${esc(m.value)}</td><td>${lv(m.status)}</td><td>${esc(m.detail)}</td></tr>`)));
    const conf = U.card('Journal details the checks depend on', `<div class="form"><label>Online ISSN (eISSN), for example 1234-5678<input data-set="indexing.issnOnline" value="${esc(I.issnOnline || '')}" placeholder="not registered yet"></label><label>Crossref DOI prefix, for example 10.12345<input data-set="indexing.doiPrefix" value="${esc(I.doiPrefix || '')}" placeholder="not set"></label><label>Issues planned each year (set by the Editorial Board)<input type="number" min="0" max="12" data-set="indexing.issuesPerYear" value="${esc(I.issuesPerYear || 0)}"></label><p class="muted">Statements a person must confirm (the system cannot see them):</p>${[['peer_review_public', 'The peer-review process is described publicly'], ['ethics_public', 'A publication-ethics statement is published'], ['apc_stated', 'Fees, or the absence of fees, are stated'], ['english_abstracts', 'Titles and abstracts are in English'], ['ajol_permissions', 'AJOL may run an article download service'], ['african_published', 'The journal is published in Africa'], ['repec_archive', 'A RePEc archive has been set up and accepted']].map(([k, t]) => `<label class="inline"><input type="checkbox" data-set="indexing.facts.${k}"${(I.facts || {})[k] ? ' checked' : ''}> ${esc(t)}</label>`).join('')}</div>`);
    const det = rep.indexes.map((x, n) => U.card(`${esc(x.name)} ${U.chip(VCHIP[x.verdict][0], VCHIP[x.verdict][1])}`, U.table(['Requirement', 'Now', 'Status'], x.criteria.map(c => `<tr><td>${esc(c.label)}${c.benchmark ? ' ' + U.chip('amber', 'project benchmark') : ''}</td><td>${esc(c.shown)}</td><td>${lv(c.status)}</td></tr>`)) + (x.docs.length ? `<h3>Documents to prepare</h3><div class="form">${x.docs.map((d, i) => `<label class="inline"><input type="checkbox" data-set="indexing.tracker.${x.id}.docs.${i}"${d.done ? ' checked' : ''}> ${esc(d.name)}</label>`).join('')}</div>` : '') + `<div class="form"><label>Where we are<select data-set="indexing.tracker.${x.id}.status">${Object.entries(J.INDEX_STATUS).map(([k, n]) => `<option value="${k}"${x.status === k ? ' selected' : ''}>${esc(n)}</option>`).join('')}</select></label><label>Next corrective action<input data-set="indexing.tracker.${x.id}.action" value="${esc(x.action)}" placeholder="none"></label><label>Who is responsible<input data-set="indexing.tracker.${x.id}.owner" value="${esc(x.owner)}"></label></div><label>Application deadline<input type="date" data-set="indexing.tracker.${x.id}.deadline" value="${esc(x.deadline)}"></label><p><a href="${esc(x.url)}" rel="noopener noreferrer">Official criteria</a></p>`)).join('');
    return `<h1>Indexing readiness</h1>${head}${mon}${conf}${det}`;
  };
  /* Assigned tasks: corrective actions with a named person, a due date and a close-out. */
  R.tasks = function (parts) {
    const bad = need('eic', 'admin', 'editor'); if (bad) return bad;
    const u = me(), mgr = J.can(u.role, 'tasks.manage'), all = J.tasks(), svc = id => (J.INDEXES.find(i => i.id === id) || {}).name || '';
    const open = all.filter(t => t.status === 'open' && (mgr || t.assigneeId === u.id)).sort((a, b) => (a.dueOn || '9999') < (b.dueOn || '9999') ? -1 : 1), closed = all.filter(t => t.status !== 'open' && (mgr || t.assigneeId === u.id)).sort((a, b) => b.closedAt - a.closedAt).slice(0, 20);
    const pre = parts && parts[0] === 'new' ? (J.INDEXES.find(i => i.id === parts[1]) || {}) : {}, today = new Date(J.now()).toISOString().slice(0, 10);
    const form = mgr ? U.card('Assign a task', `<form class="form" data-form="task" aria-label="Assign a task"><label>What needs doing<input name="title" required minlength="3" maxlength="200" value="${pre.name ? esc('Follow up: ' + pre.name) : ''}"></label>
      <label>Details (optional)<textarea name="detail" maxlength="2000" rows="3"></textarea></label>
      <label>Assign to<select name="assigneeId" required>${J.assignable().map(x => `<option value="${esc(x.id)}">${esc(x.name)} (${esc(x.role)})</option>`).join('')}</select></label>
      <label>Due date (optional)<input type="date" name="dueOn" min="${today}"></label>
      <label>Related service (optional)<select name="subject"><option value="">None</option>${J.INDEXES.map(i => `<option value="${esc(i.id)}"${i.id === pre.id ? ' selected' : ''}>${esc(i.name)}</option>`).join('')}</select></label>
      <p><button class="btn primary" type="submit">Assign task</button></p></form>`) : '';
    const row = t => `<tr><td>${esc(t.title)}${t.detail ? '<br><small class="muted">' + esc(t.detail) + '</small>' : ''}</td>
      <td>${mgr ? `<label class="sr" for="as-${esc(t.id)}">Assigned to</label><select id="as-${esc(t.id)}" data-act-change="taskassign" data-id="${esc(t.id)}">${J.assignable().map(x => `<option value="${esc(x.id)}"${x.id === t.assigneeId ? ' selected' : ''}>${esc(x.name)}</option>`).join('')}</select>` : esc((J.user(t.assigneeId) || {}).name || '')}</td>
      <td>${t.dueOn ? esc(t.dueOn) + (J.taskOverdue(t) ? ' ' + U.chip('red', 'overdue') : '') : 'no date'}</td><td>${esc(svc(t.subject) || 'none')}</td>
      <td><button class="btn" data-act="taskdone" data-id="${esc(t.id)}">Mark done</button>${mgr ? ' <button class="btn ghost" data-act="taskcancel" data-id="${esc(t.id)}">Cancel</button>' : ''}</td></tr>`;
    const list = U.card(mgr ? 'Open tasks' : 'My open tasks', U.table(['Task', 'Assigned to', 'Due', 'Service', ''], open.map(row)));
    const done = U.card('Recently closed', U.table(['Task', 'Assigned to', 'Closed', 'Outcome'], closed.map(t => `<tr><td>${esc(t.title)}</td><td>${esc((J.user(t.assigneeId) || {}).name || '')}</td><td>${esc(U.fd(t.closedAt))}</td><td>${U.chip(t.status === 'done' ? 'green' : 'grey', t.status === 'done' ? 'Done' : 'Cancelled')}${t.closingNote ? ' ' + esc(t.closingNote) : ''}</td></tr>`)));
    return `<h1>Tasks</h1>${U.card('How tasks work', '<p>A task is a corrective action given to one named person, with a due date. The person is told by email and notification when it is assigned or handed over. An open task past its due date raises an alert for the Editor-in-Chief and a message to the assignee. A closed task does not change again.</p>')}${form}${list}${done}`;
  };
  /* Automated alerts for the Editor-in-Chief: worked out from the Indexing page's data and sent once when new. */
  const SEV = { high: ['red', 'High'], medium: ['amber', 'Medium'], info: ['blue', 'Good news'] };
  R.alerts = function () {
    const bad = need('eic', 'admin'); if (bad) return bad;
    const list = J.alerts(), on = J.alertsOn();
    const head = U.card('Alerts', `<p>The system checks the Indexing page's data (application deadlines, tracker status, monitored measures) and tells the Editor-in-Chief by email and notification the first time an alert appears. When an alert clears and later returns, it is sent again. Nothing here contacts an index or any other service.</p>
      <label class="inline"><input type="checkbox" data-set="automation.alerts"${on ? ' checked' : ''}> Send new alerts to the Editor-in-Chief automatically. The list below always stays up to date.</label>`);
    const groups = ['high', 'medium', 'info'].map(k => { const rows = list.filter(a => a.severity === k); return rows.length ? U.card(SEV[k][1] + ' (' + rows.length + ')', U.table(['Alert', 'What it says', 'Owner'], rows.map(a => `<tr><td>${U.chip(SEV[k][0], SEV[k][1])} ${esc(a.title)}</td><td>${esc(a.detail)}${J.INDEXES.some(i => i.id === a.subject) ? ' <a href="#/tasks/new/' + esc(a.subject) + '">Assign a task</a>' : a.rule === 'task_overdue' ? ' <a href="#/tasks">Open tasks</a>' : ''}</td><td>${esc(a.owner || 'none recorded')}</td></tr>`)) + '<p><a class="btn" href="#/indexing">Open the Indexing page</a></p>') : ''; }).join('');
    const rules = U.card('The rules', U.table(['Rule', 'Level', 'When it fires'], J.ALERT_RULES.map(r => `<tr><td>${esc(r.label)}</td><td>${U.chip(SEV[r.severity][0], SEV[r.severity][1])}</td><td>${esc(r.def)}</td></tr>`)));
    return `<h1>Alerts</h1>${head}${list.length ? groups : U.card('Right now', '<p>No alerts. Nothing needs attention.</p>')}${rules}`;
  };
  /* Quarterly report: for the Editor-in-Chief, with a stricter copy for University management. Counts and rates only. */
  const QCHIP = { measured: 'green', no_data: 'grey', withheld: 'amber', not_connected: 'grey' };
  const QSTATUS = { measured: 'Measured', no_data: 'No data', withheld: 'Withheld', not_connected: 'Not connected' };
  R.report = function () {
    const bad = need('eic', 'admin'); if (bad) return bad;
    const cur = J.quarterOf(J.now()); ui.repY = Number(ui.repY) || cur.year; ui.repQ = Number(ui.repQ) || cur.quarter; ui.repA = ui.repA || 'editor';
    const rep = J.quarterlyReport(ui.repY, ui.repQ, ui.repA), years = []; for (let y = cur.year; y >= cur.year - 3; y--) years.push(y);
    const pick = `<form class="form" aria-label="Report period"><label>Year<select data-filter="repY">${years.map(y => `<option value="${y}"${y === ui.repY ? ' selected' : ''}>${y}</option>`).join('')}</select></label>
      <label>Quarter<select data-filter="repQ">${[1, 2, 3, 4].map(q => `<option value="${q}"${q === ui.repQ ? ' selected' : ''}>Q${q} (${['Jan to Mar', 'Apr to Jun', 'Jul to Sep', 'Oct to Dec'][q - 1]})</option>`).join('')}</select></label>
      <label>Copy for<select data-filter="repA"><option value="editor"${ui.repA === 'editor' ? ' selected' : ''}>Editor-in-Chief (exact figures)</option><option value="management"${ui.repA === 'management' ? ' selected' : ''}>University management (small figures withheld)</option></select></label>
      <button type="button" class="btn" data-act="print">Print or save as PDF</button></form>`;
    const head = U.card('JETED quarterly report, ' + esc(rep.period.label), `<p>${esc(rep.note)}</p><p class="muted">Period: ${esc(U.fd(rep.period.from))} to ${esc(U.fd(rep.period.to - 1))}. Prepared ${esc(U.fdt(rep.generatedAt))}. Figures come from this system's own records; nothing is fetched from Crossref, an index or any other service.</p>${pick}`);
    const secs = rep.sections.map(s => U.card(esc(s.title), U.table(['Measure', 'This quarter', 'Status'], s.kpis.map(k => `<tr><td>${esc(k.label)}<br><small class="muted">${esc(k.def)}</small></td><td data-kpi="${esc(k.key)}">${esc(k.display)}${k.note ? '<br><small class="muted">' + esc(k.note) + '</small>' : ''}</td><td>${U.chip(QCHIP[k.status], QSTATUS[k.status])}</td></tr>`)))).join('');
    const ix = U.card('Indexing status', '<p>Where each service stands in the Indexing tracker. A service that is not confirmed is not claimed anywhere.</p>' + U.table(['Service', 'Tracker status', 'Readiness', 'Deadline', 'Next action', 'Owner'], rep.indexing.map(x => `<tr><td>${esc(x.name)}</td><td>${esc(J.INDEX_STATUS[x.status] || x.status)}</td><td>${U.chip(VCHIP[x.verdict][0], VCHIP[x.verdict][1])}</td><td>${x.deadline ? esc(x.deadline) + (x.overdue ? ' ' + U.chip('red', 'overdue') : '') : 'none set'}</td><td>${x.action == null ? 'not shown in this copy' : esc(x.action || 'none recorded')}</td><td>${x.owner == null ? 'not shown in this copy' : esc(x.owner || 'none recorded')}</td></tr>`)));
    const nm = U.card('What this report does not measure', '<p>These items from the concept note have no data source in the system yet. They are listed so a gap is never mistaken for a good result.</p><ul>' + rep.notMeasured.map(n => `<li><strong>${esc(n.label)}.</strong> ${esc(n.why)}</li>`).join('') + '</ul>');
    return `<h1>Quarterly report</h1>${head}${secs}${ix}${nm}`;
  };
  R.admin = function () {
    const bad = need('eic', 'admin'); if (bad) return bad; const S = J.state.settings, d = S.deadlines, A = S.automation;
    const names = { screening: 'Initial editorial screening (days)', assign: 'Editor assignment', invite: 'Reviewer invitation response', review: 'Peer review completion', minor: 'Minor revision', major: 'Major revision', decision: 'Final editorial decision', production: 'Copyediting and production' };
    return `<h1>Administration</h1>
      ${U.card('Deadlines (Editor-in-Chief configurable)', `<form class="form" data-form="deadlines">${Object.keys(names).map(k => `<label>${names[k]}<input type="number" min="1" max="120" name="${k}" value="${d[k]}"></label>`).join('')}<p><button class="btn primary">Save deadlines</button> <span class="muted">Reminders fire at T−3, T, T+1, T+3 (editor) and T+7 (escalated to the EiC).</span></p></form>`)}
      ${U.card('Automation policy', `<p>Administrative steps run automatically. <strong>Decisions are automatic only when the reviewers agree.</strong> Screening judgement and editor assignment stay with people, and any split, thin or third-round case waits for an editor.</p><div class="form"><label class="inline"><input type="checkbox" data-set="automation.autoScreen"${A.autoScreen ? ' checked' : ''}> Run automated technical checks on submission and advance clean submissions to editorial screening</label><label class="inline"><input type="checkbox" data-set="automation.autoProduction"${A.autoProduction ? ' checked' : ''}> Start production automatically after acceptance</label><label class="inline"><input type="checkbox" data-set="automation.autoDecide"${A.autoDecide ? ' checked' : ''}> Decide automatically when the reviewers agree (accept, minor or major revision, or reject). Any disagreement waits for an editor.</label><label class="inline"><input type="checkbox" data-set="automation.autoPublish"${A.autoPublish ? ' checked' : ''}> Schedule and publish automatically once the author approves proofs</label><label class="inline"><input type="checkbox" data-set="automation.alerts"${A.alerts !== false ? ' checked' : ''}> Email the Editor-in-Chief when a new alert appears (deadlines, actions needed, measures below target)</label><label class="inline"><input type="checkbox" data-set="automation.demoAutopilot"${A.demoAutopilot ? ' checked' : ''}> <strong>Demo autopilot (prototype only).</strong> Plays the editors, reviewers and author with simulated reports, so a submission runs all the way to publication without clicks. Every step is logged as simulated.</label></div>`)}
      ${U.card('Peer review and AI', `<label>Review mode<select data-set="reviewMode"><option value="double"${S.reviewMode === 'double' ? ' selected' : ''}>Double-anonymous (default)</option><option value="single"${S.reviewMode === 'single' ? ' selected' : ''}>Single-anonymous</option></select></label><label class="inline"><input type="checkbox" data-set="externalAI"${S.externalAI ? ' checked' : ''} disabled> External AI services (disabled: requires data-processing agreement; prototype never contacts any)</label>`)}
      ${U.card('Users and roles', U.table(['Name', 'Role', 'Affiliation', 'Verified'], J.state.users.map(x => `<tr><td>${esc(x.name)}</td><td>${esc(x.role)}</td><td>${esc(x.affiliation)}</td><td>${x.verified ? 'yes' : 'pending'}</td></tr>`)))}
      ${U.card('Journals on this platform (multi-journal ready)', U.table(['Code', 'Journal', 'State'], C.journals.map(j => `<tr><td>${esc(j.code)}</td><td>${esc(j.name)}</td><td>${j.active ? 'live' : 'planned'}</td></tr>`)))}
      ${U.card('AI invocation log', U.table(['When', 'Purpose', 'Model', 'Manuscript'], J.state.aiLog.slice(-10).reverse().map(x => `<tr><td>${esc(U.fdt(x.at))}</td><td>${esc(x.purpose)}</td><td>${esc(x.model)}</td><td>${esc(x.ms)}</td></tr>`)))}`;
  };

  /* ---------- audit, outbox, notifications ---------- */
  R.audit = function () {
    const bad = need('eic', 'admin', 'editor', 'author', 'reviewer'); if (bad) return bad; const u = me(), v = J.verifyAudit();
    const full = J.can(u.role, 'audit.view'); let log = J.state.audit;
    if (!full) log = log.filter(e => e.actorId === u.id);
    return `<h1>${full ? 'Audit log' : 'My activity history'}</h1>${full ? `<p>${v.ok ? U.chip('green', 'Hash chain intact · ' + v.count + ' entries') : U.chip('red', 'Chain broken at #' + v.brokenAt)} <button class="btn" data-act="tamper">Simulate tampering (on a copy)</button> <span id="tamper-out" class="muted"></span></p><p class="muted">Entries are append-only and each hash covers the previous one, so any edit is detectable.</p>` : ''}
      ${U.table(['#', 'When', 'Role', 'Action', 'Entity', 'Detail', 'Hash'], log.slice().reverse().slice(0, 150).map(e => `<tr><td>${e.seq}</td><td>${esc(U.fdt(e.at))}</td><td>${esc(e.role)}</td><td>${esc(e.action)}</td><td>${esc(e.entity)}</td><td>${esc(e.detail)}</td><td><code>${esc(e.hash.slice(0, 10))}</code></td></tr>`))}`;
  };
  R.outbox = function () {
    const bad = need(); if (bad) return bad; const u = me(), all = ['eic', 'admin'].includes(u.role);
    const list = J.state.outbox.filter(m => all || m.toId === u.id).slice().reverse();
    return `<h1>Simulated email outbox</h1>${U.notice('info', 'No email is really sent. This shows what the production system would send' + (all ? ' (all recipients, as Editor-in-Chief/admin)' : ' to you') + '.')}${list.map(m => `<article class="mail"><p class="muted">${esc(U.fdt(m.at))} · To: ${esc(m.to)}</p><h3>${esc(m.subject)}</h3><pre>${esc(m.body).replace(/#\/verify\/(\w+)/, '<a href="#/verify/$1">#/verify/$1</a>')}</pre></article>`).join('') || '<p class="muted">Nothing yet.</p>'}`;
  };
  R.notifications = function () {
    const bad = need(); if (bad) return bad; const u = me(), list = J.state.notifications.filter(n => n.userId === u.id).slice().reverse();
    list.forEach(n => (n.read = true)); J.save();
    return `<h1>Notifications</h1>${U.table(['When', 'Message'], list.map(n => `<tr><td>${esc(U.fdt(n.at))}</td><td>${esc(n.text)}</td></tr>`))}`;
  };
})();
