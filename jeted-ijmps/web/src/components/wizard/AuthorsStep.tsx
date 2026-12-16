"use client";
import { useState } from "react";
import { call } from "@/lib/browser-api";
import type { DraftAuthor } from "@/api/types";
import type { StepProps } from "./Wizard";
import { Messages } from "./Messages";

const blank = (): DraftAuthor => ({ name: "", affiliation: "", email: "", orcid: "", country: "", ror_id: "", corresponding: false, credit_roles: [] });

export function AuthorsStep({ m, rules, me, reload, go }: StepProps) {
  const [rows, setRows] = useState<DraftAuthor[]>(() => {
    if (m.authors?.length) return m.authors.map((a) => ({ ...a, email: a.email ?? "", orcid: a.orcid ?? "", country: a.country ?? "", ror_id: a.ror_id ?? "" }));
    return [{ ...blank(), name: me.user?.name ?? "", email: me.user?.email ?? "", corresponding: true }];
  });
  const [error, setError] = useState("");
  const [saved, setSaved] = useState("");
  const [busy, setBusy] = useState(false);

  const set = (i: number, patch: Partial<DraftAuthor>) => setRows((r) => r.map((a, j) => (j === i ? { ...a, ...patch } : a)));
  const setCorresponding = (i: number) => setRows((r) => r.map((a, j) => ({ ...a, corresponding: j === i })));
  const toggleRole = (i: number, role: string) =>
    setRows((r) => r.map((a, j) => (j !== i ? a : { ...a, credit_roles: a.credit_roles.includes(role) ? a.credit_roles.filter((x) => x !== role) : [...a.credit_roles, role] })));
  const move = (i: number, d: number) =>
    setRows((r) => {
      const k = i + d;
      if (k < 0 || k >= r.length) return r;
      const c = [...r];
      [c[i], c[k]] = [c[k]!, c[i]!];
      return c;
    });

  async function onSave(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    const authors = rows.map((a) => ({
      name: a.name.trim(),
      affiliation: a.affiliation.trim(),
      email: a.email?.trim() || null,
      orcid: a.orcid?.trim() || null,
      country: a.country || null,
      ror_id: a.ror_id?.trim() || null,
      corresponding: a.corresponding,
      credit_roles: a.credit_roles,
    }));
    const r = await call("PUT", `/manuscripts/${m.id}/authors`, { authors });
    setBusy(false);
    if (!r.ok) {
      const detail = (r.problem.errors as { loc?: string[]; msg?: string }[] | undefined)?.map((x) => `${(x.loc ?? []).slice(-2).join(" ")}: ${x.msg}`).join("; ");
      return setError(detail || (r.problem.detail as string) || "The authors could not be saved.");
    }
    setSaved("Saved.");
    await reload();
    go(2);
  }

  return (
    <form onSubmit={onSave}>
      <Messages error={error} saved={saved} />
      <p className="muted">List authors in the order they should appear. Exactly one author is the corresponding author and needs an email address.</p>
      {rows.map((a, i) => (
        <fieldset className="card" key={i}>
          <legend>Author {i + 1}</legend>
          <label htmlFor={`an${i}`}>Full name</label>
          <input id={`an${i}`} value={a.name} onChange={(e) => set(i, { name: e.target.value })} required />
          <label htmlFor={`af${i}`}>Affiliation</label>
          <input id={`af${i}`} value={a.affiliation} onChange={(e) => set(i, { affiliation: e.target.value })} required />
          <label htmlFor={`ae${i}`}>Email</label>
          <input id={`ae${i}`} type="email" value={a.email ?? ""} onChange={(e) => set(i, { email: e.target.value })} />
          <label htmlFor={`ao${i}`}>ORCID iD <span className="muted">(optional, e.g. 0000-0002-1825-0097)</span></label>
          <input id={`ao${i}`} value={a.orcid ?? ""} onChange={(e) => set(i, { orcid: e.target.value })} />
          <label htmlFor={`ac${i}`}>Country of the institution</label>
          <select id={`ac${i}`} value={a.country ?? ""} onChange={(e) => set(i, { country: e.target.value })} required>
            <option value="">Choose a country</option>
            {rules.countries.map((c) => (
              <option key={c.code} value={c.code}>{c.name}</option>
            ))}
          </select>
          <label htmlFor={`ar${i}`}>ROR id <span className="muted">(optional, e.g. 03vek6s52, from ror.org)</span></label>
          <input id={`ar${i}`} value={a.ror_id ?? ""} onChange={(e) => set(i, { ror_id: e.target.value })} />
          <label><input type="radio" name="corresponding" checked={a.corresponding} onChange={() => setCorresponding(i)} /> Corresponding author</label>
          <details>
            <summary>Contribution roles (CRediT) — {a.credit_roles.length} selected</summary>
            {rules.credit_roles.map((role) => (
              <label key={role}><input type="checkbox" checked={a.credit_roles.includes(role)} onChange={() => toggleRole(i, role)} /> {role}</label>
            ))}
          </details>
          <p>
            <button type="button" className="btn secondary" onClick={() => move(i, -1)} disabled={i === 0}>Move up</button>{" "}
            <button type="button" className="btn secondary" onClick={() => move(i, 1)} disabled={i === rows.length - 1}>Move down</button>{" "}
            <button type="button" className="btn secondary" onClick={() => setRows((r) => r.filter((_, j) => j !== i))} disabled={rows.length === 1}>Remove</button>
          </p>
        </fieldset>
      ))}
      <p><button type="button" className="btn secondary" onClick={() => setRows((r) => [...r, blank()])} disabled={rows.length >= 50}>Add another author</button></p>
      <p>
        <button type="button" className="btn secondary" onClick={() => go(0)}>Back</button>{" "}
        <button className="btn" disabled={busy}>Save and continue</button>
      </p>
    </form>
  );
}
