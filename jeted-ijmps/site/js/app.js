/* Router, chrome (header/footer), and event/action handling. */
(function () {
  'use strict';
  const J = window.JETED, U = J.ui, esc = U.esc, C = J.config;
  const $ = s => document.querySelector(s), main = $('#main');
  const curId = () => (location.hash.split('/')[2] || '');
  let tt;
  U.toast = (msg, type) => { const t = $('#toast'); t.textContent = msg; t.className = 'toast show ' + (type || ''); clearTimeout(tt); tt = setTimeout(() => (t.className = 'toast'), type === 'err' ? 7000 : 3500); };

  function chrome() {
    const u = J.me(), th = C.theme, root = document.documentElement.style;
    root.setProperty('--primary', th.primary); root.setProperty('--primary-dark', th.primaryDark); root.setProperty('--accent', th.accent); root.setProperty('--surface', th.surface); root.setProperty('--ink', th.ink);
    const nTasks = u ? J.openTasksFor(u.id).length : 0;
    const nAlerts = u && ['eic', 'admin'].includes(u.role) ? J.alerts().length : 0;
    const unread = u ? J.state.notifications.filter(n => n.userId === u.id && !n.read).length : 0;
    const roles = ['author', 'reviewer', 'editor', 'eic', 'admin'], roleName = { author: 'Authors', reviewer: 'Reviewers', editor: 'Editors', eic: 'Editor-in-Chief', admin: 'Administrators' };
    const sel = `<label class="sr" for="who">Demo sign-in</label><select id="who" data-act-change="who"><option value="">${u ? 'Switch demo user…' : 'Demo sign-in…'}</option>${roles.map(r => `<optgroup label="${roleName[r]}">${J.state.users.filter(x => x.role === r && x.verified).map(x => `<option value="${x.id}"${u && u.id === x.id ? ' selected' : ''}>${esc(x.name)}</option>`).join('')}</optgroup>`).join('')}</select>`;
    $('#platformbar').innerHTML = `<img class="uoklogo" src="img/uok-logo.png" width="93" height="31" alt="${esc(C.platform.institution)}"><span class="pf"><strong>${esc(C.platform.name)}</strong><small>${esc(C.platform.subtitle)}</small></span><span class="jlist">${C.journals.map(j => `<span class="${j.active ? 'on' : ''}" title="${esc(j.name)}">${esc(j.code)}${j.active ? '' : ' (soon)'}</span>`).join('')}</span>`;
    const link = (h, t) => `<a href="${h}"${location.hash.startsWith(h) && h !== '#/' ? ' aria-current="page"' : ''}>${t}</a>`;
    $('#hdr').innerHTML = `<a class="brand" href="#/"><span class="mark" aria-hidden="true">J</span><span><strong>${esc(C.journal.short)}</strong><small>${esc(C.journal.name)}</small></span></a>
      <nav aria-label="Main">${link('#/', 'Home')}${link('#/about', 'About')}${link('#/issues', 'Issues')}${link('#/authors', 'For authors')}${link('#/board', 'Editorial board')}${link('#/policies', 'Policies')}${link('#/stats', 'Statistics')}${u ? link('#/dash', 'Dashboard') : link('#/portal', 'Portals')}${u && ['editor', 'eic', 'admin'].includes(u.role) ? link('#/analytics', 'Analytics') : ''}${u && ['eic', 'admin'].includes(u.role) ? link('#/admin', 'Admin') : ''}${u && ['eic', 'admin'].includes(u.role) ? link('#/indexing', 'Indexing') : ''}${u && ['eic', 'admin'].includes(u.role) ? link('#/report', 'Report') : ''}${u && ['eic', 'admin', 'editor'].includes(u.role) ? link('#/tasks', 'Tasks' + (nTasks ? ' (' + nTasks + ')' : '')) : ''}${u && ['eic', 'admin'].includes(u.role) ? link('#/alerts', 'Alerts' + (nAlerts ? ' (' + nAlerts + ')' : '')) : ''}${u ? link('#/audit', 'Audit') + link('#/outbox', 'Outbox') : ''}</nav>
      <div class="who">${u ? `<a href="#/notifications" class="bell" aria-label="${unread} unread notifications">🔔 ${unread || ''}</a><span class="me">${esc(u.name)} <small>${esc(u.role)}</small></span> <button class="btn ghost" data-act="signout">Sign out</button>` : `<a class="btn" href="#/signup">Sign up</a>`} ${sel}</div>`;
    const off = J.state.clockDays || 0;
    $('#ftr').innerHTML = `<div class="fgrid"><div class="flogo"><img src="img/uok-logo.png" width="93" height="31" alt="${esc(C.platform.institution)}"></div><div class="ftxt"><p><strong>${esc(C.journal.name)}</strong></p><p>${esc(C.platform.institution)} · ${esc(C.platform.name)} · <code>${esc(C.platform.host)}</code></p><p>Editorial office: <a href="mailto:${esc(C.contact.editorialOffice)}">${esc(C.contact.editorialOffice)}</a></p>
      <p class="muted">Prototype for review. The sample data is fictional, email is simulated and there is no real authentication. This is not an official University of Kigali publication.</p></div></div>
      <p class="demo">Demo controls: <button class="btn ghost" data-act="clock" data-d="1">+1 day</button> <button class="btn ghost" data-act="clock" data-d="7">+7 days</button> <span class="muted">(simulated clock offset: +${off} d. Watch the reminders and escalations fire)</span> <button class="btn ghost" data-act="reset">Reset demo data</button></p>`;
  }

  function render() {
    const parts = location.hash.replace(/^#\/?/, '').split('/'), name = parts[0] || 'home';
    let html; try { html = (U.routes[name] || U.routes.notfound)(parts.slice(1)); } catch (e) { html = `<div class="notice err">Something went wrong: ${esc(e.message)}</div>`; console.error(e); }
    main.innerHTML = html; chrome(); document.title = (name === 'home' ? '' : name.charAt(0).toUpperCase() + name.slice(1) + ' · ') + C.journal.short + ' · ' + C.platform.name;
  }
  window.addEventListener('hashchange', () => { render(); window.scrollTo(0, 0); main.focus({ preventScroll: true }); });
  const go = h => { if (location.hash === h) render(); else location.hash = h; };
  const run = (fn, ok) => { try { const r = fn(); J.asSystem(J.runAlerts); J.save(); if (ok) U.toast(typeof ok === 'function' ? ok(r) : ok, 'ok'); render(); return r; } catch (e) { U.toast(e.message, 'err'); } };
  const val = id => { const e = document.getElementById(id); return e ? e.value : ''; };
  const ms = id => J.ms(id);

  async function hashFile(file) {
    const buf = new Uint8Array(await file.arrayBuffer());
    if (window.crypto && crypto.subtle) { const d = await crypto.subtle.digest('SHA-256', buf); return [...new Uint8Array(d)].map(b => b.toString(16).padStart(2, '0')).join(''); }
    return J.sha256(buf);
  }

  const A = {
    print: () => window.print(),
    taskdone: el => { const n = prompt('Add a note about what was done (optional):', ''); if (n == null) return; run(() => J.completeTask(el.dataset.id, n), 'Task marked done.'); },
    taskcancel: el => { const r = prompt('Why is this task cancelled? (required)'); if (r == null) return; run(() => J.cancelTask(el.dataset.id, r), 'Task cancelled. The assignee has been told.'); },
    toggle: el => { const t = document.getElementById(el.dataset.target); t.hidden = !t.hidden; },
    signin: el => { J.signIn(el.dataset.uid); go(el.dataset.go || '#/dash'); },
    signout: () => { J.signOut(); go('#/'); },
    clock: el => run(() => J.advance(+el.dataset.d), 'Demo clock advanced; scheduler ran.'),
    reset: () => { if (confirm('Reset all demo data in this browser?')) J.reset(); },
    newdraft: () => { const m = J.newDraft(); go('#/submit/' + m.id); },
    wizgo: el => { const m = ms(curId()); m.wizardStep = +el.dataset.step; J.save(); render(); },
    addauthor: () => { const m = ms(curId()); m.authors.push({ name: '', affiliation: '', orcid: '', country: '', ror: '', email: '', corresponding: false }); J.save(); render(); },
    rmauthor: el => { const m = ms(curId()); m.authors.splice(+el.dataset.i, 1); if (!m.authors.some(a => a.corresponding)) m.authors[0].corresponding = true; J.save(); render(); },
    corr: el => { const m = ms(curId()); m.authors.forEach((a, i) => (a.corresponding = i === +el.dataset.i)); J.save(); },
    submitms: el => run(() => { const m = J.submit(ms(el.dataset.id)); go('#/ms/' + m.id); return m; }, m => 'Submitted. Your tracking number is ' + m.tracking + '.'),
    withdraw: el => run(() => J.withdraw(ms(el.dataset.id), val('wdreason')), 'Manuscript withdrawn.'),
    submitrev: el => run(() => J.submitRevision(ms(el.dataset.id), val('revresp')), 'Revision submitted.'),
    approveproof: el => run(() => J.approveProof(ms(el.dataset.id)), 'Proofs approved.'),
    screenpass: el => run(() => { if (!document.getElementById('sc-scope').checked || !document.getElementById('sc-format').checked) throw new Error('Confirm scope and format before passing screening.'); J.screen(ms(el.dataset.id), { scope: true, format: true, similarity: val('sc-sim') }); }, 'Screening passed.'),
    deskreject: el => run(() => J.deskReject(ms(el.dataset.id), val('sc-reason')), 'Manuscript desk-rejected; author notified.'),
    returnauthor: el => run(() => J.returnToAuthor(ms(el.dataset.id), val('sc-reason')), 'Returned to author.'),
    assign: el => run(() => J.assignEditor(ms(el.dataset.id), val('assign-ed')), 'Handling editor assigned.'),
    invite: el => run(() => J.invite(ms(el.dataset.id), el.dataset.rv), 'Invitation sent.'),
    autoinvite: el => run(() => J.autoInvite(ms(el.dataset.id), 2), n => n + ' invitation(s) sent.'),
    draftletter: el => { document.getElementById('dec-letter').value = (function () { const m = ms(el.dataset.id), t = val('dec-type'); const rs = m.reviews.filter(r => r.round === m.round && r.status === 'submitted'); const head = { accept: 'we are pleased to accept your manuscript for publication', minor: 'we invite you to submit a minor revision', major: 'we invite you to submit a major revision', reject: 'we regret that we cannot accept your manuscript for publication' }[t]; const next = { accept: 'The production team will contact you with proofs.', minor: 'Please submit within ' + J.state.settings.deadlines.minor + ' days.', major: 'Please submit within ' + J.state.settings.deadlines.major + ' days with a point-by-point response.', reject: 'Thank you for considering ' + C.journal.short + '.' }[t]; return 'Dear ' + m.authors.find(a => a.corresponding).name + ',\n\nThank you for submitting "' + m.title + '" (' + m.tracking + '). Following peer review, ' + head + '.\n\n' + rs.map((r, i) => 'Reviewer ' + (i + 1) + ': ' + r.report.toAuthor).join('\n\n') + '\n\n' + next + '\n\nKind regards,\n' + J.me().name + '\n' + C.journal.short; })(); },
    decide: el => run(() => J.decide(ms(el.dataset.id), val('dec-type'), val('dec-letter')), 'Decision sent to the author.'),
    rereview: el => run(() => J.startReReview(ms(el.dataset.id)), 'Re-review started.'),
    todecision: el => run(() => J.transition(ms(el.dataset.id), 'DECISION_PENDING', 'Editor decides without re-review'), 'Moved to decision.'),
    prod: el => run(() => J.production(ms(el.dataset.id), el.dataset.step), 'Production updated.'),
    publish: el => run(() => J.publish(ms(el.dataset.id), val('pub-issue')), 'Published.'),
    message: el => run(() => J.message(ms(el.dataset.id), val('msg-text')), 'Message sent.'),
    extend: el => { const r = prompt('Reason for the extension (required, will be logged):'); if (r == null) return; const d = +prompt('Extend by how many days?', '7'); run(() => J.extend(ms(el.dataset.id), el.dataset.short, d, r), 'Deadline extended.'); },
    breakglass: el => run(() => { const r = val('bg-reason'); if (!r.trim()) throw new Error('A reason is required.'); J.require('breakglass'); J.audit('breakglass.access', ms(el.dataset.id).tracking, 'Content opened. Reason: ' + r); J.mail(J.state.users.find(u => u.role === 'eic'), 'Break-glass access to ' + ms(el.dataset.id).tracking, 'Administrator ' + J.me().name + ' opened restricted content. Reason: ' + r); U.state.breakglass = el.dataset.id; }, 'Access granted and logged; EiC notified.'),
    accept: el => run(() => J.respond(el.dataset.id, true), 'Invitation accepted.'),
    decline: el => run(() => { J.respond(el.dataset.id, false, val('decline-reason')); go('#/dash'); }, 'Invitation declined.'),
    sendreview: el => run(() => { const g = k => +val('sc-' + k); J.submitReview(el.dataset.id, { scores: { originality: g('originality'), methodology: g('methodology'), significance: g('significance'), clarity: g('clarity') }, toAuthor: val('rv-author'), toEditor: val('rv-editor'), rec: val('rv-rec') }); go('#/dash'); }, 'Report submitted. Thank you.'),
    tamper: () => { const log = JSON.parse(JSON.stringify(J.state.audit)); if (log.length < 2) return; log[Math.floor(log.length / 2)].detail += ' (edited)'; const v = J.verifyAudit(log); $('#tamper-out').textContent = v.ok ? 'Not detected?!' : 'Detected: the copy fails verification at entry #' + v.brokenAt + '. Your real log is untouched.'; }
  };
  document.addEventListener('click', e => { const el = e.target.closest('[data-act]'); if (!el || el.tagName === 'SELECT' || el.tagName === 'INPUT' && el.type === 'file') return; if (el.tagName === 'A') return; if (A[el.dataset.act]) { if (el.type === 'submit') e.preventDefault(); A[el.dataset.act](el); } });
  document.addEventListener('change', async e => {
    const t = e.target, ch = t.dataset.actChange;
    if (ch === 'taskassign') { run(() => J.updateTask(t.dataset.id, { assigneeId: t.value }), 'Task handed over. The new assignee has been told.'); return; }
    if (ch === 'who') { if (t.value) { J.signIn(t.value); go('#/dash'); } return; }
    if (ch === 'upload' || ch === 'uploadrev') {
      const f = t.files[0]; if (!f) return; const m = ms(curId());
      try { const sha = await hashFile(f); const kind = ch === 'uploadrev' ? 'manuscript' : val('filekind'); J.addFile(m, { name: f.name, size: f.size, kind, sha256: sha, round: ch === 'uploadrev' ? m.round + 1 : m.round }); J.save(); U.toast('File recorded with SHA-256 checksum.', 'ok'); } catch (err) { U.toast(err.message, 'err'); } render(); return;
    }
    if (t.dataset.decl) { const m = ms(curId()); m.declarations[t.dataset.decl] = t.checked; J.save(); return; }
    if (t.dataset.filter) { U.state[t.dataset.filter] = t.type === 'checkbox' ? t.checked : t.value; render(); return; }
    if (t.dataset.set) run(() => J.setting(t.dataset.set, t.type === 'checkbox' ? t.checked : t.value), 'Setting saved and audited.');
  });
  document.addEventListener('input', e => {
    const t = e.target;
    if (t.dataset.filter === 'q') { U.state.q = t.value; const pos = t.selectionStart; render(); const n = document.querySelector('[data-filter="q"]'); if (n) { n.focus(); n.setSelectionRange(pos, pos); } return; }
    const m = location.hash.startsWith('#/submit/') ? ms(curId()) : null; if (!m || m.state !== 'DRAFT') return;
    if (t.dataset.bind) { m[t.dataset.bind] = t.dataset.bind === 'keywords' ? t.value.split(',').map(x => x.trim()).filter(Boolean) : t.value; J.save(); }
    if (t.dataset.author) { const [i, k] = t.dataset.author.split('.'); m.authors[+i][k] = t.value; J.save(); }
  });
  document.addEventListener('submit', e => {
    const f = e.target.closest('form[data-form]'); if (!f) { if (e.target.matches && e.target.matches('form')) e.preventDefault(); return; } e.preventDefault(); const d = Object.fromEntries(new FormData(f).entries());
    if (f.dataset.form === 'signup') run(() => { const u = J.register({ name: d.name, email: d.email, affiliation: d.affiliation, orcid: d.orcid, role: d.role, keywords: d.keywords, agree: !!d.agree }); go('#/outbox'); return u; }, 'Account created. Open the Outbox to find your (simulated) verification email.');
    if (f.dataset.form === 'task') run(() => { const t = J.createTask({ title: d.title, detail: d.detail, assigneeId: d.assigneeId, dueOn: d.dueOn, subject: d.subject }); go('#/tasks'); return t; }, 'Task assigned. The person has been told.');
    if (f.dataset.form === 'deadlines') run(() => { J.require('settings'); Object.keys(d).forEach(k => { const n = +d[k]; if (!(n >= 1 && n <= 120)) throw new Error('Deadlines must be 1 to 120 days.'); J.state.settings.deadlines[k] = n; }); J.audit('settings.deadlines', 'settings', JSON.stringify(J.state.settings.deadlines)); J.runScheduler(); }, 'Deadlines saved and audited.');
  });
  // signup happens before a session exists: allow the outbox page for the newly registered user's mail
  const origOutbox = U.routes.outbox;
  U.routes.outbox = function () { if (!J.me()) { const last = J.state.users.slice(-1)[0]; if (last && !last.verified) { const list = J.state.outbox.filter(m => m.toId === last.id); return '<h1>Check your email (simulated)</h1>' + U.notice('info', 'No real email is sent. Open the link below to verify your address.') + list.map(m => `<article class="mail"><h3>${esc(m.subject)}</h3><pre>${esc(m.body).replace(/#\/verify\/(\w+)/, '<a href="#/verify/$1">#/verify/$1</a>')}</pre></article>`).join(''); } } return origOutbox(); };

  J.load(); render();
})();
