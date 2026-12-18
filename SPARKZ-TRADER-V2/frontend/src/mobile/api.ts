// The phone app's connection to the SPARKZ server (the same server as the dashboard, same password).
export type Dict = Record<string, any>;

const KEY = "sparkz-dashboard-key";
export class AuthError extends Error {}

export function getKey(): string {
  try { return localStorage.getItem(KEY) ?? ""; } catch { return ""; }
}
export function setKey(k: string): void {
  try { if (k) localStorage.setItem(KEY, k); else localStorage.removeItem(KEY); } catch { /* private mode */ }
}

/** Password -> login token (kept on this phone). Returns null, or why it failed (wrong password, locked ...). */
export async function login(password: string, website = ""): Promise<string | null> {
  if (!password.trim()) return "Enter the dashboard password.";
  const r = await fetch("/api/auth/login", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ password, website }), cache: "no-store" });
  let j: any = {};
  try { j = await r.json(); } catch { /* empty */ }
  if (!r.ok) return typeof j.detail === "string" ? j.detail : "login failed";
  setKey(j.token ?? "");
  return null;
}

async function call(path: string, init: RequestInit = {}): Promise<any> {
  const k = getKey();
  const headers: Record<string, string> = { ...(init.headers as Record<string, string> ?? {}) };
  if (k) headers["Authorization"] = `Bearer ${k}`;
  const r = await fetch(path, { ...init, headers, cache: "no-store" });
  if (r.status === 401) throw new AuthError("login required");
  const text = await r.text();
  if (!r.ok) {
    let msg = text;
    try { msg = JSON.parse(text).detail ?? text; } catch { /* plain text */ }
    throw new Error(typeof msg === "string" ? msg.slice(0, 300) : JSON.stringify(msg).slice(0, 300));
  }
  return text ? JSON.parse(text) : {};
}

export const get = (path: string) => call(path);
export const post = (path: string, body?: unknown) =>
  call(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body ?? {}) });

export function buzz(ms = 12): void {
  try { navigator.vibrate?.(ms); } catch { /* not supported */ }
}
