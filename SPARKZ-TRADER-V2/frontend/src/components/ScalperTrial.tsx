import { useCallback, useEffect, useState } from "react";
import { num, signedMoney, when } from "./format";
import { Button, ErrorBox, KeyValues, Panel, StatCard, StatGrid, Table } from "./ui";
import { Dict, get, post } from "../services/api";

/** The scalper's demo trial (backend app/scalper/trial.py): scorecard, safety stops, finish line. */
export default function ScalperTrial() {
  const [t, setT] = useState<Dict | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => get("/api/scalper/trial").then((r) => { setT(r); setError(null); }).catch((e) => setError((e as Error).message)), []);
  useEffect(() => { load(); const i = setInterval(load, 5000); return () => clearInterval(i); }, [load]);
  const act = async (what: "start" | "end", text: string) => {
    if (!window.confirm(text)) return;
    setBusy(true);
    try { setT(await post(`/api/scalper/trial/${what}`)); setError(null); } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  };
  if (!t) return error ? <ErrorBox error={error} /> : null;
  const o: Dict = t.overall ?? {};
  const sf: Dict = t.safety ?? {};
  const st: Dict = t.settings ?? {};
  const b: Dict | null = t.backtest?.gold ?? null;
  const cd: Dict = t.conditions ?? {};
  const sz: Dict = t.sizing ?? {};
  const g: Dict | null = t.backtest?.gold_live ?? null;
  const running = t.state === "RUNNING";
  const pct = t.progress?.target ? Math.min(100, (100 * t.progress.runs) / t.progress.target) : 0;
  const tone = (v: number | null | undefined) => (v == null ? "neutral" : v > 0 ? "up" : "down") as "up" | "down" | "neutral";
  return (
    <Panel title="Demo trial: scorecard, safety stops, finish line" right={
      running
        ? <Button kind="ghost" onClick={() => act("end", "End the demo trial now? Its runs so far are kept, but there will be no verdict.")} disabled={busy}>End trial</Button>
        : <Button onClick={() => act("start", `Start a new demo trial of ${st.target_runs ?? 300} runs? It replaces the previous trial's record. The scalper still needs START, and it stays on DEMO accounts only.`)} disabled={busy}>Start the demo trial</Button>}>
      {error && <ErrorBox error={error} />}
      <p className="text-sm">
        <b>{t.state.replace("_", " ")}</b>{" · "}{t.verdict?.text}
        {t.end_reason && t.state !== "RUNNING" && <span className="text-base-muted"> ({when(t.ended_at)})</span>}
      </p>
      <div className="mt-2 h-2 w-full bg-base-tint" role="progressbar" aria-label="Trial progress" aria-valuemin={0} aria-valuemax={t.progress?.target ?? 0} aria-valuenow={t.progress?.runs ?? 0}>
        <div className="h-2 bg-accent-brass" style={{ width: `${pct}%` }} />
      </div>
      <p className="mt-1 text-xs text-base-muted">{t.progress?.runs ?? 0} of {t.progress?.target ?? "—"} runs{t.started_at ? ` · started ${when(t.started_at)}` : ""}{t.start_balance ? ` · starting balance ${num(t.start_balance, 2)}` : ""}</p>
      {sf.blocked && <p className="mt-2 text-sm text-accent-down">Safety stop: {sf.blocked}</p>}
      <div className="mt-3">
        <StatGrid cols={4}>
          <StatCard label="Net (trial)" value={o.runs ? signedMoney(o.net_usd) : "—"} tone={tone(o.net_usd)} hint={o.avg_run_usd != null ? `${signedMoney(o.avg_run_usd)} per run` : undefined} />
          <StatCard label="Runs won" value={o.runs_won_pct != null ? `${o.runs_won_pct}%` : "—"} hint={o.trades_won_pct != null ? `trades won ${o.trades_won_pct}% of ${o.trades}` : undefined} />
          <StatCard label="Profit factor" value={o.profit_factor != null ? num(o.profit_factor, 2) : "—"} hint={o.t_stat != null ? `t ${o.t_stat} (needs 2 to pass)` : "t: needs more runs"} />
          <StatCard label="Worst drawdown" value={o.runs ? signedMoney(-o.max_drawdown_usd) : "—"} hint={o.worst_run_usd != null ? `worst run ${signedMoney(o.worst_run_usd)}` : undefined} />
        </StatGrid>
      </div>
      <div className="mt-3">
        <h3 className="text-sm font-semibold mb-1">The two things lot doubling needs</h3>
        <KeyValues items={[
          ["1. Edge at a fixed 0.01 lot", `${cd.fixed_lot_edge?.state ?? "—"}: ${cd.fixed_lot_edge?.text ?? ""}`],
          ["2. Wins in streaks", `${cd.streaks?.state ?? "—"}: ${cd.streaks?.text ?? ""}`],
          ["Sizing now", sz.mode === "basket"
            ? `basket: ${sz.basket?.basket_count} identical trades, take profit ${sz.basket?.basket_tp} $, all stopped together at -${sz.basket?.basket_stop_pct}% of equity, 0.01 lot per ${sz.basket?.basket_per_001} $ of balance`
            : sz.mode === "house"
            ? `house money: a bigger trade risks only the run's winnings + the first trade's risk${sz.max_doublings ? `; banked after ${sz.max_doublings} bigger trades` : ""}`
            : `doubling 0.01, 0.02, 0.04 …${sz.max_doublings ? `; banked after ${sz.max_doublings} bigger trades` : ""}`],
          ["Take profit / stop (gold, $)", `${sz.take_profit ?? "—"} / ${sz.stop_loss ?? "—"}`],
        ]} />
        <p className="mt-1 text-xs text-base-muted">If 1 is NO, no lot sizing can make money. If 2 is NO, doubling after wins only adds risk.</p>
      </div>
      <div className="mt-3 grid gap-3 md:grid-cols-2">
        <div>
          <h3 className="text-sm font-semibold mb-1">Safety stops</h3>
          <KeyValues items={[
            ["Today's losses", `${num(sf.today_loss ?? 0, 2)} of ${sf.daily_limit != null ? num(sf.daily_limit, 2) : "—"} (${st.daily_loss_pct}% of the start; then no run until tomorrow, ${st.tz})`],
            ["Trial result", `${signedMoney(sf.trial_net ?? 0)} (ends FAILED at -${sf.trial_limit != null ? num(sf.trial_limit, 2) : "—"}, ${st.max_loss_pct}%)`],
            ["Losing streak", `${st.loss_streak} losing runs in a row: ${st.streak_pause_hours} h pause${sf.paused_until ? ` (paused until ${when(sf.paused_until)})` : ""}`],
            ["Lot cap", `${st.lot_cap} lots per trade while the trial is on`],
          ]} />
        </div>
        <div>
          <h3 className="text-sm font-semibold mb-1">Gold: demo vs the backtest of the same settings</h3>
          {b ? (
            <Table head={["", "Runs", "Runs won", "Trades won", "Avg per run"]} align={["l", "r", "r", "r", "r"]} rows={[
              ["Backtest", b.runs, `${b.runs_won_pct}%`, `${b.trades_won_pct}%`, signedMoney(b.avg_run_usd)],
              ["Demo", g?.runs ?? 0, g?.runs_won_pct != null ? `${g.runs_won_pct}%` : "—", g?.trades_won_pct != null ? `${g.trades_won_pct}%` : "—", g?.avg_run_usd != null ? signedMoney(g.avg_run_usd) : "—"],
            ]} />
          ) : <p className="text-sm text-base-muted">{t.backtest?.note}</p>}
          {b && <p className="mt-1 text-xs text-base-muted">Backtest: {b.data}, {b.costs}, {b.account}{b.blown_at ? `; that account was wiped out on ${String(b.blown_at).slice(0, 10)}` : ""}. Other markets: {t.backtest?.other_markets}.</p>}
        </div>
      </div>
      <div className="mt-3">
        <Table head={["Market", "Runs", "Won", "Net", "Avg per run"]} align={["l", "r", "r", "r", "r"]}
          rows={(t.markets ?? []).map((m: Dict) => [<b>{m.symbol}</b>, m.runs, `${m.runs_won_pct}%`, signedMoney(m.net_usd), signedMoney(m.avg_run_usd)])}
          empty="No trial run yet." />
      </div>
      <p className="mt-2 text-xs text-base-muted">
        Finish line: PASSED needs a net profit with t ≥ 2 after real demo fills; a net loss is FAILED; anything else NOT PROVEN.
        Even PASSED unlocks nothing: real money stays behind the Phase F checklist.
      </p>
    </Panel>
  );
}
