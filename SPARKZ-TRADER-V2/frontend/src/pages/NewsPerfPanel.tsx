import { useEffect, useState } from "react";
import { ErrorBox, Panel } from "../components/ui";
import { Dict, get } from "../services/api";

/** AI NEWS PERFORMANCE: recorded events, the engine's decisions (LIVE) or research replays (REPLAY), what the
 *  market then did, and whether the decision held up. Everything missing is shown as INCOMPLETE. */
const DEC_CLS: Record<string, string> = { BUY: "text-accent-up", SELL: "text-accent-down", WAIT: "text-accent-warn", NO_TRADE: "text-base-muted" };
const ORIGIN: Record<string, string> = { LIVE_CAPTURE: "live capture", PRE_RELEASE_REFERENCE: "pre-release record", RETROSPECTIVE: "retrieved after the release" };

function lagos(iso?: string | null) {
  if (!iso) return "—";
  try { return new Date(iso).toLocaleString("en-GB", { timeZone: "Africa/Lagos", day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" }); } catch { return iso; }
}
const pct = (v: Dict | null | undefined) => (v?.value == null ? "—" : `${Math.round(v.value * 1000) / 10}%`);
const ci = (v: Dict | null | undefined) => (v?.ci95 ? ` (95% ${v.ci95.map((x: number) => Math.round(x * 1000) / 10).join("–")}%)` : "");

function Stat({ label, value, n, extra }: { label: string; value: string; n?: number; extra?: string }) {
  return (
    <div className="border border-base-border/70 px-2 py-1.5">
      <div className="stat-label">{label}</div>
      <div className="text-lg font-mono-nums">{value}</div>
      <div className="text-[10px] text-base-muted">{n != null ? `n = ${n}` : ""}{extra ? ` · ${extra}` : ""}</div>
    </div>
  );
}

function Summary({ s, title }: { s: Dict; title: string }) {
  const st: Dict = s.strategy ?? {};
  return (
    <div>
      <div className="stat-label mb-1">{title}</div>
      <div className="grid grid-cols-2 md:grid-cols-4 gap-2">
        <Stat label="Decisions assessed" value={String(s.assessed ?? 0)} n={s.decisions_total} extra={`${s.incomplete ?? 0} incomplete`} />
        <Stat label="BUY / SELL / WAIT / NO TRADE" value={`${s.counts?.BUY ?? 0} / ${s.counts?.SELL ?? 0} / ${s.counts?.WAIT ?? 0} / ${s.counts?.NO_TRADE ?? 0}`} />
        <Stat label="Directional accuracy" value={pct(s.directional_accuracy)} n={s.directional_accuracy?.n} extra={ci(s.directional_accuracy).trim()} />
        <Stat label="Decision coverage" value={pct(s.coverage)} n={s.coverage?.n} />
        <Stat label="False BUY rate" value={pct(s.false_buy_rate)} n={s.false_buy_rate?.n} />
        <Stat label="False SELL rate" value={pct(s.false_sell_rate)} n={s.false_sell_rate?.n} />
        <Stat label="Avg favourable / adverse" value={`${s.avg_favourable?.mean ?? "—"} / ${s.avg_adverse?.mean ?? "—"}`} n={s.avg_favourable?.n} />
        <Stat label="Avg net after costs" value={String(s.avg_net_after_costs?.mean ?? "—")} n={s.avg_net_after_costs?.n} extra="bid/ask only" />
      </div>
      <div className="grid grid-cols-2 md:grid-cols-4 gap-2 mt-2">
        <Stat label="Simulated trades" value={String(st.trades ?? 0)} extra={st.sample} />
        <Stat label="Win rate" value={pct(st.win_rate)} n={st.win_rate?.n} extra={ci(st.win_rate).trim()} />
        <Stat label="Profit factor / expectancy" value={`${st.profit_factor ?? "—"} / ${st.expectancy?.mean ?? "—"}`} n={st.expectancy?.n} />
        <Stat label="Max drawdown · avg win / loss" value={`${st.max_drawdown ?? "—"} · ${st.avg_win ?? "—"} / ${st.avg_loss ?? "—"}`} />
      </div>
      {st.note && <p className="text-xs text-accent-warn mt-1">{st.note}</p>}
    </div>
  );
}

export default function NewsPerfPanel() {
  const [ov, setOv] = useState<Dict | null>(null);
  const [sel, setSel] = useState<string | null>(null);
  const [ev, setEv] = useState<Dict | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { get("/api/news/performance").then((d) => { setOv(d); if (d.events?.length && !sel) setSel(d.events[d.events.length - 1].key); }).catch((e) => setErr((e as Error).message)); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (sel) get(`/api/news/performance/events/${sel}`).then(setEv).catch((e) => setErr((e as Error).message)); }, [sel]);
  return (
    <>
      <Panel title="AI news performance" right={<span className="text-xs text-base-muted">LIVE = decided at the time · REPLAY = research re-run, never mixed</span>}>
        <ErrorBox error={err} />
        {ov && <div className="grid gap-4 lg:grid-cols-2">
          <Summary s={ov.live ?? {}} title="Live decisions (recorded by the engine)" />
          <Summary s={ov.replay ?? {}} title="Replays (research only)" />
        </div>}
        {(ov?.tampered_records ?? 0) > 0 && ov && <p className="text-xs text-accent-down mt-2">{ov.tampered_records} record(s) failed the integrity check and are ignored.</p>}
        <p className="text-[11px] text-base-muted mt-2">{ov?.calibration_policy}</p>
      </Panel>

      <Panel title="Economic event history">
        <table className="w-full text-sm">
          <thead><tr className="text-left text-xs text-base-muted"><th className="py-1">Release (Lagos)</th><th>Event</th><th>Category</th><th>Status</th><th>Live decision</th><th>Replay / logic</th><th>Prices</th></tr></thead>
          <tbody>{(ov?.events ?? []).map((e: Dict) => (
            <tr key={e.key} onClick={() => setSel(e.key)} className={`border-t border-base-border/60 cursor-pointer hover:bg-base-tint ${sel === e.key ? "bg-base-tint" : ""}`}>
              <td className="py-1.5 font-mono-nums">{lagos(e.release_utc)}</td><td>{e.name}</td><td>{e.category}</td>
              <td className={e.status === "COMPLETE" ? "text-accent-up" : "text-accent-warn"}>{e.status}</td>
              <td className={DEC_CLS[e.live_decision] ?? "text-base-muted"}>{e.live_decision ?? e.live}</td>
              <td className={DEC_CLS[e.replay_decision ?? e.logic_only] ?? "text-base-muted"}>{e.replay_decision ?? (e.logic_only ? `${e.logic_only} (logic only)` : "—")}</td>
              <td className="text-xs">{e.price_quality}</td>
            </tr>))}</tbody>
        </table>
        {!ov?.events?.length && <p className="text-sm text-base-muted">No event recorded yet.</p>}
      </Panel>

      {ev && <EventDetail e={ev} />}
    </>
  );
}

function EventDetail({ e }: { e: Dict }) {
  const a: Dict = e.analysis ?? {};
  const live: Dict = e.live ?? {};
  const rp: Dict = e.replay ?? {};
  const timeline: Dict[] = live.status === "RECORDED" ? live.timeline : (rp.timeline ?? []);
  return (
    <Panel title={`${e.event?.name} · ${lagos(e.event?.release_utc)} Lagos`} right={<span className={`text-xs ${e.status === "COMPLETE" ? "text-accent-up" : "text-accent-warn"}`}>{e.status}</span>}>
      {(e.warnings ?? []).length > 0 && <ul className="text-xs text-accent-warn list-disc pl-4 mb-3">{e.warnings.map((w: string) => <li key={w}>{w}</li>)}</ul>}
      <div className="text-xs text-base-muted mb-3">Release {e.event?.release_utc} UTC · {e.event?.release_lagos} Lagos · {e.event?.currency} · {e.event?.category}</div>

      <div className="stat-label mb-1">Actual vs forecast</div>
      <table className="w-full text-sm mb-3">
        <thead><tr className="text-left text-xs text-base-muted"><th className="py-1">Figure</th><th>Actual</th><th>Forecast (recorded before the release)</th><th>Previous</th><th>Revised previous</th><th>Surprise</th></tr></thead>
        <tbody>{Object.entries(e.figures ?? {}).map(([k, f]: [string, any]) => (
          <tr key={k} className="border-t border-base-border/60 align-top">
            <td className="py-1.5">{a.figures?.[k]?.name ?? k}</td>
            <td><b>{f.actual?.value ?? "DATA UNAVAILABLE"}</b><div className="text-[10px] text-base-muted">{f.actual ? `${f.actual.kind} · ${ORIGIN[f.actual.origin] ?? f.actual.origin}` : ""}</div></td>
            <td>{f.forecast?.value ?? "NOT RECORDED"}<div className={`text-[10px] ${f.forecast?.kind === "REFERENCE_ESTIMATE" ? "text-accent-warn" : "text-base-muted"}`}>{f.forecast ? `${f.forecast.kind} · ${ORIGIN[f.forecast.origin] ?? f.forecast.origin}` : ""}</div></td>
            <td>{f.previous?.value ?? "—"}</td><td>{f.revised_previous?.value ?? "—"}</td>
            <td>{a.figures?.[k]?.status ?? "—"}</td>
          </tr>))}</tbody>
      </table>

      <div className="grid gap-4 lg:grid-cols-2">
        <div>
          <div className="stat-label mb-1">Interpretation · {a.scenario ?? "—"}</div>
          <p className="text-sm">{a.summary}</p>
          {(a.details ?? []).length > 0 && <ul className="text-xs text-base-muted list-disc pl-4 mt-1">{a.details.map((x: string) => <li key={x}>{x}</li>)}</ul>}
          {(e.interpretation_review ?? []).length > 0 && <><div className="stat-label mt-3 mb-1">Post-event review</div>
            <table className="w-full text-xs"><tbody>{e.interpretation_review.map((q: Dict) => (
              <tr key={q.question} className="border-t border-base-border/50 align-top"><td className="py-1 pr-2 text-base-muted w-1/3">{q.question}</td><td className={q.answer?.startsWith("INCOMPLETE") ? "text-accent-warn" : ""}>{q.answer}</td></tr>))}</tbody></table></>}
        </div>
        <div>
          <div className="stat-label mb-1">Gold reaction · {e.market?.quality} {e.market?.source ? `(${e.market.source})` : ""}</div>
          {e.market?.status === "INCOMPLETE" ? <p className="text-sm text-accent-warn">INCOMPLETE: {e.market?.why}</p> : (
            <table className="w-full text-xs"><thead><tr className="text-left text-base-muted"><th>After</th><th>Price</th><th>Change</th><th>%</th><th>Dir</th><th>Max up</th><th>Max down</th></tr></thead>
              <tbody>{(e.horizon_table ?? []).map((h: Dict) => (
                <tr key={h.minutes} className="border-t border-base-border/50"><td className="py-1">{h.minutes >= 60 ? `${h.minutes / 60} h` : `${h.minutes} min`}</td>
                  {h.status === "MISSING" ? <td colSpan={6} className="text-base-muted">no candle (not interpolated)</td> : <>
                    <td className="font-mono-nums">{h.price}</td><td>{h.change}</td><td>{h.pct}</td><td>{h.direction}</td><td>{h.mfe_up}</td><td>{h.mae_up}</td></>}</tr>))}</tbody></table>)}
          {e.market?.reversal != null && <p className="text-xs mt-1">Reversal 1 min vs 1 h: {e.market.reversal ? "yes" : "no"} · persistence {e.market.persistence} · volatility {e.market.volatility_ratio ?? "—"}x</p>}
          <p className="text-[11px] text-base-muted mt-1">DXY and Treasury yields: no historical observations recorded, not used.</p>
        </div>
      </div>

      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <div>
          <div className="stat-label mb-1">Original AI decision</div>
          {live.status === "RECORDED" ? (
            <div className="text-sm"><b className={DEC_CLS[live.evaluated?.decision]}>{live.evaluated?.decision}</b> at {lagos(live.evaluated?.time)} · assessment <b>{live.assessment?.result ?? live.assessment?.status}</b>
              {live.assessment?.executable_net != null && <> · net after costs {live.assessment.executable_net}</>}{live.assessment?.executable_note && <div className="text-xs text-accent-warn">{live.assessment.executable_note}</div>}</div>
          ) : <p className="text-sm text-accent-warn">NOT RECORDED. {live.why}</p>}
          {e.logic_only && <p className="text-sm mt-2">{e.logic_only.label}: <b className={DEC_CLS[e.logic_only.decision] ?? ""}>{e.logic_only.decision ?? "open"}</b> - {e.logic_only.why}</p>}
          {rp.status === "COMPLETE" && <p className="text-sm mt-2">REPLAY: <b className={DEC_CLS[rp.evaluated_decision?.decision]}>{rp.evaluated_decision?.decision}</b> ({rp.assumptions?.join("; ")})</p>}
          {rp.status && rp.status !== "COMPLETE" && <p className="text-xs text-base-muted mt-1">Replay {rp.status}: {rp.why}</p>}
        </div>
        <div>
          <div className="stat-label mb-1">Records (immutable)</div>
          <ul className="text-xs space-y-1">{(e.records ?? []).map((r: Dict) => (
            <li key={r.record_id}><b>{ORIGIN[r.origin] ?? r.origin}</b> · {r.record_id?.slice(0, 12)} · created {lagos(r.created_at)}{r.provenance?.git_commit ? ` · git ${r.provenance.git_commit.slice(0, 7)} (${r.provenance.committed_at})` : ""}{r.provenance?.note ? <div className="text-base-muted">{r.provenance.note}</div> : null}</li>))}</ul>
        </div>
      </div>

      <div className="mt-4">
        <div className="stat-label mb-1">{live.status === "RECORDED" ? "Recorded decision timeline" : "Event replay timeline (research, not a live record)"}</div>
        {timeline.length ? <table className="w-full text-xs"><tbody>{timeline.map((x: Dict, i: number) => (
          <tr key={i} className="border-t border-base-border/50 align-top"><td className="py-1 pr-2 whitespace-nowrap font-mono-nums">{lagos(x.time)}</td><td className="pr-2">{(x.phase ?? "").replace(/_/g, " ")}</td>
            <td className={`pr-2 font-semibold ${DEC_CLS[x.decision] ?? ""}`}>{x.decision}{x.confidence ? ` (${x.confidence})` : ""}</td><td>{(x.reasons ?? [x.why]).slice(-1)[0]}</td></tr>))}</tbody></table>
          : <p className="text-sm text-base-muted">No timeline: the event was not recorded live and the replay needs price history (export it with bridge/export_mt5_history.py on the PC).</p>}
      </div>
    </Panel>
  );
}
