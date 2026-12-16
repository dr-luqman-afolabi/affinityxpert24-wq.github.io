/* JETED / UoK Journals — branding & platform configuration.
   To re-skin for another UoK journal or for official University of Kigali branding,
   edit ONLY this file (colours, names, scope keywords, journals list). */
window.JETED_CONFIG = {
  platform: {
    name: 'UoK Journals',
    subtitle: 'Scholarly Publishing Platform',
    institution: 'University of Kigali',
    host: 'www.jeted.uok.ac.rw',
    domainHint: 'www.jeted.uok.ac.rw — requested address; DNS and hosting must be provisioned by University of Kigali IT'
  },
  journal: {
    code: 'JETED',
    name: 'Journal of Enterprise, Technology and Economic Development',
    short: 'JETED',
    issn: 'ISSN to be assigned',
    license: 'CC BY 4.0 (default, subject to institutional decision D10)',
    /* Names as supplied by the journal, spellings corrected after a public-web check (to be confirmed by the journal). Affiliation (University of Kigali) as stated by the journal; biographies not yet supplied. */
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
    { code: 'JETED', name: 'JETED — Enterprise, technology and economic development', active: true },
    { code: 'EDSS', name: 'Future journal — Education and social sciences', active: false },
    { code: 'COMP', name: 'Future journal — Computing and innovation', active: false }
  ],
  /* Placeholder palette. Replace with University of Kigali brand tokens once supplied. */
  theme: { primary: '#14385c', primaryDark: '#0c2540', accent: '#b88a2e', surface: '#f5f7fa', ink: '#1b2430' },
  limits: { maxFileMB: 100, reviewerCap: 3, allowedExt: ['docx', 'pdf', 'csv', 'xlsx', 'txt', 'zip'] },
  contact: { editorialOffice: 'JETED@uok.ac.rw' }
};
