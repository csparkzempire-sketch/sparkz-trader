import { useCallback, useEffect, useState } from "react";
import { ErrorBox, KeyValues, Loading, Page, PageHeader, Panel, Table, inputCls } from "../components/ui";
import { Dict, get } from "../services/api";

/** CHART PATTERN INTELLIGENCE: formations, breakout state, the combined decision and its plan. SHADOW MODE. */
const DEC_CLS: Record<string, string> = { BUY: "text-accent-up border-accent-up", SELL: "text-accent-down border-accent-down", WAIT: "text-accent-warn border-accent-warn", NO_TRADE: "text-base-muted border-base-border" };
const STATE_CLS: Record<string, string> = { CONFIRMED: "text-accent-up", BREAKOUT_PENDING: "text-accent-warn", DEVELOPING: "text-base-text", PROVISIONAL: "text-base-muted", FAILED: "text-accent-down", EXPIRED: "text-base-muted" };
const DIR_CLS: Record<string, string> = { BULLISH: "text-accent-up", BEARISH: "text-accent-down", CONFLICTING: "text-accent-warn", NEUTRAL: "text-base-muted", BILATERAL: "text-accent-warn" };
const lbl = (s: unknown) => (s == null || s === "" ? "—" : String(s).replace(/_/g, " "));
const n = (v: unknown, d = 2) => (typeof v === "number" && Number.isFinite(v) ? v.toFixed(d) : "—");
const t = (iso: unknown) => { if (!iso) return "—"; try { return new Date(String(iso)).toLocaleString("en-GB", { hour: "2-digit", minute: "2-digit", day: "2-digit", month: "short" }); } catch { return String(iso); } };

function PatternChart({ c }: { c: Dict }) {
  const cs: Dict[] = c?.candles ?? [];
  if (!cs.length) return <p className="text-sm text-base-muted">No candles.</p>;
  const W = 900, H = 320, pad = 8;
  const lines: Dict[] = c.lines ?? [], marks: Dict[] = c.marks ?? [];
  const ys = cs.flatMap((k) => [k.h, k.l]).concat(lines.flatMap((l) => [l.y0, l.y1]));
  const lo = Math.min(...ys), hi = Math.max(...ys);
  const x = (i: number) => pad + (i + 0.5) * ((W - 2 * pad) / cs.length);
  const y = (p: number) => pad + (hi - p) / (hi - lo || 1) * (H - 2 * pad);
  const bw = Math.max(1, (W - 2 * pad) / cs.length * 0.6);
  const COL: Record<string, string> = { upper: "#e0b44c", lower: "#e0b44c", neckline: "#5fb3f6" };
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="w-full h-auto" role="img" aria-label="Price with formation boundaries">
      {cs.map((k, i) => {
        const up = k.c >= k.o;
        const col = up ? "var(--chart-up, #3fb27f)" : "var(--chart-down, #e5484d)";
        return (<g key={i}>
          <line x1={x(i)} x2={x(i)} y1={y(k.h)} y2={y(k.l)} stroke={col} strokeWidth={1} />
          <rect x={x(i) - bw / 2} y={y(Math.max(k.o, k.c))} width={bw} height={Math.max(1, Math.abs(y(k.o) - y(k.c)))} fill={col} />
        </g>);
      })}
      {lines.map((l, j) => <line key={j} x1={x(l.i0)} x2={x(l.i1)} y1={y(l.y0)} y2={y(l.y1)} stroke={COL[l.kind] ?? "#aaa"} strokeWidth={2} strokeDasharray={l.kind === "neckline" ? "6 4" : undefined} />)}
      {marks.map((m, j) => m.kind === "breakout" || m.kind === "retest"
        ? <circle key={j} cx={x(m.i)} cy={y(m.y)} r={5} fill="none" stroke={m.kind === "breakout" ? "#5fb3f6" : "#e0b44c"} strokeWidth={2} />
        : <circle key={j} cx={x(m.i)} cy={y(m.y)} r={3} fill={m.provisional ? "transparent" : "#e0b44c"} stroke="#e0b44c" />)}
    </svg>
  );
}

export default function ChartPatternsPage() {
  const [symbol, setSymbol] = useState("XAUUSD");
  const [d, setD] = useState<Dict | null>(null);
  const [bt, setBt] = useState<Dict | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const load = useCallback(() => {
    get(`/api/chart-patterns/intelligence?symbol=${encodeURIComponent(symbol)}`).then((x) => { setD(x); setErr(null); }).catch((e) => setErr((e as Error).message));
  }, [symbol]);
  useEffect(() => { load(); const i = setInterval(load, 20000); return () => clearInterval(i); }, [load]);
  useEffect(() => { get("/api/chart-patterns/backtest").then(setBt).catch(() => setBt(null)); }, []);
  const p: Dict = d?.pattern ?? {};
  const pl: Dict = d?.plan ?? {};
  const w: Dict = d?.wait ?? {};
  const ev: Dict = d?.evidence ?? {};
  const h: Dict = d?.history ?? {};
  const mtf: Dict = d?.multi_timeframe ?? {};
  return (
    <Page>
      <PageHeader title="Chart pattern intelligence" subtitle="Formations, breakouts and retests on closed candles, combined with candlesticks, structure and higher timeframes. SHADOW MODE: shown and recorded, never executed."
        right={<input className={`${inputCls} w-32`} value={symbol} onChange={(e) => setSymbol(e.target.value.toUpperCase())} aria-label="Symbol" />} />
      <ErrorBox error={err} />
      {!d && !err && <Loading what="Reading the chart" />}
      {d && (<>
        <div className="grid gap-4 lg:grid-cols-3">
          <Panel title="Trading decision">
            <div className={`border-2 ${DEC_CLS[d.decision] ?? ""} p-4 text-center`}>
              <div className="stat-label">{d.instrument} · {lbl(d.status)} · {lbl(d.entry_style)} entry</div>
              <div className={`text-4xl font-bold tracking-wide ${(DEC_CLS[d.decision] ?? "").split(" ")[0]}`}>{lbl(d.decision)}</div>
              {d.strength && <div className="text-sm mt-1 font-semibold">{lbl(d.strength)} <span className="text-base-muted font-normal">({ev.points} points)</span></div>}
              <div className="text-[11px] text-base-muted mt-1">reason <b>{d.reason_code}</b> · analysed {t(d.analysis_time)}</div>
            </div>
            <p className="text-sm mt-3">{d.explanation}</p>
            <p className="text-[11px] text-base-muted mt-2">{d.governance?.execution}. {d.governance?.risk_manager}. Feed {d.feed}.</p>
          </Panel>
          <Panel title="Market direction">
            <KeyValues items={[
              ["Overall", <span className={DIR_CLS[d.market_direction] ?? ""}>{lbl(d.market_direction)}</span>],
              [`H4 (${mtf.direction?.timeframe ?? "4h"})`, lbl(mtf.direction?.trend)],
              [`H1 (${mtf.structure?.timeframe ?? "1h"})`, lbl(mtf.structure?.trend)],
              [`Setup (${d.timeframes?.setup})`, lbl(d.market?.trend)],
              [`Confirmation (${mtf.confirmation?.timeframe ?? "5m"})`, lbl(mtf.confirmation?.last_candle)],
              ["Price", n(d.price)],
              ["Data", d.data_freshness?.age_seconds != null ? `last candle ${Math.round(d.data_freshness.age_seconds / 60)} min ago` : "—"],
            ]} />
          </Panel>
          <Panel title="Pattern status">
            {d.pattern ? <KeyValues items={[
              ["Pattern", <span className={DIR_CLS[p.bias] ?? ""}>{lbl(p.pattern)} · {p.timeframe}</span>],
              ["State", <span className={STATE_CLS[p.state] ?? ""}>{lbl(p.state)}</span>],
              ["Breakout", p.breakout ? `${lbl(p.direction)} at ${n(p.breakout.level)} (${t(p.breakout.time)})` : "none yet"],
              ["Retest", p.retest ? `held at ${n(p.retest.level)} (${t(p.retest.time)})` : "—"],
              ["Upper / up trigger", n(p.up_trigger)], ["Lower / down trigger", n(p.down_trigger)],
              ["Height", n(p.height)], ["Quality", n(p.quality)],
            ]} /> : <p className="text-sm text-base-muted">No formation on the setup chart.</p>}
          </Panel>
        </div>

        <Panel title={`Price structure (${d.timeframes?.setup}) with formation boundaries`}>
          <PatternChart c={d.chart} />
          <p className="text-[11px] text-base-muted mt-1">Gold lines: boundaries · dashed blue: neckline · dots: swings (hollow = provisional) · blue ring: breakout · gold ring: retest.</p>
        </Panel>

        {d.decision === "WAIT" && d.wait && (
          <Panel title="What would make it a trade">
            <KeyValues items={[["Developing pattern", lbl(w.developing_pattern)], ["Resistance", n(w.resistance)], ["Support", n(w.support)],
              ["Preferred bias", <span className={DIR_CLS[w.preferred_bias] ?? ""}>{lbl(w.preferred_bias)}</span>],
              ["Confirmation required", w.confirmation_required], ["Invalidation", w.invalidation], ["Timeframe", w.timeframe]]} />
          </Panel>)}

        <div className="grid gap-4 lg:grid-cols-2">
          <Panel title="Trade plan">
            {d.plan ? <KeyValues items={[
              ["Entry zone", `${n(pl.entry_zone?.[0])} – ${n(pl.entry_zone?.[1])}`], ["Entry trigger", pl.trigger],
              ["Stop loss", `${n(pl.stop_loss)} · ${pl.stop_basis}`],
              ["Take profit", (pl.take_profit ?? []).map((v: number) => n(v)).join(" / ")], ["Targets", pl.target_basis],
              ["Risk : reward", pl.risk_reward != null ? `${pl.risk_reward} : 1 (min ${pl.min_risk_reward})` : "—"],
              ["Expiry", `${pl.validity_candles} ${pl.timeframe} candles, until ${t(pl.expires_at)}`],
              ["Holding horizon", pl.estimated_holding], ["Invalidation", (pl.invalidation ?? []).join("; ")],
              ["Risk check", d.risk?.detail ?? "—"],
            ]} /> : <p className="text-sm text-base-muted">No plan until a formation is confirmed by a breakout{d.entry_style === "CONSERVATIVE" ? " and a held retest" : ""}.</p>}
          </Panel>
          <Panel title="Evidence (each move counted once)">
            {ev.breakdown ? <ul className="text-sm space-y-0.5 font-mono-nums">{ev.breakdown.map((x: string, i: number) =>
              <li key={i} className={x.startsWith("+0") ? "text-base-muted" : x.startsWith("-") ? "text-accent-down" : "text-accent-up"}>{x}</li>)}</ul>
              : <p className="text-sm text-base-muted">Scored once a breakout confirms the formation.</p>}
            {ev.candlestick_confirmation && <p className="text-xs mt-2">Candlesticks: breakout {ev.candlestick_confirmation.breakout_candle?.map(lbl).join(", ") || "none"}; retest {ev.candlestick_confirmation.retest_candle?.map(lbl).join(", ") || "none"}. Structure: {lbl(ev.market_structure?.breakout_candle)}.</p>}
          </Panel>
        </div>

        <div className="grid gap-4 lg:grid-cols-2">
          <Panel title="Detected formations">
            <Table head={["Pattern", "TF", "State", "Bias", "Since"]} empty="No formation."
              rows={[...(d.formations ?? []), ...(mtf.structure?.formations ?? []), ...(mtf.direction?.formations ?? [])].map((f: Dict) =>
                [lbl(f.pattern), f.timeframe, <span className={STATE_CLS[f.state] ?? ""}>{lbl(f.state)}</span>, <span className={DIR_CLS[f.bias] ?? ""}>{lbl(f.bias)}</span>, t(f.start)])} />
          </Panel>
          <Panel title="Historical evidence">
            {d.history ? (<>
              <KeyValues items={[
                ["Query", `${lbl(h.query?.pattern)} · ${h.query?.timeframe} · ${lbl(h.query?.breakout_direction)} · ${lbl(h.query?.style)}`],
                ["Similar formations", `${h.formations} (${Object.entries(h.outcome_of_formations ?? {}).map(([k, v]) => `${lbl(k).toLowerCase()} ${v}`).join(", ")})`],
                ["Traded cases", `${h.n}: ${h.wins} wins, ${h.losses} losses, ${h.timeouts} timeouts`],
                ["Avg favourable / adverse", `${n(h.avg_favourable_r)} R / ${n(h.avg_adverse_r)} R`],
                ["Expectancy after costs", h.reliable && h.expectancy_r?.mean != null ? `${n(h.expectancy_r.mean, 3)} R [${n(h.expectancy_r.ci95?.[0], 3)}, ${n(h.expectancy_r.ci95?.[1], 3)}]` : "not shown: fewer than 30 cases"],
              ]} />
              {h.limitation && <p className="text-xs text-accent-warn mt-2">{h.limitation}</p>}
            </>) : <p className="text-sm text-base-muted">Shown for a confirmed formation.</p>}
          </Panel>
        </div>

        <Panel title="Backtest (local gold history, both entry styles)">
          {bt ? <Table head={["TF", "Pattern", "Style", "n", "E (R)", "95% CI", "Holdout E (R)"]}
            rows={Object.entries(bt.timeframes ?? {}).flatMap(([tf, x]: [string, any]) => Object.entries(x.patterns ?? {}).flatMap(([name, r]: [string, any]) =>
              (["AGGRESSIVE", "CONSERVATIVE"] as const).filter((s) => r[s]?.all?.n >= 30).map((s) => [tf, lbl(name), s.toLowerCase(), r[s].all.n,
                n(r[s].all.expectancy_r?.mean, 3), `${n(r[s].all.expectancy_r?.ci95?.[0], 3)} … ${n(r[s].all.expectancy_r?.ci95?.[1], 3)}`,
                `${n(r[s].evaluation.expectancy_r?.mean, 3)} (n ${r[s].evaluation.n})`])))} />
            : <p className="text-sm text-base-muted">No backtest report on this server.</p>}
          <p className="text-[11px] text-base-muted mt-2">Rows with 30+ trades. Many combinations were tested, so a single interval above zero can be luck: SHADOW until validated live.</p>
        </Panel>
      </>)}
      <p className="text-[10px] text-base-muted mt-4 tracking-wide">C-SPARKZ EMPIRE · chart pattern intelligence · shadow mode</p>
    </Page>
  );
}
