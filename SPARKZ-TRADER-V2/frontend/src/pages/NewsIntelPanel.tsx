import { useCallback, useEffect, useState } from "react";
import { ErrorBox, Panel } from "../components/ui";
import { Dict, get, post } from "../services/api";

/** AI NEWS INTELLIGENCE: the release, the market's reaction and the engine's BUY / SELL / WAIT / NO TRADE. */
const FIG: [string, string][] = [["cpi_mm", "Headline CPI m/m"], ["cpi_yy", "Headline CPI y/y"], ["core_cpi_mm", "Core CPI m/m"], ["core_cpi_yy", "Core CPI y/y"]];
const DEC_CLS: Record<string, string> = { BUY: "text-accent-up border-accent-up", SELL: "text-accent-down border-accent-down", WAIT: "text-accent-warn border-accent-warn", NO_TRADE: "text-base-muted border-base-border" };
const NA = <span className="text-base-muted">DATA UNAVAILABLE</span>;
const KIND: Record<string, string> = { OFFICIAL_BLS_ACTUAL: "official BLS actual", OWNER_ENTERED_ACTUAL: "entered by you", PROVIDER_ACTUAL: "provider actual (not official)",
  PROVIDER_CONSENSUS: "provider consensus", REFERENCE_ESTIMATE: "reference estimate (not consensus)", PREVIOUS_PUBLISHED: "previous published", PREVIOUS_REVISED: "revised previous" };

function useNow(ms = 1000) { const [n, set] = useState(Date.now()); useEffect(() => { const t = setInterval(() => set(Date.now()), ms); return () => clearInterval(t); }, [ms]); return n; }
const pct = (v: unknown) => (v == null || v === "" ? null : typeof v === "number" ? `${v > 0 ? "+" : ""}${v}%` : String(v));

function countdown(iso: string, now: number): string {
  const s = Math.round((new Date(iso).getTime() - now) / 1000);
  const a = Math.abs(s), h = Math.floor(a / 3600), m = Math.floor((a % 3600) / 60), sec = a % 60;
  const t = `${h ? `${h}h ` : ""}${m}m ${String(sec).padStart(2, "0")}s`;
  return s >= 0 ? `in ${t}` : `${t} ago`;
}
function local(iso: string | null | undefined, tz: string) {
  if (!iso) return "—";
  try { return new Date(iso).toLocaleTimeString("en-GB", { timeZone: tz, hour: "2-digit", minute: "2-digit", second: "2-digit" }); } catch { return iso; }
}

export default function NewsIntelPanel({ compact = false }: { compact?: boolean }) {
  const [s, setS] = useState<Dict | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const now = useNow();
  const load = useCallback(() => { get("/api/news/intel").then((d) => { setS(d.session); setErr(null); }).catch((e) => setErr((e as Error).message)); }, []);
  useEffect(() => { load(); const t = setInterval(load, 5000); return () => clearInterval(t); }, [load]);
  if (err) return <Panel title="AI news intelligence"><ErrorBox error={err} /></Panel>;
  if (!s) return <Panel title="AI news intelligence"><p className="text-sm text-base-muted">No scheduled US CPI release in the next 8 days.</p></Panel>;
  const tz = s.display_tz ?? "Africa/Lagos";
  const d: Dict = s.decision ?? {};
  const a: Dict = s.analysis ?? {};
  const r: Dict = s.reaction ?? {};
  const q: Dict = s.quote ?? {};
  return (
    <Panel title="AI news intelligence" right={<span className="text-xs text-base-muted">mode <b className="text-base-text">{s.mode}</b> · phase <b className="text-base-text">{(s.phase ?? "").replace(/_/g, " ")}</b></span>}>
      {s.mode_note && <p className="text-xs text-accent-warn mb-2">{s.mode_note}</p>}
      <div className="grid gap-4 lg:grid-cols-3">
        <div>
          <div className="stat-label">Event</div>
          <div className="text-lg font-semibold">{s.title}</div>
          <div className="text-sm text-base-muted">{s.release_local} ({tz}) · {s.release_new_york}</div>
          <div className="mt-2 text-2xl font-mono-nums">{countdown(s.release, now)}</div>
          <div className="text-xs text-base-muted mt-1">{s.currency} · importance {s.importance} · reference month {s.reference_month}</div>
          <div className={`text-xs mt-1 ${s.schedule_check?.verified ? "text-accent-up" : "text-accent-warn"}`}>BLS schedule: {s.schedule_check ? `${s.schedule_check.verified ? "VERIFIED" : "NOT VERIFIED"} - ${s.schedule_check.detail}` : "not checked yet"}</div>
        </div>
        <div className={`border-2 ${DEC_CLS[d.decision] ?? ""} p-3 flex flex-col items-center justify-center text-center`}>
          <div className="stat-label">AI decision · XAUUSD</div>
          <div className={`text-4xl font-bold tracking-wide ${(DEC_CLS[d.decision] ?? "").split(" ")[0]}`}>{(d.decision ?? "—").replace("_", " ")}</div>
          <div className="text-sm mt-1">{d.confidence ? `${d.confidence} CONFIDENCE` : "no confidence level (no trade signal)"}</div>
          <div className="text-[11px] text-base-muted mt-1">analysed {local(d.analysis_time, tz)} · valid until {local(d.expires_at, tz)}</div>
          {d.pathway && <div className="text-xs mt-1">pathway <b>{d.pathway.replace(/_/g, " ")}</b>{d.signal_type === "PRICE_ACTION" ? " · price-action signal, not a news surprise" : ""}</div>}
          {d.reason_code && <div className="text-[11px] mt-1">signal reason <b>{d.reason_code}</b>: {d.reason_text}</div>}
        </div>
        <div>
          <div className="stat-label">Live market (MT5)</div>
          {s.feed_status && <FeedStatus f={s.feed_status} tz={tz} />}
          {q.unavailable ? <p className="text-sm text-accent-warn">{q.unavailable}</p> : (
            <div className="text-sm space-y-0.5">
              <div>Gold <b className="font-mono-nums">{q.bid} / {q.ask}</b> · spread {q.spread}{r.spread_ratio != null && ` (${r.spread_ratio}x normal)`}</div>
              <div>Since the pre-release reference {r.reference_price ?? "—"}: <b>{r.direction ?? "—"}</b> {r.move != null && `${r.move > 0 ? "+" : ""}${r.move} (${r.move_atr} ATR)`}</div>
              <div>Volatility: {r.volatility != null ? `${r.volatility}x M5 ATR biggest minute` : "—"} · ATR M5 {r.atr_m5 ?? "—"}</div>
              <div>DXY: {s.dxy?.status === "AVAILABLE" ? `${s.dxy.direction} ${s.dxy.move}` : NA}</div>
              <div>Treasury yields: {NA}</div>
              <div className="text-[11px] text-base-muted">{q.source} · {q.age_s != null ? `${q.age_s}s old` : ""}</div>
            </div>)}
        </div>
      </div>

      <div className="mt-4 overflow-x-auto">
        <table className="w-full text-sm">
          <thead><tr className="text-left text-base-muted text-xs"><th className="py-1">Figure</th><th>Actual</th><th>Forecast</th><th>Previous</th><th>Surprise</th></tr></thead>
          <tbody>{FIG.map(([k, n]) => { const f: Dict = s.figures?.[k] ?? {}; const x: Dict = a.figures?.[k] ?? {}; return (
            <tr key={k} className="border-t border-base-border/60 align-top">
              <td className="py-1.5">{n}</td>
              <td><b>{pct(f.actual) ?? NA}</b><div className="text-[10px] text-base-muted">{f.actual_kind ? `${KIND[f.actual_kind] ?? f.actual_kind} · ` : ""}{f.actual_source ?? ""}{f.actual_time ? ` · ${local(f.actual_time, tz)}` : ""}</div></td>
              <td>{pct(f.forecast) ?? NA}<div className={`text-[10px] ${f.forecast_kind === "REFERENCE_ESTIMATE" ? "text-accent-warn" : "text-base-muted"}`}>{f.forecast_kind ? `${KIND[f.forecast_kind]} · ` : ""}{f.forecast_source ?? ""}{f.forecast_retrieved_at ? ` · ${String(f.forecast_retrieved_at).startsWith("read") ? f.forecast_retrieved_at : local(f.forecast_retrieved_at, tz)}` : ""}</div></td>
              <td>{pct(f.previous) ?? NA}<div className="text-[10px] text-base-muted">{f.previous_kind ? `${KIND[f.previous_kind]} · ` : ""}{f.previous_source ?? ""}</div>
                {f.previous_revised && <div className="text-[10px]">{KIND.PREVIOUS_REVISED}: <b>{pct(f.previous_revised.value)}</b>{f.previous_revised.changed ? " (changed)" : " (unchanged)"} · BLS</div>}</td>
              <td className={x.policy === "hawkish" ? "text-accent-down" : x.policy === "dovish" ? "text-accent-up" : ""}>{x.status ?? "—"}{x.policy && x.policy !== "neutral" ? ` (${x.policy})` : ""}</td>
            </tr>); })}</tbody>
        </table>
        {s.meta?.revision && <p className="text-xs text-base-muted mt-1">Revision: last month's headline m/m {s.meta.revision.changed ? `revised from ${s.meta.revision.was}% to ${s.meta.revision.now}%` : "not revised"}.</p>}
        {!s.consensus_verified && <p className="text-xs text-accent-warn mt-1">Forecasts shown are pre-release reference estimates, not a verified calendar consensus.</p>}
        {s.discrepancy && <p className="text-xs text-accent-down mt-1">Sources disagree: {s.discrepancy}</p>}
      </div>

      <div className="grid gap-4 lg:grid-cols-2 mt-4">
        <div>
          <div className="stat-label mb-1">AI interpretation · {a.scenario ?? "—"}{a.strength ? ` (${a.strength})` : ""}</div>
          <p className="text-sm">{a.summary ?? "Waiting for the release."}</p>
          {a.scenario && a.scenario !== "INCOMPLETE" && <ul className="text-sm mt-2 space-y-0.5">
            <li>Gold: <b>{a.gold ? `tends ${a.gold}` : "no directional reading"}</b></li>
            <li>US dollar: <b>{a.usd ? `tends ${a.usd}` : "no directional reading"}</b></li>
            <li>EURUSD: <b>{a.eurusd ? `tends ${a.eurusd}` : "no directional reading"}</b></li>
          </ul>}
          {(a.details ?? []).length > 0 && <ul className="text-xs text-base-muted mt-2 list-disc pl-4">{a.details.map((x: string) => <li key={x}>{x}</li>)}</ul>}
          <p className="text-[11px] text-base-muted mt-2">{a.core_weight_note}</p>
        </div>
        <div>
          <div className="stat-label mb-1">Why this decision</div>
          <ul className="text-sm list-disc pl-4 space-y-0.5">{(d.reasons ?? []).map((x: string) => <li key={x}>{x}</li>)}</ul>
          {(d.against ?? []).length > 0 && <><div className="stat-label mt-2 mb-1">Evidence against</div>
            <ul className="text-sm list-disc pl-4 text-accent-warn">{d.against.map((x: string) => <li key={x}>{x}</li>)}</ul></>}
          {(d.invalidation ?? []).length > 0 && <><div className="stat-label mt-2 mb-1">Invalidated if</div>
            <ul className="text-xs list-disc pl-4 text-base-muted">{d.invalidation.map((x: string) => <li key={x}>{x}</li>)}</ul></>}
          {d.plan && <p className="text-xs mt-2">Illustrative levels: entry ≈ {d.plan.entry}, stop {d.plan.stop} (risk {d.plan.risk}). {d.plan.note}</p>}
          <p className="text-[11px] text-base-muted mt-2">{d.strategy_status}</p>
        </div>
      </div>

      {d.paths && <Pathways d={d} />}

      {d.evidence && <div className="mt-4">
        <div className="stat-label mb-1">Evidence, judged separately</div>
        <table className="w-full text-xs"><tbody>{Object.entries(d.evidence).map(([k, v]: [string, any]) => (
          <tr key={k} className="border-t border-base-border/50"><td className="py-1 pr-2 capitalize">{k.replace(/_/g, " ")}</td>
            <td className={`pr-2 font-semibold ${v.status === "CONFIRMS" ? "text-accent-up" : v.status === "CONTRADICTS" || v.status === "ABNORMAL" ? "text-accent-down" : v.status === "DATA UNAVAILABLE" ? "text-base-muted" : ""}`}>{v.status}</td>
            <td className="text-base-muted">{v.detail}</td></tr>))}</tbody></table>
      </div>}

      {!compact && <>
        <div className="mt-4">
          <div className="stat-label mb-1">Signal history (when and why the conclusion changed)</div>
          <table className="w-full text-xs">
            <tbody>{(s.history ?? []).slice().reverse().map((h: Dict, i: number) => (
              <tr key={i} className="border-t border-base-border/50 align-top">
                <td className="py-1 pr-2 whitespace-nowrap font-mono-nums">{local(h.time, tz)}</td>
                <td className="pr-2">{(h.phase ?? "").replace(/_/g, " ")}</td>
                <td className={`pr-2 font-semibold ${(DEC_CLS[h.decision] ?? "").split(" ")[0]}`}>{h.decision}{h.confidence ? ` (${h.confidence})` : ""}</td>
                <td className="pr-2">{h.transition ? <b>{h.transition.replace("->", "→")}</b> : ""}</td>
                <td className="pr-2">{h.pathway ? h.pathway.replace(/_/g, " ") : h.scenario ?? ""}</td>
                <td className="pr-2 font-mono-nums text-[10px]">{h.reason_code ?? ""}</td>
                <td>{h.why}</td>
              </tr>))}</tbody>
          </table>
        </div>
        {(s.shadow ?? []).length > 0 && <div className="mt-4">
          <div className="stat-label mb-1">Hypothetical signals (recorded only, no order sent)</div>
          <table className="w-full text-xs"><thead><tr className="text-left text-base-muted"><th className="py-1">Time</th><th>Signal</th><th>Pathway</th><th>Entry ref</th><th>Invalidation</th><th>Best</th><th>Worst</th><th>Status</th></tr></thead>
            <tbody>{s.shadow.slice().reverse().map((x: Dict, i: number) => (
              <tr key={i} className="border-t border-base-border/50"><td className="py-1 font-mono-nums">{local(x.time, tz)}</td>
                <td className={(DEC_CLS[x.decision] ?? "").split(" ")[0]}>{x.decision}</td><td>{(x.pathway ?? "").replace(/_/g, " ")}</td>
                <td>{x.entry_reference}</td><td>{x.invalidation ?? "—"}</td><td>{x.best}</td><td>{x.worst}</td><td>{x.status}</td></tr>))}</tbody></table>
        </div>}
        <div className="mt-4 grid gap-4 lg:grid-cols-2">
          <div>
            <div className="stat-label mb-1">Market snapshots</div>
            <table className="w-full text-xs"><tbody>{Object.values(s.snapshots ?? {}).map((x: any) => (
              <tr key={x.label} className="border-t border-base-border/50"><td className="py-1 pr-2">{x.label}</td><td className="pr-2 font-mono-nums">{local(x.taken_at, tz)}</td>
                <td className="font-mono-nums">{x.prices?.XAUUSD?.mid ?? x.prices?.XAUUSD?.unavailable ?? "—"}</td><td className="text-base-muted">{x.reconstructed ? "from the 1m candle" : "live"}</td></tr>))}</tbody></table>
          </div>
          <ManualActuals sid={s.id} onDone={load} />
        </div>
        <div className="mt-4">
          <div className="stat-label mb-1">Event log</div>
          <div className="max-h-64 overflow-y-auto"><table className="w-full text-xs"><tbody>{(s.log ?? []).slice().reverse().map((x: Dict, i: number) => (
            <tr key={i} className="border-t border-base-border/50 align-top"><td className="py-1 pr-2 whitespace-nowrap font-mono-nums">{local(x.time, tz)}</td>
              <td className="pr-2 uppercase text-base-muted">{x.kind}</td><td>{x.text}</td></tr>))}</tbody></table></div>
        </div>
        <p className="text-[11px] text-base-muted mt-3">Deterministic engine: the news gives a hypothesis, the market reaction must confirm it. Confidence levels are labels, not probabilities (no historical calibration yet). Not a promise of profit; the news strategy is unvalidated and never trades real money. BLS polls: {(s.bls_polls ?? []).map((p: Dict) => `${local(p.at, tz)} ${p.result}`).join(" · ") || "none yet"}.</p>
      </>}
    </Panel>
  );
}

function FeedStatus({ f, tz }: { f: Dict; tz: string }) {
  const tone = f.fresh ? "text-accent-up border-accent-up/60" : f.connection === "CONNECTED" ? "text-accent-warn border-accent-warn/60" : "text-accent-down border-accent-down/60";
  return (
    <div className={`border ${tone} px-2 py-1.5 mb-2 text-xs`}>
      <div className="font-semibold">Gold feed: {f.connection ?? "—"} · {f.fresh ? "FRESH" : "STALE / NOT USABLE"}</div>
      <div className="text-base-text">symbol <b>{f.broker_symbol ?? "none"}</b>{f.robot_feed_reports_as ? ` (as ${f.robot_feed_reports_as})` : ""} · bid {f.bid ?? "—"} · ask {f.ask ?? "—"} · spread {f.spread ?? "—"}</div>
      <div className="text-base-muted">last tick {local(f.last_tick_time, tz)} ({f.tick_time_age_s ?? "—"} s old) · received {local(f.last_update, tz)} ({f.tick_age_s ?? "—"} s ago)</div>
      <div className="text-base-muted">latest M1 candle {local(f.last_m1_candle, tz)} ({f.m1_age_s ?? "—"} s) · {f.m1_candles ?? 0} M1 candles</div>
      {!f.fresh && <div className="mt-0.5">{f.why}{f.why && f.connection !== "CONNECTED" ? " · run CHECK_MT5_FEED.bat on the PC" : ""}</div>}
    </div>
  );
}

function ManualActuals({ sid, onDone }: { sid: string; onDone: () => void }) {
  const [v, setV] = useState<Dict>({ source: "bls.gov CPI news release" });
  const [msg, setMsg] = useState<string | null>(null);
  const send = async () => {
    const body: Dict = { source: String(v.source ?? "").trim() };
    if (!body.source) { setMsg("enter where the figures come from"); return; }
    for (const [k, n] of FIG) {
      if (v[k] === undefined || String(v[k]).trim() === "") continue;
      const x = Number(String(v[k]).replace(",", "."));
      if (!Number.isFinite(x) || Math.abs(x) > 50) { setMsg(`${n}: type a percentage such as 0.3 or -0.1`); return; }
      body[k] = x;
    }
    if (Object.keys(body).length === 1) { setMsg("enter at least one figure"); return; }
    try { await post(`/api/news/intel/${sid}/actuals`, body); setMsg("saved: labelled as entered by you"); onDone(); } catch (e) { setMsg((e as Error).message); }
  };
  return (
    <div>
      <div className="stat-label mb-1">Enter the official figures yourself (only if the BLS feed fails)</div>
      <div className="grid grid-cols-2 gap-1">
        {FIG.map(([k, n]) => <label key={k} className="text-xs">{n} %<input value={v[k] ?? ""} onChange={(e) => setV({ ...v, [k]: e.target.value })} className="w-full bg-base-bg border border-base-border px-1 py-0.5" inputMode="decimal" /></label>)}
      </div>
      <label className="text-xs block mt-1">Source<input value={v.source} onChange={(e) => setV({ ...v, source: e.target.value })} className="w-full bg-base-bg border border-base-border px-1 py-0.5" /></label>
      <button onClick={send} className="mt-1 text-xs px-2.5 py-1 border border-base-border hover:bg-base-tint">Save official figures</button>
      {msg && <span className="text-xs ml-2">{msg}</span>}
    </div>
  );
}

function PathBox({ title, p, extra }: { title: string; p: Dict; extra?: React.ReactNode }) {
  const ok = p.status === "CONFIRMED" || p.decision === "BUY" || p.decision === "SELL";
  return (
    <div className={`border px-2 py-1.5 ${ok ? "border-accent-up/60" : "border-base-border/70"}`}>
      <div className="stat-label">{title}</div>
      <div className="text-sm font-semibold">{p.bias ?? (p.status === "CONFIRMED" ? `${p.direction} confirmed` : p.direction ? `${p.direction}: not confirmed` : "not confirmed")}</div>
      {p.code && <div className="text-[10px] font-mono-nums">{p.code}</div>}
      {extra}
      {(p.supporting ?? []).length > 0 && <ul className="text-[11px] list-disc pl-4 text-accent-up/90">{p.supporting.map((x: string) => <li key={x}>{x}</li>)}</ul>}
      {(p.conflicting ?? []).length > 0 && <ul className="text-[11px] list-disc pl-4 text-accent-warn">{p.conflicting.map((x: string) => <li key={x}>{x}</li>)}</ul>}
    </div>
  );
}

function Pathways({ d }: { d: Dict }) {
  const st: Dict = d.structure ?? {};
  const q: Dict = d.data_quality ?? {};
  return (
    <div className="mt-4">
      <div className="grid gap-2 lg:grid-cols-3">
        <PathBox title="Macro news bias" p={d.paths.macro} extra={<div className="text-[11px]">macro path: {d.paths.macro.decision}</div>} />
        <PathBox title="Post-news momentum" p={d.paths.momentum} />
        <PathBox title="Reversal analysis" p={d.paths.reversal} extra={d.paths.reversal.checks && <div className="text-[11px]">{Object.entries(d.paths.reversal.checks).map(([k, v]: [string, any]) => `${v.ok ? "✓" : "✗"} ${k.replace(/_/g, " ")}`).join(" · ")}</div>} />
      </div>
      <div className="grid gap-2 lg:grid-cols-3 mt-2 text-xs">
        <div className="border border-base-border/70 px-2 py-1.5">
          <div className="stat-label">Market structure</div>
          {st.available ? <>
            <div>phase <b>{(st.phase ?? "").replace(/_/g, " ")}</b> · swings {st.swings?.sequence} · trend {st.trend}</div>
            <div>initial impulse {st.impulse?.direction} {st.impulse?.size_atr} ATR · max up {st.max_up} · max down {st.max_down}</div>
            <div>break of structure {st.bos ?? "none"} · change of character {st.choch ?? "none"} · sweep {st.liquidity_sweep ? "yes" : "no"} · failed breakout {st.failed_breakout ? "yes" : "no"}</div>
            <div>retest held {st.retest_held ? "yes" : "no"} · impulse retraced {Math.round((st.impulse_retraced ?? 0) * 100)}% · M5 {st.m5_last ?? "—"} · M1 {(st.m1_last3 ?? []).join("/")}</div>
            {st.divergence && <div>RSI divergence {st.divergence}</div>}
          </> : <div className="text-base-muted">{st.why ?? "not available"}</div>}
        </div>
        <div className="border border-base-border/70 px-2 py-1.5">
          <div className="stat-label">Current market regime</div>
          <div className="text-sm font-semibold">{(d.regime ?? "UNKNOWN").replace(/_/g, " ")}</div>
          <div>volatility {st.volatility_state ?? "—"}</div>
        </div>
        <div className="border border-base-border/70 px-2 py-1.5">
          <div className="stat-label">Data freshness</div>
          <div>gold feed <b>{q.gold_feed}</b> · DXY {q.dxy} · yields {q.yields}</div>
          <div>forecasts: {q.forecasts}</div>
        </div>
      </div>
      {(d.conflicting ?? []).length > 0 && <div className="mt-2 text-xs"><span className="stat-label">Conflicting evidence: </span>{d.conflicting.join(" · ")}</div>}
      {(d.entry_conditions ?? []).length > 0 && <div className="mt-1 text-xs"><span className="stat-label">Entry conditions: </span>{d.entry_conditions.join(" · ")}</div>}
    </div>
  );
}
