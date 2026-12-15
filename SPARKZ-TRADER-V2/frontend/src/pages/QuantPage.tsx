import { useCallback, useEffect, useState } from "react";
import { ErrorBox, KeyValues, Loading, Page, PageHeader, Panel, Table, inputCls } from "../components/ui";
import { Dict, get } from "../services/api";

/** SPARKZ QUANT — quantitative market intelligence. Numbers only; SHADOW MODE. */
const DEC_CLS: Record<string, string> = { BUY: "text-accent-up border-accent-up", SELL: "text-accent-down border-accent-down", WAIT: "text-accent-warn border-accent-warn", NO_TRADE: "text-base-muted border-base-border" };
const DIR_CLS: Record<string, string> = { BULLISH: "text-accent-up", BEARISH: "text-accent-down", NEUTRAL: "text-base-muted", CONFLICTING: "text-accent-warn", UNAVAILABLE: "text-base-muted" };
const lbl = (s: unknown) => (s == null || s === "" ? "—" : String(s).replace(/_/g, " "));
const n = (v: unknown, d = 2) => (typeof v === "number" && Number.isFinite(v) ? v.toFixed(d) : "—");
const pct = (v: unknown, d = 0) => (typeof v === "number" && Number.isFinite(v) ? `${(v * 100).toFixed(d)}%` : "—");

export default function QuantPage() {
  const [symbol, setSymbol] = useState("XAUUSD");
  const [d, setD] = useState<Dict | null>(null);
  const [c, setC] = useState<Dict | null>(null);
  const [st, setSt] = useState<Dict | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const load = useCallback(() => {
    get(`/api/quant/consolidated?symbol=${encodeURIComponent(symbol)}`).then((x) => { setC(x); setErr(null); }).catch((e) => setErr((e as Error).message));
    get(`/api/quant/intelligence?symbol=${encodeURIComponent(symbol)}`).then(setD).catch((e) => setErr((e as Error).message));
  }, [symbol]);
  useEffect(() => { load(); const i = setInterval(load, 30000); return () => clearInterval(i); }, [load]);
  useEffect(() => { get("/api/quant/study").then(setSt).catch(() => setSt(null)); }, []);
  const v: Dict = d?.volatility ?? {}, tr: Dict = d?.trend ?? {}, s: Dict = d?.statistics ?? {}, sw: Dict = d?.swings ?? {};
  const pr: Dict = d?.probability ?? {}, an: Dict = d?.analogues ?? {}, pl: Dict = d?.plan ?? {}, w: Dict = d?.wait ?? {};
  const reg: Dict = d?.regime ?? {};
  const cmp: Dict = st?.comparison_XAUUSD_1h ?? {};
  return (
    <Page>
      <PageHeader title="SPARKZ QUANT — quantitative market intelligence" subtitle="Direction, regime, volatility, swings and statistics computed from numbers only (no chart is read). SHADOW MODE: research assessments, never executed."
        right={<input className={`${inputCls} w-32`} value={symbol} onChange={(e) => setSymbol(e.target.value.toUpperCase())} aria-label="Symbol" />} />
      <ErrorBox error={err} />
      {!d && !err && <Loading what="Calculating" />}
      {d && (<>
        <div className="grid gap-4 lg:grid-cols-3">
          <Panel title="Final decision">
            <div className={`border-2 ${DEC_CLS[d.decision] ?? ""} p-4 text-center`}>
              <div className="stat-label">{d.instrument} · {d.timeframe} · {lbl(d.status)}</div>
              <div className={`text-4xl font-bold tracking-wide ${(DEC_CLS[d.decision] ?? "").split(" ")[0]}`}>{lbl(d.decision)}</div>
              <div className="text-sm mt-1">{lbl(d.strength)} {d.evidence ? `(score ${d.evidence.score > 0 ? "+" : ""}${d.evidence.score})` : ""}</div>
              <div className="text-[11px] text-base-muted mt-1">reason <b>{d.reason_code}</b> · horizon {d.horizon}</div>
            </div>
            <p className="text-sm mt-3">{d.explanation}</p>
            <p className="text-[11px] text-base-muted mt-2">{d.governance?.execution}. {d.governance?.risk_manager}. DEMO AUTO {d.governance?.demo_auto}; LIVE {d.governance?.live}.</p>
          </Panel>
          <Panel title="Market direction and regime">
            <KeyValues items={[
              ["Live instrument", `${d.instrument} · ${n(d.price, 3)} · feed ${d.feed ?? "—"}`],
              ["Market direction", <span className={DIR_CLS[d.direction] ?? ""}>{lbl(d.direction)}</span>],
              ["Market regime", `${lbl(reg.display)} (${(reg.labels ?? []).map(lbl).join(", ") || "—"})`],
              ["Trend classification", lbl(tr.state)],
              ["Invalidated by", reg.invalidated_by ?? "—"],
              ["Data quality", `${lbl(d.data_quality?.quality)}${d.data_quality?.age_seconds != null ? ` · last candle ${Math.round(d.data_quality.age_seconds / 60)} min ago` : ""}`],
            ]} />
          </Panel>
          <Panel title="Consolidated intelligence">
            {c ? (<>
              <Table head={["Engine", "View", "Signal"]} rows={(c.engines ?? []).map((e: Dict) => [lbl(e.engine), <span className={DIR_CLS[e.direction] ?? ""}>{lbl(e.direction)}</span>, e.actionable ? lbl(e.decision) : "—"])} />
              <div className={`mt-2 font-semibold ${(DEC_CLS[c.final] ?? "").split(" ")[0]}`}>Final assessment: {lbl(c.final)}</div>
              <p className="text-xs mt-1">{c.why}</p>
              <p className="text-[11px] text-base-muted mt-1">{c.independence_note}{c.measured_agreement ? ` · measured: candle/chart vs quant same direction ${pct(c.measured_agreement.same_direction_share)} (correlation ${n(c.measured_agreement.correlation)})` : ""}</p>
            </>) : <p className="text-sm text-base-muted">Loading…</p>}
          </Panel>
        </div>

        {d.decision === "WAIT" && d.wait && (
          <Panel title="What is needed">
            <KeyValues items={[["Preferred bias", <span className={DIR_CLS[w.preferred_bias] ?? ""}>{lbl(w.preferred_bias)}</span>],
              ["Condition", w.condition], ["Timeframe", w.timeframe], ["Invalidation", w.invalidation],
              ["Current evidence", (w.evidence ?? []).join(" · ") || "none"]]} />
          </Panel>)}

        <div className="grid gap-4 lg:grid-cols-3">
          <Panel title="Volatility">
            <KeyValues items={[["Level", lbl(v.level)], ["Dynamics", lbl(v.dynamics)], ["ATR (14)", n(v.atr, 3)],
              ["Realised vol (20)", pct(v.realised_vol_20, 3)], ["EWMA vol", pct(v.ewma_vol, 3)], ["Annualised", pct(v.annualised, 1)],
              ["Parkinson / GK / RS", `${pct(v.parkinson, 3)} / ${pct(v.garman_klass, 3)} / ${pct(v.rogers_satchell, 3)}`],
              ["Percentile (own history)", pct(v.percentile)], ["Expected move (horizon)", n(v.expected_move_next_h, 2)]]} />
          </Panel>
          <Panel title="Trend mathematics">
            <KeyValues items={[["Normalised slope 20 / 50 / 100", `${n(tr.tz20)} / ${n(tr.tz50)} / ${n(tr.tz100)}`],
              ["Regression fit R² (50)", n(tr.r2_50)], ["Efficiency 20 / 50", `${n(tr.er20)} / ${n(tr.er50)}`],
              ["Rate of change 20 / 50", `${pct(tr.roc_20, 2)} / ${pct(tr.roc_50, 2)}`], ["Persistence (20)", n(tr.persist20)],
              ["Price vs EMA20 (ATR)", n(tr.ma_fast_atr)], ["Distance from regression (σ)", n(tr.dev_reg50)]]} />
          </Panel>
          <Panel title="Statistics and swings">
            <KeyValues items={[["Z-score 20 / 100", `${n(s.z20)} / ${n(s.z100)}`], ["Percentile in 250", pct(s.pct250)],
              ["Momentum t (20)", n(s.mom_t20)], ["Autocorrelation / variance ratio", `${n(s.ac1_250, 3)} / ${n(s.vr5_250)}`],
              ["Drawdown from 250 high", pct(s.dd250, 1)], ["Swing structure", sw.structure ?? "—"],
              ["Last swing high", sw.last_high ? `${n(sw.last_high.price, 3)} (${sw.last_high.label ?? "first"})` : "—"],
              ["Last swing low", sw.last_low ? `${n(sw.last_low.price, 3)} (${sw.last_low.label ?? "first"})` : "—"]]} />
          </Panel>
        </div>

        <div className="grid gap-4 lg:grid-cols-3">
          <Panel title="Probability">
            {pr.status === "VALIDATED"
              ? <KeyValues items={[["Upward", pct(pr.up)], ["Downward", pct(pr.down)], ["Sideways", pct(pr.sideways)], ["Horizon", pr.horizon], ["Outcome", pr.outcome]]} />
              : <div><div className="text-lg font-semibold text-accent-warn">PROBABILITY NOT YET VALIDATED</div>
                  <p className="text-xs text-base-muted mt-1">Models: up {pr.why?.up}, down {pr.why?.down}. A probability is shown only after out-of-sample validation and the owner's approval.</p></div>}
          </Panel>
          <Panel title="Historical analogues">
            {an.available ? <KeyValues items={[["Comparable observations", `${an.n} of ${an.pool}`],
              ["Criteria", `${an.criteria?.features?.length} features · regime ${lbl(an.criteria?.regime)} · max distance ${an.criteria?.max_distance}`],
              ["Outcomes (after costs)", `up ${an.outcomes?.up_after_costs} · down ${an.outcomes?.down_after_costs} · sideways ${an.outcomes?.sideways}`],
              ["Avg favourable / adverse (long, ATR)", `${n(an.avg_favourable_long_atr)} / ${n(an.avg_adverse_long_atr)}`],
              ["Horizon · cost", `${an.horizon_candles} candles · ${an.cost_assumed}`]]} /> : <p className="text-sm text-base-muted">{an.detail}</p>}
            {an.limitations && <p className="text-[11px] text-base-muted mt-2">{an.limitations.join("; ")}.</p>}
          </Panel>
          <Panel title="Trade plan">
            {d.plan ? <KeyValues items={[["Side", lbl(pl.side)], ["Entry zone", `${n(pl.entry_zone?.[0], 3)} – ${n(pl.entry_zone?.[1], 3)}`],
              ["Stop loss", `${n(pl.stop_loss, 3)} · ${pl.structural_invalidation}`], ["Targets", (pl.take_profit ?? []).map((x: number) => n(x, 3)).join(" / ")],
              ["Risk : reward", pl.risk_reward], ["Expiry", pl.expires_at], ["Holding", pl.holding_horizon],
              ["Sizing", pl.sizing?.detail ?? "—"], ["Broker spec", d.broker_spec]]} /> : <p className="text-sm text-base-muted">No plan without a directional view.</p>}
          </Panel>
        </div>

        <Panel title="Evidence (one vote per correlated family)">
          <Table head={["Family", "Vote", "Why"]} empty="No votes." rows={(d.evidence?.votes ?? []).map((e: Dict) => [e.family, <span className={e.points > 0 ? "text-accent-up" : e.points < 0 ? "text-accent-down" : ""}>{e.points > 0 ? "+" : ""}{e.points}</span>, e.why])} />
          <p className="text-[11px] text-base-muted mt-2">{d.evidence?.note}</p>
        </Panel>

        {st && (<Panel title="Research evidence (out of sample)">
          <Table head={["Market", "TF", "Horizon", "P(up) status", "Brier skill", "P(down) status", "Brier skill"]}
            rows={(st.forecasts ?? []).map((f: Dict) => [f.symbol, f.timeframe, f.horizon, lbl(f.up?.logistic?.status), n(f.up?.logistic?.bss, 4), lbl(f.dn?.logistic?.status), n(f.dn?.logistic?.bss, 4)])} />
          {cmp.period && <Table head={["Approach (XAUUSD 1h)", "Trades", "Win", "Expectancy (R)", "95% CI", "PF", "Max DD (R)"]}
            rows={Object.entries(cmp).filter(([, x]: [string, any]) => x && typeof x === "object" && "trades" in x).map(([k, x]: [string, any]) => [lbl(k), x.trades, pct(x.win_rate),
              n(x.expectancy_r?.mean, 3), `${n(x.expectancy_r?.ci95?.[0], 3)} … ${n(x.expectancy_r?.ci95?.[1], 3)}`, n(x.profit_factor), n(x.max_drawdown_r, 1)])} />}
          <p className="text-[11px] text-base-muted mt-2">Same candles, costs and execution for every approach ({cmp.period?.[0]?.slice(0, 10)} – {cmp.period?.[1]?.slice(0, 10)}). Nothing here claims an edge unless its interval is above zero.</p>
        </Panel>)}
      </>)}
      <p className="text-[10px] text-base-muted mt-4 tracking-wide">C-SPARKZ EMPIRE · SPARKZ QUANT · shadow mode</p>
    </Page>
  );
}
