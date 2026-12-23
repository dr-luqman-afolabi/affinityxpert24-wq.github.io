"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, clearSessionHint, problem, setCsrf } from "@/lib/browser-api";
import type { ManuscriptItem, SessionState } from "@/api/types";

export default function Portal() {
  const [me, setMe] = useState<SessionState | null | undefined>(undefined);
  const [items, setItems] = useState<ManuscriptItem[] | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    (async () => {
      const r = await api.GET("/me");
      const st = r.response.ok ? (r.data as unknown as SessionState) : null;
      if (!st || st.status !== "ok") return setMe(null);
      setCsrf(st.csrf_token);
      setMe(st);
      const list = await api.GET("/manuscripts", { params: { query: { limit: 50 } } });
      if (list.response.ok) setItems(((list.data as unknown as { items: ManuscriptItem[] }).items) ?? []);
      else if (list.response.status === 403) setItems([]); // a role with no manuscript list (e.g. reviewer) simply has none here
      else setError(problem(list.error));
    })();
  }, []);

  async function logout() {
    await api.POST("/auth/logout");
    clearSessionHint();
    window.location.assign("/");
  }

  if (me === undefined) return <p>Loading…</p>;
  if (me === null) return <p className="notice">Please <Link href="/login">sign in</Link> to open your portal.</p>;
  return (
    <>
      <h1>My portal</h1>
      <p className="muted">Signed in as {me.user?.name} · roles: {me.user?.roles.join(", ")}</p>
      {error ? <p role="alert" className="notice error">{error}</p> : null}
      <h2>Manuscripts</h2>
      {me.user?.roles.includes("author") ? <p><Link className="btn" href="/portal/submit">Start a new submission</Link></p> : null}
      {items === null ? <p>Loading…</p> : items.length === 0 ? <p className="muted">Nothing to show yet.</p> : items.map((m) => (
        <div className="card" key={m.id}>
          {m.state === "DRAFT" ? (
            <Link href={`/portal/submissions/${m.id}`}><strong>Draft</strong>{m.title ? ` — ${m.title}` : " — untitled"} (continue editing)</Link>
          ) : (
            <Link href={`/portal/manuscripts/${m.id}`}><strong>{m.tracking_no}</strong>{m.title ? ` — ${m.title}` : ""}</Link>
          )}
          <div className="muted">State: {m.state.replaceAll("_", " ").toLowerCase()} · round {m.round}</div>
        </div>
      ))}
      <p className="notice">Reviewing and editorial actions are not in this new interface yet; they are still done in the current site.</p>
      <p><button className="btn secondary" onClick={logout}>Sign out</button></p>
    </>
  );
}
