import { FormEvent, useEffect, useRef, useState } from "react";
import { setLoginAsker, submitLogin } from "../services/api";

/** The dashboard's login form. It opens when the server asks for the password (a 401) and closes once logged in.
 * Validation: the password is required; the server's answer (wrong password, locked for N minutes) is shown below.
 * Spam protection: a hidden "website" field that people never see; the server refuses a login that fills it, and the
 * server also locks an address after 5 wrong passwords in 15 minutes. */
export default function LoginDialog() {
  const [open, setOpen] = useState(false);
  const [pw, setPw] = useState("");
  const [trap, setTrap] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const resolver = useRef<((ok: boolean) => void) | null>(null);
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    setLoginAsker(() => new Promise<boolean>((resolve) => {
      resolver.current = resolve;
      setErr(null); setPw(""); setTrap(""); setOpen(true);
    }));
    return () => setLoginAsker(null);
  }, []);
  useEffect(() => { if (open) input.current?.focus(); }, [open]);

  const finish = (ok: boolean) => { setOpen(false); resolver.current?.(ok); resolver.current = null; };
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!pw.trim()) { setErr("Enter the dashboard password."); input.current?.focus(); return; }
    setBusy(true);
    const why = await submitLogin(pw, trap);
    setBusy(false);
    if (why) { setErr(why); setPw(""); input.current?.focus(); return; }
    finish(true);
  };
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 grid place-items-center bg-black/70 p-4" role="dialog" aria-modal="true" aria-labelledby="login-title"
      onKeyDown={(e) => { if (e.key === "Escape") finish(false); }}>
      <form onSubmit={submit} noValidate className="w-full max-w-sm bg-base-panel border border-base-border p-6 shadow-2xl">
        <h2 id="login-title" className="text-2xl mb-1">Log in to SPARKZ</h2>
        <p className="text-sm text-base-muted mb-5">Enter your SPARKZ dashboard password.</p>
        <label htmlFor="login-password" className="block text-sm font-semibold mb-1">Password</label>
        <input id="login-password" ref={input} type="password" autoComplete="current-password" required maxLength={200}
          value={pw} onChange={(e) => { setPw(e.target.value); if (err) setErr(null); }}
          aria-invalid={!!err} aria-describedby={err ? "login-error" : undefined}
          className="w-full bg-base-bg border border-base-border px-3 py-2.5 text-base" />
        {/* spam trap: hidden from people and screen readers; only bots fill it in */}
        <div aria-hidden="true" style={{ position: "absolute", left: "-10000px", width: 1, height: 1, overflow: "hidden" }}>
          <label htmlFor="login-website">Website</label>
          <input id="login-website" type="text" tabIndex={-1} autoComplete="off" value={trap} onChange={(e) => setTrap(e.target.value)} />
        </div>
        <p id="login-error" role="alert" className="min-h-[1.5rem] mt-2 text-sm text-accent-down">{err ?? ""}</p>
        <div className="mt-3 flex items-center gap-3">
          <button type="submit" disabled={busy} className="flex-1 px-5 py-2.5 bg-accent-brand text-white font-bold tracking-wide disabled:opacity-60">
            {busy ? "Checking…" : "Log in"}
          </button>
          <button type="button" onClick={() => finish(false)} className="px-4 py-2.5 border border-base-border text-sm">Cancel</button>
        </div>
        <p className="mt-4 text-xs text-base-muted">5 wrong passwords lock this device for 15 minutes. <a href="/privacy" className="underline">Privacy</a></p>
      </form>
    </div>
  );
}
