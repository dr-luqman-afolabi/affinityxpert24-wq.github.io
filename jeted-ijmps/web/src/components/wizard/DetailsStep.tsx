"use client";
import { useState } from "react";
import { call } from "@/lib/browser-api";
import { splitList } from "@/lib/submission";
import type { StepProps } from "./Wizard";
import { Messages } from "./Messages";

export function DetailsStep({ m, rules, reload, go }: StepProps) {
  const [error, setError] = useState("");
  const [saved, setSaved] = useState("");
  const [busy, setBusy] = useState(false);

  async function onSave(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    setBusy(true);
    setError("");
    const body = {
      title: String(f.get("title")).trim(),
      abstract: String(f.get("abstract")).trim(),
      keywords: splitList(String(f.get("keywords"))),
      subject: String(f.get("subject")) || null,
      article_type: String(f.get("article_type")) || null,
      jel: splitList(String(f.get("jel"))),
      funding: String(f.get("funding")).trim() || null,
      suggested_reviewers: String(f.get("suggested")).trim() || null,
      excluded_reviewers: String(f.get("excluded")).trim() || null,
      if_version: m.draft_version,
    };
    const r = await call("PATCH", `/manuscripts/${m.id}`, body);
    setBusy(false);
    if (r.ok) {
      setSaved("Saved.");
      await reload();
      return go(1);
    }
    if (r.status === 409 && r.problem.code === "version_conflict") {
      setError("This draft was changed in another window. It has been reloaded; please check your entries and save again.");
      return reload();
    }
    const detail = (r.problem.errors as { loc?: string[]; msg?: string }[] | undefined)?.map((x) => `${(x.loc ?? []).slice(-1)[0]}: ${x.msg}`).join("; ");
    setError(detail || (r.problem.detail as string) || "The details could not be saved.");
  }

  return (
    <form onSubmit={onSave} key={m.draft_version}>
      <Messages error={error} saved={saved} />
      <label htmlFor="title">Title</label>
      <input id="title" name="title" defaultValue={m.title} maxLength={300} required />
      <label htmlFor="abstract">Abstract <span className="muted">(at least {rules.abstract_min_chars} characters)</span></label>
      <textarea id="abstract" name="abstract" defaultValue={m.abstract} maxLength={5000} rows={8} required />
      <label htmlFor="keywords">Keywords <span className="muted">(separate with commas; at least {rules.keywords_min})</span></label>
      <input id="keywords" name="keywords" defaultValue={m.keywords.join(", ")} required />
      <label htmlFor="subject">Subject area</label>
      <select id="subject" name="subject" defaultValue={m.subject ?? ""} required>
        <option value="">Choose…</option>
        {rules.subjects.map((s) => <option key={s}>{s}</option>)}
      </select>
      <label htmlFor="article_type">Article type</label>
      <select id="article_type" name="article_type" defaultValue={m.article_type ?? ""} required>
        <option value="">Choose…</option>
        {rules.article_types.map((t) => <option key={t.key} value={t.key}>{t.name}{t.research ? "" : " (not research)"}</option>)}
      </select>
      <label htmlFor="jel">JEL classification codes <span className="muted">(optional, comma-separated)</span></label>
      <input id="jel" name="jel" defaultValue={m.jel.join(", ")} />
      <label htmlFor="funding">Funding statement <span className="muted">(optional)</span></label>
      <textarea id="funding" name="funding" defaultValue={m.funding ?? ""} maxLength={1000} rows={3} />
      <label htmlFor="suggested">Suggested reviewers <span className="muted">(optional; the editor decides)</span></label>
      <textarea id="suggested" name="suggested" rows={2} maxLength={2000} />
      <label htmlFor="excluded">Reviewers to exclude <span className="muted">(optional)</span></label>
      <textarea id="excluded" name="excluded" rows={2} maxLength={2000} />
      <p><button className="btn" disabled={busy}>Save and continue</button></p>
    </form>
  );
}
