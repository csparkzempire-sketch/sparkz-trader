import React from "react";

export const isNum = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);
export function money(v: unknown, d = 2): string {
  return isNum(v) ? v.toLocaleString(undefined, { minimumFractionDigits: d, maximumFractionDigits: d }) : "—";
}
export function signed(v: unknown, d = 2): string {
  return isNum(v) ? `${v > 0 ? "+" : ""}${money(v, d)}` : "—";
}
export const tone = (v: unknown) => (isNum(v) && v !== 0 ? (v > 0 ? "up" : "down") : "");
export function px(v: unknown): string {
  if (!isNum(v)) return "—";
  const d = Math.abs(v) >= 1000 ? 2 : Math.abs(v) >= 10 ? 3 : 5;
  return v.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: d });
}
export function clock(iso?: string | null): string {
  if (!iso) return "";
  const t = new Date(iso);
  return isNaN(t.getTime()) ? "" : t.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}
export function day(iso?: string | null): string {
  if (!iso) return "—";
  const t = new Date(iso);
  return isNaN(t.getTime()) ? "—" : t.toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

const P = { fill: "none", stroke: "currentColor", strokeWidth: 1.8, strokeLinecap: "round" as const, strokeLinejoin: "round" as const };
export const Icon = {
  home: <svg viewBox="0 0 24 24" {...P}><path d="M3 11l9-7 9 7" /><path d="M5 10v10h14V10" /><path d="M10 20v-6h4v6" /></svg>,
  bot: <svg viewBox="0 0 24 24" {...P}><rect x="4" y="7" width="16" height="12" rx="3" /><path d="M12 3v4M9 13h.01M15 13h.01M9 16h6" /></svg>,
  trade: <svg viewBox="0 0 24 24" {...P}><path d="M4 19V5M4 19h16" /><path d="M7 15l4-4 3 3 5-6" /></svg>,
  history: <svg viewBox="0 0 24 24" {...P}><path d="M3 12a9 9 0 1 0 3-6.7L3 8" /><path d="M3 3v5h5M12 7v5l3 2" /></svg>,
  stats: <svg viewBox="0 0 24 24" {...P}><path d="M5 20V10M12 20V4M19 20v-7" /></svg>,
  gear: <svg viewBox="0 0 24 24" {...P}><circle cx="12" cy="12" r="3" /><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z" /></svg>,
  play: <svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor"><path d="M8 5v14l11-7z" /></svg>,
  pause: <svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor"><path d="M7 5h4v14H7zM13 5h4v14h-4z" /></svg>,
  stop: <svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor"><rect x="6" y="6" width="12" height="12" rx="2" /></svg>,
  alert: <svg viewBox="0 0 24 24" width="18" height="18" {...P}><path d="M12 3l10 18H2z" /><path d="M12 10v5M12 18h.01" /></svg>,
  bolt: <svg viewBox="0 0 24 24" width="56" height="56"><defs><linearGradient id="gg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stopColor="#fae896" /><stop offset=".45" stopColor="#d6af37" /><stop offset="1" stopColor="#8a681a" /></linearGradient></defs><path d="M13.2 2.5L6.6 12.6h4.6l-1.6 8.9 7.8-11.2h-4.9z" fill="url(#gg)" /></svg>,
};

export function Sheet({ onClose, children }: { onClose: () => void; children: React.ReactNode }) {
  return (
    <div className="scrim" onClick={onClose}>
      <div className="sheet" role="dialog" aria-modal="true" onClick={(e) => e.stopPropagation()}>
        <div className="grab" />
        {children}
      </div>
    </div>
  );
}

export function Stat({ l, v, cls = "" }: { l: string; v: React.ReactNode; cls?: string }) {
  return <div className="stat"><div className="l">{l}</div><div className={`v num ${cls}`}>{v}</div></div>;
}

export function Row({ k, v, cls = "" }: { k: string; v: React.ReactNode; cls?: string }) {
  return <div className="row"><span className="k">{k}</span><span className={`v num ${cls}`}>{v}</span></div>;
}

/** Equity curve as a light SVG area chart (gold). */
export function Curve({ points, height = 150 }: { points: { equity: number }[]; height?: number }) {
  if (points.length < 2) return <div className="empty">The curve appears after two closed trades.</div>;
  const w = 340, h = height, pad = 6;
  const ys = points.map((p) => p.equity);
  const lo = Math.min(...ys), hi = Math.max(...ys), span = hi - lo || 1;
  const xy = points.map((p, i) => [pad + (i * (w - 2 * pad)) / (points.length - 1), pad + (h - 2 * pad) * (1 - (p.equity - lo) / span)]);
  const line = xy.map(([x, y], i) => `${i ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
  const area = `${line} L${xy[xy.length - 1][0].toFixed(1)},${h - pad} L${pad},${h - pad} Z`;
  return (
    <svg viewBox={`0 0 ${w} ${h}`} width="100%" height={h} role="img" aria-label="Equity curve">
      <defs><linearGradient id="cv" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor="#d6af37" stopOpacity=".35" /><stop offset="1" stopColor="#d6af37" stopOpacity="0" /></linearGradient></defs>
      <path d={area} fill="url(#cv)" />
      <path d={line} fill="none" stroke="#f6dc84" strokeWidth="2" />
    </svg>
  );
}
