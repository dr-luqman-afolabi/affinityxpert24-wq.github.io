"use client";
import { useState } from "react";
import { upload } from "@/lib/browser-api";
import { extOf, fmtSize } from "@/lib/submission";
import type { StepProps } from "./Wizard";
import { Messages } from "./Messages";

const LABEL: Record<string, string> = {
  manuscript: "Manuscript (anonymous, for review)",
  titlepage: "Title page (with author details)",
  cover: "Cover letter",
  dataset: "Dataset",
  supplementary: "Supplementary material",
  response: "Response to reviewers",
};

export function FilesStep({ m, rules, reload, go }: StepProps) {
  const [kind, setKind] = useState("manuscript");
  const [error, setError] = useState("");
  const [saved, setSaved] = useState("");
  const [busy, setBusy] = useState(false);

  async function onUpload(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const file = (form.elements.namedItem("file") as HTMLInputElement).files?.[0];
    setError("");
    setSaved("");
    if (!file) return setError("Choose a file first.");
    if (!rules.allowed_ext.includes(extOf(file.name))) return setError(`.${extOf(file.name) || "?"} files are not accepted. Allowed: ${rules.allowed_ext.join(", ")}.`);
    if (file.size > rules.max_file_mb * 1048576) return setError(`That file is larger than ${rules.max_file_mb} MB.`);
    setBusy(true);
    const r = await upload<{ scan?: string }>(m.id, kind, file);
    setBusy(false);
    if (!r.ok) {
      const msg =
        r.problem.code === "file_infected" ? "The security scan found a problem with that file, so it was rejected."
        : r.problem.code === "too_large" ? `That file is larger than ${rules.max_file_mb} MB.`
        : (r.problem.detail as string) || "The file could not be uploaded.";
      return setError(msg);
    }
    setSaved(`${file.name} uploaded (security scan: ${r.data?.scan ?? "pending"}).`);
    form.reset();
    await reload();
  }

  return (
    <div>
      <Messages error={error} saved={saved} />
      <p className="muted">Allowed types: {rules.allowed_ext.join(", ")}; up to {rules.max_file_mb} MB each. The manuscript file must not contain author names. Files cannot be deleted; uploading again adds a new version.</p>
      <form onSubmit={onUpload}>
        <label htmlFor="kind">File type</label>
        <select id="kind" value={kind} onChange={(e) => setKind(e.target.value)}>
          {rules.file_kinds.map((k) => <option key={k} value={k}>{LABEL[k] ?? k}</option>)}
        </select>
        <label htmlFor="file">File</label>
        <input id="file" name="file" type="file" accept={rules.allowed_ext.map((x) => `.${x}`).join(",")} />
        <p><button className="btn" disabled={busy}>{busy ? "Uploading…" : "Upload"}</button></p>
      </form>
      <h2>Uploaded files</h2>
      {m.files.length === 0 ? <p className="muted">No files yet.</p> : (
        <ul>
          {m.files.map((f) => (
            <li key={f.id}>
              {LABEL[f.kind] ?? f.kind} — <a href={`/api/v1/manuscripts/${m.id}/files/${f.id}/download`}>{f.name}</a> (v{f.version}, {fmtSize(f.size_bytes)}, scan: {f.scan})
            </li>
          ))}
        </ul>
      )}
      <p>
        <button className="btn secondary" onClick={() => go(1)}>Back</button>{" "}
        <button className="btn" onClick={() => go(3)}>Continue</button>
      </p>
    </div>
  );
}
