"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, clearSessionHint, hasSessionHint, setCsrf } from "@/lib/browser-api";
import type { SessionState } from "@/api/types";

export function SessionNav() {
  const [s, setS] = useState<SessionState | null | undefined>(undefined);
  useEffect(() => {
    // Only ask the API who we are if this browser signed in (a plain hint, not a credential): anonymous readers of public
    // pages should not cause a 401 on every page view.
    if (!hasSessionHint()) return setS(null);
    api.GET("/me").then(({ data, response }) => {
      if (response.ok && data) {
        const st = data as unknown as SessionState;
        setCsrf(st.csrf_token);
        setS(st);
      } else {
        clearSessionHint();
        setS(null);
      }
    });
  }, []);
  if (s === undefined) return null;
  if (!s || s.status !== "ok") return <Link href="/login">Sign in</Link>;
  return (
    <>
      <Link href="/portal">My portal</Link>
      <span className="muted" style={{ color: "#fff" }}>{s.user?.name}</span>
    </>
  );
}
