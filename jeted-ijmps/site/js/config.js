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
    /* The concept note names these categories. Lengths are filled in only where we already had a benchmarked range; the rest are for the Editorial Board to set. `research: false` marks content that is not original research (it must be labelled as such, and is not counted when a service asks for research articles). */
    articleTypes: [
      { key: 'research-article', name: 'Research article', words: '6,000 to 9,000', research: true, note: 'Original empirical or theoretical work that adds something clear to a named body of literature.' },
      { key: 'review-article', name: 'Review article', words: '6,000 to 9,000', research: true, note: 'A systematic or structured review of a defined body of evidence, with the search method reported.' },
      { key: 'policy-paper', name: 'Empirical policy paper', words: '3,000 to 4,500', research: true, note: 'What the evidence means for government, regulators, enterprises or development partners, with the data and method shown.' },
      { key: 'conceptual-paper', name: 'Conceptual paper', words: 'To be set by the Editorial Board', research: true, note: 'A new framework or argument, grounded in the existing literature.' },
      { key: 'case-study', name: 'Case study', words: '4,000 to 6,000', research: true, note: 'One enterprise, programme or policy studied in depth, with the method and evidence set out.' },
      { key: 'research-note', name: 'Research note', words: '2,000 to 3,500', research: true, note: 'A single focused result or a replication.' },
      { key: 'data-paper', name: 'Data paper', words: 'To be set by the Editorial Board', research: true, note: 'A dataset described well enough for others to reuse it, with where it is held.' },
      { key: 'policy-brief', name: 'Policy brief', words: 'To be set by the Editorial Board', research: false, note: 'A short summary for decision makers, always linked to a published article or a study behind it.' },
      { key: 'invited-perspective', name: 'Invited perspective', words: 'To be set by the Editorial Board', research: false, note: 'A commissioned view from an expert. Clearly labelled, and not presented as original research.' },
      { key: 'book-review', name: 'Book review', words: 'To be set by the Editorial Board', research: false, note: 'A review of a recent book. Labelled as non-research content.' },
      { key: 'editorial', name: 'Editorial', words: 'To be set by the Editorial Board', research: false, note: 'Written by the editors. Labelled as non-research content.' }
    ],
    /* Topics from the concept note, shown on the About page. The six subject areas above stay as the submission form's menu. */
    topics: ['economics and development policy', 'enterprise and entrepreneurship', 'SMEs and family businesses', 'corporate strategy and organisational performance', 'finance, banking and capital markets', 'accounting, auditing, taxation and governance', 'fintech and digital financial services', 'artificial intelligence in business and economic decision making', 'digital transformation and platform economies', 'innovation and technology adoption', 'international trade and regional integration', 'industrial policy', 'labour markets and productivity', 'marketing and consumer change', 'supply chains and logistics', 'sustainability and green enterprise', 'the circular economy', 'climate finance', 'public-private partnerships', 'financial inclusion', 'investment and economic institutions', 'data-driven business decisions', 'emerging-market enterprise', 'responsible technological innovation'],
    editorInChief: { name: 'Dr Luqman Afolabi', affiliation: 'University of Kigali' },
    homeCountry: 'RW',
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
  /* ISO 3166-1 alpha-2 codes (plus XK for Kosovo, which has no ISO code but is widely used). Names in English. Used for the author country on the submission form. */
  countries: {
    AF: 'Afghanistan', AX: 'Åland Islands', AL: 'Albania', DZ: 'Algeria', AS: 'American Samoa', AD: 'Andorra', AO: 'Angola', AI: 'Anguilla',
    AQ: 'Antarctica', AG: 'Antigua & Barbuda', AR: 'Argentina', AM: 'Armenia', AW: 'Aruba', AU: 'Australia', AT: 'Austria', AZ: 'Azerbaijan',
    BS: 'Bahamas', BH: 'Bahrain', BD: 'Bangladesh', BB: 'Barbados', BY: 'Belarus', BE: 'Belgium', BZ: 'Belize', BJ: 'Benin', BM: 'Bermuda',
    BT: 'Bhutan', BO: 'Bolivia', BA: 'Bosnia & Herzegovina', BW: 'Botswana', BV: 'Bouvet Island', BR: 'Brazil', IO: 'British Indian Ocean Territory',
    VG: 'British Virgin Islands', BN: 'Brunei', BG: 'Bulgaria', BF: 'Burkina Faso', BI: 'Burundi', KH: 'Cambodia', CM: 'Cameroon', CA: 'Canada',
    CV: 'Cape Verde', BQ: 'Caribbean Netherlands', KY: 'Cayman Islands', CF: 'Central African Republic', TD: 'Chad', CL: 'Chile', CN: 'China',
    CX: 'Christmas Island', CC: 'Cocos (Keeling) Islands', CO: 'Colombia', KM: 'Comoros', CK: 'Cook Islands', CR: 'Costa Rica', CI: 'Côte d’Ivoire',
    HR: 'Croatia', CU: 'Cuba', CW: 'Curaçao', CY: 'Cyprus', CZ: 'Czechia', CD: 'Democratic Republic of the Congo', DK: 'Denmark', DJ: 'Djibouti',
    DM: 'Dominica', DO: 'Dominican Republic', EC: 'Ecuador', EG: 'Egypt', SV: 'El Salvador', GQ: 'Equatorial Guinea', ER: 'Eritrea', EE: 'Estonia',
    SZ: 'Eswatini', ET: 'Ethiopia', FK: 'Falkland Islands', FO: 'Faroe Islands', FJ: 'Fiji', FI: 'Finland', FR: 'France', GF: 'French Guiana',
    PF: 'French Polynesia', TF: 'French Southern Territories', GA: 'Gabon', GM: 'Gambia', GE: 'Georgia', DE: 'Germany', GH: 'Ghana', GI: 'Gibraltar',
    GR: 'Greece', GL: 'Greenland', GD: 'Grenada', GP: 'Guadeloupe', GU: 'Guam', GT: 'Guatemala', GG: 'Guernsey', GN: 'Guinea', GW: 'Guinea-Bissau',
    GY: 'Guyana', HT: 'Haiti', HM: 'Heard & McDonald Islands', HN: 'Honduras', HK: 'Hong Kong', HU: 'Hungary', IS: 'Iceland', IN: 'India',
    ID: 'Indonesia', IR: 'Iran', IQ: 'Iraq', IE: 'Ireland', IM: 'Isle of Man', IL: 'Israel', IT: 'Italy', JM: 'Jamaica', JP: 'Japan', JE: 'Jersey',
    JO: 'Jordan', KZ: 'Kazakhstan', KE: 'Kenya', KI: 'Kiribati', XK: 'Kosovo', KW: 'Kuwait', KG: 'Kyrgyzstan', LA: 'Laos', LV: 'Latvia',
    LB: 'Lebanon', LS: 'Lesotho', LR: 'Liberia', LY: 'Libya', LI: 'Liechtenstein', LT: 'Lithuania', LU: 'Luxembourg', MO: 'Macao', MG: 'Madagascar',
    MW: 'Malawi', MY: 'Malaysia', MV: 'Maldives', ML: 'Mali', MT: 'Malta', MH: 'Marshall Islands', MQ: 'Martinique', MR: 'Mauritania',
    MU: 'Mauritius', YT: 'Mayotte', MX: 'Mexico', FM: 'Micronesia', MD: 'Moldova', MC: 'Monaco', MN: 'Mongolia', ME: 'Montenegro', MS: 'Montserrat',
    MA: 'Morocco', MZ: 'Mozambique', MM: 'Myanmar', NA: 'Namibia', NR: 'Nauru', NP: 'Nepal', NL: 'Netherlands', NC: 'New Caledonia',
    NZ: 'New Zealand', NI: 'Nicaragua', NE: 'Niger', NG: 'Nigeria', NU: 'Niue', NF: 'Norfolk Island', KP: 'North Korea', MK: 'North Macedonia',
    MP: 'Northern Mariana Islands', NO: 'Norway', OM: 'Oman', PK: 'Pakistan', PW: 'Palau', PS: 'Palestine', PA: 'Panama', PG: 'Papua New Guinea',
    PY: 'Paraguay', PE: 'Peru', PH: 'Philippines', PN: 'Pitcairn Islands', PL: 'Poland', PT: 'Portugal', PR: 'Puerto Rico', QA: 'Qatar',
    CG: 'Republic of the Congo', RE: 'Réunion', RO: 'Romania', RU: 'Russia', RW: 'Rwanda', WS: 'Samoa', SM: 'San Marino', ST: 'São Tomé & Príncipe',
    SA: 'Saudi Arabia', SN: 'Senegal', RS: 'Serbia', SC: 'Seychelles', SL: 'Sierra Leone', SG: 'Singapore', SX: 'Sint Maarten', SK: 'Slovakia',
    SI: 'Slovenia', SB: 'Solomon Islands', SO: 'Somalia', ZA: 'South Africa', GS: 'South Georgia & South Sandwich Islands', KR: 'South Korea',
    SS: 'South Sudan', ES: 'Spain', LK: 'Sri Lanka', BL: 'St. Barthélemy', SH: 'St. Helena', KN: 'St. Kitts & Nevis', LC: 'St. Lucia',
    MF: 'St. Martin', PM: 'St. Pierre & Miquelon', VC: 'St. Vincent & Grenadines', SD: 'Sudan', SR: 'Suriname', SJ: 'Svalbard & Jan Mayen',
    SE: 'Sweden', CH: 'Switzerland', SY: 'Syria', TW: 'Taiwan', TJ: 'Tajikistan', TZ: 'Tanzania', TH: 'Thailand', TL: 'Timor-Leste', TG: 'Togo',
    TK: 'Tokelau', TO: 'Tonga', TT: 'Trinidad & Tobago', TN: 'Tunisia', TR: 'Türkiye', TM: 'Turkmenistan', TC: 'Turks & Caicos Islands',
    TV: 'Tuvalu', UM: 'U.S. Outlying Islands', VI: 'U.S. Virgin Islands', UG: 'Uganda', UA: 'Ukraine', AE: 'United Arab Emirates',
    GB: 'United Kingdom', US: 'United States', UY: 'Uruguay', UZ: 'Uzbekistan', VU: 'Vanuatu', VA: 'Vatican City', VE: 'Venezuela', VN: 'Vietnam',
    WF: 'Wallis & Futuna', EH: 'Western Sahara', YE: 'Yemen', ZM: 'Zambia', ZW: 'Zimbabwe'
  },
  /* Placeholder palette. Replace with University of Kigali brand tokens once supplied. */
  theme: { primary: '#70142e', primaryDark: '#4f0e20', accent: '#dd9200', surface: '#f8f4f5', ink: '#231a1d' },   // University of Kigali maroon, gold and blue (taken from its logo and website)
  limits: { maxFileMB: 100, reviewerCap: 3, allowedExt: ['docx', 'pdf', 'csv', 'xlsx', 'txt', 'zip'] },
  contact: { editorialOffice: 'JETED@uok.ac.rw' }
};
