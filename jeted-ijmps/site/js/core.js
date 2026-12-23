/* JETED IJMPS prototype, domain core: state machine, policy, deadlines, audit, identity firewall.
   Pure client-side, persisted to localStorage. DEMO ONLY: no real authentication or server security. */
(function () {
  'use strict';
  const DAY = 864e5;
  const J = (window.JETED = { config: window.JETED_CONFIG, DAY });
  const KEY = 'jeted-ijmps-demo-v1';

  /* ---------- SHA-256 (sync; used for audit hash-chain and file checksums) ---------- */
  const primes = []; for (let n = 2; primes.length < 64; n++) if (primes.every(p => n % p)) primes.push(n);
  const frac = x => Math.floor((x - Math.floor(x)) * 4294967296);
  const K = primes.map(p => frac(Math.cbrt(p))), H0 = primes.slice(0, 8).map(p => frac(Math.sqrt(p)));
  J.sha256 = function (msg) {
    const bytes = typeof msg === 'string' ? new TextEncoder().encode(msg) : msg;
    const l = bytes.length, total = ((l + 9 + 63) >> 6) << 6, buf = new Uint8Array(total);
    buf.set(bytes); buf[l] = 0x80;
    const dv = new DataView(buf.buffer);
    dv.setUint32(total - 8, Math.floor((l * 8) / 4294967296)); dv.setUint32(total - 4, (l * 8) >>> 0);
    const H = H0.slice(), w = new Uint32Array(64);
    for (let o = 0; o < total; o += 64) {
      for (let i = 0; i < 16; i++) w[i] = dv.getUint32(o + i * 4);
      for (let i = 16; i < 64; i++) {
        const a = w[i - 15], b = w[i - 2];
        const s0 = ((a >>> 7) | (a << 25)) ^ ((a >>> 18) | (a << 14)) ^ (a >>> 3);
        const s1 = ((b >>> 17) | (b << 15)) ^ ((b >>> 19) | (b << 13)) ^ (b >>> 10);
        w[i] = (w[i - 16] + s0 + w[i - 7] + s1) | 0;
      }
      let [a, b, c, d, e, f, g, h] = H;
      for (let i = 0; i < 64; i++) {
        const S1 = ((e >>> 6) | (e << 26)) ^ ((e >>> 11) | (e << 21)) ^ ((e >>> 25) | (e << 7));
        const t1 = (h + S1 + ((e & f) ^ (~e & g)) + K[i] + w[i]) | 0;
        const S0 = ((a >>> 2) | (a << 30)) ^ ((a >>> 13) | (a << 19)) ^ ((a >>> 22) | (a << 10));
        const t2 = (S0 + ((a & b) ^ (a & c) ^ (b & c))) | 0;
        h = g; g = f; f = e; e = (d + t1) | 0; d = c; c = b; b = a; a = (t1 + t2) | 0;
      }
      [a, b, c, d, e, f, g, h].forEach((v, i) => (H[i] = (H[i] + v) | 0));
    }
    return H.map(x => (x >>> 0).toString(16).padStart(8, '0')).join('');
  };

  /* ---------- store ---------- */
  J.load = function () {
    let s = null;
    try { s = JSON.parse(localStorage.getItem(KEY)); } catch (e) { s = null; }
    if (!s || s.version !== 1) { s = J.seed(); }
    J.state = s; J.runScheduler(); J.save();
  };
  J.save = () => { try { localStorage.setItem(KEY, JSON.stringify(J.state)); } catch (e) { /* quota */ } };
  J.reset = () => { localStorage.removeItem(KEY); location.hash = '#/'; location.reload(); };
  J.now = () => Date.now() + (J.state.clockDays || 0) * DAY;
  J.advance = days => { J.state.clockDays = (J.state.clockDays || 0) + days; J.audit('clock.advance', 'demo', '+' + days + ' day(s) (demo clock)'); J.runScheduler(); J.save(); };
  J.user = id => J.state.users.find(u => u.id === id);
  J.ms = id => J.state.manuscripts.find(m => m.id === id);
  J.me = () => (J.state.session ? J.user(J.state.session.userId) : null);
  let sysActor = null;
  J.actor = () => sysActor || (J.me() ? { id: J.me().id, role: J.me().role, name: J.me().name } : { id: null, role: 'public', name: 'Public visitor' });
  J.asSystem = fn => { const p = sysActor; sysActor = { id: null, role: 'system', name: 'System' }; try { return fn(); } finally { sysActor = p; } };
  J.signIn = id => { J.state.session = { userId: id }; J.audit('auth.signin', id, 'Demo sign-in (no real authentication)'); J.save(); };
  J.signOut = () => { if (J.me()) J.audit('auth.signout', J.me().id, ''); J.state.session = null; J.save(); };

  /* ---------- policy (RBAC as data, PRD §6) ---------- */
  const PERMS = {
    public: ['public.read'],
    author: ['ms.create', 'ms.track.own', 'ms.withdraw', 'ms.revise', 'file.upload.own', 'proof.approve'],
    reviewer: ['review.respond', 'review.submit', 'ms.view.assigned'],
    editor: ['queue.view', 'screen', 'invite', 'decide', 'message', 'production', 'identity.reviewer', 'identity.author', 'extend', 'analytics.own', 'audit.assigned', 'tasks.own'],
    eic: ['queue.view', 'queue.view.all', 'screen', 'assign', 'invite', 'decide', 'message', 'production', 'publish', 'identity.reviewer', 'identity.author', 'extend', 'override', 'settings', 'analytics', 'audit.view', 'tasks.manage', 'tasks.own'],
    admin: ['users.manage', 'settings', 'analytics', 'audit.view', 'breakglass', 'ms.metadata', 'tasks.manage', 'tasks.own'],
    system: ['*']
  };
  J.can = (role, perm) => (PERMS[role] || []).includes(perm) || (PERMS[role] || []).includes('*');
  J.PERMS = PERMS;
  J.require = (perm) => { const a = J.actor(); if (!J.can(a.role, perm)) throw new Error('Not permitted: your role (' + a.role + ') lacks "' + perm + '".'); };

  /* ---------- audit (append-only, hash-chained) ---------- */
  const GENESIS = '0'.repeat(64);
  J.audit = function (action, entity, detail) {
    const a = J.actor(), log = J.state.audit, prev = log.length ? log[log.length - 1].hash : GENESIS;
    const e = { seq: log.length + 1, at: J.now(), actorId: a.id, role: a.role, action, entity, detail: detail || '' };
    e.prev = prev; e.hash = J.sha256(prev + JSON.stringify([e.seq, e.at, e.actorId, e.role, e.action, e.entity, e.detail]));
    log.push(e); return e;
  };
  J.verifyAudit = function (log) {
    let prev = GENESIS; log = log || J.state.audit;
    for (const e of log) {
      const h = J.sha256(prev + JSON.stringify([e.seq, e.at, e.actorId, e.role, e.action, e.entity, e.detail]));
      if (e.prev !== prev || e.hash !== h) return { ok: false, brokenAt: e.seq };
      prev = e.hash;
    }
    return { ok: true, count: log.length };
  };

  /* ---------- notifications (simulated email + in-app) ---------- */
  J.mail = function (toUser, subject, body) {
    J.state.outbox.push({ at: J.now(), toId: toUser ? toUser.id : null, to: toUser ? toUser.name + ' <demo@invalid>' : 'editorial office', subject, body });
    if (toUser) J.state.notifications.push({ id: 'n' + J.state.notifications.length + '-' + J.now(), userId: toUser.id, at: J.now(), text: subject, read: false });
  };
  const eicUser = () => J.state.users.find(u => u.role === 'eic');

  /* ---------- manuscript state machine (PRD §4.1) ---------- */
  const E = ['editor', 'eic'];
  const P = ['editor', 'eic', 'production']; /* production staff run the production steps; only the EiC publishes */
  const TRANS = {
    DRAFT: { SUBMITTED: ['author'] },
    SUBMITTED: { TECHNICAL_CHECK: ['system'] },
    TECHNICAL_CHECK: { EDITORIAL_SCREENING: E, DRAFT: E },
    EDITORIAL_SCREENING: { EDITOR_ASSIGNED: ['eic'], REJECTED: E },
    EDITOR_ASSIGNED: { REVIEWERS_INVITED: E, REJECTED: E },
    REVIEWERS_INVITED: { IN_REVIEW: ['system'] },
    IN_REVIEW: { DECISION_PENDING: ['system', 'editor', 'eic'] },
    DECISION_PENDING: { ACCEPTED: E, MINOR_REVISION: E, MAJOR_REVISION: E, REJECTED: E },
    MINOR_REVISION: { REVISION_SUBMITTED: ['author'] },
    MAJOR_REVISION: { REVISION_SUBMITTED: ['author'] },
    REVISION_SUBMITTED: { REVIEWERS_INVITED: E, DECISION_PENDING: E },
    ACCEPTED: { IN_PRODUCTION: P },
    IN_PRODUCTION: { PROOFING: P },
    PROOFING: { SCHEDULED: P },
    SCHEDULED: { PUBLISHED: ['eic'] }
  };
  const WITHDRAWABLE = ['SUBMITTED', 'TECHNICAL_CHECK', 'EDITORIAL_SCREENING', 'EDITOR_ASSIGNED', 'REVIEWERS_INVITED', 'IN_REVIEW', 'DECISION_PENDING', 'MINOR_REVISION', 'MAJOR_REVISION', 'REVISION_SUBMITTED'];
  WITHDRAWABLE.forEach(s => (TRANS[s] = Object.assign({}, TRANS[s], { WITHDRAWN: ['author'] })));
  J.TRANS = TRANS;
  /* The automation (system) actor may ONLY perform these transitions. It can never withdraw. It reaches a decision state only from DECISION_PENDING, and only through J.autoDecide, which checks the journal's autoDecide switch and the rules in J.decisionPlan. */
  const SYSTEM = { SUBMITTED: ['TECHNICAL_CHECK'], TECHNICAL_CHECK: ['EDITORIAL_SCREENING'], REVIEWERS_INVITED: ['IN_REVIEW'], IN_REVIEW: ['DECISION_PENDING'], DECISION_PENDING: ['ACCEPTED', 'MINOR_REVISION', 'MAJOR_REVISION', 'REJECTED'], ACCEPTED: ['IN_PRODUCTION'], PROOFING: ['SCHEDULED'], SCHEDULED: ['PUBLISHED'] };
  J.SYSTEM_TRANSITIONS = SYSTEM;
  J.STATE_LABEL = {
    DRAFT: 'Draft', SUBMITTED: 'Submitted', TECHNICAL_CHECK: 'Technical check', EDITORIAL_SCREENING: 'Editorial screening',
    EDITOR_ASSIGNED: 'Editor assigned', REVIEWERS_INVITED: 'Reviewers invited', IN_REVIEW: 'Under review', DECISION_PENDING: 'Decision pending',
    MINOR_REVISION: 'Minor revision required', MAJOR_REVISION: 'Major revision required', REVISION_SUBMITTED: 'Revision submitted',
    ACCEPTED: 'Accepted', IN_PRODUCTION: 'In production', PROOFING: 'Proofing', SCHEDULED: 'Scheduled', PUBLISHED: 'Published',
    REJECTED: 'Rejected', WITHDRAWN: 'Withdrawn'
  };
  J.TERMINAL = ['PUBLISHED', 'REJECTED', 'WITHDRAWN'];
  const MILESTONE = { SUBMITTED: 'received', EDITOR_ASSIGNED: 'assigned', REVIEWERS_INVITED: 'invited', IN_REVIEW: 'review', ACCEPTED: 'decision', MINOR_REVISION: 'decision', MAJOR_REVISION: 'decision', REJECTED: 'decision', PUBLISHED: 'published' };

  /* The ONLY way to change manuscript.state: role-guarded, writes timeline + audit together. */
  J.transition = function (ms, to, note) {
    const a = J.actor(), allowed = (TRANS[ms.state] || {})[to];
    if (!allowed) throw new Error('Illegal transition ' + ms.state + ' → ' + to);
    if (a.role === 'system' && !(SYSTEM[ms.state] || []).includes(to)) throw new Error('Automation is not permitted to move a manuscript from ' + J.STATE_LABEL[ms.state] + ' to ' + J.STATE_LABEL[to] + '.');
    if (a.role !== 'system' && !allowed.includes(a.role)) throw new Error('Role "' + a.role + '" may not move a manuscript from ' + J.STATE_LABEL[ms.state] + ' to ' + J.STATE_LABEL[to] + '.');
    const from = ms.state, at = J.now();
    ms.state = to; ms.stateAt = at;
    ms.timeline.push({ at, from, to, role: a.role, actorId: a.id, note: note || '' });
    const m = MILESTONE[to]; if (m && !(ms.milestones || (ms.milestones = {}))[m]) ms.milestones[m] = at;
    if (to === 'MINOR_REVISION' || to === 'MAJOR_REVISION') ms.milestones.decision = ms.milestones.decision || at;
    J.audit('state.transition', ms.tracking || ms.id, from + ' → ' + to + (note ? ': ' + note : ''));
    return ms;
  };
  J.sys = (ms, to, note) => J.asSystem(() => J.transition(ms, to, note));

  /* ---------- 7-step tracker (PRD §4.2) ---------- */
  J.STEPS = ['Submission received', 'Initial screening completed', 'Editor assigned', 'Reviewers invited', 'Peer review', 'Editorial decision', 'Publication'];
  const DONE = { DRAFT: 0, SUBMITTED: 1, TECHNICAL_CHECK: 1, EDITORIAL_SCREENING: 1, EDITOR_ASSIGNED: 3, REVIEWERS_INVITED: 3, IN_REVIEW: 4, DECISION_PENDING: 5, REVISION_SUBMITTED: 5, MINOR_REVISION: 6, MAJOR_REVISION: 6, ACCEPTED: 6, IN_PRODUCTION: 6, PROOFING: 6, SCHEDULED: 6, PUBLISHED: 7, REJECTED: 6, WITHDRAWN: 0 };
  J.stepInfo = function (ms) {
    const done = DONE[ms.state] || 0, m = ms.milestones || {};
    const times = [m.received, ms.screening && ms.screening.passedAt, m.assigned, m.invited, m.review, m.decision, m.published];
    return J.STEPS.map((label, i) => ({ label, status: i < done ? 'done' : i === done && !J.TERMINAL.includes(ms.state) ? 'current' : 'pending', at: i < done ? times[i] : null }));
  };

  /* ---------- deadlines, reminders and escalation (PRD §8) ---------- */
  J.dueItems = function (ms) {
    const d = J.state.settings.deadlines, out = [], ex = ms.extensions || {};
    const add = (k, label, ownerRole, ownerId, start, days) => out.push({ key: ms.id + ':' + k, short: k, label, ownerRole, ownerId, dueAt: start + (days + ((ex[k] || {}).days || 0)) * DAY, startAt: start, days: days + ((ex[k] || {}).days || 0), msId: ms.id });
    if (ms.state === 'TECHNICAL_CHECK' || ms.state === 'EDITORIAL_SCREENING') {
      if (ms.screening && ms.screening.passedAt) add('assign', 'Editor assignment', 'eic', null, ms.screening.passedAt, d.assign);
      else add('screening', 'Initial editorial screening', 'editor', ms.editorId, (ms.milestones && ms.milestones.received) || ms.stateAt, d.screening);
    }
    if (ms.state === 'DECISION_PENDING') add('decision', 'Final editorial decision', 'editor', ms.editorId, ms.stateAt, d.decision);
    if (ms.state === 'MINOR_REVISION') add('revision', 'Minor revision (author)', 'author', ms.submitterId, ms.stateAt, d.minor);
    if (ms.state === 'MAJOR_REVISION') add('revision', 'Major revision (author)', 'author', ms.submitterId, ms.stateAt, d.major);
    if (ms.state === 'IN_PRODUCTION' || ms.state === 'PROOFING') add('production', 'Copyediting and production', 'editor', ms.editorId, ms.stateAt, d.production);
    ms.reviews.filter(r => r.round === ms.round).forEach(r => {
      if (r.status === 'invited') add('inv-' + r.id, 'Reviewer invitation response', 'reviewer', r.reviewerId, r.invitedAt, d.invite);
      if (r.status === 'accepted') add('rev-' + r.id, 'Peer review completion', 'reviewer', r.reviewerId, r.acceptedAt, d.review);
    });
    return out;
  };
  J.itemStatus = function (it, now) {
    now = now || J.now(); const diff = (now - it.dueAt) / DAY;
    if (diff >= 7) return { code: 'escalated', label: 'Overdue ' + Math.floor(diff) + 'd · escalated to EiC', level: 'red' };
    if (diff >= 0) return { code: 'overdue', label: diff < 1 ? 'Due today / overdue' : 'Overdue ' + Math.floor(diff) + 'd', level: 'amber' };
    if (diff >= -3) return { code: 'soon', label: 'Due in ' + Math.ceil(-diff) + 'd', level: 'amber' };
    return { code: 'ok', label: 'Due in ' + Math.ceil(-diff) + 'd', level: 'green' };
  };
  const LADDER = [['T-3', -3], ['T', 0], ['T+1', 1], ['T+3', 3], ['T+7', 7]];
  J.LADDER = LADDER; J.WITHDRAWABLE = WITHDRAWABLE;
  J.runScheduler = function () {
    J.asSystem(() => { J.runAlerts(); });
    J.asSystem(() => {
      const now = J.now();
      J.state.manuscripts.forEach(ms => {
        if (J.TERMINAL.includes(ms.state) || ms.state === 'DRAFT') return;
        ms.reminders = ms.reminders || {};
        // auto-expire unanswered reviewer invitations at T
        ms.reviews.filter(r => r.round === ms.round && r.status === 'invited').forEach(r => {
          const it = J.dueItems(ms).find(i => i.short === 'inv-' + r.id);
          if (it && now >= it.dueAt) {
            r.status = 'expired'; r.respondedAt = now; J.audit('review.invite.expired', ms.tracking, 'Invitation expired automatically (no response)');
            const ed = J.user(ms.editorId) || eicUser(); J.mail(ed, 'Reviewer invitation expired: ' + ms.tracking, 'An invitation received no response by its deadline and has expired. Please invite the next candidate.');
            J.reconcile(ms);
          }
        });
        J.dueItems(ms).forEach(it => {
          LADDER.forEach(([step, off]) => {
            const rk = it.key + '|' + step;
            if (now >= it.dueAt + off * DAY && !ms.reminders[rk]) {
              ms.reminders[rk] = now;
              const owner = it.ownerId ? J.user(it.ownerId) : null, ed = J.user(ms.editorId), eic = eicUser();
              let to = owner || eic;
              if (step === 'T+3') to = ed && it.ownerRole !== 'editor' ? ed : eic;
              if (step === 'T+7') to = eic;
              const subj = (step === 'T-3' ? 'Reminder: ' : step === 'T' ? 'Due today: ' : step === 'T+1' ? 'Overdue: ' : step === 'T+3' ? 'Overdue 3 days (editor notified): ' : 'ESCALATION to Editor-in-Chief: ') + it.label + ': ' + ms.tracking;
              J.mail(to, subj, 'Item: ' + it.label + '\nDue: ' + new Date(it.dueAt).toISOString().slice(0, 10) + '\nLadder step: ' + step + '\n(Simulated email. No real message is sent.)');
              J.audit('reminder.sent', ms.tracking, step + ' · ' + it.label + ' → ' + (to ? to.name : 'office'));
            }
          });
        });
      });
    });
  };

  /* ---------- review engine ---------- */
  J.reconcile = function (ms) {
    J.asSystem(() => {
      const rs = ms.reviews.filter(r => r.round === ms.round);
      const acc = rs.filter(r => r.status === 'accepted' || r.status === 'submitted').length;
      const pend = rs.filter(r => r.status === 'invited').length, open = rs.filter(r => r.status === 'accepted').length, sub = rs.filter(r => r.status === 'submitted').length;
      if (ms.state === 'REVIEWERS_INVITED' && (acc >= 2 || (pend === 0 && acc >= 1))) J.transition(ms, 'IN_REVIEW', 'Reviewers confirmed');
      if (ms.state === 'IN_REVIEW' && open === 0 && pend === 0 && sub >= 1) J.transition(ms, 'DECISION_PENDING', 'All reports received');
    });
    J.autoDecide(ms);
  };
  const norm = s => (s || '').trim().toLowerCase();
  J.activeReviews = id => J.state.manuscripts.reduce((n, m) => n + m.reviews.filter(r => r.reviewerId === id && (r.status === 'accepted' || r.status === 'invited') && !J.TERMINAL.includes(m.state)).length, 0);
  J.coiCheck = function (ms, rv) {
    const issues = [];
    if (ms.authors.some(a => norm(a.affiliation) && norm(a.affiliation) === norm(rv.affiliation))) issues.push('Same institution as an author (' + rv.affiliation + ')');
    if (ms.authors.some(a => norm(a.name) === norm(rv.name))) issues.push('Reviewer is listed as an author');
    if (ms.submitterId === rv.id) issues.push('Reviewer is the submitter');
    if ((ms.excludedReviewers || '').toLowerCase().includes(norm(rv.name))) issues.push('Author asked to exclude this reviewer');
    if (ms.reviews.some(r => r.reviewerId === rv.id && r.round === ms.round && ['invited', 'accepted', 'submitted'].includes(r.status))) issues.push('Already invited in this round');
    if (J.activeReviews(rv.id) >= J.config.limits.reviewerCap) issues.push('Workload cap reached (' + J.config.limits.reviewerCap + ' active reviews)');
    return issues;
  };
  J.invite = function (ms, reviewerId) {
    J.require('invite');
    if (!['EDITOR_ASSIGNED', 'REVIEWERS_INVITED', 'IN_REVIEW'].includes(ms.state)) throw new Error('Reviewers can be invited only after an editor is assigned and before a decision.');
    const rv = J.user(reviewerId), issues = J.coiCheck(ms, rv);
    if (issues.length) throw new Error('Invitation blocked: ' + issues.join('; '));
    const r = { id: 'rv' + J.now() + Math.floor(Math.random() * 1e4), round: ms.round, reviewerId, status: 'invited', invitedAt: J.now() };
    ms.reviews.push(r); J.audit('review.invite', ms.tracking, 'Invited reviewer ' + rv.name);
    J.mail(rv, 'Invitation to review ' + ms.tracking, 'You are invited to review a manuscript for ' + J.config.journal.short + '. Please respond within ' + J.state.settings.deadlines.invite + ' days.');
    if (ms.state === 'EDITOR_ASSIGNED') J.transition(ms, 'REVIEWERS_INVITED', 'First invitation sent');
    return r;
  };
  J.respond = function (rid, accept, reason) {
    const ms = J.state.manuscripts.find(m => m.reviews.some(r => r.id === rid)), r = ms.reviews.find(x => x.id === rid);
    J.require('review.respond');
    if (r.reviewerId !== J.actor().id) throw new Error('This invitation belongs to another reviewer.');
    if (r.status !== 'invited') throw new Error('This invitation is no longer open.');
    r.status = accept ? 'accepted' : 'declined'; r.respondedAt = J.now(); if (accept) r.acceptedAt = r.respondedAt; else r.declineReason = reason || '';
    J.audit(accept ? 'review.accept' : 'review.decline', ms.tracking, accept ? 'Reviewer accepted' : 'Reviewer declined: ' + (reason || 'no reason'));
    J.reconcile(ms); return ms;
  };
  J.submitReview = function (rid, report) {
    const ms = J.state.manuscripts.find(m => m.reviews.some(r => r.id === rid)), r = ms.reviews.find(x => x.id === rid);
    J.require('review.submit');
    if (r.reviewerId !== J.actor().id) throw new Error('This assignment belongs to another reviewer.');
    if (r.status !== 'accepted') throw new Error('Accept the invitation before submitting a report.');
    if (!report.toAuthor || report.toAuthor.trim().length < 20) throw new Error('Comments to the author are required (at least a few sentences).');
    if (!report.rec) throw new Error('Choose a recommendation.');
    r.report = report; r.status = 'submitted'; r.submittedAt = J.now();
    J.audit('review.submit', ms.tracking, 'Report submitted (recommendation: ' + report.rec + ')');
    const ed = J.user(ms.editorId); if (ed) J.mail(ed, 'Review report received: ' + ms.tracking, 'A reviewer report has been submitted.');
    J.reconcile(ms); return ms;
  };

  /* ---------- submission ---------- */
  J.newDraft = function () {
    J.require('ms.create');
    const me = J.me(), id = 'm' + J.now() + Math.floor(Math.random() * 1e4);
    const ms = { id, tracking: null, title: '', abstract: '', keywords: [], subject: '', articleType: '', jel: '', funding: '', authors: [{ name: me.name, affiliation: me.affiliation, orcid: me.orcid || '', country: '', ror: '', email: me.email, corresponding: true }], submitterId: me.id, state: 'DRAFT', stateAt: J.now(), round: 1, editorId: null, files: [], declarations: {}, suggestedReviewers: '', excludedReviewers: '', reviews: [], decisions: [], timeline: [], milestones: {}, extensions: {}, reminders: {}, messages: [], production: {}, wizardStep: 1, createdAt: J.now() };
    J.state.manuscripts.push(ms); J.audit('ms.draft.create', id, 'Draft created'); J.save(); return ms;
  };
  J.DECLS = [['originality', 'The work is original, not under consideration elsewhere, and not previously published.'], ['ethics', 'Ethical approval was obtained where required (or is not applicable).'], ['coi', 'All conflicts of interest are declared (or there are none).'], ['funding', 'All funding sources are declared (or there are none).'], ['data', 'A data availability statement is included in the manuscript.'], ['ai', 'Any use of AI tools in preparing the work is disclosed in the manuscript.'], ['consent', 'All authors have consented to this submission.']];
  /* ROR id: nine characters, `0` + six Crockford base32 characters + two check digits (98 minus value*100 mod 97). Catches typing slips only; it does not prove the id exists. */
  J.rorId = function (v) {
    const s = String(v || '').trim().replace(/^(https?:\/\/)?(www\.)?ror\.org\//i, '').replace(/\/+$/, '').toLowerCase();
    if (!/^0[0-9a-hjkmnp-tv-z]{6}[0-9]{2}$/.test(s)) return null;
    let n = 0; for (const ch of s.slice(1, 7)) n = (n * 32 + '0123456789abcdefghjkmnpqrstvwxyz'.indexOf(ch)) % 97;
    return +s.slice(7) === 98 - (n * 100) % 97 ? s : null;
  };
  J.articleType = key => J.config.journal.articleTypes.find(t => t.key === key) || null;
  J.articleTypeIsResearch = key => !!(J.articleType(key) || {}).research;
  J.countryName = code => J.config.countries[code] || '';
  J.validateSubmission = function (ms) {
    const p = [];
    if (!ms.title.trim()) p.push('Title is required.');
    if (ms.abstract.trim().length < 50) p.push('Abstract must be at least 50 characters.');
    if (ms.keywords.length < 3) p.push('Provide at least 3 keywords.');
    if (!ms.subject) p.push('Choose a subject area.');
    if (!ms.articleType) p.push('Choose the article type.');
    if (!ms.authors.length || ms.authors.some(a => !a.name.trim() || !a.affiliation.trim())) p.push('Every author needs a name and an affiliation.');
    else if (ms.authors.some(a => !a.country)) p.push('Every author needs a country (the country of the institution named).');
    if (ms.authors.some(a => a.ror && !J.rorId(a.ror))) p.push('One author has a ROR id that is not valid (nine characters, for example 03vek6s52).');
    if (!ms.authors.some(a => a.corresponding)) p.push('Mark a corresponding author.');
    if (!ms.files.some(f => f.kind === 'manuscript')) p.push('Upload the anonymised manuscript.');
    J.DECLS.forEach(([k, t]) => { if (!ms.declarations[k]) p.push('Declaration not confirmed: ' + t); });
    return p;
  };
  J.anonymityWarnings = function (ms) {
    const w = [], f = ms.files.filter(x => x.kind === 'manuscript').pop();
    const names = ms.authors.flatMap(a => a.name.split(/\s+/).filter(t => t.length > 3));
    const hay = [['title', ms.title], ['abstract', ms.abstract], f ? ['file name', f.name] : null].filter(Boolean);
    hay.forEach(([where, text]) => names.forEach(n => { if (text.toLowerCase().includes(n.toLowerCase())) w.push('Possible author name "' + n + '" found in the ' + where + '.'); }));
    return [...new Set(w)];
  };
  J.submit = function (ms) {
    J.require('ms.create'); if (ms.state !== 'DRAFT') throw new Error('Only drafts can be submitted.');
    const p = J.validateSubmission(ms); if (p.length) throw new Error(p[0] + (p.length > 1 ? ' (+' + (p.length - 1) + ' more)' : ''));
    const y = new Date(J.now()).getUTCFullYear(), n = (J.state.seq[y] || 0) + 1; J.state.seq[y] = n;
    ms.tracking = J.config.journal.code + '-' + y + '-' + String(n).padStart(5, '0');
    J.transition(ms, 'SUBMITTED', 'Submitted by author'); ms.submittedAt = J.now();
    J.sys(ms, 'TECHNICAL_CHECK', 'Automatic acknowledgement and file checks queued');
    J.mail(J.me(), 'Submission received: ' + ms.tracking, 'Thank you. Your manuscript "' + ms.title + '" was received. Track it at any time in the Author Portal.');
    J.autoTechCheck(ms); J.autopilot(ms); J.save(); return ms;
  };
  J.addFile = function (ms, f) {
    J.require('file.upload.own');
    const ext = (f.name.split('.').pop() || '').toLowerCase();
    if (!J.config.limits.allowedExt.includes(ext)) throw new Error('File type ".' + ext + '" is not allowed (allowed: ' + J.config.limits.allowedExt.join(', ') + ').');
    if (f.size > J.config.limits.maxFileMB * 1048576) throw new Error('File exceeds ' + J.config.limits.maxFileMB + ' MB.');
    const version = ms.files.filter(x => x.kind === f.kind).length + 1;
    const rec = { id: 'f' + J.now() + Math.floor(Math.random() * 1e4), name: f.name, size: f.size, kind: f.kind, sha256: f.sha256, version, uploadedAt: J.now(), by: J.actor().id, round: f.round || ms.round, note: f.note || '' };
    ms.files.push(rec); J.audit('file.upload', ms.tracking || ms.id, f.kind + ' v' + version + ' · ' + f.name + ' · sha256 ' + f.sha256.slice(0, 12) + '…'); return rec;
  };
  J.withdraw = function (ms, reason) {
    J.require('ms.withdraw'); if (!reason || !reason.trim()) throw new Error('A reason is required to withdraw.');
    J.transition(ms, 'WITHDRAWN', reason); ms.reviews.forEach(r => { if (r.status === 'invited' || r.status === 'accepted') r.status = 'cancelled'; });
  };
  J.submitRevision = function (ms, response) {
    J.require('ms.revise'); if (!response || response.trim().length < 20) throw new Error('Please write a response to the reviewers/editor (a few sentences).');
    if (!ms.files.some(f => f.round === ms.round + 1 && f.kind === 'manuscript')) throw new Error('Upload the revised manuscript first.');
    ms.responses = ms.responses || []; ms.responses.push({ round: ms.round, at: J.now(), text: response });
    J.transition(ms, 'REVISION_SUBMITTED', 'Revised manuscript and response uploaded');
  };

  /* ---------- editorial ---------- */
  J.screen = function (ms, c) {
    J.require('screen');
    if (!['TECHNICAL_CHECK', 'EDITORIAL_SCREENING'].includes(ms.state)) throw new Error('Manuscript is not in screening.');
    ms.screening = Object.assign(ms.screening || {}, c);
    if (ms.state === 'TECHNICAL_CHECK') J.transition(ms, 'EDITORIAL_SCREENING', 'Technical check passed');
    ms.screening.passedAt = J.now(); J.audit('ms.screening', ms.tracking, 'Screening passed (similarity ' + (c.similarity === '' ? 'n/a' : c.similarity + '%') + ')');
  };
  J.assignEditor = function (ms, editorId) {
    J.require('assign'); if (ms.state !== 'EDITORIAL_SCREENING' || !(ms.screening && ms.screening.passedAt)) throw new Error('Complete screening before assigning an editor.');
    const ed = J.user(editorId);
    if (ms.authors.some(a => norm(a.affiliation) === norm(ed.affiliation))) throw new Error('Conflict of interest: ' + ed.name + ' shares an institution with an author. Choose another editor.');
    ms.editorId = editorId; J.transition(ms, 'EDITOR_ASSIGNED', 'Assigned to ' + ed.name);
    J.mail(ed, 'Manuscript assigned: ' + ms.tracking, 'You have been assigned as handling editor.');
  };
  J.deskReject = function (ms, reason) {
    if (!reason || !reason.trim()) throw new Error('A reason is required.');
    J.transition(ms, 'REJECTED', 'Desk rejection: ' + reason); ms.decisions.push({ round: 0, type: 'DESK_REJECT', letter: reason, at: J.now(), by: J.actor().id });
    J.mail(J.user(ms.submitterId), 'Decision on ' + ms.tracking, reason);
  };
  J.returnToAuthor = function (ms, reason) { if (!reason.trim()) throw new Error('Explain what the author must fix.'); J.transition(ms, 'DRAFT', 'Returned to author: ' + reason); ms.returnedReason = reason; J.mail(J.user(ms.submitterId), 'Action needed on ' + ms.tracking, reason); };
  J.decide = function (ms, type, letter) {
    J.require('decide'); if (!letter || letter.trim().length < 20) throw new Error('A decision letter is required.');
    const map = { accept: 'ACCEPTED', minor: 'MINOR_REVISION', major: 'MAJOR_REVISION', reject: 'REJECTED' }; if (!map[type]) throw new Error('Unknown decision.');
    J.transition(ms, map[type], 'Decision: ' + type);
    ms.decisions.push({ round: ms.round, type, letter, at: J.now(), by: J.actor().id });
    J.mail(J.user(ms.submitterId), 'Decision on ' + ms.tracking + ': ' + J.STATE_LABEL[map[type]], letter);
    if (type === 'accept' && J.state.settings.automation.autoProduction) J.sys(ms, 'IN_PRODUCTION', 'Automatic: production started after acceptance');
  };
  /* ---------- automatic decisions ----------
     The rule is deliberately narrow. Reports that agree decide the paper; anything contested, thin or unusual is left in "Decision pending" for a human editor.
       accept    every report says accept and the average score is at least 3.5
       reject    every report says reject
       minor     every report says accept or minor, at least one says minor
       major     reports say accept, minor or major, at least one says major
     Held for an editor: fewer than 2 reports, a reject mixed with any other recommendation, a low-scoring accept, or a third round.
     Nothing here is a judgement call; the letter quotes the reviewers' own comments to the author. */
  J.AUTO_RULE = { minReports: 2, acceptMeanScore: 3.5, maxRound: 2 };
  J.decisionPlan = function (ms) {
    const R = J.AUTO_RULE, rs = ms.reviews.filter(r => r.round === ms.round && r.status === 'submitted' && r.report);
    if (rs.length < R.minReports) return { hold: 'only ' + rs.length + ' report(s); at least ' + R.minReports + ' are needed' };
    if (ms.round > R.maxRound) return { hold: 'round ' + ms.round + ' is past the automatic limit of ' + R.maxRound };
    const recs = rs.map(r => r.report.rec), has = k => recs.includes(k);
    const scores = rs.flatMap(r => Object.values(r.report.scores || {}).map(Number)).filter(n => n > 0), mean = scores.length ? scores.reduce((a, b) => a + b, 0) / scores.length : 0;
    if (has('reject') && recs.some(x => x !== 'reject')) return { hold: 'the reviewers disagree (reject mixed with ' + [...new Set(recs.filter(x => x !== 'reject'))].join(', ') + ')' };
    if (recs.every(x => x === 'reject')) return { type: 'reject', why: 'all ' + rs.length + ' reports recommend rejection' };
    if (recs.every(x => x === 'accept')) return mean >= R.acceptMeanScore ? { type: 'accept', why: 'all ' + rs.length + ' reports recommend acceptance (mean score ' + mean.toFixed(1) + ')' } : { hold: 'all recommend acceptance but the mean score is ' + mean.toFixed(1) + ', below ' + R.acceptMeanScore };
    if (has('major')) return { type: 'major', why: 'the reports ask for at least a major revision' };
    return { type: 'minor', why: 'the reports ask for a minor revision' };
  };
  J.autoLetter = function (ms, plan) {
    const d = J.state.settings.deadlines, rs = ms.reviews.filter(r => r.round === ms.round && r.status === 'submitted' && r.report);
    const head = { accept: 'We are pleased to accept your manuscript for publication in ' + J.config.journal.name + '.', minor: 'Your manuscript needs a minor revision before it can be accepted. Please submit your revision within ' + d.minor + ' days.', major: 'Your manuscript needs a major revision before it can be considered further. Please submit your revision within ' + d.major + ' days, with a response to each point.', reject: 'After peer review we are unable to publish your manuscript in ' + J.config.journal.name + '.' }[plan.type];
    const body = rs.map((r, i) => 'Reviewer ' + (i + 1) + ' (recommendation: ' + r.report.rec + ')\n' + r.report.toAuthor.trim()).join('\n\n');
    return 'Dear author,\n\n' + head + '\n\nThis decision follows the reviewers\' recommendations: ' + plan.why + '. It was issued automatically under the journal\'s published decision rule. If you think it is wrong, write to the editorial office (' + J.config.contact.editorialOffice + ') and a human editor will look at it.\n\n' + body;
  };
  J.autoDecide = function (ms) {
    if (!J.state.settings.automation.autoDecide || ms.state !== 'DECISION_PENDING') return;
    const plan = J.decisionPlan(ms);
    if (plan.hold) { J.asSystem(() => J.audit('decision.auto.held', ms.tracking, 'Left for a human editor: ' + plan.hold)); const ed = J.user(ms.editorId); if (ed) J.mail(ed, 'Needs your decision: ' + ms.tracking, 'The reports are in, but the automatic decision rule did not apply: ' + plan.hold + '.'); return; }
    const map = { accept: 'ACCEPTED', minor: 'MINOR_REVISION', major: 'MAJOR_REVISION', reject: 'REJECTED' }, letter = J.autoLetter(ms, plan);
    J.asSystem(() => {
      J.transition(ms, map[plan.type], 'Automatic decision: ' + plan.type + ' (' + plan.why + ')');
      ms.decisions.push({ round: ms.round, type: plan.type, letter, at: J.now(), by: null, auto: true });
      J.audit('decision.auto', ms.tracking, plan.type + ': ' + plan.why);
      J.mail(J.user(ms.submitterId), 'Decision on ' + ms.tracking + ': ' + J.STATE_LABEL[map[plan.type]], letter);
      const ed = J.user(ms.editorId); if (ed) J.mail(ed, 'Decided automatically: ' + ms.tracking, 'The decision rule issued "' + plan.type + '" because ' + plan.why + '.');
      if (plan.type === 'accept' && J.state.settings.automation.autoProduction) J.transition(ms, 'IN_PRODUCTION', 'Automatic: production started after acceptance');
    });
  };
  J.startReReview = function (ms) {
    J.require('decide'); if (ms.state !== 'REVISION_SUBMITTED') throw new Error('No revision to re-review.');
    const prev = ms.reviews.filter(r => r.round === ms.round && r.status === 'submitted').map(r => r.reviewerId);
    ms.round += 1; J.transition(ms, 'REVIEWERS_INVITED', 'Round ' + ms.round + ' re-review');
    prev.forEach(id => { const rv = J.user(id); ms.reviews.push({ id: 'rv' + J.now() + id, round: ms.round, reviewerId: id, status: 'invited', invitedAt: J.now() }); J.mail(rv, 'Re-review invitation: ' + ms.tracking, 'A revised manuscript is ready for your re-review.'); });
  };
  J.extend = function (ms, short, days, reason) { J.require('extend'); if (!reason || !reason.trim()) throw new Error('A reason is required for an extension.'); ms.extensions[short] = { days: ((ms.extensions[short] || {}).days || 0) + days, reason }; J.audit('deadline.extend', ms.tracking, short + ' +' + days + 'd: ' + reason); };
  J.message = function (ms, text) { J.require('message'); if (!text.trim()) throw new Error('Message is empty.'); ms.messages.push({ at: J.now(), by: J.actor().id, text }); J.mail(J.user(ms.submitterId), 'Message from the editorial office: ' + ms.tracking, text); J.audit('correspondence.send', ms.tracking, 'Message to author'); };
  J.production = function (ms, step) {
    J.require('production');
    if (step === 'start') J.transition(ms, 'IN_PRODUCTION', 'Production started');
    if (step === 'proof') { ms.production.copyedited = J.now(); J.transition(ms, 'PROOFING', 'Copyedit complete; proofs sent to author'); J.mail(J.user(ms.submitterId), 'Proofs ready: ' + ms.tracking, 'Please review and approve your proofs.'); }
    if (step === 'schedule') { if (!ms.production.proofApproved) throw new Error('The author has not approved the proofs yet.'); J.transition(ms, 'SCHEDULED', 'Scheduled for issue'); }
  };
  J.approveProof = function (ms) { J.require('proof.approve'); if (ms.state !== 'PROOFING') throw new Error('Not in proofing.'); ms.production.proofApproved = J.now(); J.audit('proof.approve', ms.tracking, 'Author approved proofs'); J.autoPublish(ms); };
  J.publish = function (ms, issueId) {
    J.require('publish'); const issue = J.state.issues.find(i => i.id === issueId); if (!issue) throw new Error('Choose an issue.');
    J.transition(ms, 'PUBLISHED', 'Published in ' + issue.label);
    const art = { id: 'a' + J.now(), msId: ms.id, title: ms.title, abstract: ms.abstract, keywords: ms.keywords, subject: ms.subject, articleType: ms.articleType || '', authors: ms.authors.map(a => ({ name: a.name, affiliation: a.affiliation, orcid: a.orcid, country: a.country || '', ror: J.rorId(a.ror) || '' })), receivedAt: (ms.milestones || {}).received || null, revisedAt: (ms.timeline.filter(e => e.to === 'REVISION_SUBMITTED').pop() || {}).at || null, acceptedAt: (ms.decisions.filter(d => d.type === 'accept').pop() || {}).at || null, issueId, publishedAt: J.now(), doi: null, views: 0, sample: !!ms.sample };
    J.state.articles.push(art); ms.articleId = art.id; return art;
  };


  /* ---------- registration (simulated email verification; NO passwords are collected or stored in this prototype) ---------- */
  J.orcidValid = function (v) {
    if (!/^\d{4}-\d{4}-\d{4}-\d{3}[\dX]$/.test(v)) return false;
    const d = v.replace(/-/g, ''); let t = 0; for (let i = 0; i < 15; i++) t = (t + +d[i]) * 2;
    const c = (12 - (t % 11)) % 11; return d[15] === (c === 10 ? 'X' : String(c));
  };
  J.register = function (f) {
    const email = (f.email || '').trim().toLowerCase();
    if (!f.name || f.name.trim().length < 3) throw new Error('Enter your full name.');
    if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) throw new Error('Enter a valid email address.');
    if (J.state.users.some(u => (u.email || '').toLowerCase() === email)) throw new Error('An account with this email already exists (the production system would not reveal this).');
    if (!f.affiliation || !f.affiliation.trim()) throw new Error('Institutional affiliation is required.');
    if (f.orcid && !J.orcidValid(f.orcid.trim())) throw new Error('ORCID iD is not valid (format 0000-0000-0000-0000 with a correct check digit).');
    if (!f.agree) throw new Error('Please accept the privacy and publication-ethics terms.');
    const role = f.role === 'reviewer' ? 'reviewer' : 'author', id = 'u' + J.now() + Math.floor(Math.random() * 1e4);
    const u = { id, role, name: f.name.trim(), email, affiliation: f.affiliation.trim(), orcid: (f.orcid || '').trim(), keywords: (f.keywords || '').split(',').map(x => x.trim()).filter(Boolean), verified: false, token: J.sha256(id + J.now()).slice(0, 24), registeredAt: J.now() };
    J.state.users.push(u);
    J.asSystem(() => { J.audit('auth.register', id, 'Account created (' + role + '), awaiting email verification'); J.mail(u, 'Verify your email for ' + J.config.journal.short, 'Welcome. Open this link to verify your address: #/verify/' + u.token); });
    J.save(); return u;
  };
  J.verifyEmail = function (token) {
    const u = J.state.users.find(x => x.token && x.token === token);
    if (!u) throw new Error('This verification link is invalid or has already been used.');
    u.verified = true; u.token = null; J.state.session = { userId: u.id };
    J.audit('auth.verify', u.id, 'Email verified; signed in'); J.save(); return u;
  };

  /* ---------- automation (administrative steps only; editorial judgement stays human) ---------- */
  J.autoTechCheck = function (ms) {
    if (!J.state.settings.automation.autoScreen || ms.state !== 'TECHNICAL_CHECK') return;
    const checks = [], hold = [];
    const ok = (label, pass, detail) => { checks.push({ label, pass, detail }); if (!pass) hold.push(label + (detail ? ': ' + detail : '')); };
    ok('Required files present', ms.files.some(f => f.kind === 'manuscript'));
    ok('File types and sizes valid', ms.files.every(f => J.config.limits.allowedExt.includes((f.name.split('.').pop() || '').toLowerCase())));
    ok('Declarations complete', J.DECLS.every(([k]) => ms.declarations[k]));
    const aw = J.anonymityWarnings(ms); ok('Anonymisation (basic text check)', aw.length === 0, aw[0] || '');
    const sc = J.scopeCheck(ms); ok('Within journal scope (keyword check, advisory)', !sc.flag, sc.flag ? 'few scope terms matched' : '');
    checks.push({ label: 'Similarity screening', pass: null, detail: 'Stub: no similarity service is connected (decision D1). The editor records the result manually.' });
    checks.push({ label: 'Virus scan', pass: null, detail: 'Stub: there is no scanner in the prototype' });
    ms.techCheck = { at: J.now(), checks, hold };
    J.audit('automation.techcheck', ms.tracking, hold.length ? 'Held for editor: ' + hold.join('; ') : 'All automated checks passed');
    if (!hold.length) J.sys(ms, 'EDITORIAL_SCREENING', 'Automatic: technical checks passed');
    else { const eic = J.state.users.find(u => u.role === 'eic'); J.mail(eic, 'Automated checks flagged ' + ms.tracking, hold.join('\n')); }
  };
  /* DEMO ONLY, off unless settings.automation.demoAutopilot is switched on (it is deliberately not in the stored defaults or in policy.json). Plays the editor, the reviewers and the author so a demo can run from submission to publication
     without clicks. In the live system these steps are done by people: the system never screens, assigns, reviews or decides on its own. Every action it takes is
     written to the audit log as "Demo autopilot acting as ...". It stops, leaving the paper to a human, whenever an automated check holds it or no editor or reviewer is eligible. */
  J.autopilot = function (ms) {
    if (!J.state.settings.automation.demoAutopilot) return;
    const original = J.state.session, say = (who, what) => J.asSystem(() => J.audit('demo.autopilot', ms.tracking, 'Demo autopilot acting as ' + who + ': ' + what));
    const as = (u, fn) => { J.state.session = { userId: u.id }; return fn(); };
    const eic = J.state.users.find(u => u.role === 'eic'), author = J.user(ms.submitterId);
    try {
      if (ms.state !== 'EDITORIAL_SCREENING') return say('system', 'stopped, the automated checks held this paper for an editor');
      as(eic, () => J.screen(ms, { scope: true, format: true, similarity: '' })); say('Editor-in-Chief', 'screening passed');
      const ed = J.suggestEditor(ms); if (!ed) return say('system', 'stopped, no editor without a conflict of interest is available');
      as(eic, () => J.assignEditor(ms, ed.id)); say('Editor-in-Chief', 'assigned ' + ed.name);
      const n = as(ed, () => J.autoInvite(ms, 2)); say(ed.name, 'invited ' + n + ' suggested reviewers');
      ms.reviews.filter(r => r.round === ms.round && r.status === 'invited').forEach(r => {
        const rv = J.user(r.reviewerId);
        as(rv, () => J.respond(r.id, true));
        as(rv, () => J.submitReview(r.id, { scores: { originality: 4, methodology: 4, significance: 4, clarity: 4 }, toAuthor: 'Simulated report from the demo autopilot. A real reviewer would comment here on the paper itself.', toEditor: 'Simulated.', rec: 'accept' }));
        say(rv.name, 'accepted the invitation and sent a simulated report recommending acceptance');
      });
      if (ms.state !== 'DECISION_PENDING' && ms.state !== 'IN_PRODUCTION') return say('system', 'stopped, the reports are not all in or the decision was not an acceptance');
      if (ms.state === 'DECISION_PENDING') { as(ed, () => J.decide(ms, 'accept', 'Simulated decision letter from the demo autopilot. In the live system the handling editor writes this.')); say(ed.name, 'accepted the paper'); }
      if (ms.state === 'IN_PRODUCTION') { as(eic, () => J.production(ms, 'proof')); say('Editor-in-Chief', 'copyediting done, proofs sent'); as(author, () => J.approveProof(ms)); say(author.name, 'approved the proofs'); }
    } catch (e) { say('system', 'stopped: ' + e.message); } finally { J.state.session = original; }
  };
  J.openIssue = () => J.state.issues.find(i => i.status !== 'published');
  J.autoPublish = function (ms) {
    if (!J.state.settings.automation.autoPublish || ms.state !== 'PROOFING' || !ms.production.proofApproved) return;
    const iss = J.openIssue(); if (!iss) return;
    J.asSystem(() => { J.transition(ms, 'SCHEDULED', 'Automatic: proofs approved; scheduled into ' + iss.label); J.publish(ms, iss.id); J.audit('automation.publish', ms.tracking, 'Published automatically under the EiC-configured policy'); const u = J.user(ms.submitterId); J.mail(u, 'Your article is published: ' + ms.tracking, 'Your article is now online.'); });
  };
  J.suggestEditor = function (ms) {
    const load = id => J.state.manuscripts.filter(m => m.editorId === id && !J.TERMINAL.includes(m.state)).length;
    const norm = x => (x || '').trim().toLowerCase();
    return J.state.users.filter(u => u.role === 'editor' && !ms.authors.some(a => norm(a.affiliation) === norm(u.affiliation))).sort((a, b) => load(a.id) - load(b.id))[0] || null;
  };
  J.autoInvite = function (ms, n) {
    J.require('invite'); let sent = 0;
    for (const s of J.suggestReviewers(ms)) { if (sent >= (n || 2)) break; if (s.coi.length) continue; J.invite(ms, s.rv.id); sent++; }
    if (!sent) throw new Error('No eligible reviewer found (all blocked by conflicts or workload).');
    return sent;
  };
  J.setting = (path, v) => { J.require('settings'); const k = path.split('.'); let o = J.state.settings; k.slice(0, -1).forEach(x => (o = o[x] || (o[x] = {}))); o[k.pop()] = v; J.audit('settings.change', 'settings', path + ' = ' + v); };

  /* ---------- AI-assisted (advisory only, runs locally; PRD §10) ---------- */
  J.tokens = s => (s || '').toLowerCase().split(/[^a-z]+/).filter(t => t.length > 3);
  J.suggestReviewers = function (ms) {
    const bag = new Set(J.tokens([ms.title, ms.abstract, ms.keywords.join(' '), ms.subject].join(' ')));
    const res = J.state.users.filter(u => u.role === 'reviewer').map(rv => {
      const matched = [...new Set(rv.keywords.filter(k => J.tokens(k).some(t => bag.has(t))))];
      return { rv, score: matched.length, matched, coi: J.coiCheck(ms, rv), load: J.activeReviews(rv.id) };
    }).sort((a, b) => b.score - a.score);
    J.state.aiLog.push({ at: J.now(), purpose: 'reviewer-matching', model: 'local keyword overlap (no external service)', ms: ms.tracking, by: J.actor().id });
    J.audit('ai.invoke', ms.tracking, 'Reviewer matching (local, advisory)');
    return res;
  };
  J.scopeCheck = function (ms) {
    const text = (ms.title + ' ' + ms.abstract + ' ' + ms.keywords.join(' ')).toLowerCase();
    const hits = J.config.journal.scope.filter(k => text.includes(k));
    return { hits, flag: hits.length < 2 };
  };

  /* ---------- views of data respecting the identity firewall (PRD §7) ---------- */
  J.authorView = function (ms) {
    const cur = ms.reviews.filter(r => r.round === ms.round);
    return {
      reviewersAssigned: cur.filter(r => ['accepted', 'submitted'].includes(r.status)).length,
      invitationsPending: cur.filter(r => r.status === 'invited').length,
      reportsReceived: cur.filter(r => r.status === 'submitted').length,
      daysInReview: ms.milestones && ms.milestones.review && ['IN_REVIEW', 'DECISION_PENDING'].includes(ms.state) ? Math.floor((J.now() - ms.milestones.review) / DAY) : null
    };
  };
  J.visibleMs = function (user) {
    const all = J.state.manuscripts;
    if (!user) return [];
    if (user.role === 'author') return all.filter(m => m.submitterId === user.id);
    if (user.role === 'reviewer') return all.filter(m => m.reviews.some(r => r.reviewerId === user.id));
    if (user.role === 'editor') return all.filter(m => m.state !== 'DRAFT' && (m.editorId === user.id || (!m.editorId && ['TECHNICAL_CHECK', 'EDITORIAL_SCREENING'].includes(m.state))));
    if (user.role === 'eic') return all.filter(m => m.state !== 'DRAFT');
    if (user.role === 'admin') return all.filter(m => m.state !== 'DRAFT');
    return [];
  };

  /* ---------- analytics ---------- */
  const median = a => { if (!a.length) return null; const s = a.slice().sort((x, y) => x - y), m = s.length >> 1; return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2; };
  J.stats = function () {
    const ms = J.state.manuscripts.filter(m => m.state !== 'DRAFT'), now = J.now();
    const accepted = ms.filter(m => ['ACCEPTED', 'IN_PRODUCTION', 'PROOFING', 'SCHEDULED', 'PUBLISHED'].includes(m.state)).length;
    const rejected = ms.filter(m => m.state === 'REJECTED').length, desk = ms.filter(m => m.decisions.some(d => d.type === 'DESK_REJECT')).length;
    const decided = accepted + rejected;
    const firstDec = ms.map(m => { const t = m.timeline.find(e => ['ACCEPTED', 'MINOR_REVISION', 'MAJOR_REVISION', 'REJECTED'].includes(e.to)); const s = m.timeline.find(e => e.to === 'SUBMITTED'); return t && s ? (t.at - s.at) / DAY : null; }).filter(x => x != null);
    const stage = {};
    ms.forEach(m => m.timeline.forEach((e, i) => { const next = m.timeline[i + 1]; const end = next ? next.at : J.TERMINAL.includes(m.state) ? null : now; if (end == null) return; (stage[e.to] = stage[e.to] || []).push((end - e.at) / DAY); }));
    const stageAvg = Object.keys(stage).map(k => ({ state: k, avg: stage[k].reduce((a, b) => a + b, 0) / stage[k].length, n: stage[k].length }));
    const items = ms.filter(m => !J.TERMINAL.includes(m.state)).flatMap(m => J.dueItems(m).map(i => Object.assign({}, i, { ms: m, st: J.itemStatus(i, now) })));
    const byMonth = {}; ms.forEach(m => { const t = m.milestones && m.milestones.received; if (!t) return; const d = new Date(t), k = d.getUTCFullYear() + '-' + String(d.getUTCMonth() + 1).padStart(2, '0'); byMonth[k] = (byMonth[k] || 0) + 1; });
    const byEditor = {}; ms.filter(m => m.editorId && !J.TERMINAL.includes(m.state)).forEach(m => (byEditor[m.editorId] = (byEditor[m.editorId] || 0) + 1));
    const bySubject = {}; ms.forEach(m => { if (m.subject) bySubject[m.subject] = (bySubject[m.subject] || 0) + 1; });
    return { total: ms.length, accepted, rejected, desk, decided, acceptRate: decided ? accepted / decided : null, deskRate: ms.length ? desk / ms.length : null, medianFirstDecision: median(firstDec), nFirstDecision: firstDec.length, stageAvg, overdue: items.filter(i => i.st.code === 'overdue' || i.st.code === 'escalated'), items, byMonth, byEditor, bySubject, published: J.state.articles.length };
  };

  /* ---------- indexing readiness ----------
     A checklist per index, evaluated against facts the system holds. It does NOT ask any index whether it would accept the journal,
     and it never says "eligible": the best answer is "ready to apply", and only the index decides.
     Criteria are summarised from each index's public guidance (checked 2026-12-16 through search summaries, not the full policy texts)
     and must be re-checked against the official pages before any application. Items marked "benchmark" are this project's own targets.
     The same definitions are exported to backend/policy.json, so the prototype and the live dashboard cannot disagree. */
  const T = (id, label, fact, extra) => Object.assign({ id, label, fact, op: 'true' }, extra || {});
  J.INDEXES = [
    { id: 'issn', name: 'ISSN registration', stage: 'Registration required', url: 'https://www.issn.org/', docs: ['ISSN application form', 'Journal title page and first issue or sample'], criteria: [T('issn_online', 'An online ISSN (eISSN) is registered and shown on the journal', 'issn_online')] },
    { id: 'crossref', name: 'Crossref DOI integration', stage: 'Integration required', url: 'https://www.crossref.org/', docs: ['Crossref membership agreement', 'DOI prefix confirmation'], criteria: [T('doi_prefix', 'A DOI prefix from Crossref is configured', 'doi_prefix_set'), T('doi_share', 'Every published article has a DOI', 'doi_share', { op: 'gte', value: 1 }), T('doi_deposit', 'Every DOI deposit was accepted by Crossref', 'doi_deposit_success', { op: 'gte', value: 1 })] },
    { id: 'scholar', name: 'Google Scholar', stage: 'Discovery configuration', url: 'https://scholar.google.com/intl/en/scholar/inclusion.html', docs: [], criteria: [T('open_pages', 'Articles are openly readable at stable web addresses', 'open_license_share', { op: 'gte', value: 1 }), T('landing_ok', 'Every article page carries the citation metadata tags and a PDF link', 'landing_ok_share', { op: 'gte', value: 1 }), T('has_articles', 'At least one article is published', 'published_count', { op: 'gte', value: 1 })] },
    { id: 'openalex', name: 'OpenAlex', stage: 'Metadata configuration', url: 'https://openalex.org/', docs: [], criteria: [T('issn_online', 'An ISSN is registered (OpenAlex matches journals by ISSN)', 'issn_online'), T('doi_share', 'Every published article has a DOI', 'doi_share', { op: 'gte', value: 1 }), T('meta_complete', 'Article metadata is complete (abstract, keywords, author affiliations)', 'metadata_complete_share', { op: 'gte', value: 0.95, benchmark: true }), T('oai_ok', 'The OAI-PMH feed lists every published article without errors', 'oai_ok')] },
    { id: 'base', name: 'BASE', stage: 'Discovery configuration', url: 'https://www.base-search.net/about/en/suggest.php', docs: ['Harvesting registration request to BASE'], criteria: [T('has_articles', 'At least one article is published', 'published_count', { op: 'gte', value: 1 }), T('oai_ok', 'The OAI-PMH feed lists every published article without errors', 'oai_ok')] },
    { id: 'core', name: 'CORE', stage: 'Discovery configuration', url: 'https://core.ac.uk/services/', docs: ['Provider onboarding request to CORE'], criteria: [T('oai_ok', 'The OAI-PMH feed lists every published article without errors', 'oai_ok'), T('open_licence', 'Every article states an open licence', 'open_license_share', { op: 'gte', value: 1 }), T('meta_complete', 'Article metadata is complete', 'metadata_complete_share', { op: 'gte', value: 0.95, benchmark: true })] },
    { id: 'semanticscholar', name: 'Semantic Scholar', stage: 'Discovery configuration', url: 'https://www.semanticscholar.org/', docs: [], criteria: [T('has_articles', 'At least one article is published', 'published_count', { op: 'gte', value: 1 }), T('doi_share', 'Every published article has a DOI', 'doi_share', { op: 'gte', value: 1 }), T('landing_ok', 'Every article page carries the citation metadata tags and a PDF link', 'landing_ok_share', { op: 'gte', value: 1 })] },
    { id: 'dimensions', name: 'Dimensions', stage: 'Discovery configuration', url: 'https://www.dimensions.ai/', docs: [], criteria: [T('has_articles', 'At least one article is published', 'published_count', { op: 'gte', value: 1 }), T('doi_share', 'Every published article has a DOI', 'doi_share', { op: 'gte', value: 1 }), T('meta_complete', 'Article metadata is complete', 'metadata_complete_share', { op: 'gte', value: 0.95, benchmark: true })] },
    { id: 'road', name: 'ROAD', stage: 'Registration follows the ISSN', url: 'https://road.issn.org/', docs: [], criteria: [T('issn_online', 'An online ISSN is registered', 'issn_online'), T('open_licence', 'Every article states an open licence', 'open_license_share', { op: 'gte', value: 1 })] },
    { id: 'repec', name: 'RePEc', stage: 'Subject discovery', url: 'https://ideas.repec.org/', docs: ['RePEc archive registration (ReDIF files)'], criteria: [T('has_articles', 'Economics content is published', 'published_count', { op: 'gte', value: 1 }), T('repec_archive', 'A RePEc archive has been set up and accepted', 'repec_archive', { manual: true })] },
    { id: 'doaj', name: 'DOAJ', stage: 'Eligibility monitoring', url: 'https://doaj.org/apply/guide', docs: ['DOAJ application form answers', 'Link to the editorial board page', 'Link to the peer-review and publishing-ethics pages'], criteria: [T('issn_online', 'An ISSN is registered', 'issn_online'), T('board_public', 'An editor and an editorial board are listed publicly', 'board_public'), T('peer_review_public', 'The peer-review process is described publicly', 'peer_review_public', { manual: true }), T('track_record', 'More than a year of publishing, or at least ten open-access research articles', 'doaj_track_record'), T('two_reviewers', 'Each decided article had at least two independent reviewers', 'reviews_per_paper_min', { op: 'gte', value: 2 }), T('open_licence', 'Every article states an open licence (not "all rights reserved")', 'open_license_share', { op: 'gte', value: 1 }), T('ethics_public', 'A publication-ethics statement is published', 'ethics_public', { manual: true }), T('apc_stated', 'Fees (or the absence of fees) are stated clearly', 'apc_stated', { manual: true })] },
    { id: 'ajol', name: 'AJOL', stage: 'Application preparation', url: 'https://ajol.info/index.php/ajol/resources-for-journals', docs: ['AJOL application form (request it from AJOL)', 'Archive of PDF articles from all past issues', 'Permission for AJOL to run an article download service'], criteria: [T('issn_online', 'A registered ISSN and eISSN', 'issn_online'), T('board_public', 'An active editorial board with affiliations and contact details', 'board_public'), T('african_published', 'The journal is published in Africa', 'african_published', { manual: true }), T('permissions', 'Permission for AJOL to operate an article download service is granted', 'ajol_permissions', { manual: true }), T('regular', 'Content is supplied regularly and on time', 'regularity_ok')] },
    { id: 'ebsco', name: 'EBSCO', stage: 'Application after a publishing record exists', url: 'https://www.ebsco.com/', docs: ['EBSCO indexing request (publisher application)'], criteria: [T('issn_online', 'An ISSN is registered', 'issn_online'), T('history', 'An established publishing record (project benchmark: twelve months)', 'history_months', { op: 'gte', value: 12, benchmark: true }), T('meta_complete', 'Article metadata is complete', 'metadata_complete_share', { op: 'gte', value: 0.95, benchmark: true }), T('peer_review_public', 'Peer review is described publicly', 'peer_review_public', { manual: true })] },
    { id: 'proquest', name: 'ProQuest', stage: 'Application after a publishing record exists', url: 'https://www.proquest.com/', docs: ['Content selection and delivery agreement'], criteria: [T('issn_online', 'An ISSN is registered', 'issn_online'), T('history', 'An established publishing record (project benchmark: twelve months)', 'history_months', { op: 'gte', value: 12, benchmark: true }), T('meta_complete', 'Article metadata is complete', 'metadata_complete_share', { op: 'gte', value: 0.95, benchmark: true })] },
    { id: 'scopus', name: 'Scopus', stage: 'Eligibility monitoring', url: 'https://www.elsevier.com/products/scopus/content/content-policy-and-selection', docs: ['Title suggestion form answers', 'Evidence of two years of publishing', 'Peer-review and ethics statements'], criteria: [T('issn_online', 'An ISSN is registered', 'issn_online'), T('history', 'At least two years of publishing history', 'history_months', { op: 'gte', value: 24 }), T('peer_review_public', 'Peer review is described publicly', 'peer_review_public', { manual: true }), T('ethics_public', 'A publication-ethics and malpractice statement is published', 'ethics_public', { manual: true }), T('english', 'Titles and abstracts are in English', 'english_abstracts', { manual: true }), T('regular', 'Issues appear regularly and on time', 'regularity_ok'), T('intl_board', 'The editorial board spans several countries', 'board_countries', { op: 'gte', value: 3, benchmark: true }), T('intl_authors', 'Published authors come from several countries', 'author_countries', { op: 'gte', value: 3, benchmark: true }), T('citations', 'Citation performance (checked by Scopus, not by this system)', 'citations', { external: true })] },
    { id: 'wos', name: 'Web of Science', stage: 'Eligibility monitoring', url: 'https://clarivate.com/academia-government/scientific-and-academic-research/research-discovery-and-referencing/web-of-science/web-of-science-journal-evaluation-process-and-selection-criteria/', docs: ['Journal submission form answers'], criteria: [T('peer_review_public', 'Peer review is described publicly', 'peer_review_public', { manual: true }), T('ethics_public', 'A publication-ethics statement is published', 'ethics_public', { manual: true }), T('board_public', 'The editorial board is listed publicly', 'board_public'), T('regular', 'Publication is regular and timely', 'regularity_ok'), T('meta_complete', 'Article metadata is complete', 'metadata_complete_share', { op: 'gte', value: 0.95, benchmark: true }), T('intl_board', 'The editorial board spans several countries', 'board_countries', { op: 'gte', value: 3, benchmark: true }), T('intl_authors', 'Published authors come from several countries', 'author_countries', { op: 'gte', value: 3, benchmark: true }), T('citations', 'Citation performance (checked by Clarivate, not by this system)', 'citations', { external: true })] }
  ];
  J.evalCriterion = function (c, facts) {
    if (c.external) return { status: 'not_connected', shown: 'not connected' };
    const v = facts[c.fact];
    if (v === undefined || v === null) return { status: 'unknown', shown: c.manual ? 'needs a person to confirm' : 'no data yet' };
    const ok = c.op === 'gte' ? v >= c.value : v === true;
    return { status: ok ? 'met' : 'not_met', shown: typeof v === 'number' ? (c.fact.endsWith('_share') ? Math.round(v * 100) + '%' : String(v)) : v ? 'yes' : 'no' };
  };
  /* Where each service stands in the journal office's own work, set by a person. Only 'confirmed' is ever shown to the public, and only a person who has seen the service's own listing should set it. */
  J.INDEX_STATUS = { not_configured: 'Not configured', configured: 'Configured', awaiting_eligibility: 'Awaiting eligibility', application_submitted: 'Application submitted', under_review: 'Under review', confirmed: 'Confirmed coverage', action_required: 'Action required' };
  J.confirmedIndexes = () => J.INDEXES.filter(i => ((J.state.settings.indexing || {}).tracker || {})[i.id] && J.state.settings.indexing.tracker[i.id].status === 'confirmed').map(i => i.name);
  J.indexVerdict = rs => (rs.some(r => r.status === 'not_met') ? 'gaps' : rs.some(r => r.status === 'unknown' || r.status === 'not_connected') ? 'confirm' : 'ready');
  J.INDEX_VERDICT = { gaps: 'Not ready: gaps to close', confirm: 'Nothing failing; items to confirm', ready: 'Ready to apply (re-check the official criteria first)' };
  J.indexingFacts = function () {
    const S = J.state.settings, I = S.indexing || {}, F = I.facts || {}, arts = J.state.articles, now = J.now(), MONTH = 30.44 * DAY;
    const share = (fn) => (arts.length ? arts.filter(fn).length / arts.length : null);
    const board = J.config.journal.board || [], inst = new Set(board.map(b => norm(b.affiliation)).filter(Boolean)), ctry = new Set(board.map(b => norm(b.country)).filter(Boolean));
    const first = arts.length ? Math.min.apply(null, arts.map(a => a.publishedAt)) : null;
    const perYear = +I.issuesPerYear || 0, pubIssues = J.state.issues.filter(i => i.status === 'published' && i.publishedAt && now - i.publishedAt <= 12 * MONTH).length;
    const decided = J.state.manuscripts.filter(m => m.decisions.some(d => d.type !== 'DESK_REJECT'));
    const minReports = decided.length ? Math.min.apply(null, decided.map(m => m.reviews.filter(r => r.status === 'submitted' && r.round === 1).length)) : null;
    const st = J.stats();
    return {
      issn_online: /^\d{4}-\d{3}[\dX]$/.test(I.issnOnline || ''), doi_prefix_set: !!I.doiPrefix, published_count: arts.length,
      doi_share: share(a => !!a.doi), doi_deposit_success: null, open_license_share: share(a => /^CC/i.test(J.config.journal.license || '')),
      landing_ok_share: null, oai_ok: null,
      metadata_complete_share: share(a => (a.abstract || '').length >= 50 && (a.keywords || []).length >= 3 && a.authors.every(x => x.affiliation)),
      research_articles: arts.filter(a => J.articleTypeIsResearch(a.articleType)).length,
      doaj_track_record: first == null ? null : arts.filter(a => J.articleTypeIsResearch(a.articleType)).length >= 10 || (now - first) / MONTH > 12,
      author_count: arts.flatMap(a => a.authors).length, author_country_share: arts.length ? arts.flatMap(a => a.authors).filter(x => x.country).length / Math.max(1, arts.flatMap(a => a.authors).length) : null,
      author_countries: new Set(arts.flatMap(a => a.authors).map(x => x.country).filter(Boolean)).size || null,
      intl_author_share: (function () { const k = arts.flatMap(a => a.authors).map(x => x.country).filter(Boolean); return k.length ? k.filter(x => x !== J.config.journal.homeCountry).length / k.length : null; })(),
      ror_share: arts.length ? arts.flatMap(a => a.authors).filter(x => x.ror).length / Math.max(1, arts.flatMap(a => a.authors).length) : null,
      orcid_share: arts.length ? arts.flatMap(a => a.authors).filter(x => x.orcid).length / Math.max(1, arts.flatMap(a => a.authors).length) : null,
      history_months: first == null ? null : Math.floor((now - first) / MONTH), regularity_ok: perYear ? pubIssues >= perYear : null,
      board_size: board.length, board_public: board.length >= 3, board_institutions: inst.size, board_countries: ctry.size || null,
      reviews_per_paper_min: minReports, review_median_days: st.nFirstDecision >= 5 ? st.medianFirstDecision : null,
      retraction_notices_complete: true, declarations_captured: true,
      peer_review_public: F.peer_review_public, ethics_public: F.ethics_public, apc_stated: F.apc_stated, english_abstracts: F.english_abstracts,
      ajol_permissions: F.ajol_permissions, african_published: F.african_published, repec_archive: F.repec_archive, citations: null
    };
  };
  /* The monitored measures from the dashboard brief. status: ok | watch | gap | unknown | not_connected */
  J.indexingMonitor = function (facts) {
    const S = J.state.settings, I = S.indexing || {}, pct = x => Math.round(x * 100) + '%';
    const m = (key, label, value, status, detail) => ({ key, label, value, status, detail });
    const share = (key, label, v, need, detail) => m(key, label, v == null ? 'no articles yet' : pct(v), v == null ? 'unknown' : v >= need ? 'ok' : v >= need * 0.8 ? 'watch' : 'gap', detail);
    return [
      m('regularity', 'Publication regularity and punctuality', facts.regularity_ok == null ? 'issue frequency not decided' : facts.regularity_ok ? 'on schedule' : 'behind schedule', facts.regularity_ok == null ? 'unknown' : facts.regularity_ok ? 'ok' : 'gap', 'Issues published in the last 12 months against the target of ' + (I.issuesPerYear || 'n/a') + ' a year.'),
      share('doi', 'DOI registration success', facts.doi_deposit_success != null ? facts.doi_deposit_success : facts.doi_share, 1, 'Share of published articles with a registered DOI.'),
      share('metadata', 'Metadata completeness', facts.metadata_complete_share, 0.95, 'Abstract, three keywords and an affiliation for every author.'),
      m('board', 'Editorial board diversity', facts.board_size + ' members, ' + facts.board_institutions + ' institution(s)' + (facts.board_countries ? ', ' + facts.board_countries + ' countries' : ', countries not recorded'), facts.board_institutions >= 3 ? 'ok' : facts.board_institutions === 2 ? 'watch' : 'gap', 'Indexes look for a board that is not drawn from one institution. Add countries on the board page to measure geography.'),
      m('intl', 'International author participation', facts.author_countries == null ? (facts.author_count ? 'no author countries recorded yet' : 'no articles yet') : Math.round(facts.intl_author_share * 100) + '% of authors from outside the home country, ' + facts.author_countries + ' countries, country known for ' + pct(facts.author_country_share) + ' of authors', facts.author_countries == null ? 'unknown' : facts.author_countries >= 3 ? 'ok' : 'watch', 'Authors outside the home country, among published authors with a recorded country. Benchmark used here: authors from at least three countries (a project benchmark, not an index rule). Older articles may have no country recorded.'),
      m('review', 'Peer-review turnaround', facts.review_median_days == null ? 'fewer than 5 decisions' : Math.round(facts.review_median_days) + ' days to first decision', facts.review_median_days == null ? 'unknown' : facts.review_median_days <= 90 ? 'ok' : 'watch', 'Median from submission to first decision (benchmark: 90 days). Hidden below 5 papers.'),
      m('citations', 'Citation performance', 'not connected', 'not_connected', 'Needs a feed from OpenAlex or Crossref. This system cannot read citation counts on its own.'),
      m('ethics', 'Publication ethics compliance', 'declarations on every submission', facts.ethics_public === true ? 'ok' : 'unknown', 'Seven declarations are required before submission. The ethics statement must also be published and confirmed.'),
      m('eligibility', 'Indexing eligibility requirements', J.INDEXES.filter(i => i.id !== 'issn' && i.id !== 'crossref').map(i => i.name + ': ' + J.indexVerdict(i.criteria.map(c => J.evalCriterion(c, facts)))).join('; '), 'watch', 'Per-index checklists are below.'),
      m('links', 'Broken links and harvesting errors', 'not checked in the prototype', 'unknown', 'The live system checks its own article pages and OAI-PMH feed. Links to other websites are not checked.')
    ];
  };
  J.indexingReport = function () {
    const facts = J.indexingFacts(), S = J.state.settings, I = S.indexing || {}, tr = I.tracker || {};
    const today = new Date(J.now()).toISOString().slice(0, 10);
    const indexes = J.INDEXES.map(ix => {
      const rows = ix.criteria.map(c => Object.assign({ id: c.id, label: c.label, benchmark: !!c.benchmark }, J.evalCriterion(c, facts))), t = tr[ix.id] || {}, docs = (ix.docs || []).map((d, i) => ({ name: d, done: !!(t.docs || {})[i] }));
      return { id: ix.id, name: ix.name, stage: ix.stage, url: ix.url, verdict: J.indexVerdict(rows), criteria: rows, docs, status: t.status || 'not_configured', action: t.action || '', owner: t.owner || '', deadline: t.deadline || '', overdue: !!t.deadline && t.deadline < today && docs.some(d => !d.done), outstanding: docs.filter(d => !d.done).length };
    });
    return { facts, monitor: J.indexingMonitor(facts), indexes };
  };
  /* ---------- assigned tasks ----------
     A corrective action given to one named member of staff, with a due date and a close-out. Closed tasks never change again.
     An open task past its due date raises an alert (see J.alerts). Everything is audited, with the kind of change and never the text. */
  const TASK_ROLES = ['editor', 'eic', 'admin'];
  J.tasks = () => J.state.tasks || (J.state.tasks = []);
  J.assignable = () => J.state.users.filter(u => TASK_ROLES.includes(u.role) && u.verified);
  const dayStr = t => new Date(t).toISOString().slice(0, 10);
  J.taskOverdue = t => t.status === 'open' && !!t.dueOn && t.dueOn < dayStr(J.now());
  J.openTasksFor = id => J.tasks().filter(t => t.status === 'open' && t.assigneeId === id);
  const taskBody = (t, note) => 'Task: ' + t.title + (t.detail ? '\n' + t.detail : '') + '\nDue: ' + (t.dueOn || 'no date set') + (note ? '\n' + note : '') + '\n\nOpen the Tasks page in the journal system.\n(Simulated email. No real message is sent.)';
  const taskFind = id => { const t = J.tasks().find(x => x.id === id); if (!t) throw new Error('There is no such task.'); return t; };
  const taskCheck = (f, patch) => {
    if (!patch || 'title' in f) { const v = (f.title || '').trim(); if (v.length < 3 || v.length > 200) throw new Error('The title needs 3 to 200 characters.'); f.title = v; }
    if ('detail' in f) { f.detail = (f.detail || '').trim(); if (f.detail.length > 2000) throw new Error('The details can be at most 2000 characters.'); }
    if (!patch || 'assigneeId' in f) { if (!J.assignable().some(u => u.id === f.assigneeId)) throw new Error('Tasks can only be given to active staff of this journal.'); }
    if ('dueOn' in f && f.dueOn) { if (!/^\d{4}-\d{2}-\d{2}$/.test(f.dueOn)) throw new Error('The due date is not a date.'); if (f.dueOn < dayStr(J.now())) throw new Error('The due date cannot be in the past.'); }
    if ('subject' in f && f.subject && !J.INDEXES.some(i => i.id === f.subject)) throw new Error("There is no index called '" + f.subject + "'.");
  };
  J.createTask = function (f) {
    J.require('tasks.manage'); const a = J.actor(); f = Object.assign({ detail: '', dueOn: '', subject: '' }, f); taskCheck(f, false);
    const t = { id: 't' + J.tasks().length + '-' + J.now(), title: f.title, detail: f.detail, assigneeId: f.assigneeId, createdBy: a.id, dueOn: f.dueOn || '', subject: f.subject || '', status: 'open', createdAt: J.now(), closedAt: null, closedBy: null, closingNote: '' };
    J.tasks().push(t); J.audit('task.create', 'task:' + t.id, 'assignee ' + t.assigneeId + (t.subject ? ', service ' + t.subject : '') + ', due ' + (t.dueOn || 'no date'));
    J.mail(J.user(t.assigneeId), 'New task for you: ' + t.title, taskBody(t)); return t;
  };
  J.updateTask = function (id, patch) {
    J.require('tasks.manage'); const t = taskFind(id); if (t.status !== 'open') throw new Error('A closed task cannot be changed.');
    taskCheck(patch, true); const changed = Object.keys(patch).filter(k => patch[k] !== t[k]); const moved = 'assigneeId' in patch && patch.assigneeId !== t.assigneeId;
    Object.assign(t, patch); J.audit('task.update', 'task:' + t.id, 'changed: ' + changed.sort().join(', ') + (moved ? ' (reassigned)' : ''));
    if (moved) J.mail(J.user(t.assigneeId), 'Task handed to you: ' + t.title, taskBody(t)); return t;
  };
  J.completeTask = function (id, note) {
    J.require('tasks.own'); const a = J.actor(), t = taskFind(id);
    if (t.assigneeId !== a.id && !J.can(a.role, 'tasks.manage')) throw new Error('Only the person the task is assigned to, or the Editor-in-Chief, can finish it.');
    if (t.status !== 'open') throw new Error('This task is already closed.');
    Object.assign(t, { status: 'done', closedAt: J.now(), closedBy: a.id, closingNote: (note || '').trim() }); J.audit('task.complete', 'task:' + t.id, t.assigneeId === a.id ? 'by the assignee' : 'by a manager');
    if (t.createdBy !== a.id) J.mail(J.user(t.createdBy), 'Task done: ' + t.title, a.name + ' marked this task done.' + (t.closingNote ? '\nNote: ' + t.closingNote : '') + '\n(Simulated email. No real message is sent.)'); return t;
  };
  J.cancelTask = function (id, reason) {
    J.require('tasks.manage'); const a = J.actor(), t = taskFind(id); if (t.status !== 'open') throw new Error('This task is already closed.');
    if ((reason || '').trim().length < 3) throw new Error('Say why the task is cancelled.');
    Object.assign(t, { status: 'cancelled', closedAt: J.now(), closedBy: a.id, closingNote: reason.trim() }); J.audit('task.cancel', 'task:' + t.id, 'cancelled');
    J.mail(J.user(t.assigneeId), 'Task cancelled: ' + t.title, 'This task was cancelled.\nReason: ' + t.closingNote + '\n(Simulated email. No real message is sent.)'); return t;
  };
  /* ---------- automated alerts ----------
     Alerts are worked out from the Indexing page's own data (deadlines, tracker status, monitored measures), nothing else. A new alert
     is sent once to the Editor-in-Chief; when it clears and later returns, it is sent again. The rule list is exported to policy.json,
     so the live worker and the prototype use the same rules and severities. */
  J.ALERT_RULES = [
    { rule: 'deadline_overdue', severity: 'high', label: 'Application deadline has passed', def: 'A service has an application deadline in the past and documents are still outstanding.' },
    { rule: 'deadline_soon', severity: 'medium', label: 'Application deadline is near', def: 'A service has an application deadline within the next 14 days and documents are still outstanding.' },
    { rule: 'action_required', severity: 'high', label: 'A service is marked "Action required"', def: 'The tracker status of a service is "Action required". The alert carries the recorded next action and owner.' },
    { rule: 'no_owner', severity: 'medium', label: 'Nobody is assigned', def: 'A service is marked "Action required" but no owner is recorded.' },
    { rule: 'crossref_failed', severity: 'high', label: 'Crossref deposits have failed', def: 'At least one article has a DOI deposit recorded as failed. Live system only: the prototype has no deposits.', liveOnly: true },
    { rule: 'monitor_gap', severity: 'medium', label: 'A monitored measure is below target', def: 'A measure on the Indexing page (regularity, DOI success, metadata, board, international authors, review turnaround) is in the "gap" state.' },
    { rule: 'task_overdue', severity: 'medium', label: 'An assigned task is overdue', def: 'An open task is past its due date. The assignee is told as well.' },
    { rule: 'ready_to_apply', severity: 'info', label: 'Every checked requirement is met', def: 'All requirements the system can check for a service are met and no application has been started. A person must still confirm the service\'s own page.' }
  ];
  const ALERT_ORDER = { high: 0, medium: 1, info: 2 };
  J.alertsOn = () => J.state.settings.automation.alerts !== false;
  J.alerts = function () {
    const rep = J.indexingReport(), today = new Date(J.now()).toISOString().slice(0, 10), sev = {}, out = [];
    J.ALERT_RULES.forEach(r => { sev[r.rule] = r.severity; });
    const add = (rule, subject, title, detail, owner) => out.push({ key: subject ? rule + ':' + subject : rule, rule, severity: sev[rule], title, detail, subject: subject || null, owner: owner || '' });
    const docs = n => n + (n === 1 ? ' document' : ' documents');
    rep.indexes.forEach(x => {
      if (x.overdue) add('deadline_overdue', x.id, x.name + ': application deadline has passed', 'Deadline ' + x.deadline + ', with ' + docs(x.outstanding) + ' still outstanding.', x.owner);
      else if (x.deadline && x.outstanding > 0 && x.deadline >= today) {
        const d = Math.round((Date.parse(x.deadline) - Date.parse(today)) / 86400000);
        if (d <= 14) add('deadline_soon', x.id, x.name + ': application deadline is near', 'Deadline ' + x.deadline + ', ' + (d === 0 ? 'today' : 'in ' + d + (d === 1 ? ' day' : ' days')) + ', with ' + docs(x.outstanding) + ' still outstanding.', x.owner);
      }
      if (x.status === 'action_required') {
        add('action_required', x.id, x.name + ': action required', 'Next action: ' + (x.action || 'none recorded') + '. Owner: ' + (x.owner || 'none recorded') + '.', x.owner);
        if (!x.owner) add('no_owner', x.id, x.name + ': nobody is assigned to the action', 'The service is marked "Action required" but no owner is recorded.', '');
      }
      if (x.verdict === 'ready' && ['not_configured', 'configured', 'awaiting_eligibility'].includes(x.status)) add('ready_to_apply', x.id, x.name + ': every checked requirement is met', 'Confirm against the service\'s own page before applying. This is not a promise of acceptance.', x.owner);
    });
    J.tasks().filter(J.taskOverdue).forEach(t => { const who = J.user(t.assigneeId); add('task_overdue', t.id, 'Task overdue: ' + t.title, 'Due ' + t.dueOn + ', assigned to ' + (who ? who.name : 'someone no longer on the journal') + '.', who ? who.name : ''); });
    rep.monitor.filter(m => m.status === 'gap').forEach(m => add('monitor_gap', m.key, m.label + ' is below target', m.value + '. ' + m.detail, ''));
    return out.sort((a, b) => ALERT_ORDER[a.severity] - ALERT_ORDER[b.severity] || (a.key < b.key ? -1 : 1));
  };
  /* Send each alert that is new since the last run, as one message to the Editor-in-Chief. Alerts that have cleared are forgotten, so a return is new again. */
  J.runAlerts = function () {
    if (!J.alertsOn()) return;
    const cur = J.alerts(), seen = J.state.alertsNotified || [], fresh = cur.filter(a => !seen.includes(a.key)), eic = eicUser();
    J.state.alertsNotified = cur.map(a => a.key);
    if (!fresh.length || !eic) return;
    const high = fresh.filter(a => a.severity === 'high').length;
    J.mail(eic, 'JETED alerts: ' + fresh.length + ' new' + (high ? ' (' + high + ' high)' : ''), fresh.map(a => '[' + a.severity.toUpperCase() + '] ' + a.title + ': ' + a.detail).join('\n') + '\n\nOpen the Alerts page in the journal system to see them all.\n(Simulated email. No real message is sent.)');
    J.audit('alerts.notified', 'journal', fresh.length + ' new alert(s) sent to the Editor-in-Chief');
    fresh.filter(x => x.rule === 'task_overdue').forEach(x => { const t = J.tasks().find(y => y.id === x.subject), who = t && J.user(t.assigneeId); if (who) J.mail(who, 'Task overdue: ' + t.title, taskBody(t, 'This task is past its due date.')); });
  };
  /* ---------- quarterly report ----------
     A report for the Editor-in-Chief each quarter (and, in its "management" form, for University management). It uses only what the
     system records, shows an honest "no data" where a figure cannot be worked out, and lists what it does not measure at all.
     The management form follows the public-statistics rule: no count below 5 (including 0), no rate or median built on one.
     The measure names and definitions are exported to backend/policy.json so the live report uses the same words. */
  const Q = (key, label, unit, def) => ({ key, label, unit, def });
  J.QUARTERLY = {
    sections: [
      { id: 'submissions', title: 'Submissions and decisions', kpis: [
        Q('submissions_received', 'Submissions received', 'count', 'Manuscripts submitted in the quarter (drafts are not counted).'),
        Q('submissions_change', 'Change from the previous quarter', 'percent_change', 'Submissions received, compared with the quarter before.'),
        Q('outside_institution_share', 'Submissions with no author from the publishing institution', 'percent', 'Share of submissions received in which no author names the publishing institution (the University of Kigali) in their affiliation. A matching name is a text match, not a verified link.'),
        Q('decisions_made', 'Decisions issued', 'count', 'Editorial decisions issued in the quarter, including desk rejections and automatic decisions.'),
        Q('automatic_decision_share', 'Decisions issued automatically', 'percent', 'Share of the decisions above that the decision rule issued when the reviewers agreed.'),
        Q('acceptance_rate', 'Acceptance rate', 'percent', 'Acceptances as a share of acceptances plus rejections (desk rejections included) decided in the quarter. Revision requests are not counted either way.')
      ] },
      { id: 'speed', title: 'Speed', kpis: [
        Q('days_to_screening', 'Median days from submission to first editorial screening outcome', 'days', 'For manuscripts whose editor was assigned or which were desk-rejected in the quarter: days from submission to that first outcome.'),
        Q('days_to_first_decision', 'Median days from submission to first decision', 'days', 'For manuscripts first decided in the quarter: days from submission to the first decision (any type).'),
        Q('days_acceptance_to_publication', 'Median days from acceptance to publication', 'days', 'For articles published in the quarter: days from the accepting decision to publication.')
      ] },
      { id: 'review', title: 'Peer review', kpis: [
        Q('reviewer_acceptance_rate', 'Reviewer acceptance rate', 'percent', 'Of invitations answered in the quarter, the share that were accepted. Invitations that expired unanswered are not counted.'),
        Q('reviews_submitted', 'Review reports received', 'count', 'Review reports submitted in the quarter.'),
        Q('reviews_on_time_share', 'Reports delivered on time', 'percent', 'Of reports submitted in the quarter, the share handed in by the due date (the review deadline counted from the day the reviewer accepted, plus any extension).')
      ] },
      { id: 'publication', title: 'Publication', kpis: [
        Q('articles_published', 'Articles published', 'count', 'Articles published in the quarter.'),
        Q('research_articles_published', 'Research articles published', 'count', 'Of those, articles whose type is research content (not book reviews, editorials, policy briefs or invited perspectives).'),
        Q('research_articles_year_to_date', 'Research articles published this year', 'count', 'Research articles published from 1 January to the end of the quarter.'),
        Q('issues_published', 'Issues published', 'count', 'Issues whose publication date falls in the quarter.')
      ] },
      { id: 'reach', title: 'Reach and diversity', kpis: [
        Q('author_countries', 'Countries of the authors published', 'count', 'Different countries among the authors of articles published in the quarter (authors with no country recorded are not counted).'),
        Q('international_author_share', 'Authors from outside the home country', 'percent', 'Share of the published authors with a recorded country whose country is not Rwanda.'),
        Q('orcid_share', 'Published authors with an ORCID iD', 'percent', 'Share of the authors of articles published in the quarter who gave an ORCID iD. The iD is checked for format only.'),
        Q('ror_share', 'Published authors with a ROR id', 'percent', 'Share of the authors of articles published in the quarter who gave a ROR id. The id is checked for format only.'),
        Q('board_countries', 'Countries on the editorial board', 'count', 'Different countries recorded for the editorial board on the Indexing page (members with no country are not counted).')
      ] },
      { id: 'integrity', title: 'Integrity and infrastructure', kpis: [
        Q('doi_deposit_success_share', 'Articles whose DOI deposit Crossref accepted', 'percent', 'Of articles published in the quarter, the share whose Crossref deposit is recorded as accepted. Crossref is not contacted from here.'),
        Q('metadata_complete_share', 'Articles with complete metadata', 'percent', 'Of articles published in the quarter, the share with an abstract, three keywords and an affiliation for every author.'),
        Q('retractions', 'Articles retracted', 'count', 'Articles marked as retracted in the quarter.')
      ] }
    ],
    notMeasured: [
      { label: 'Website uptime and security incidents', why: 'Measured by the hosting service and the University IT team, not by this system.' },
      { label: 'Downloads and readership', why: 'The system does not count downloads or readers by country yet.' },
      { label: 'External citations', why: 'Needs a feed from OpenAlex or Crossref. Any figure must name its source and date.' },
      { label: 'Policy engagement and partnerships', why: 'Recorded by the editorial office, not by the system.' },
      { label: 'Author and reviewer satisfaction', why: 'There is no survey tool in the system.' },
      { label: 'Preservation status', why: 'Depends on the preservation arrangement the University chooses.' },
      { label: 'Corrections and retractions handled within policy', why: 'The policy sets no time limit yet, so there is nothing to measure against.' }
    ]
  };
  J.quarterOf = t => { const d = new Date(t); return { year: d.getUTCFullYear(), quarter: Math.floor(d.getUTCMonth() / 3) + 1 }; };
  J.quarterlyReport = function (year, quarter, audience) {
    const mgmt = audience === 'management', K = 5, DAY_ = 86400000;
    const bounds = (y, q) => [Date.UTC(y, (q - 1) * 3, 1), Date.UTC(y, q * 3, 1)];
    const [from, to] = bounds(year, quarter), py = quarter === 1 ? year - 1 : year, pq = quarter === 1 ? 4 : quarter - 1, [pfrom, pto] = bounds(py, pq);
    const inQ = (t, a, b) => t != null && t >= (a == null ? from : a) && t < (b == null ? to : b);
    const publisher = J.config.platform.institution.toLowerCase(), ms = J.state.manuscripts.filter(m => m.state !== 'DRAFT'), I = J.state.settings.indexing || {};
    const received = (a, b) => ms.filter(m => inQ((m.milestones || {}).received, a, b));
    const rec = received(), prev = received(pfrom, pto);
    const outside = rec.filter(m => !m.authors.some(a => (a.affiliation || '').toLowerCase().includes(publisher)));
    const decisions = ms.flatMap(m => m.decisions.filter(d => inQ(d.at)).map(d => Object.assign({ ms: m }, d)));
    const finals = decisions.filter(d => ['accept', 'reject', 'DESK_REJECT'].includes(d.type)), accepts = finals.filter(d => d.type === 'accept');
    const screenAt = m => { const e = (m.timeline || []).find(x => x.to === 'EDITOR_ASSIGNED'), d = m.decisions.find(x => x.type === 'DESK_REJECT'); return Math.min(e ? e.at : Infinity, d ? d.at : Infinity); };
    const screened = ms.filter(m => (m.milestones || {}).received && isFinite(screenAt(m)) && inQ(screenAt(m))).map(m => (screenAt(m) - m.milestones.received) / DAY_);
    const firstDec = ms.filter(m => (m.milestones || {}).received && m.decisions.length && inQ(Math.min.apply(null, m.decisions.map(d => d.at)))).map(m => (Math.min.apply(null, m.decisions.map(d => d.at)) - m.milestones.received) / DAY_);
    const arts = J.state.articles.filter(a => inQ(a.publishedAt)), ytd = J.state.articles.filter(a => inQ(a.publishedAt, Date.UTC(year, 0, 1), to));
    const a2p = arts.filter(a => a.acceptedAt).map(a => (a.publishedAt - a.acceptedAt) / DAY_);
    const reviews = ms.flatMap(m => m.reviews.map(r => Object.assign({ ms: m }, r)));
    const answered = reviews.filter(r => inQ(r.respondedAt) && (r.status === 'accepted' || r.status === 'submitted' || r.status === 'declined'));
    const submitted = reviews.filter(r => inQ(r.submittedAt));
    const onTime = submitted.filter(r => r.submittedAt <= (r.acceptedAt || r.respondedAt || r.invitedAt) + (J.state.settings.deadlines.review + (((r.ms.extensions || {}).review || {}).days || 0)) * DAY_);
    const au = arts.flatMap(a => a.authors), withC = au.filter(x => x.country), board = J.config.journal.board || [];
    const complete = arts.filter(a => (a.abstract || '').length >= 50 && (a.keywords || []).length >= 3 && a.authors.every(x => x.affiliation));
    const med = a => { if (!a.length) return null; const s = a.slice().sort((x, y) => x - y), h = s.length >> 1; return s.length % 2 ? s[h] : (s[h - 1] + s[h]) / 2; };
    const share = (num, den) => (den ? num / den : null);
    const vals = {
      submissions_received: [rec.length, [rec.length]],
      submissions_change: [prev.length ? (rec.length - prev.length) / prev.length : null, [rec.length, prev.length]],
      outside_institution_share: [share(outside.length, rec.length), [outside.length, rec.length - outside.length]],
      decisions_made: [decisions.length, [decisions.length]],
      automatic_decision_share: [share(decisions.filter(d => d.auto).length, decisions.length), [decisions.filter(d => d.auto).length, decisions.filter(d => !d.auto).length]],
      acceptance_rate: [share(accepts.length, finals.length), [accepts.length, finals.length - accepts.length]],
      days_to_screening: [med(screened), [screened.length]],
      days_to_first_decision: [med(firstDec), [firstDec.length]],
      days_acceptance_to_publication: [med(a2p), [a2p.length]],
      reviewer_acceptance_rate: [share(answered.filter(r => r.status !== 'declined').length, answered.length), [answered.filter(r => r.status !== 'declined').length, answered.filter(r => r.status === 'declined').length]],
      reviews_submitted: [submitted.length, [submitted.length]],
      reviews_on_time_share: [share(onTime.length, submitted.length), [onTime.length, submitted.length - onTime.length]],
      articles_published: [arts.length, [arts.length]],
      research_articles_published: [arts.filter(a => J.articleTypeIsResearch(a.articleType)).length, [arts.filter(a => J.articleTypeIsResearch(a.articleType)).length]],
      research_articles_year_to_date: [ytd.filter(a => J.articleTypeIsResearch(a.articleType)).length, [ytd.filter(a => J.articleTypeIsResearch(a.articleType)).length]],
      issues_published: [J.state.issues.filter(i => i.status === 'published' && inQ(i.publishedAt)).length, null],
      author_countries: [withC.length ? new Set(withC.map(x => x.country)).size : null, [withC.length]],
      international_author_share: [share(withC.filter(x => x.country !== J.config.journal.homeCountry).length, withC.length), [withC.filter(x => x.country !== J.config.journal.homeCountry).length, withC.filter(x => x.country === J.config.journal.homeCountry).length]],
      orcid_share: [share(au.filter(x => x.orcid).length, au.length), [au.filter(x => x.orcid).length, au.filter(x => !x.orcid).length]],
      ror_share: [share(au.filter(x => x.ror).length, au.length), [au.filter(x => x.ror).length, au.filter(x => !x.ror).length]],
      board_countries: [new Set(board.map(b => (b.country || '').trim().toLowerCase()).filter(Boolean)).size || null, null],
      metadata_complete_share: [share(complete.length, arts.length), [complete.length, arts.length - complete.length]]
    };
    const notConnected = { doi_deposit_success_share: 'Crossref is not connected in the prototype.', retractions: 'The prototype does not record retractions.' };
    const fmt = (unit, v) => v == null ? '' : unit === 'count' ? String(v) : unit === 'percent' ? Math.round(v * 100) + '%' : unit === 'percent_change' ? (v > 0 ? '+' : '') + Math.round(v * 100) + '%' : v.toFixed(1) + ' days';
    const sections = J.QUARTERLY.sections.map(s => ({ id: s.id, title: s.title, kpis: s.kpis.map(k => {
      const base = { key: k.key, label: k.label, unit: k.unit, def: k.def };
      if (notConnected[k.key]) return Object.assign(base, { status: 'not_connected', value: null, display: 'not connected', note: notConnected[k.key] });
      const [value, counts] = vals[k.key];
      if (mgmt && counts && counts.some(c => c < K)) return Object.assign(base, { status: 'withheld', value: null, display: 'withheld (fewer than 5 behind it)', note: '' });
      if (value == null) return Object.assign(base, { status: 'no_data', value: null, display: 'no data this quarter', note: '' });
      return Object.assign(base, { status: 'measured', value, display: fmt(k.unit, value), note: '' });
    }) }));
    const idx = J.indexingReport().indexes.map(x => ({ id: x.id, name: x.name, status: x.status, verdict: x.verdict, deadline: x.deadline, overdue: x.overdue, action: mgmt ? null : x.action, owner: mgmt ? null : x.owner }));
    return { period: { year, quarter, label: year + ' Q' + quarter, from, to }, audience: mgmt ? 'management' : 'editor', generatedAt: J.now(), sections, indexing: idx, notMeasured: J.QUARTERLY.notMeasured,
      note: mgmt ? 'This copy is for University management. It holds counts and rates only: nothing about a manuscript, an author or a reviewer, and no figure resting on fewer than 5 cases.' : 'This copy is for the Editor-in-Chief. It holds counts and rates only, no titles, author names or reviewer names, but small figures are shown exactly.' };
  };
  J.suppress = (n, min) => (n == null ? null : n < (min || 5) ? 'suppressed (n<5)' : n);
})();
