import { useCallback, useEffect, useState } from "react";
import { num, price } from "../components/format";
import { Button, Direction, Empty, ErrorBox, KeyValues, Page, PageHeader, Panel, StatCard, StatGrid, Table } from "../components/ui";
import { Dict, get } from "../services/api";

const LABELS: Record<string, string> = {
  trend_following: "Trend following", market_structure: "Market structure (BOS / CHoCH)",
  support_resistance: "Support & resistance", supply_demand: "Supply & demand", trendline_break: "Trendline break",
  sr_flip: "Support/resistance flip", range_trading: "Range trading", liquidity_sweep: "Liquidity sweep",
  scalping_momentum: "Scalping momentum",
};
const label = (k: string) => LABELS[k] ?? k;

/** Polls /api/assistant (the server refreshes the analysis at most every assistant.refresh_seconds). */
export function useAssistant(every = 30_000) {
  const [data, setData] = useState<Dict | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(async () => {
    try { setData(await get("/api/assistant")); setError(null); } catch (e) { setError((e as Error).message); }
  }, []);
  useEffect(() => { load(); const t = setInterval(load, every); return () => clearInterval(t); }, [load, every]);
  return { data, error, reload: load };
}

function minutes(m: unknown): string {
  if (typeof m !== "number") return "—";
  return m >= 1440 ? `${(m / 1440).toFixed(1)} d` : m >= 60 ? `${(m / 60).toFixed(1)} h` : `${m} min`;
}

export function AgreementHistory({ h }: { h?: Dict | null }) {
  if (!h) return null;
  return (
    <div className="text-xs text-base-muted border-l-2 border-base-border pl-3">
      <div>{h.note}</div>
      {h.available ? <div className="mt-1 text-base-text">History at this agreement level: {h.text}.{h.higher_is_better_in_history === false ? " In that test, higher agreement did not mean better results." : ""}</div>
        : <div className="mt-1">No history figure: {h.why}.</div>}
    </div>
  );
}

export function Decision({ r, compact = false }: { r: Dict; compact?: boolean }) {
  const tone = r.action === "BUY" ? "up" : r.action === "SELL" ? "down" : "neutral";
  return (
    <div className="grid gap-3">
      <StatGrid cols={compact ? 2 : 4}>
        <StatCard label="Assistant decision" value={r.action} tone={tone} hint={`needs ${num(r.min_confidence_pct, 0)}% strategy agreement`} />
        <StatCard label="Strategy agreement" value={`${num(r.confidence_pct, 1)}%`}
          hint={`not a probability · buy votes ${num(r.direction_votes?.buy, 2)} · sell votes ${num(r.direction_votes?.sell, 2)}`} />
        {!compact && <StatCard label="Higher-timeframe bias" value={r.higher_timeframe_bias} hint="1d · 4h · 1h trend vote" />}
        {!compact && <StatCard label="Price" value={price(r.price)} hint={`spread used ${num(r.spread, 2)}`} />}
      </StatGrid>
      <ul className="text-sm list-disc pl-5 grid gap-1">
        {(r.reasons ?? []).map((x: string, i: number) => <li key={i}>{x}</li>)}
      </ul>
    </div>
  );
}

function Plan({ p }: { p: Dict | null }) {
  if (!p) return <Panel title="Trade plan"><Empty>No setup near the execution timeframe right now.</Empty></Panel>;
  const h = p.history ?? {};
  return (
    <Panel title="Trade plan" right={<span className="text-xs text-base-muted">{label(p.strategy)} · {p.tf}</span>}>
      <div className="grid md:grid-cols-2 gap-x-8 gap-y-4">
        <KeyValues items={[
          ["Direction", <Direction d={p.action} />],
          ["Entry", price(p.entry)],
          ["Stop", price(p.stop)],
          ["Target", price(p.target)],
          ["Reward : risk", `${num(p.risk_reward, 2)} : 1`],
          ["Why", (p.reasons ?? []).join("; ")],
        ]} />
        <KeyValues items={[
          ["Past setups of this kind", h.samples ?? 0],
          ["Target reached first", h.samples ? `${num(h.hit_rate_pct, 1)}%` : "—"],
          ["Average result (after spread)", h.samples ? `${num(h.avg_r_net, 2)} R` : "—"],
          ["Time to play out: fast (25%)", minutes(h.minutes?.fast_p25)],
          ["Typical (median)", minutes(h.minutes?.typical_p50)],
          ["Slow (75%)", minutes(h.minutes?.slow_p75)],
        ]} />
      </div>
      <p className="text-[11px] text-base-muted mt-3">Times and hit rate come from this detector's earlier setups on the same timeframe, measured on candles before now.</p>
    </Panel>
  );
}

function FitBars({ fit }: { fit: Dict }) {
  const rows = Object.entries(fit ?? {}) as [string, number][];
  return (
    <Panel title="Which strategies fit the market now" right={<span className="text-xs text-base-muted">share of total fit, all timeframes</span>}>
      <div className="grid gap-2">
        {rows.map(([k, v]) => (
          <div key={k} className="grid grid-cols-[11rem_minmax(0,1fr)_3.5rem] items-center gap-3 text-sm">
            <span className="truncate">{label(k)}</span>
            <div className="h-2.5 bg-base-tint"><div className="h-2.5 bg-accent-brand" style={{ width: `${Math.min(100, v)}%` }} /></div>
            <span className="text-right font-mono-nums">{num(v, 1)}%</span>
          </div>
        ))}
      </div>
    </Panel>
  );
}

function Timeframes({ tfs }: { tfs: Dict }) {
  const rows = Object.entries(tfs ?? {}).map(([tf, v]: [string, any]) => [
    tf, v.trend, num(v.adx, 0), num(v.rsi, 0), v.last_structure_event ?? "—",
    (v.signals ?? []).length ? (v.signals as Dict[]).map((s) => `${s.action} ${label(s.strategy)}${s.age_candles ? ` (${s.age_candles} ago)` : ""}`).join(" · ") : "—",
  ]);
  return <Panel title="Timeframe by timeframe"><Table head={["TF", "Trend", "ADX", "RSI", "Last structure", "Active setups"]} rows={rows} /></Panel>;
}

const STATUS_CLS: Record<string, string> = { VALIDATED: "text-accent-up", PROVISIONALLY_VALIDATED: "text-accent-warn", DEMO_ONLY: "text-accent-warn", SHADOW: "text-base-muted", RESEARCH_ONLY: "text-accent-down" };

function HybridSelector() {
  const [st, setSt] = useState<Dict | null>(null);
  const [dec, setDec] = useState<Dict[]>([]);
  const [sym, setSym] = useState("XAUUSD");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const load = useCallback(() => {
    get(`/api/hybrid/status?symbol=${sym}&tf=1d`).then(setSt).catch((e) => setErr((e as Error).message));
    get("/api/hybrid/decisions?limit=12").then((d) => setDec(d.decisions ?? [])).catch(() => setDec([]));
  }, [sym]);
  useEffect(() => { load(); }, [load]);
  const decideNow = async () => {
    setBusy(true); setErr(null);
    try { await get(`/api/hybrid/decide?symbol=${encodeURIComponent(sym)}&tf=1d`); load(); } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  };
  const rt: Dict | null = st?.regime_filter_test ?? null;
  return (
    <Panel title="Hybrid strategy selector" right={<span className="flex gap-2 items-center">
      <select value={sym} onChange={(e) => setSym(e.target.value)} className="bg-base-panel border border-base-border px-2 py-1 text-xs">
        {["XAUUSD", "BTCUSD", "ETHUSD", "EURUSD", "GBPUSD", "USDJPY"].map((x) => <option key={x}>{x}</option>)}</select>
      <Button kind="ghost" onClick={decideNow} disabled={busy}>{busy ? "Deciding…" : "Decide now (1d)"}</Button></span>}>
      <ErrorBox error={err} />
      <p className="text-xs text-base-muted mb-3">Decides which strategy may act (TREND_FOLLOWING, SCALPING, RANGE_STRATEGY or NO_TRADE) from the stored evidence, then the risk manager and every existing check still decide the trade. Only VALIDATED strategies are live-eligible; PROVISIONALLY_VALIDATED means the history statistics pass but the swap, multiple-testing, provenance or independent checks are still open, so demo and research only.</p>
      <Table head={["Strategy", "Status (1d)", "Evidence"]} rows={(st?.strategies ?? []).map((x: Dict) => [
        <span>{x.strategy.replace(/_/g, " ")}<div className="text-[11px] text-base-muted">{x.engine}</div></span>,
        <span><b className={STATUS_CLS[x.status] ?? ""}>{x.status.replace(/_/g, " ")}</b>
          <div className="text-[11px] text-base-muted">{x.live_eligible ? "live-eligible" : "not live-eligible"}</div></span>,
        <span className="whitespace-normal text-xs">{x.evidence?.passed ? `${x.evidence.trades} trades ${x.evidence.period ?? ""}: ${x.evidence.avg_r >= 0 ? "+" : ""}${x.evidence.avg_r}R per trade, t ${x.evidence.conservative_t ?? x.evidence.t_stat} (conservative), bootstrap ${JSON.stringify(x.evidence.bootstrap_ci95 ?? null)}, out-of-sample ${x.evidence.oos_avg_r}R, windows ${x.evidence.positive_windows}, max DD ${x.evidence.max_drawdown_r}R${(x.evidence.caveats ?? []).length ? ` · caveat: ${x.evidence.caveats.join(", ")}` : ""}`
          : (x.evidence?.failed ?? []).join("; ")}
          {(x.promotion?.blockers ?? []).length > 0 && <ul className="mt-1 list-disc pl-4 text-accent-warn">{x.promotion.blockers.map((b: string) => <li key={b}>{b}</li>)}</ul>}</span>])} />
      {rt && <p className="text-xs text-base-muted mt-3">Regime as a filter on the daily robots ({rt.trades} trades): {Object.entries(rt.verdict ?? {}).map(([k, v]) => `${k.replace(/_/g, " ")} ${v}`).join(" · ")}. Without a filter {rt.filters?.none?.total_r}R; the regime is therefore shown and recorded, never blocking those robots.</p>}
      <div className="mt-4">
        <div className="stat-label mb-1">Latest decisions</div>
        {dec.length ? <Table head={["Time (UTC)", "Market", "Source", "Regime", "Selected", "Why"]} rows={dec.map((d) => [
          String(d.time).slice(0, 16).replace("T", " "), `${d.symbol} ${d.timeframe}`, d.source, d.regime,
          <b className={d.selected === "NO_TRADE" ? "text-accent-down" : "text-accent-up"}>{d.selected}</b>,
          <span className="whitespace-normal text-xs">{(d.reasons ?? [])[0]}</span>])} /> : <Empty>No decision recorded yet.</Empty>}
      </div>
    </Panel>
  );
}

const pct = (v: unknown) => (v == null ? "—" : `${v} %`);

/** /api/costs/swaps: the broker's swap rates (from the MT5 bridge) and how much swap each daily robot can absorb. */
function SwapCosts() {
  const [d, setD] = useState<Dict | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { get("/api/costs/swaps").then(setD).catch((e) => setErr((e as Error).message)); }, []);
  const specs = Object.values(d?.broker_specs ?? {}) as Dict[];
  const sens: Dict = d?.sensitivity ?? {};
  const chk: Dict = d?.swap_check ?? {};
  return (
    <Panel title="Overnight swap costs">
      <ErrorBox error={err} />
      <p className="text-xs text-base-muted mb-3">The history tests charge spread but no swap. Below: the annual swap (both sides) at which each daily robot's average result reaches zero, and where its t-statistic drops below 2. The broker's own rates come from the MT5 trading bridge; past rates are not available.</p>
      <Table head={["Market", "Original avg R (t)", "Break-even: both / long / short", "t < 2 at (both)", "With the broker's current swaps"]}
        rows={Object.entries(sens).map(([m, x]: [string, any]) => [m,
          `${x.original.avg_r >= 0 ? "+" : ""}${x.original.avg_r}R (${x.original.t})`,
          `${pct(x.break_even.both.expectancy_zero_pct)} / ${pct(x.break_even.long_only.expectancy_zero_pct)} / ${pct(x.break_even.short_only.expectancy_zero_pct)}`,
          pct(x.break_even.both.t_2_pct),
          <span className={`whitespace-normal text-xs ${chk[m]?.passed ? "text-accent-up" : "text-accent-warn"}`}>{chk[m]?.detail ?? "—"}</span>])} />
      <div className="mt-4">
        <div className="stat-label mb-1">Broker swap specification (MT5)</div>
        {specs.length ? <Table head={["Symbol", "Long", "Short", "Mode", "Triple day", "Received (UTC)", "Account", "From"]} rows={specs.map((x) => [
          x.symbol, num(x.swap_long, 2), num(x.swap_short, 2), x.swap_mode_name ?? x.swap_mode, x.swap_rollover3days_name ?? "—",
          String(x.received_at ?? "").slice(0, 16).replace("T", " "), x.account_demo ? "demo" : x.account_demo === false ? "real" : "—", x.source === "mt5_collector" ? "collector" : "trading bridge"])} />
          : <Empty>No swap rates received yet: with MT5 open, double-click COLLECT_MT5_SPECS.bat (read-only, never trades).</Empty>}
        <p className="text-[11px] text-base-muted mt-2">{d?.note}</p>
      </div>
    </Panel>
  );
}

export default function AssistantPage() {
  const { data, error, reload } = useAssistant();
  const r = data?.report;
  const mode = data?.drives_entries ? "decides the robot's entries (entry mode ASSISTANT)"
    : data?.gate_entries ? "must agree before the robot opens a trade" : "advisory only (gate off)";
  return (
    <Page>
      <PageHeader title="Market assistant" subtitle={`Reads 1d, 4h, 1h, 15m, 5m and 1m candles with nine strategies before any trade. The assistant ${mode}.`}
        right={<Button kind="ghost" onClick={reload}>Refresh</Button>} />
      <ErrorBox error={error || data?.error} />
      {!r ? <Empty>Waiting for enough candles to analyse…</Empty> : (
        <>
          <Panel title="Decision" right={<span className="text-xs text-base-muted">timeframes: {(r.timeframes_available ?? []).join(" · ")} · updated {num(data?.age_seconds, 0)} s ago</span>}>
            <Decision r={r} />
            <div className="mt-3"><AgreementHistory h={data?.agreement_history} /></div>
          </Panel>
          <Plan p={r.plan} />
          <FitBars fit={r.strategy_fit_pct} />
          <Timeframes tfs={r.timeframes} />
          <HybridSelector />
          <SwapCosts />
          <p className="text-[11px] text-base-muted">{r.disclaimer}</p>
        </>
      )}
    </Page>
  );
}
