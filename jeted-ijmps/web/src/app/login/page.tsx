"use client";
import { useState } from "react";
import { api, problem, setCsrf, setSessionHint } from "@/lib/browser-api";
import type { SessionState } from "@/api/types";

export default function Login() {
  const [step, setStep] = useState<"password" | "mfa" | "enrol">("password");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function onPassword(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    setBusy(true);
    setError("");
    const { data, error: err, response } = await api.POST("/auth/login", {
      body: { email: String(f.get("email")), password: String(f.get("password")) } as never,
    });
    setBusy(false);
    if (!response.ok || !data) return setError(problem(err));
    const st = data as unknown as SessionState;
    setCsrf(st.csrf_token);
    if (st.status === "ok") return finish();
    setStep(st.status === "mfa_required" ? "mfa" : "enrol");
  }

  async function onCode(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    const raw = String(f.get("code")).trim();
    setBusy(true);
    setError("");
    const body = /^\d{6}$/.test(raw) ? { code: raw } : { recovery_code: raw };
    const { error: err, response } = await api.POST("/auth/mfa/verify", { body: body as never });
    setBusy(false);
    if (!response.ok) return setError(problem(err));
    finish();
  }

  function finish() {
    setSessionHint();
    window.location.assign("/portal"); // a full load so the header re-reads the session
  }

  return (
    <>
      <h1>Sign in</h1>
      {error ? <p role="alert" className="notice error">{error}</p> : null}
      {step === "password" ? (
        <form onSubmit={onPassword}>
          <label htmlFor="email">Email address</label>
          <input id="email" name="email" type="email" autoComplete="username" required />
          <label htmlFor="password">Password</label>
          <input id="password" name="password" type="password" autoComplete="current-password" required />
          <p><button className="btn" disabled={busy}>Sign in</button></p>
          <p className="muted">New accounts, email verification and password reset are not in this new interface yet; use the current site for those.</p>
        </form>
      ) : null}
      {step === "mfa" ? (
        <form onSubmit={onCode}>
          <p>Enter the 6-digit code from your authenticator app, or one of your recovery codes.</p>
          <label htmlFor="code">Code</label>
          <input id="code" name="code" inputMode="numeric" autoComplete="one-time-code" required />
          <p><button className="btn" disabled={busy}>Verify</button></p>
        </form>
      ) : null}
      {step === "enrol" ? (
        <p className="notice">Your role requires two-step verification, which must be set up first. Setting it up is not in this new interface yet.</p>
      ) : null}
    </>
  );
}
