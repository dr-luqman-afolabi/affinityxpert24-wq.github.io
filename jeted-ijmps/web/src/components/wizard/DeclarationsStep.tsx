"use client";
import { useState } from "react";
import { call } from "@/lib/browser-api";
import type { StepProps } from "./Wizard";
import { Messages } from "./Messages";

export function DeclarationsStep({ m, rules, reload, go }: StepProps) {
  const [acc, setAcc] = useState<Record<string, boolean>>(() => Object.fromEntries(rules.declarations.map((d) => [d.key, !!m.declarations[d.key]])));
  const [error, setError] = useState("");
  const [saved, setSaved] = useState("");
  const [busy, setBusy] = useState(false);

  async function onSave(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    const r = await call("PUT", `/manuscripts/${m.id}/declarations`, { accepted: acc });
    setBusy(false);
    if (!r.ok) return setError((r.problem.detail as string) || "The declarations could not be saved.");
    setSaved("Saved.");
    await reload();
    go(4);
  }

  return (
    <form onSubmit={onSave}>
      <Messages error={error} saved={saved} />
      <p className="muted">Each statement must be accepted before you can submit.</p>
      {rules.declarations.map((d) => (
        <label key={d.key} className="card" style={{ display: "block" }}>
          <input type="checkbox" name={`decl-${d.key}`} checked={!!acc[d.key]} onChange={(e) => setAcc((a) => ({ ...a, [d.key]: e.target.checked }))} /> {d.text}
        </label>
      ))}
      <p>
        <button type="button" className="btn secondary" onClick={() => go(2)}>Back</button>{" "}
        <button className="btn" disabled={busy}>Save and continue</button>
      </p>
    </form>
  );
}
