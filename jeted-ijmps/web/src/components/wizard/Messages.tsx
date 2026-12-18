export function Messages({ error, saved }: { error: string; saved: string }) {
  return (
    <>
      <div aria-live="polite">{saved ? <p className="notice">{saved}</p> : null}</div>
      {error ? <p role="alert" className="notice error">{error}</p> : null}
    </>
  );
}
