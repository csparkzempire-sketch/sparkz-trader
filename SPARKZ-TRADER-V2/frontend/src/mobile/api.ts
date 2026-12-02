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

async function call(path: string, init: RequestInit = {}): Promise<any> {
  const headers = { ...(init.headers as Record<string, string> ?? {}), "X-Dashboard-Key": getKey() };
  const r = await fetch(path, { ...init, headers, cache: "no-store" });
  if (r.status === 401) throw new AuthError("password required");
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
