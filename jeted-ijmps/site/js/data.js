/* Sample data for the DEMO only. Every person, institution and manuscript below is fictional.
   Replaced by real records when the production system is connected. */
(function () {
  'use strict';
  const J = window.JETED, DAY = J.DAY;
  J.seed = function () {
    const t0 = Date.now(), ago = d => t0 - d * DAY, yr = new Date(t0).getUTCFullYear();
    const users = [].concat([
      { id: 'a1', role: 'author', name: 'Demo Author One', email: 'author1@example.invalid', affiliation: 'University of Kigali', orcid: '0000-0000-0000-0001', keywords: [] },
      { id: 'a2', role: 'author', name: 'Demo Author Two', email: 'author2@example.invalid', affiliation: 'Sample University B', orcid: '', keywords: [] },
      { id: 'r1', role: 'reviewer', name: 'Demo Reviewer Alpha', email: 'r1@example.invalid', affiliation: 'Sample Institute D', orcid: '', keywords: ['fintech', 'mobile money', 'financial inclusion', 'MSME'] },
      { id: 'r2', role: 'reviewer', name: 'Demo Reviewer Beta', email: 'r2@example.invalid', affiliation: 'Sample University E', orcid: '', keywords: ['trade', 'regional integration', 'development economics', 'remittances'] },
      { id: 'r3', role: 'reviewer', name: 'Demo Reviewer Gamma', email: 'r3@example.invalid', affiliation: 'Sample Institute F', orcid: '', keywords: ['artificial intelligence', 'productivity', 'digital skills', 'technology'] },
      { id: 'r4', role: 'reviewer', name: 'Demo Reviewer Delta', email: 'r4@example.invalid', affiliation: 'University of Kigali', orcid: '', keywords: ['entrepreneurship', 'cooperative finance', 'enterprise', 'procurement'] },
      { id: 'e1', role: 'editor', name: 'Demo Associate Editor One', email: 'e1@example.invalid', affiliation: 'Sample Institute C', orcid: '', keywords: [] },
      { id: 'e2', role: 'editor', name: 'Demo Associate Editor Two', email: 'e2@example.invalid', affiliation: 'Sample University B', orcid: '', keywords: [] },
      { id: 'eic', role: 'eic', name: 'Demo Editor-in-Chief', email: 'eic@example.invalid', affiliation: 'Sample Institute G', orcid: '', keywords: [] },
      { id: 'adm', role: 'admin', name: 'Demo Journal Administrator', email: 'admin@example.invalid', affiliation: 'University of Kigali (IT)', orcid: '', keywords: [] }
    ]).map(u => Object.assign({ verified: true }, u));
    const issues = [
      { id: 'i1', volume: 1, number: 1, year: yr, label: 'Vol. 1, No. 1 (' + yr + ')', status: 'published' },
      { id: 'i2', volume: 1, number: 2, year: yr + 1, label: 'Vol. 1, No. 2 (' + (yr + 1) + ')', status: 'in preparation' }
    ];
    const abs = t => 'SAMPLE ABSTRACT. This fictional record illustrates how an abstract appears in the prototype. It describes a study on ' + t + ', summarising the research question, data, method and main findings in a few sentences for demonstration purposes only.';
    const S = { seq: {}, n: 0 };
    const mk = o => {
      S.n += 1; const track = J.config.journal.code + '-' + yr + '-' + String(S.n).padStart(5, '0'); S.seq[yr] = S.n;
      const tl = []; let prev = 'DRAFT';
      o.path.forEach(([st, d, role]) => { tl.push({ at: ago(d), from: prev, to: st, role: role || 'system', actorId: null, note: '' }); prev = st; });
      const at = k => { const e = tl.find(x => x.to === k); return e ? e.at : undefined; };
      const ms = {
        id: 'm' + S.n, tracking: track, title: o.title, abstract: abs(o.title.toLowerCase()), keywords: o.keywords, subject: o.subject, articleType: o.articleType || 'research-article', jel: '', funding: 'None declared (sample)',
        authors: o.authors || [{ name: users.find(u => u.id === o.author).name, affiliation: users.find(u => u.id === o.author).affiliation, orcid: '', email: '', corresponding: true }],
        submitterId: o.author, state: prev, stateAt: tl[tl.length - 1].at, round: o.round || 1, editorId: o.editor || null,
        files: [{ id: 'f' + S.n, name: 'anonymised-manuscript.pdf', size: 482000 + S.n * 1111, kind: 'manuscript', sha256: J.sha256('sample-file-' + S.n), version: 1, uploadedAt: ago(o.path[0][1]), by: o.author, round: 1, note: 'sample' }],
        declarations: Object.fromEntries(J.DECLS.map(([k]) => [k, true])), suggestedReviewers: '', excludedReviewers: '',
        reviews: (o.reviews || []).map((r, i) => Object.assign({ id: 'rv' + S.n + '_' + i, round: o.round || 1 }, r)), decisions: o.decisions || [],
        timeline: tl, milestones: { received: at('SUBMITTED'), assigned: at('EDITOR_ASSIGNED'), invited: at('REVIEWERS_INVITED'), review: at('IN_REVIEW'), decision: at('ACCEPTED') || at('REJECTED') || at('MINOR_REVISION') || at('MAJOR_REVISION'), published: at('PUBLISHED') },
        screening: o.screened != null ? { passedAt: ago(o.screened), similarity: 8, scope: true, format: true, declarations: true } : undefined,
        extensions: {}, reminders: {}, messages: [], production: o.production || {}, submittedAt: at('SUBMITTED'), sample: true, wizardStep: 5, createdAt: ago(o.path[0][1] + 1)
      };
      return ms;
    };
    const rep = (rec, extra) => ({ scores: { originality: 4, methodology: 3, significance: 4, clarity: 4 }, toAuthor: 'SAMPLE REPORT. The topic is relevant and the argument is clear. Please strengthen the robustness checks and clarify the data sources.', toEditor: 'SAMPLE confidential note to the editor.', rec });
    const subm = (rv, d1, d2, rec) => ({ reviewerId: rv, status: 'submitted', invitedAt: ago(d1), acceptedAt: ago(d1 - 1), respondedAt: ago(d1 - 1), submittedAt: ago(d2), report: rep(rec) });
    const base = [['SUBMITTED', 0], ['TECHNICAL_CHECK', 0], ['EDITORIAL_SCREENING', 0]];
    const early = (d, ed) => [['SUBMITTED', d], ['TECHNICAL_CHECK', d], ['EDITORIAL_SCREENING', d - 1, 'editor'], ['EDITOR_ASSIGNED', d - 2, 'eic']];
    const mss = [
      mk({ title: 'Digital Finance and MSME Growth in Africa', keywords: ['digital finance', 'MSME', 'growth'], subject: 'Finance and financial inclusion', author: 'a1', editor: 'e1', screened: 38,
        path: [['SUBMITTED', 40], ['TECHNICAL_CHECK', 40], ['EDITORIAL_SCREENING', 39, 'editor'], ['EDITOR_ASSIGNED', 36, 'eic'], ['REVIEWERS_INVITED', 35, 'editor'], ['IN_REVIEW', 30]],
        reviews: [subm('r1', 35, 12, 'minor'), { reviewerId: 'r3', status: 'accepted', invitedAt: ago(35), acceptedAt: ago(30), respondedAt: ago(30) }] }),
      mk({ title: 'Artificial Intelligence and Economic Development', keywords: ['artificial intelligence', 'development', 'productivity'], subject: 'Technology and innovation', author: 'a1', editor: 'e2', screened: 60,
        path: [['SUBMITTED', 70], ['TECHNICAL_CHECK', 70], ['EDITORIAL_SCREENING', 69, 'editor'], ['EDITOR_ASSIGNED', 66, 'eic'], ['REVIEWERS_INVITED', 65, 'editor'], ['IN_REVIEW', 60], ['DECISION_PENDING', 14], ['MAJOR_REVISION', 10, 'editor']],
        reviews: [subm('r3', 65, 16, 'major'), subm('r2', 65, 14, 'major')],
        decisions: [{ round: 1, type: 'major', at: ago(10), by: 'e2', letter: 'SAMPLE DECISION LETTER. Both reviewers see merit in the paper but request substantial additional analysis. Please submit a revised manuscript with a point-by-point response within 30 days.\n\nReviewer 1: Please strengthen the robustness checks.\nReviewer 2: Clarify the data sources and identification strategy.' }] }),
      mk({ title: 'Trade Integration and Enterprise Development', keywords: ['trade', 'integration', 'enterprise'], subject: 'Trade and regional integration', author: 'a2', editor: 'e1', screened: 150,
        path: [['SUBMITTED', 160], ['TECHNICAL_CHECK', 160], ['EDITORIAL_SCREENING', 159, 'editor'], ['EDITOR_ASSIGNED', 156, 'eic'], ['REVIEWERS_INVITED', 155, 'editor'], ['IN_REVIEW', 150], ['DECISION_PENDING', 120], ['ACCEPTED', 118, 'editor'], ['IN_PRODUCTION', 115, 'editor'], ['PROOFING', 105, 'editor'], ['SCHEDULED', 95, 'editor'], ['PUBLISHED', 90, 'eic']],
        reviews: [subm('r2', 155, 125, 'accept'), subm('r4', 155, 122, 'minor')], production: { proofApproved: ago(100) }, decisions: [{ round: 1, type: 'accept', at: ago(118), by: 'e1', letter: 'SAMPLE: Accepted.' }] }),
      mk({ title: 'Mobile Money Adoption and Household Resilience', keywords: ['mobile money', 'resilience', 'households'], subject: 'Finance and financial inclusion', author: 'a2',
        path: [['SUBMITTED', 2], ['TECHNICAL_CHECK', 2], ['EDITORIAL_SCREENING', 1, 'editor']] }),
      mk({ title: 'Green Entrepreneurship Finance in East Africa', keywords: ['entrepreneurship', 'green finance', 'east africa'], subject: 'Enterprise and entrepreneurship', author: 'a2', editor: 'e2', screened: 12,
        path: [['SUBMITTED', 14], ['TECHNICAL_CHECK', 14], ['EDITORIAL_SCREENING', 13, 'editor'], ['EDITOR_ASSIGNED', 10, 'eic'], ['REVIEWERS_INVITED', 4, 'editor']],
        reviews: [{ reviewerId: 'r4', status: 'invited', invitedAt: ago(4) }, { reviewerId: 'r1', status: 'accepted', invitedAt: ago(4), acceptedAt: ago(3), respondedAt: ago(3) }] }),
      mk({ title: 'Fintech Regulation and Financial Inclusion', keywords: ['fintech', 'regulation', 'financial inclusion'], subject: 'Public policy and governance', author: 'a1', editor: 'e1', screened: 55,
        path: [['SUBMITTED', 58], ['TECHNICAL_CHECK', 58], ['EDITORIAL_SCREENING', 57, 'editor'], ['EDITOR_ASSIGNED', 54, 'eic'], ['REVIEWERS_INVITED', 53, 'editor'], ['IN_REVIEW', 50], ['DECISION_PENDING', 2]],
        reviews: [subm('r1', 53, 6, 'minor'), subm('r2', 53, 2, 'accept')] }),
      mk({ title: 'Public Procurement Reform and SME Participation', keywords: ['procurement', 'SME', 'reform'], subject: 'Public policy and governance', author: 'a2', editor: 'e2',
        path: [['SUBMITTED', 140], ['TECHNICAL_CHECK', 140], ['EDITORIAL_SCREENING', 139, 'editor'], ['EDITOR_ASSIGNED', 137, 'eic'], ['REVIEWERS_INVITED', 136, 'editor'], ['IN_REVIEW', 130], ['DECISION_PENDING', 100], ['ACCEPTED', 98, 'editor'], ['IN_PRODUCTION', 95, 'editor'], ['PROOFING', 90, 'editor'], ['SCHEDULED', 88, 'editor'], ['PUBLISHED', 85, 'eic']], screened: 138, production: { proofApproved: 1 } }),
      mk({ title: 'Remittances and Small Business Capital Formation in the Great Lakes Region', keywords: ['remittances', 'capital formation', 'regional'], subject: 'Development economics', author: 'a2', editor: 'e1',
        path: [['SUBMITTED', 135], ['TECHNICAL_CHECK', 135], ['EDITORIAL_SCREENING', 134, 'editor'], ['EDITOR_ASSIGNED', 132, 'eic'], ['REVIEWERS_INVITED', 131, 'editor'], ['IN_REVIEW', 126], ['DECISION_PENDING', 98], ['ACCEPTED', 96, 'editor'], ['IN_PRODUCTION', 94, 'editor'], ['PROOFING', 90, 'editor'], ['SCHEDULED', 88, 'editor'], ['PUBLISHED', 85, 'eic']], screened: 133, production: { proofApproved: 1 } }),
      mk({ title: 'Digital Skills, Productivity and Firm Performance', keywords: ['digital skills', 'productivity', 'firms'], subject: 'Technology and innovation', author: 'a1', editor: 'e2',
        path: [['SUBMITTED', 130], ['TECHNICAL_CHECK', 130], ['EDITORIAL_SCREENING', 129, 'editor'], ['EDITOR_ASSIGNED', 127, 'eic'], ['REVIEWERS_INVITED', 126, 'editor'], ['IN_REVIEW', 120], ['DECISION_PENDING', 96], ['ACCEPTED', 94, 'editor'], ['IN_PRODUCTION', 92, 'editor'], ['PROOFING', 90, 'editor'], ['SCHEDULED', 88, 'editor'], ['PUBLISHED', 85, 'eic']], screened: 128, production: { proofApproved: 1 } }),
      mk({ title: 'Cooperative Finance and Rural Enterprise Resilience', keywords: ['cooperative finance', 'rural', 'resilience'], subject: 'Enterprise and entrepreneurship', author: 'a2', editor: 'e1', screened: 40,
        path: [['SUBMITTED', 45], ['TECHNICAL_CHECK', 45], ['EDITORIAL_SCREENING', 44, 'editor'], ['EDITOR_ASSIGNED', 41, 'eic'], ['REVIEWERS_INVITED', 40, 'editor'], ['IN_REVIEW', 36], ['DECISION_PENDING', 12], ['ACCEPTED', 9, 'editor'], ['IN_PRODUCTION', 5, 'editor']],
        reviews: [subm('r2', 40, 14, 'accept'), subm('r4', 40, 12, 'accept')] }),
      mk({ title: 'A Note on Cryptocurrency Price Cycles', keywords: ['cryptocurrency', 'price', 'cycles'], subject: '', author: 'a2', screened: 80,
        path: [['SUBMITTED', 82], ['TECHNICAL_CHECK', 82], ['EDITORIAL_SCREENING', 81, 'editor'], ['REJECTED', 80, 'editor']], decisions: [{ round: 0, type: 'DESK_REJECT', at: ago(80), by: 'e1', letter: 'SAMPLE: Outside the journal scope.' }] }),
      mk({ title: 'Informal Trade Networks and Cross-Border Enterprise', keywords: ['informal trade', 'networks', 'enterprise'], subject: 'Trade and regional integration', author: 'a1', editor: 'e2', screened: 100,
        path: [['SUBMITTED', 110], ['TECHNICAL_CHECK', 110], ['EDITORIAL_SCREENING', 109, 'editor'], ['EDITOR_ASSIGNED', 106, 'eic'], ['REVIEWERS_INVITED', 105, 'editor'], ['IN_REVIEW', 100], ['DECISION_PENDING', 70], ['REJECTED', 68, 'editor']],
        reviews: [subm('r2', 105, 72, 'reject'), subm('r3', 105, 70, 'reject')], decisions: [{ round: 1, type: 'reject', at: ago(68), by: 'e2', letter: 'SAMPLE: Rejected after review.' }] }),
      mk({ title: 'Platform Work and Youth Employment', keywords: ['platform work', 'youth', 'employment'], subject: 'Development economics', author: 'a2', editor: 'e1', screened: 90,
        path: [['SUBMITTED', 100], ['TECHNICAL_CHECK', 100], ['EDITORIAL_SCREENING', 99, 'editor'], ['EDITOR_ASSIGNED', 96, 'eic'], ['REVIEWERS_INVITED', 95, 'editor'], ['IN_REVIEW', 90], ['DECISION_PENDING', 60], ['REJECTED', 58, 'editor']],
        reviews: [subm('r1', 95, 62, 'reject'), subm('r3', 95, 60, 'major')], decisions: [{ round: 1, type: 'reject', at: ago(58), by: 'e1', letter: 'SAMPLE: Rejected after review.' }] })
    ];
    const articles = mss.filter(m => m.state === 'PUBLISHED').map((m, i) => ({ id: 'ar' + (i + 1), msId: m.id, title: m.title, abstract: m.abstract, keywords: m.keywords, subject: m.subject, articleType: m.articleType, authors: m.authors.map(a => ({ name: a.name, affiliation: a.affiliation, orcid: '' })), issueId: 'i1', receivedAt: m.milestones.received || null, revisedAt: null, acceptedAt: m.milestones.decision || null, publishedAt: m.milestones.published, doi: null, views: 120 - i * 17, sample: true }));
    mss.filter(m => m.state === 'PUBLISHED').forEach((m, i) => (m.articleId = 'ar' + (i + 1)));
    const audit = []; // seed log starts empty and is hash-chained from the first demo action
    return {
      version: 1, clockDays: 0, seq: S.seq, users, manuscripts: mss, articles, issues, audit, outbox: [], notifications: [], aiLog: [], session: null,
      settings: { deadlines: { screening: 3, assign: 2, invite: 5, review: 21, minor: 14, major: 30, decision: 7, production: 14 }, reviewMode: 'double', externalAI: false, apc: false, automation: { autoScreen: true, autoProduction: true, autoPublish: true, autoDecide: true, alerts: true }, indexing: { issnOnline: '', doiPrefix: '', issuesPerYear: 0, facts: { peer_review_public: true, ethics_public: true, apc_stated: true, african_published: true }, tracker: {} } }
    };
  };
})();
