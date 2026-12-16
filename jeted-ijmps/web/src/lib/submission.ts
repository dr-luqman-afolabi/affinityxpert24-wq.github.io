import type { DraftAuthor, FieldProblem, ManuscriptDetail, SubmissionRules } from "@/api/types";

export const STEPS = ["Details", "Authors", "Files", "Declarations", "Review and submit"] as const;
export const STEP_OF_FIELD = (field: string): number =>
  field.startsWith("authors") ? 1 : field === "files" ? 2 : field === "declarations" ? 3 : 0;

/** Split "a, b; c" into trimmed non-empty items. */
export const splitList = (s: string): string[] => s.split(/[,;\n]/).map((x) => x.trim()).filter(Boolean);

/** The same checks the server makes when you submit, so people see what is missing before they try. The server is still the authority. */
export function localProblems(m: ManuscriptDetail, rules: SubmissionRules): FieldProblem[] {
  const out: FieldProblem[] = [];
  const add = (field: string, message: string) => out.push({ field, message });
  if (!m.title.trim()) add("title", "A title is required.");
  if (m.abstract.trim().length < rules.abstract_min_chars) add("abstract", `The abstract needs at least ${rules.abstract_min_chars} characters.`);
  if (m.keywords.filter((k) => k.trim()).length < rules.keywords_min) add("keywords", `At least ${rules.keywords_min} keywords are required.`);
  if (!(m.subject ?? "").trim()) add("subject", "Choose a subject area.");
  const authors: DraftAuthor[] = m.authors ?? [];
  if (!authors.length) add("authors", "Add at least one author.");
  authors.forEach((a, i) => {
    if (!a.name.trim() || !a.affiliation.trim()) add(`authors.${i + 1}`, "Every author needs a name and an affiliation.");
  });
  if (authors.length && !authors.some((a) => a.corresponding)) add("authors", "Mark one author as the corresponding author.");
  if (authors.some((a) => a.corresponding && !a.email)) add("authors", "The corresponding author needs an email address.");
  if (!m.files.some((f) => f.kind === "manuscript" && f.scan === "clean")) add("files", "Upload the manuscript file.");
  const missing = rules.declarations.filter((d) => !m.declarations[d.key]);
  if (missing.length) add("declarations", "All declarations must be accepted.");
  return out;
}

export const fmtSize = (n: number) => (n >= 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`);
export const extOf = (name: string) => (name.includes(".") ? name.split(".").pop()!.toLowerCase() : "");
