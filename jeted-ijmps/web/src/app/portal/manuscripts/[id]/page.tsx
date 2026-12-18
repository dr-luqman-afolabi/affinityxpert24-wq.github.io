"use client";
import Link from "next/link";
import { use, useEffect, useState } from "react";
import { api, problem, setCsrf } from "@/lib/browser-api";
import type { SessionState, Tracker } from "@/api/types";

export default function ManuscriptTracker({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const [t, setT] = useState<Tracker | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    (async () => {
      const me = await api.GET("/me");
      if (me.response.ok) setCsrf((me.data as unknown as SessionState).csrf_token);
      const r = await api.GET("/manuscripts/{id}/tracker", { params: { path: { id } } });
      if (r.response.ok) setT(r.data as unknown as Tracker);
      else setError(r.response.status === 401 ? "Please sign in first." : r.response.status === 404 ? "No such manuscript." : problem(r.error));
    })();
  }, [id]);
  return (
    <>
      <p><Link href="/portal">← My portal</Link></p>
      {error ? <p role="alert" className="notice error">{error}</p> : null}
      {t ? (
        <>
          <h1>{t.tracking_no}</h1>
          <p className="muted">State: {t.state.replaceAll("_", " ").toLowerCase()} · round {t.round}</p>
          <ol className="steps" aria-label="Progress">
            {t.steps.map((s) => (
              <li key={s.label} className={s.status} aria-current={s.status === "current" ? "step" : undefined}>
                {s.label}{s.at ? <span className="muted"> — {new Date(s.at).toLocaleDateString("en-GB")}</span> : null}
              </li>
            ))}
          </ol>
          {t.next_action ? <p className="notice">Next: {t.next_action.label} ({t.next_action.owner}), due {new Date(t.next_action.due_at).toLocaleDateString("en-GB")}{t.next_action.overdue ? " — overdue" : ""}</p> : null}
        </>
      ) : null}
    </>
  );
}
