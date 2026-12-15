import { useCallback, useEffect, useState } from "react";
import { ErrorBox, KeyValues, Loading, Page, PageHeader, Panel, Table, inputCls } from "../components/ui";
import { Dict, get } from "../services/api";

/** CANDLESTICK INTELLIGENCE: patterns, price action, multi-timeframe context and a time-bounded decision.
 *  SHADOW MODE: shown and recorded, never executed. */
const DEC_CLS: Record<string, string> = { BUY: "text-accent-up border-accent-up", SELL: "text-accent-down border-accent-down", WAIT: "text-accent-warn border-accent-warn", NO_TRADE: "text-base-muted border-base-border" };
const STR_CLS: Record<string, string> = { VERY_STRONG: "text-accent-up", STRONG: "text-accent-up", MODERATE: "text-accent-warn", WEAK: "text-base-muted" };
const lbl = (s: unknown) => (s == null ? "—" : String(s).replace(/_/g, " "));
const t = (iso: unknown) => { if (!iso) return "—"; try { return new Date(String(iso)).toLocaleString("en-GB", { hour: "2-digit", minute: "2-digit", day: "2-digit", month: "short" }); } catch { return String(iso); } };
const n = (v: unknown, d = 2) => (typeof v === "number" && Number.isFinite(v) ? v.toFixed(d) : "—");
const DIRCLS = (d: unknown) => (d === "BULLISH" || d === "UP" || d === "BUY" ? "text-accent-up" : d === "BEARISH" || d === "DOWN" || d === "SELL" ? "text-accent-down" : "text-base-muted");

function useNow(ms = 1000) { const [x, set] = useState(Date.now()); useEffect(() => { const i = setInterval(() => set(Date.now()), ms); return () => clearInterval(i); }, [ms]); return x; }
function left(iso: unknown, now: number) {
  if (!iso) return null;
  const s = Math.round((new Date(String(iso)).getTime() - now) / 1000);
  if (s <= 0) return "expired";
  return `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s left`;
}

export default function CandlesPage() {
  const [symbol, setSymbol] = useState("XAUUSD");
  const [d, setD] = useState<Dict | null>(null);
  const [bt, setBt] = useState<Dict | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const now = useNow();
  const load = useCallback(() => {
    get(`/api/candles/intelligence?symbol=${encodeURIComponent(symbol)}`).then((x) => { setD(x); setErr(null); }).catch((e) => setErr((e as Error).message));
  }, [symbol]);
  useEffect(() => { load(); const i = setInterval(load, 15000); return () => clearInterval(i); }, [load]);
  useEffect(() => { get("/api/candles/backtest").then(setBt).catch(() => setBt(null)); }, []);

  const m: Dict = d?.market ?? {};
  const p: Dict = d?.pattern ?? {};
  const pl: Dict = d?.plan ?? {};
  const h: Dict = d?.history ?? {};
  const w: Dict = d?.wait ?? {};
  const mtf: Dict = d?.multi_timeframe ?? {};
  const tfs: Dict = d?.timeframes ?? {};
  return (
    <Page>
      <PageHeader title="Candlestick intelligence" subtitle="Patterns, price action and context on closed candles, with a time-bounded, explainable plan. SHADOW MODE: shown and recorded, never executed."
        right={<input className={`${inputCls} w-32`} value={symbol} onChange={(e) => setSymbol(e.target.value.toUpperCase())} aria-label="Symbol" />} />
      <ErrorBox error={err} />
      {!d && !err && <Loading what="Analysing the candles" />}
      {d && (<>
        <div className="grid gap-4 lg:grid-cols-3">
          <Panel title="Trading decision">
            <div className={`border-2 ${DEC_CLS[d.decision] ?? ""} p-4 text-center`}>
              <div className="stat-label">{d.instrument} · {lbl(d.status)}</div>
              <div className={`text-4xl font-bold tracking-wide ${(DEC_CLS[d.decision] ?? "").split(" ")[0]}`}>{lbl(d.decision)}</div>
              {p.strength && <div className={`text-sm mt-1 font-semibold ${STR_CLS[p.strength] ?? ""}`}>{lbl(p.strength)} <span className="text-base-muted font-normal">({p.points} points)</span></div>}
              <div className="text-[11px] text-base-muted mt-1">analysed {t(d.analysis_time)} · reason <b>{d.reason_code}</b>{pl.expires_at ? ` · ${left(pl.expires_at, now)}` : ""}</div>
            </div>
            <p className="text-sm mt-3">{d.explanation}</p>
            <p className="text-[11px] text-base-muted mt-2">{d.governance?.execution}. {d.governance?.risk_manager}. Feed {d.feed}.</p>
          </Panel>
          <Panel title="Live market analysis">
            <KeyValues items={[
              ["Price", n(d.price)],
              ["Setup trend", <span className={DIRCLS(m.trend)}>{lbl(m.trend)}</span>],
              ["Regime", lbl(m.regime)],
              ["Location", lbl(m.location)],
              ["S / R", `${n(m.support)} / ${n(m.resistance)}`],
              ["Volatility", `${lbl(m.volatility)}${m.volatility_ratio != null ? ` (${m.volatility_ratio}x)` : ""} · ATR ${n(m.atr)}`],
              ["Momentum", `${lbl(m.momentum)}${m.rsi != null ? ` (RSI ${m.rsi})` : ""}`],
              ["Structure", m.structure_event ? lbl(m.structure_event) : m.structure_trend === 1 ? "up" : m.structure_trend === -1 ? "down" : "—"],
              ["News", lbl(d.news?.mode)],
            ]} />
            {d.news?.reason && <p className="text-[11px] text-base-muted mt-2">News: {d.news.reason}</p>}
          </Panel>
          <Panel title="Multi-timeframe analysis">
            <Table head={["Role", "TF", "Direction"]} rows={[
              ["Direction", tfs.direction, mtf.direction],
              ["Structure", tfs.structure, mtf.structure],
              ["Setup", tfs.setup, { direction: m.trend }],
              ["Confirmation", tfs.confirmation, mtf.confirmation],
              ["Entry (optional)", tfs.entry, mtf.entry],
            ].map(([r, tf, x]: any) => [r, tf, <span className={DIRCLS(x?.direction)}>{lbl(x?.direction)}{x?.why ? <span className="text-base-muted text-[11px]"> · {x.why}</span> : ""}</span>])} />
          </Panel>
        </div>

        {d.decision === "WAIT" && (
          <Panel title="What would make it a trade">
            <KeyValues items={[["Preferred direction", <span className={DIRCLS(w.preferred_direction)}>{lbl(w.preferred_direction)}</span>],
              ["Price condition", w.price_condition], ["Confirmation candle", w.confirmation_candle], ["Timeframe", w.timeframe],
              ["Invalidation", w.invalidation], ["Expires", w.expires_at ? `${t(w.expires_at)} (${left(w.expires_at, now)})` : "—"]]} />
          </Panel>)}
        {d.decision === "NO_TRADE" && (
          <Panel title="Why no trade"><p className="text-sm"><b>{d.reason_code}</b>: {d.explanation}</p></Panel>)}

        <div className="grid gap-4 lg:grid-cols-2">
          <Panel title="Trade plan">
            {d.plan ? <KeyValues items={[
              ["Pattern", <span className={DIRCLS(p.direction)}>{lbl(p.name)} · {p.timeframe} · {p.confirmed ? "confirmed" : "awaiting confirmation"}</span>],
              ["Entry zone", `${n(pl.entry_zone?.[0])} – ${n(pl.entry_zone?.[1])}`],
              ["Entry confirmation", pl.trigger],
              ["Stop loss", `${n(pl.stop_loss)} · ${pl.stop_basis ?? ""}`],
              ["Take profit", (pl.take_profit ?? []).map((x: number) => n(x)).join(" / ") || "none"],
              ["Risk : reward", pl.risk_reward != null ? `${pl.risk_reward} : 1 (min ${pl.min_risk_reward})` : "—"],
              ["Valid for", `${pl.validity_candles} ${pl.timeframe} candles, until ${t(pl.expires_at)}`],
              ["Holding horizon", pl.estimated_holding],
              ["Invalidation", (pl.invalidation ?? []).join("; ")],
              ["Risk check", d.risk?.detail ?? "—"],
            ]} /> : <p className="text-sm text-base-muted">No plan: no directional pattern on the latest closed candles.</p>}
          </Panel>
          <Panel title="Score breakdown">
            {p.score_breakdown ? <ul className="text-sm space-y-0.5 font-mono-nums">{p.score_breakdown.map((x: string, i: number) =>
              <li key={i} className={x.startsWith("+0") ? "text-base-muted" : x.startsWith("-") ? "text-accent-down" : "text-accent-up"}>{x}</li>)}</ul>
              : <p className="text-sm text-base-muted">—</p>}
            <p className="text-[11px] text-base-muted mt-2">WEAK ≤ 2 · MODERATE 3–4 · STRONG 5–6 · VERY STRONG ≥ 7 points. Labels, not probabilities.</p>
          </Panel>
        </div>

        <div className="grid gap-4 lg:grid-cols-2">
          <Panel title="Detected patterns (closed candles)">
            <Table head={["Pattern", "Kind", "Strength", "Status", "Candle close"]} empty="No directional pattern on the last 3 closed candles."
              rows={(d.detected ?? []).map((x: Dict) => [<span className={DIRCLS(x.direction)}>{lbl(x.pattern)}</span>, lbl(x.kind),
                <span className={STR_CLS[x.strength] ?? ""}>{lbl(x.strength)} ({x.points})</span>, lbl(x.status), t(x.candle_close)])} />
            {d.indecision?.length > 0 && <p className="text-xs text-base-muted mt-2">Indecision: {d.indecision.map(lbl).join(", ")}</p>}
            {d.provisional && <p className="text-xs text-accent-warn mt-2">Forming candle (PROVISIONAL, not a signal): {d.provisional.patterns_if_it_closed_now?.length ? d.provisional.patterns_if_it_closed_now.map(lbl).join(", ") : "no pattern yet"}</p>}
          </Panel>
          <Panel title="Price action (last closed candle)">
            <Table head={["Event", "Detail", "Zone"]} empty="No price-action event on the last closed candle."
              rows={(d.price_action ?? []).map((e: Dict) => [<span className={DIRCLS(e.direction)}>{lbl(e.name)}</span>, e.detail, e.zone ? `${n(e.zone[0])} – ${n(e.zone[1])}` : "—"])} />
          </Panel>
        </div>

        <div className="grid gap-4 lg:grid-cols-2">
          <Panel title="Historical intelligence (comparable cases)">
            {d.history ? (<>
              <KeyValues items={[
                ["Query", `${lbl(h.query?.pattern)} · ${h.query?.timeframe} · ${lbl(h.query?.location)} · higher TFs ${lbl(h.query?.higher_timeframes)}`],
                ["Cases", `${h.n} (${h.wins} wins, ${h.losses} losses, ${h.timeouts} timeouts)`],
                ["Win rate", h.n ? `${n((h.win_rate?.value ?? 0) * 100, 1)}% [95% ${n((h.win_rate?.ci95?.[0] ?? 0) * 100, 0)}–${n((h.win_rate?.ci95?.[1] ?? 0) * 100, 0)}%]` : "—"],
                ["Expectancy after costs", h.expectancy_r?.mean != null ? `${n(h.expectancy_r.mean, 3)} R [${n(h.expectancy_r.ci95?.[0], 3)}, ${n(h.expectancy_r.ci95?.[1], 3)}]` : "—"],
                ["Reliable", h.reliable ? "yes (30+ cases)" : "no"],
              ]} />
              {h.limitation && <p className="text-xs text-accent-warn mt-2">{h.limitation}</p>}
              <p className="text-[11px] text-base-muted mt-1">{h.note}. Only cases whose outcome was known before now are counted.</p>
            </>) : <p className="text-sm text-base-muted">No pattern selected.</p>}
          </Panel>
          <Panel title="Backtest (local gold history)">
            {bt ? <Table head={["TF", "Pattern", "n", "E (R)", "95% CI"]} rows={Object.entries(bt.timeframes ?? {}).flatMap(([tf, x]: [string, any]) =>
              Object.entries(x.patterns ?? {}).filter(([, r]: [string, any]) => r.all?.n >= 30)
                .sort((a: any, b: any) => (b[1].all?.expectancy_r?.mean ?? -9) - (a[1].all?.expectancy_r?.mean ?? -9)).slice(0, 8)
                .map(([name, r]: [string, any]) => [tf, lbl(name), r.all.n, n(r.all.expectancy_r?.mean, 3),
                  `${n(r.all.expectancy_r?.ci95?.[0], 3)} … ${n(r.all.expectancy_r?.ci95?.[1], 3)}`]))} />
              : <p className="text-sm text-base-muted">No backtest report on this server.</p>}
            <p className="text-[11px] text-base-muted mt-2">Top patterns by expectancy (30+ cases). After costs no pattern is reliably positive on its own: patterns are evidence, not a strategy.</p>
          </Panel>
        </div>

        <Panel title="Signal register">
          <Table head={["Created", "Pattern", "Side", "Entry zone", "Stop", "Target", "Status", "Reason"]} empty="No signal shown yet."
            rows={(d.signals ?? []).map((s: Dict) => [t(s.created), lbl(s.pattern), <span className={DIRCLS(s.side)}>{s.side}</span>,
              `${n(s.entry_zone?.[0])} – ${n(s.entry_zone?.[1])}`, n(s.stop_loss), (s.take_profit ?? []).map((x: number) => n(x)).join(" / "),
              lbl(s.status), s.reason ?? (s.status === "ACTIVE" ? left(s.expires_at, now) : "")])} />
        </Panel>
      </>)}
      <p className="text-[10px] text-base-muted mt-4 tracking-wide">C-SPARKZ EMPIRE · candlestick intelligence · shadow mode</p>
    </Page>
  );
}
