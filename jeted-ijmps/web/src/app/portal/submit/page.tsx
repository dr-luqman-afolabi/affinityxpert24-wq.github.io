"use client";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { call, setCsrf } from "@/lib/browser-api";
import type { SessionState } from "@/api/types";

/** Creates an empty draft, then opens it in the wizard. */
export default function Submit() {
  const [error, setError] = useState("");
  const started = useRef(false);

  useEffect(() => {
    if (started.current) return; // React strict mode runs effects twice in development; one draft is enough
    started.current = true;
    (async () => {
      const me = await call<SessionState>("GET", "/me");
      if (!me.ok || me.data?.status !== "ok") return setError("Please sign in first.");
      setCsrf(me.data.csrf_token);
      const r = await call<{ id: string }>("POST", "/manuscripts", {});
      if (r.ok && r.data) window.location.replace(`/portal/submissions/${r.data.id}`);
      else setError(r.status === 403 ? "Only authors can start a submission." : (r.problem.detail as string) || "A draft could not be created.");
    })();
  }, []);

  return error ? <><p role="alert" className="notice error">{error}</p><p><Link href="/portal">← My portal</Link></p></> : <p>Creating your draft…</p>;
}
