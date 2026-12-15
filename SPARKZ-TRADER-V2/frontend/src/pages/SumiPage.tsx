import { useCallback, useEffect, useState } from "react";
import { ErrorBox, KeyValues, Loading, Page, PageHeader, Panel, Table, inputCls } from "../components/ui";
import { Dict, get } from "../services/api";

/** SPARKZ UNIFIED MARKET INTELLIGENCE — every engine on one snapshot, grouped evidence, one decision. */
const DEC_CLS: Record<string, string> = { BUY: "text-accent-up border-accent-up", SELL: "text-accent-down border-accent-down", WAIT: "text-accent-warn border-accent-warn", NO_TRADE: "text-base-muted border-base-border" };
const DIR_CLS: Record<string, string> = { BULLISH: "text-accent-up", BEARISH: "text-accent-down", NEUTRAL: "text-base-muted", MIXED: "text-accent-warn", UNAVAILABLE: "text-base-muted italic" };
const lbl = (s: unknown) => (s == null || s === "" ? "—" : String(s).replace(/_/g, " "));
const n = (v: unknown, d = 2) => (typeof v === "number" && Number.isFinite(v) ? v.toFixed(d) : "—");
const lagos = (iso: unknown) => { if (!iso) return "—"; try { return new Date(String(iso)).toLocaleString("en-GB", { timeZone: "Africa/Lagos", day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }); } catch { return String(iso); } };
const ENGINE_NAME: Record<string, string> = { validated_strategy: "Validated strategy (daily)", quant: "Quantitative", candlestick: "Candlestick", momentum: "Momentum", chart_pattern: "Chart pattern", market_structure: "Market structure", news: "Economic news", cross_market: "Cross-market", historical: "Historical memory" };

export default function SumiPage() {
  const [symbol, setSymbol] = useState("XAUUSD");
  const [d, setD] = useState<Dict | null>(null);
  const [res, setRes] = useState<Dict | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const load = useCallback(() => {
    get(`/api/sumi/assessment?symbol=${encodeURIComponent(symbol)}`).then((x) => { setD(x); setErr(null); }).catch((e) => setErr((e as Error).message));
  }, [symbol]);
  useEffect(() => { load(); const i = setInterval(load, 30000); return () => clearInterval(i); }, [load]);
  useEffect(() => { get("/api/sumi/research").then(setRes).catch(() => setRes(null)); }, []);
  const lv: Dict = d?.live ?? {}, ev: Dict = d?.evidence ?? {}, w: Dict = d?.wait ?? {}, pl: Dict = d?.plan ?? {};
  const cmp: Dict = res?.comparison ?? {};
  const hist = (d?.engines ?? []).find((e: Dict) => e.engine === "historical");
  return (
    <Page>
      <PageHeader title="SPARKZ Unified Market Intelligence" subtitle="Every intelligence engine on the same market snapshot, evidence grouped so one price move is counted once, one deterministic decision. The orchestrator never places orders; the risk manager has the final say."
        right={<input className={`${inputCls} w-32`} value={symbol} onChange={(e) => setSymbol(e.target.value.toUpperCase())} aria-label="Symbol" />} />
      <ErrorBox error={err} />
      {!d && !err && <Loading what="Running all engines" />}
      {d && (<>
        <div className="grid gap-4 lg:grid-cols-3">
          <Panel title="Final decision">
            <div className={`border-2 ${DEC_CLS[d.decision] ?? ""} p-4 text-center`}>
              <div className="stat-label">{d.instrument} ({d.broker_symbol}) · manual signal mode</div>
              <div className={`text-4xl font-bold tracking-wide ${(DEC_CLS[d.decision] ?? "").split(" ")[0]}`}>{lbl(d.decision)}</div>
              <div className="text-[11px] text-base-muted mt-1">reason <b>{d.reason_code}</b> · {lagos(d.analysis_time)} Lagos · {d.seconds}s</div>
            </div>
            <p className="text-sm mt-3">{d.explanation}</p>
            <p className="text-[11px] text-base-muted mt-2">Orchestrator {d.governance?.orchestrator}; final authority: {d.governance?.final_authority}. New strategies {lbl(d.governance?.new_strategies)}; DEMO AUTO {d.governance?.demo_auto}; LIVE {d.governance?.live}. No LLM in any number or permission.</p>
          </Panel>
          <Panel title="Live market">
            <KeyValues items={[["Instrument", `${d.instrument} · broker ${d.broker_symbol}`], ["Price", n(lv.price, 3)],
              ["Bid / ask", `${n(lv.bid, 3)} / ${n(lv.ask, 3)}`], ["Spread", n(lv.spread, 3)],
              ["Session", `${lv.session?.name ?? "—"} (${lv.session?.local_time ?? ""} Lagos)`],
              ["Data quality", Object.entries(lv.quality ?? {}).map(([k, v]) => `${k} ${String(v).toLowerCase()}`).join(" · ")],
              ["Freshness", Object.entries(lv.freshness ?? {}).filter(([, v]) => v != null).map(([k, v]) => `${k} ${Math.round(Number(v) / 60)}m`).join(" · ")],
              ["Broker spec", lbl(d.snapshot_summary?.spec)], ["News mode", lbl(d.snapshot_summary?.news_mode)],
              ["Snapshot", d.snapshot]]} />
          </Panel>
          <Panel title="Final market assessment">
            <KeyValues items={[["Market regime", `${lbl(d.condition?.primary)} (${(d.condition?.all ?? []).map(lbl).join(", ")})`],
              ["Evidence lean", <span className={DIR_CLS[ev.lean] ?? ""}>{lbl(ev.lean)} ({lbl(ev.method)})</span>],
              ["Bullish scenario", d.scenarios?.bullish], ["Bearish scenario", d.scenarios?.bearish], ["Neutral scenario", d.scenarios?.neutral]]} />
            <p className="text-[11px] text-base-muted mt-2">{d.condition?.note}</p>
          </Panel>
        </div>

        {d.decision === "WAIT" && d.wait && (
          <Panel title="What is needed">
            <KeyValues items={[["Preferred direction", <span className={DIR_CLS[w.preferred_direction] ?? ""}>{lbl(w.preferred_direction ?? "none")}</span>],
              ["Conditions for entry", w.conditions], ["Confirmation", w.confirmation ?? "—"],
              ["Price level", w.level ? Object.entries(w.level).filter(([, v]) => v != null).map(([k, v]) => `${lbl(k)} ${Array.isArray(v) ? v.join("–") : v}`).join(" · ") : "—"],
              ["Timeframe", w.timeframe], ["Signal expiry", w.expires ? (String(w.expires).includes("T") ? `${lagos(w.expires)} Lagos` : w.expires) : "—"],
              ["Invalidation", Array.isArray(w.invalidation) ? w.invalidation.join("; ") : w.invalidation]]} />
          </Panel>)}

        <Panel title="Intelligence engines">
          <Table head={["Group", "Engine", "Status", "View", "Timeframe", "Horizon", "Validation", "Detail"]}
            rows={(d.engines ?? []).map((e: Dict) => [e.group, ENGINE_NAME[e.engine] ?? e.engine, lbl(e.status),
              <span className={DIR_CLS[e.direction] ?? ""}>{lbl(e.direction)}</span>, e.timeframe ?? "—", e.horizon ?? "—",
              <span className="text-xs">{e.validation}</span>,
              <span className="text-xs">{e.detail?.explanation ?? e.supporting?.[0] ?? e.conflicting?.[0] ?? ""}</span>])} />
        </Panel>

        <div className="grid gap-4 lg:grid-cols-2">
          <Panel title="Engine agreement (by evidence group)">
            <Table head={["Group", "View", "Engines", "Missing"]} rows={Object.entries(d.groups ?? {}).map(([g, v]: [string, any]) => [
              `${g} · ${v.name}`, <span className={DIR_CLS[v.direction] ?? ""}>{lbl(v.direction)}</span>,
              Object.entries(v.engines).map(([k, x]) => `${k} ${String(x).toLowerCase()}`).join(", "), v.missing.join(", ") || "—"])} />
            <div className="text-xs mt-2">Supporting bullish: {(ev.bullish_groups ?? []).join(", ") || "none"} · bearish: {(ev.bearish_groups ?? []).join(", ") || "none"} · missing information: {(ev.missing_groups ?? []).join(", ") || "none"}</div>
            {(ev.correlation_warnings ?? []).map((x: string, i: number) => <p key={i} className="text-xs text-accent-warn mt-1">⚠ {x}</p>)}
          </Panel>
          <Panel title="Timeframes">
            <Table head={["Engine", "Timeframe", "Horizon", "View"]} rows={(d.timeframes?.rows ?? []).map((r: Dict) => [ENGINE_NAME[r.engine] ?? r.engine, r.timeframe, r.horizon, <span className={DIR_CLS[r.direction] ?? ""}>{lbl(r.direction)}</span>])} />
            <p className={`text-xs mt-2 ${d.timeframes?.conflict ? "text-accent-warn" : "text-base-muted"}`}>{d.timeframes?.explanation}</p>
          </Panel>
        </div>

        <div className="grid gap-4 lg:grid-cols-2">
          <Panel title="Trade plan">
            {d.plan ? <KeyValues items={[["Direction", lbl(pl.direction)], ["Strategy", pl.strategy], ["Entry", `${n(pl.entry_zone?.[0], 3)} – ${n(pl.entry_zone?.[1], 3)}`],
              ["Entry trigger", pl.entry_trigger], ["Stop loss", n(pl.stop_loss, 3)], ["Take profit 1 / 2", `${n(pl.take_profit_1, 3)} / ${n(pl.take_profit_2, 3)}`],
              ["Risk : reward", pl.risk_reward], ["Position size", pl.position_size != null ? `${pl.position_size} lot` : (pl.sizing?.detail ?? "—")],
              ["Holding horizon", pl.holding_horizon], ["Signal expiry", `${lagos(pl.expiry)} Lagos`],
              ["Supporting", (pl.supporting ?? []).join("; ")], ["Conflicting", (pl.conflicting ?? []).join("; ") || "none"]]} />
              : <p className="text-sm text-base-muted">No plan: no eligible strategy has an actionable entry.</p>}
            {d.risk_authorisation && <Table head={["Risk check", "Result", "Detail"]} rows={d.risk_authorisation.checks.map((c: Dict) => [c.check, <span className={c.result === "FAIL" ? "text-accent-down" : c.result === "PASS" ? "text-accent-up" : "text-base-muted"}>{c.result}</span>, <span className="text-xs">{c.detail}</span>])} />}
          </Panel>
          <Panel title="Historical evidence">
            {hist && hist.direction !== "UNAVAILABLE" ? <KeyValues items={[["Comparable observations", `${hist.detail?.n} of ${hist.detail?.pool}`],
              ["Outcomes", `up ${hist.detail?.outcomes?.up_after_costs} · down ${hist.detail?.outcomes?.down_after_costs} · sideways ${hist.detail?.outcomes?.sideways}`],
              ["Horizon", hist.horizon], ["Method", hist.detail?.criteria?.distance], ["Validation", hist.validation]]} />
              : <p className="text-sm text-base-muted">{hist?.conflicting?.[0] ?? "Not available."}</p>}
            {d.shadow_signals?.length > 0 && <p className="text-xs mt-2">Shadow signals recorded now: {d.shadow_signals.map((s: Dict) => `${s.engine} ${s.side}`).join(", ")} (not traded).</p>}
          </Panel>
        </div>

        {cmp.period && (<Panel title="Before activation: identical-period comparison (XAUUSD)">
          <Table head={["System", "Trades", "/year", "Win", "Expectancy (R)", "95% CI", "PF", "Max DD (R)", "Sharpe"]}
            rows={Object.entries(cmp).filter(([, x]: [string, any]) => x && typeof x === "object" && "trades" in x).map(([k, x]: [string, any]) => [lbl(k), x.trades, x.per_year ?? "—", x.win_rate != null ? `${Math.round(x.win_rate * 100)}%` : "—",
              n(x.expectancy_r?.mean, 3), x.expectancy_r?.ci95 ? `${n(x.expectancy_r.ci95[0], 3)} … ${n(x.expectancy_r.ci95[1], 3)}` : "—", n(x.profit_factor), n(x.max_drawdown_r, 1), n(x.sharpe_annualised_from_trades)])} />
          <p className="text-[11px] text-base-muted mt-2">{cmp.period?.[0]?.slice(0, 10)} – {cmp.period?.[1]?.slice(0, 10)}. Shadow replay: {res?.shadow_replay?.runs} historical assessments — {Object.entries(res?.shadow_replay?.decisions ?? {}).map(([k, v]) => `${k} ${v}`).join(", ")}. The unified system is not claimed superior until validated forward.</p>
        </Panel>)}
      </>)}
      <p className="text-[10px] text-base-muted mt-4 tracking-wide">C-SPARKZ EMPIRE · SPARKZ Unified Market Intelligence · times shown in Africa/Lagos, stored in UTC</p>
    </Page>
  );
}
