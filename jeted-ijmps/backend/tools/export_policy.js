/* Exports the prototype's rules (state machine, RBAC, deadlines, reminder ladder) to backend/policy.json.
   The backend must load policy.json as its single source of truth; CI runs `node export_policy.js --check`
   so the prototype (executable spec) and the policy file can never drift apart. */
const fs = require('fs'), path = require('path'), vm = require('vm');
const site = path.join(__dirname, '..', '..', 'site', 'js');
const ctx = { window: {}, localStorage: { getItem() { return null; }, setItem() {} }, console, TextEncoder, Uint8Array, Uint32Array, DataView, Date, Math, JSON };
vm.createContext(ctx);
['config', 'core', 'data'].forEach(f => vm.runInContext(fs.readFileSync(path.join(site, f + '.js'), 'utf8'), ctx));
const J = ctx.window.JETED, seed = J.seed();
// Roles that exist in the PRD/DB enum but not in the prototype. Deliberately least-privilege; none may decide, publish or see identities.
// PROPOSED: the University must confirm these (PRD §17). Everything else is generated from the prototype.
const BACKEND_ROLES = {
  office: ['queue.view', 'queue.view.all', 'screen', 'message', 'tasks.own'],
  production: ['production', 'tasks.own'],
  integrity: ['queue.view', 'audit.view', 'tasks.own']
};
const MFA_REQUIRED_ROLES = ['editor', 'eic', 'admin', 'office', 'production', 'integrity'];
const out = {
  _comment: 'GENERATED from site/js/core.js by tools/export_policy.js — do not edit by hand.',
  version: 1,
  states: Object.keys(J.STATE_LABEL),
  terminal_states: J.TERMINAL,
  transitions: Object.fromEntries(Object.entries(J.TRANS).map(([from, to]) => [from, to])),
  system_transitions: J.SYSTEM_TRANSITIONS,
  withdrawable_from: J.WITHDRAWABLE,
  permissions: Object.assign({}, J.PERMS, BACKEND_ROLES),
  mfa_required_roles: MFA_REQUIRED_ROLES,
  declarations: J.DECLS.map(([key, text]) => ({ key, text })),
  // Mirrors J.validateSubmission in the prototype (the numbers are literals there, so keep them in step by hand).
  submission_rules: { abstract_min_chars: 50, keywords_min: 3 },
  default_deadlines_days: seed.settings.deadlines,
  reminder_ladder: J.LADDER.map(([step, offset_days]) => ({ step, offset_days })),
  review_mode_default: seed.settings.reviewMode,
  automation_defaults: seed.settings.automation,
  // ISO 3166-1 country list for the author country field, and the journal's home country (the base for "international" authors).
  countries: J.config.countries,
  article_types: J.config.journal.articleTypes.map(t => ({ key: t.key, name: t.name, research: t.research })),
  home_country: J.config.journal.homeCountry,
  limits: { reviewer_active_cap: J.config.limits.reviewerCap, max_file_mb: J.config.limits.maxFileMB, allowed_ext: J.config.limits.allowedExt },
  // Per-index readiness checklists (summarised from public guidance; see J.INDEXES). The backend evaluates the same data.
  indexing: J.INDEXES,
  indexing_status: J.INDEX_STATUS,
  quarterly: J.QUARTERLY,
  alert_rules: J.ALERT_RULES,
  tracking_number_format: '{journal}-{YYYY}-{seq:05d}'
};
const file = path.join(__dirname, '..', 'policy.json'), text = JSON.stringify(out, null, 2) + '\n';
if (process.argv.includes('--check')) { const cur = fs.existsSync(file) ? fs.readFileSync(file, 'utf8') : ''; if (cur !== text) { console.error('policy.json is out of date with site/js/core.js — run: node backend/tools/export_policy.js'); process.exit(1); } console.log('policy.json matches the prototype'); }
else { fs.writeFileSync(file, text); console.log('wrote', file); }
