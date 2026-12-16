import { useCallback, useEffect, useState } from "react";
import { ErrorBox, KeyValues, Loading, Page, PageHeader, Panel, Table } from "../components/ui";
import { Dict, get } from "../services/api";

/** ANALYSIS DESK — every watched market analysed for manual trading. SPARKZ never places these trades. */
const n = (v: unknown, d = 2) => (typeof v === "number" && Number.isFinite(v) ? v.toFixed(d) : "—");
const DIR_CLS = (d: unknown) => (String(d).includes("BULL") ? "text-accent-up" : String(d).includes("BEAR") ? "text-accent-down" : String(d) === "MIXED" ? "text-accent-warn" : "text-base-muted");
const GRADE_CLS: Record<string, string> = { PROVEN: "bg-accent-up/20 text-accent-up", PROMISING: "bg-accent-warn/20 text-accent-warn" };
const lagos = (iso: unknown) => { if (!iso) return "—"; try { return new Date(String(iso)).toLocaleString("en-GB", { timeZone: "Africa/Lagos", day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }); } catch { return String(iso); } };

function SetupChart({ chart, drawings }: { chart: Dict; drawings: Dict[] }) {
  const cs: Dict[] = chart?.candles ?? [];
  if (!cs.length) return <p className="text-sm text-base-muted">No candles for this market yet.</p>;
  const W = 900, H = 340, pad = 8, right = 150;
  const hl = drawings.filter((d) => d.type === "hline" && typeof d.price === "number");
  const tr = drawings.filter((d) => d.type === "trend");
  const ys = cs.flatMap((k) => [k.h, k.l]);
  const near = hl.map((d) => d.price).filter((p: number) => p > Math.min(...ys) * 0.97 && p < Math.max(...ys) * 1.03);
  const lo = Math.min(...ys, ...near), hi = Math.max(...ys, ...near);
  const plotW = W - right;
  const x = (i: number) => pad + (i + 0.5) * ((plotW - 2 * pad) / cs.length);
  const y = (p: number) => pad + (hi - p) / (hi - lo || 1) * (H - 2 * pad);
  const t0 = new Date(cs[0].t).getTime(), t1 = new Date(cs[cs.length - 1].t).getTime();
  const xt = (iso: string) => { const t = new Date(iso).getTime(); return pad + ((t - t0) / Math.max(1, t1 - t0)) * (plotW - 2 * pad); };
  const bw = Math.max(1, (plotW - 2 * pad) / cs.length * 0.6);
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="w-full h-auto" role="img" aria-label="Setup chart">
      {cs.map((k, i) => { const col = k.c >= k.o ? "#3fb27f" : "#e5484d"; return (<g key={i}>
        <line x1={x(i)} x2={x(i)} y1={y(k.h)} y2={y(k.l)} stroke={col} />
        <rect x={x(i) - bw / 2} y={y(Math.max(k.o, k.c))} width={bw} height={Math.max(1, Math.abs(y(k.o) - y(k.c)))} fill={col} /></g>); })}
      {hl.filter((d) => d.price >= lo && d.price <= hi).map((d, j) => (<g key={`h${j}`}>
        <line x1={pad} x2={plotW} y1={y(d.price)} y2={y(d.price)} stroke={d.color} strokeWidth={d.name?.includes("entry") || d.name?.includes("sl") || d.name?.includes("tp") ? 2 : 1} strokeDasharray={d.style === "dash" ? "6 4" : d.style === "dot" ? "2 4" : undefined} />
        <text x={plotW + 4} y={y(d.price) + 4} fontSize="11" fill={d.color}>{d.label}</text></g>))}
      {tr.map((d, j) => <line key={`t${j}`} x1={xt(d.t1)} x2={xt(d.t2)} y1={y(d.p1)} y2={y(d.p2)} stroke={d.color} strokeWidth={2} />)}
    </svg>
  );
}

export default function DeskPage() {
  const [list, setList] = useState<Dict | null>(null);
  const [sel, setSel] = useState<string | null>(null);
  const [d, setD] = useState<Dict | null>(null);
  const [tf, setTf] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const loadList = useCallback(() => {
    get("/api/desk").then((x) => { setList(x); setErr(null); if (!sel && x.markets?.length) setSel(x.markets[0].symbol); }).catch((e) => setErr((e as Error).message));
  }, [sel]);
  useEffect(() => { loadList(); const i = setInterval(loadList, 60000); return () => clearInterval(i); }, [loadList]);
  useEffect(() => {
    if (!sel) return;
    setD(null);
    get(`/api/desk/${encodeURIComponent(sel)}${tf ? `?tf=${tf}` : ""}`).then(setD).catch((e) => setErr((e as Error).message));
  }, [sel, tf]);
  return (
    <Page>
      <PageHeader title="Analysis desk" subtitle="Every market you watch, analysed for manual trading: direction, key levels and trade ideas from PROVEN and PROMISING strategies only. SPARKZ never places these trades — you do, in MT5." />
      <ErrorBox error={err} />
      {!list && !err && <Loading what="Analysing your markets" />}
      {list && (<>
        <Panel title="Markets" right={<span className="text-xs text-base-muted">updated {lagos(list.last_sweep)} Lagos · every {Math.round((list.every_seconds ?? 120) / 60)} min</span>}>
          <Table head={["Market", "Price", "Direction", "Status", "Best idea", "Entry / stop / TP1", "R:R"]} empty="No market yet: the MT5 bridge must watch markets (SETUP_SPARKZ.bat)."
            rows={(list.markets ?? []).map((m: Dict) => [
              <button className={`underline-offset-2 ${sel === m.symbol ? "font-semibold underline" : "hover:underline"}`} onClick={() => { setTf(null); setSel(m.symbol); }}>{m.symbol}</button>,
              n(m.price, 3), <span className={DIR_CLS(m.direction)}>{m.direction ?? "—"}</span>, m.status?.replace(/_/g, " "),
              m.best ? <span><span className={`px-1.5 py-0.5 text-[10px] rounded ${GRADE_CLS[m.best.grade] ?? ""}`}>{m.best.grade}</span> {m.best.side ?? "watch"} · {m.best.strategy}</span> : <span className="text-base-muted text-xs">{m.summary}</span>,
              m.best?.entry != null ? `${n(m.best.entry, 3)} / ${n(m.best.stop, 3)} / ${n(m.best.tp1, 3)}` : "—", m.best?.rr ?? "—"])} />
          {Object.keys(list.errors ?? {}).length > 0 && <p className="text-xs text-accent-warn mt-2">Not analysed: {Object.entries(list.errors).map(([k, v]) => `${k} (${v})`).join("; ")}</p>}
        </Panel>

        {sel && !d && <Loading what={`Analysing ${sel}`} />}
        {d && (<>
          <div className="grid gap-4 lg:grid-cols-3">
            <Panel title={`${d.symbol} — direction`}>
              <div className={`text-3xl font-bold ${DIR_CLS(d.direction)}`}>{d.direction ?? "—"}</div>
              <KeyValues items={[...Object.entries(d.views ?? {}).map(([k, v]) => [k, <span className={DIR_CLS(v)}>{String(v).replace(/_/g, " ")}</span>] as [string, any]),
                ["Regime", (d.regime?.labels ?? []).join(", ").replace(/_/g, " ") || "—"], ["Volatility", String(d.regime?.volatility ?? "—").replace(/_/g, " ")],
                ["Bid / ask", `${n(d.bid, 3)} / ${n(d.ask, 3)}`], ["News", `${d.news ?? "—"}${d.news_reason ? ` · ${d.news_reason}` : ""}`]]} />
              {d.warning && <p className="text-xs text-accent-warn mt-2">⚠ {d.warning}</p>}
            </Panel>
            <Panel title="Key levels">
              <KeyValues items={[["Resistance", n(d.levels?.resistance, 3)], ["Last swing high", n(d.levels?.swing_high, 3)], ["Support", n(d.levels?.support, 3)], ["Last swing low", n(d.levels?.swing_low, 3)]]} />
            </Panel>
            <Panel title="Summary">
              <p className="text-sm">{d.summary}</p>
              <p className="text-[11px] text-base-muted mt-2">Analysed {lagos(d.analysed_at)} Lagos. Same lines appear in MT5 with the SPARKZ_Desk tool (INSTALL_MT5_DESK.bat).</p>
            </Panel>
          </div>

          <Panel title={`Chart (${d.chart?.timeframe}) with the setup drawn`} right={<span className="flex gap-1">{["15m", "1h", "4h", "1d"].map((t) => <button key={t} onClick={() => setTf(t)} className={`px-2 py-0.5 text-xs border ${d.chart?.timeframe === t ? "border-accent-brand" : "border-base-border text-base-muted"}`}>{t}</button>)}</span>}>
            <SetupChart chart={d.chart} drawings={d.drawings ?? []} />
            <p className="text-[11px] text-base-muted mt-1">Blue = entry / buy trigger · red = stop loss / sell trigger · green = targets · grey dotted = levels · gold = pattern lines.</p>
          </Panel>

          <Panel title="Trade ideas (proven and promising strategies only)">
            {(d.setups ?? []).length === 0 && <p className="text-sm text-base-muted">No proven or promising strategy covers this market yet: use the direction and levels as context only.</p>}
            <div className="grid gap-3 lg:grid-cols-2">
              {(d.setups ?? []).map((s: Dict, i: number) => (
                <div key={i} className="border border-base-border p-3">
                  <div className="flex items-center gap-2 mb-1"><span className={`px-1.5 py-0.5 text-[10px] rounded ${GRADE_CLS[s.grade] ?? "text-base-muted"}`}>{s.grade}</span><b>{s.strategy}</b><span className="text-xs text-base-muted">· {s.status}</span></div>
                  {s.status === "ACTIVE" || s.status === "HELD" ? <KeyValues items={[["Direction", <span className={DIR_CLS(s.side === "BUY" ? "BULL" : "BEAR")}>{s.side}</span>],
                    ["Entry", s.entry_zone ? `${n(s.entry_zone[0], 3)} – ${n(s.entry_zone[1], 3)}` : n(s.entry, 3)], ["Stop loss", n(s.stop, 3)],
                    ["Take profit 1 / 2", `${n(s.tp1, 3)} / ${n(s.tp2, 3)}`], ["Risk : reward", s.rr ?? "—"],
                    ["Lots for MT5", s.sizing?.lots != null ? `${s.sizing.lots} (risks ${n(s.sizing.loss_at_stop)})` : s.sizing?.detail ?? "—"],
                    ["Valid until", lagos(s.expires)], ["Invalidation", s.invalidation ?? "—"], ["How", s.how]]} />
                    : s.status === "DEVELOPING" ? <KeyValues items={[["BUY if", `${s.buy_if?.trigger} → stop ${n(s.buy_if?.stop, 3)}, TP ${n(s.buy_if?.tp1, 3)} / ${n(s.buy_if?.tp2, 3)}`],
                      ["SELL if", `${s.sell_if?.trigger} → stop ${n(s.sell_if?.stop, 3)}, TP ${n(s.sell_if?.tp1, 3)} / ${n(s.sell_if?.tp2, 3)}`],
                      ["Expires", s.expires ?? "—"], ["Rule", s.how]]} />
                    : <p className="text-sm text-base-muted">{s.how}</p>}
                  <p className="text-[11px] text-base-muted mt-2">Record: {s.evidence}. {s.caveat}</p>
                </div>))}
            </div>
          </Panel>
        </>)}
      </>)}
      <p className="text-[10px] text-base-muted mt-4 tracking-wide">C-SPARKZ EMPIRE · analysis desk · you place every trade yourself</p>
    </Page>
  );
}
