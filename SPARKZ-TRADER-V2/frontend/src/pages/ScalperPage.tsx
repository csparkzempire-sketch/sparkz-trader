import { useCallback, useEffect, useState } from "react";
import { num, signedMoney, when } from "../components/format";
import { Button, ErrorBox, HighRisk, KeyValues, Page, PageHeader, Panel, StatCard, StatGrid, Table } from "../components/ui";
import { Dict, get, post } from "../services/api";
import ScalperTrial from "../components/ScalperTrial";

export default function ScalperPage() {
  const [d, setD] = useState<Dict | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => get("/api/scalper").then((r) => { setD(r); setError(null); }).catch((e) => setError((e as Error).message)), []);
  useEffect(() => { load(); const t = setInterval(load, 3000); return () => clearInterval(t); }, [load]);
  const act = async (what: string, confirmText?: string) => {
    if (confirmText && !window.confirm(confirmText)) return;
    setBusy(true);
    try { setD(await post(`/api/scalper/${what}`)); setError(null); } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  };
  const c: Dict | null = d?.cycle ?? null;
  const s: Dict = d?.summary ?? {};
  const cfg: Dict = d?.config ?? {};
  return (
    <>
      <PageHeader title="Scalper (demo)" subtitle={cfg.mode === "basket"
        ? `Basket mode: follows the trend and opens ${cfg.basket_count ?? "—"} identical trades together with one take profit (${cfg.basket_tp ?? "—"} $) and one stop where all of them lose ${cfg.basket_stop_pct ?? "—"}% of equity. Lots grow with the balance. DEMO accounts only.`
        : cfg.mode === "press"
        ? "Press mode: follows the trend (1h + 15m, 1-minute structure, last seconds), opens 0.01 lot with a small take profit, and after each profit opens again at double the lots, until a change of character, consolidation, a stop loss or 30 minutes. DEMO accounts only."
        : "Short gold scalps of minutes (30 at most). Follows the trend, waits in consolidation, enters on a pullback; doubling adds, next lot doubled after a win. DEMO accounts only."} right={<HighRisk>DEMO ONLY</HighRisk>} />
      <Page>
        {error && <ErrorBox error={error} />}
        <Panel>
          <div className="flex flex-wrap items-center gap-3">
            <span className={`inline-flex items-center gap-2 text-lg font-semibold ${d?.running ? "text-accent-up" : "text-base-muted"}`}>
              <span className={`h-3 w-3 rounded-full ${d?.running ? "bg-accent-up animate-pulse" : "bg-base-muted"}`} />
              {d?.running ? (d?.paused ? "Running, paused" : "Running") : "Stopped"}
            </span>
            <div className="ml-auto flex flex-wrap gap-2">
              {d?.running
                ? <Button kind="ghost" onClick={() => act("stop")} disabled={busy}>⏹ STOP</Button>
                : <Button onClick={() => act("start", "Start the scalper on your DEMO account? It opens short gold trades by itself and doubles the lot after wins.")} disabled={busy}>▶ START</Button>}
              {c && c.state === "OPEN" && <Button kind="ghost" onClick={() => act("close", "Close every trade of the open cycle now?")} disabled={busy}>Close now</Button>}
            </div>
          </div>
          <p className="mt-3 text-sm">{d?.status ?? "…"}</p>
          {d?.analysis && <p className="mt-1 text-xs text-base-muted">Latest analysis ({when(d.analysis.time)}): {d.analysis.reason}</p>}
          {d?.cooling_until && <p className="mt-1 text-xs text-base-muted">Pause after a losing cycle until {when(d.cooling_until)}</p>}
          {d?.problem && <p className="mt-1 text-xs text-accent-down">Not trading: {d.problem}</p>}
        </Panel>
        <ScalperTrial />
        <StatGrid cols={4}>
          <StatCard label="Next first lot" value={d ? num(d.next_lot, 2) : "—"} hint={`doubles after a win, up to ${cfg.lot_cap ?? "—"}`} />
          <StatCard label="Cycles" value={`${s.cycles ?? 0}`} hint={`${s.won ?? 0} won`} />
          <StatCard label="Net result" value={s.net_profit != null ? signedMoney(s.net_profit) : "—"} tone={(s.net_profit ?? 0) >= 0 ? "up" : "down"} hint="from MT5's closed deals" />
          <StatCard label="Best / worst cycle" value={s.best != null ? `${signedMoney(s.best)} / ${signedMoney(s.worst)}` : "—"} />
        </StatGrid>
        <Panel title={`Markets (${(d?.markets ?? []).length}; at most ${cfg.max_markets ?? "—"} runs at once)`}>
          <Table head={["Market", "Run", "What it sees", "Result"]} align={["l", "l", "l", "r"]}
            rows={(d?.markets ?? []).map((m: Dict) => [<b>{m.symbol}</b>,
              m.cycle ? `${m.cycle.side} · ${(m.cycle.legs ?? []).length} trade(s) · ${m.cycle.wins ?? 0} profit(s)` : "—",
              <span className="text-xs">{String(m.analysis?.reason ?? m.status ?? "").slice(0, 120)}</span>,
              m.summary?.cycles ? signedMoney(m.summary.net_profit) : "—"])}
            empty="No market yet: the MT5 bridge sends the markets it watches (BRIDGE_WATCH)." />
        </Panel>
        <Panel title="First open run">
          {!c ? <p className="text-sm text-base-muted">No cycle open.</p> : (
            <>
              <KeyValues items={[["Cycle", `#${c.id} ${c.side} (${c.state})`], ["Opened", when(c.opened_at)], ["Stop loss", num(c.stop, 2)], ["Take profit", num(c.tp, 2)],
                ["Floating", c.floating != null ? signedMoney(c.floating) : "—"], ["Adds", `${c.adds} of ${cfg.max_adds}`]]} />
              <Table head={["Trade", "Lots", "Entry", "Risk at stop (MT5)"]} align={["l", "r", "r", "r"]}
                rows={(c.legs ?? []).map((l: Dict, i: number) => [i === 0 ? "first" : `add ${i}`, num(l.volume, 2), num(l.price, 2), l.risk_at_stop != null ? num(l.risk_at_stop, 2) : "—"])} />
            </>
          )}
        </Panel>
        <Panel title="What the robot is doing">
          <ul className="text-sm space-y-1 max-h-64 overflow-auto">
            {(d?.activity ?? []).map((a: Dict, i: number) => <li key={i}><span className="text-base-muted text-xs mr-2">{when(a.time)}</span>{a.text}</li>)}
          </ul>
        </Panel>
        <Panel title="Cycles (newest first)">
          <Table head={["Closed", "Side", "Trades", "First lot", "Result", "Why", "Minutes"]} align={["l", "l", "r", "r", "r", "l", "r"]}
            rows={(d?.history ?? []).map((h: Dict) => [when(h.closed_at ?? h.opened_at), h.side, (h.legs ?? []).length, num(h.start_lot, 2),
              h.profit != null ? <span className={h.profit > 0 ? "text-accent-up" : "text-accent-down"}>{signedMoney(h.profit)}</span> : h.state,
              h.close_reason ?? h.note ?? "", h.minutes ?? "—"])}
            empty="No cycle yet." />
        </Panel>
        <p className="text-xs text-base-muted">
          {cfg.mode === "press"
            ? <>Press settings: take profit {cfg.press_tp} $, stop loss {cfg.press_sl} $ per trade, lots double after each profit up to {cfg.lot_cap}, seconds view {cfg.seconds_window} s, {cfg.max_minutes} min per run, {cfg.cooldown_minutes} min pause after a losing run (.env SCALP_*).</>
            : <>Settings: stop {cfg.min_sl}–{cfg.max_sl} $ beyond the pullback, target {cfg.rr} × the stop, add every {cfg.step} $ (up to {cfg.max_adds}), {cfg.max_minutes} min limit, {cfg.cooldown_minutes} min pause after a loss (.env SCALP_*).</>}
          Tested on real 2025 gold first: this robot lost on every account size (technical report §26), which is why it is locked to demo.
        </p>
      </Page>
    </>
  );
}
