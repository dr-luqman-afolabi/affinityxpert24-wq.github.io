/* JETED / UoK Journals: branding and platform configuration.
   To re-skin for another UoK journal or for official University of Kigali branding,
   edit ONLY this file (colours, names, scope keywords, journals list). */
window.JETED_CONFIG = {
  platform: {
    name: 'UoK Journals',
    subtitle: 'Scholarly Publishing Platform',
    institution: 'University of Kigali',
    host: 'www.jeted.uok.ac.rw',
    domainHint: 'www.jeted.uok.ac.rw is the requested address; University of Kigali IT must set up the DNS and hosting'
  },
  journal: {
    code: 'JETED',
    name: 'Journal of Enterprise, Technology and Economic Development',
    short: 'JETED',
    issn: 'ISSN to be assigned',
    license: 'CC BY 4.0 (default, subject to institutional decision D10)',
    /* Names as supplied by the journal, spellings corrected after a public-web check (to be confirmed by the journal). Affiliation (University of Kigali) as stated by the journal; biographies not yet supplied. */
    /* Proposed article types and lengths (benchmarked against African business/economics journals, whose research-article limits run roughly 5,000-10,000 words). Editorial Board to confirm. */
    articleTypes: [
      { name: 'Research article', words: '6,000 to 9,000', note: 'Original empirical or theoretical work that adds something clear to a named body of literature.' },
      { name: 'Case study', words: '4,000 to 6,000', note: 'One enterprise, programme or policy studied in depth, with the method and evidence set out.' },
      { name: 'Policy and practice note', words: '3,000 to 4,500', note: 'What the evidence means for government, regulators, enterprises or development partners.' },
      { name: 'Review article', words: '6,000 to 9,000', note: 'A structured review of a defined body of evidence, with the search method reported.' },
      { name: 'Research note', words: '2,000 to 3,500', note: 'A single focused result, a replication or a data note.' }
    ],
    editorInChief: { name: 'Dr Luqman Afolabi', affiliation: 'University of Kigali' },
    board: [{ name: 'Prof. Ogechi Adeola', affiliation: 'University of Kigali' }, { name: 'Prof. Nnamdi Madichie', affiliation: 'University of Kigali' }, { name: 'Prof. James Baba Abugre', affiliation: 'University of Kigali' }, { name: 'Prof. George Kimathi', affiliation: 'University of Kigali' }],
    scope: ['enterprise', 'entrepreneurship', 'msme', 'sme', 'technology', 'digital', 'fintech', 'finance',
            'economic', 'development', 'trade', 'innovation', 'artificial intelligence', 'productivity',
            'financial inclusion', 'mobile money', 'africa', 'regional', 'policy', 'labour', 'remittances',
            'cooperative', 'procurement', 'skills'],
    subjects: ['Enterprise and entrepreneurship', 'Technology and innovation', 'Development economics',
               'Trade and regional integration', 'Finance and financial inclusion', 'Public policy and governance']
  },
  journals: [
    { code: 'JETED', name: 'JETED: Enterprise, technology and economic development', active: true }
  ],
  /* Placeholder palette. Replace with University of Kigali brand tokens once supplied. */
  theme: { primary: '#14385c', primaryDark: '#0c2540', accent: '#b88a2e', surface: '#f5f7fa', ink: '#1b2430' },
  limits: { maxFileMB: 100, reviewerCap: 3, allowedExt: ['docx', 'pdf', 'csv', 'xlsx', 'txt', 'zip'] },
  contact: { editorialOffice: 'JETED@uok.ac.rw' }
};
