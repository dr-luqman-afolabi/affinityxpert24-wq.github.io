"use client";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { call, setCsrf } from "@/lib/browser-api";
import { STEPS } from "@/lib/submission";
import type { ManuscriptDetail, Meta, SessionState, SubmissionRules } from "@/api/types";
import { DetailsStep } from "./DetailsStep";
import { AuthorsStep } from "./AuthorsStep";
import { FilesStep } from "./FilesStep";
import { DeclarationsStep } from "./DeclarationsStep";
import { ReviewStep } from "./ReviewStep";

export type StepProps = {
  m: ManuscriptDetail;
  rules: SubmissionRules;
  me: SessionState;
  reload: () => Promise<void>;
  go: (step: number) => void;
};

export function Wizard({ id }: { id: string }) {
  const [me, setMe] = useState<SessionState | null | undefined>(undefined);
  const [rules, setRules] = useState<SubmissionRules | null>(null);
  const [m, setM] = useState<ManuscriptDetail | null>(null);
  const [step, setStep] = useState(0);
  const [error, setError] = useState("");

  const reload = useCallback(async () => {
    const r = await call<ManuscriptDetail>("GET", `/manuscripts/${id}`);
    if (r.ok && r.data) setM(r.data);
    else setError(r.status === 404 ? "No such submission." : (r.problem.detail as string) ?? "The submission could not be loaded.");
  }, [id]);

  useEffect(() => {
    (async () => {
      const who = await call<SessionState>("GET", "/me");
      if (!who.ok || !who.data || who.data.status !== "ok") return setMe(null);
      setCsrf(who.data.csrf_token);
      setMe(who.data);
      const meta = await call<Meta>("GET", "/meta");
      if (meta.ok && meta.data) setRules(meta.data.submission);
      else setError("The submission rules could not be loaded.");
      await reload();
    })();
  }, [reload]);

  const go = (s: number) => {
    setStep(s);
    window.scrollTo({ top: 0 });
  };

  if (me === undefined) return <p>Loading…</p>;
  if (me === null) return <p className="notice">Please <Link href="/login">sign in</Link> to continue your submission.</p>;
  if (error && !m) return <><p role="alert" className="notice error">{error}</p><p><Link href="/portal">← My portal</Link></p></>;
  if (!m || !rules) return <p>Loading…</p>;
  if (m.state !== "DRAFT")
    return (
      <>
        <p className="notice">This manuscript has been submitted and can no longer be edited here.</p>
        <p><Link className="btn" href={`/portal/manuscripts/${m.id}`}>Follow its progress</Link></p>
      </>
    );

  const props: StepProps = { m, rules, me, reload, go };
  return (
    <>
      <p><Link href="/portal">← My portal</Link></p>
      <h1>New submission</h1>
      <nav aria-label="Submission steps">
        <ol className="steps wizard">
          {STEPS.map((label, i) => (
            <li key={label} className={i === step ? "current" : i < step ? "done" : ""}>
              <button className="linklike" onClick={() => go(i)} aria-current={i === step ? "step" : undefined}>{i + 1}. {label}</button>
            </li>
          ))}
        </ol>
      </nav>
      {step === 0 ? <DetailsStep {...props} /> : null}
      {step === 1 ? <AuthorsStep {...props} /> : null}
      {step === 2 ? <FilesStep {...props} /> : null}
      {step === 3 ? <DeclarationsStep {...props} /> : null}
      {step === 4 ? <ReviewStep {...props} /> : null}
    </>
  );
}
