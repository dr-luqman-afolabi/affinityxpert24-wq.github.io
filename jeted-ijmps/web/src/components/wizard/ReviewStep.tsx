"use client";
import Link from "next/link";
import { useState } from "react";
import { call } from "@/lib/browser-api";
import { STEPS, STEP_OF_FIELD, localProblems } from "@/lib/submission";
import type { FieldProblem, SubmitResult } from "@/api/types";
import type { StepProps } from "./Wizard";

export function ReviewStep({ m, rules, reload, go }: StepProps) {
  const [serverProblems, setServerProblems] = useState<FieldProblem[]>([]);
  const [error, setError] = useState("");
  const [done, setDone] = useState<SubmitResult | null>(null);
  const [busy, setBusy] = useState(false);
  const local = localProblems(m, rules);

  async function onSubmit() {
    setBusy(true);
    setError("");
    setServerProblems([]);
    const r = await call<SubmitResult>("POST", `/manuscripts/${m.id}/submit`);
    setBusy(false);
    if (r.ok && r.data) return setDone(r.data);
    if (r.problem.code === "incomplete_submission") setServerProblems((r.problem.problems as FieldProblem[]) ?? []);
    else if (r.problem.code === "scan_pending") setError("A file is still being scanned. Wait a moment and try again.");
    else setError((r.problem.detail as string) || "The submission could not be sent.");
    await reload();
  }

  if (done)
    return (
      <div>
        <p role="status" className="notice">Submitted. Your tracking number is <strong data-testid="tracking">{done.tracking_no}</strong>.</p>
        <p>Technical check: {done.technical_check ?? "completed"}{done.hold?.length ? ` — held for: ${done.hold.join("; ")}` : ""}.</p>
        <p><Link className="btn" href={`/portal/manuscripts/${done.id}`}>Follow its progress</Link></p>
      </div>
    );

  const shown = serverProblems.length ? serverProblems : local;
  return (
    <div>
      <h2>Check before you submit</h2>
      {shown.length === 0 ? <p role="status" className="notice">Everything required is in place.</p> : (
        <ul>
          {shown.map((p, i) => (
            <li key={i}>
              {p.message} <button className="linklike" onClick={() => go(STEP_OF_FIELD(p.field))}>Go to {STEPS[STEP_OF_FIELD(p.field)]}</button>
            </li>
          ))}
        </ul>
      )}
      {error ? <p role="alert" className="notice error">{error}</p> : null}
      <dl>
        <dt>Title</dt><dd>{m.title || "—"}</dd>
        <dt>Authors</dt><dd>{m.authors?.map((a) => a.name).join(", ") || "—"}</dd>
        <dt>Keywords</dt><dd>{m.keywords.join(", ") || "—"}</dd>
        <dt>Files</dt><dd>{m.files.length}</dd>
      </dl>
      <p className="muted">Once submitted the manuscript goes to the automatic technical check and can no longer be edited here.</p>
      <p>
        <button className="btn secondary" onClick={() => go(3)}>Back</button>{" "}
        <button className="btn" onClick={onSubmit} disabled={busy}>{busy ? "Submitting…" : "Submit manuscript"}</button>
      </p>
    </div>
  );
}
