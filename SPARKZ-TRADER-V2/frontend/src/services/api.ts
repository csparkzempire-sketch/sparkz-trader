// API client and the live connection (WebSocket with a polling fallback).
import { Dict } from "../types/api";

export type { Dict };

/** Where the SPARKZ server is: "" = the same address as this page (running locally, or one hosted service);
 * set VITE_API_BASE (e.g. https://sparkz.onrender.com) when the dashboard is hosted apart from the server. */
export const API_BASE: string = ((import.meta as any).env?.VITE_API_BASE ?? "").replace(/\/$/, "");

const KEY = "sparkz-dashboard-key";            // now holds a login token (older versions: the password)
export function dashboardKey(): string {
  try { return localStorage.getItem(KEY) ?? ""; } catch { return ""; }
}

/** Sends the password (and the hidden spam-trap field) to POST /api/auth/login; keeps the token on this device.
 * Returns null when logged in, otherwise the reason to show. */
export async function submitLogin(password: string, website = ""): Promise<string | null> {
  if (!password.trim()) return "Enter the dashboard password.";
  let r: Response;
  try {
    r = await fetch(API_BASE + "/api/auth/login", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ password, website }) });
  } catch {
    return "No connection to the SPARKZ server.";
  }
  if (!r.ok) {
    let msg = "Wrong password.";
    try { const d = (await r.json()).detail; if (typeof d === "string") msg = d; } catch { /* plain */ }
    return msg;
  }
  const { token } = await r.json();
  try { localStorage.setItem(KEY, token); } catch { /* private mode */ }
  return null;
}

/** The dashboard registers its login dialog here (components/LoginDialog.tsx); it resolves true once logged in. */
type LoginAsker = () => Promise<boolean>;
let asker: LoginAsker | null = null;
let pending: Promise<boolean> | null = null;
export function setLoginAsker(f: LoginAsker | null) { asker = f; }

/** One login at a time, however many requests got a 401 together. */
function login(): Promise<boolean> {
  if (pending) return pending;
  const ask: LoginAsker = asker ?? (async () => {
    const pw = window.prompt("SPARKZ dashboard password:");
    if (!pw) return false;
    const why = await submitLogin(pw);
    if (why) window.alert(`Login failed: ${why}`);
    return !why;
  });
  pending = ask().finally(() => { pending = null; });
  return pending;
}

/** A server protected by a dashboard password answers 401: log in once, keep the token on this device. */
async function call(path: string, init: RequestInit = {}, retry = true): Promise<Response> {
  const k = dashboardKey();
  const headers: Record<string, string> = { ...(init.headers as Record<string, string> ?? {}) };
  if (k) { headers["Authorization"] = `Bearer ${k}`; headers["X-Dashboard-Key"] = k; }
  const r = await fetch(API_BASE + path, { ...init, headers });
  if (r.status === 401 && retry && !path.startsWith("/api/bridge") && await login()) return call(path, init, false);
  return r;
}

export async function get<T = any>(path: string): Promise<T> {
  const r = await call(path);
  if (!r.ok) throw new Error(`${r.status} ${(await r.text()).slice(0, 200)}`);
  return r.json();
}

export async function post<T = any>(path: string, body?: unknown): Promise<T> {
  const r = await call(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body ?? {}) });
  const text = await r.text();
  if (!r.ok) {
    let msg = text;
    try { msg = JSON.parse(text).detail ?? text; } catch { /* plain text */ }
    throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
  }
  return text ? JSON.parse(text) : ({} as T);
}

/** Starts a research job and polls it until it finishes. */
export async function runJob(kind: string, body: Dict, onTick?: (s: string) => void): Promise<Dict> {
  const { job } = await post<{ job: string }>(`/api/backtest/${kind}`, body);
  const t0 = Date.now();
  for (;;) {
    await new Promise((r) => setTimeout(r, 1000));
    const j = await get(`/api/backtest/jobs/${job}`);
    onTick?.(`${Math.round((Date.now() - t0) / 1000)} s`);
    if (j.status === "done") return j.result;
    if (j.status === "error") throw new Error(j.error);
  }
}
