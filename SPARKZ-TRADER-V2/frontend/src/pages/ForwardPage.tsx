import { useCallback, useEffect, useState } from "react";
import { ErrorBox, Loading, Page, PageHeader, Panel, Table } from "../components/ui";
import { Dict, get } from "../services/api";

/** DEMO FORWARD TEST — every strategy on the MT5 demo account (and on paper), scored side by side. */
const n = (v: unknown, d = 2) => (typeof v === "number" && Number.isFinite(v) ? v.toFixed(d) : "—");
const sgn = (v: unknown) => (typeof v === "number" ? (v > 0 ? "text-accent-up" : v < 0 ? "text-accent-down" : "") : "text-base-muted");
const lagos = (iso: unknown) => { if (!iso) return "—"; try { return new Date(String(iso)).toLocaleString("en-GB", { timeZone: "Africa/Lagos", day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }); } catch { return String(iso); } };

export default function ForwardPage() {
  const [d, setD] = useState<Dict | null>(null);
  const [h, setH] = useState<Dict | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const load = useCallback(() => {
    get("/api/forward").then((x) => { setD(x); setErr(null); }).catch((e) => setErr((e as Error).message));
  }, []);
  useEffect(() => { load(); const i = setInterval(load, 20000); return () => clearInterval(i); }, [load]);
  useEffect(() => { get("/api/forward/historical").then(setH).catch(() => setH(null)); }, []);
  return (
    <Page>
      <PageHeader title="Demo forward test" subtitle="Every strategy traded side by side on the MT5 demo account and on paper, with a fixed small risk, so each one proves itself on real prices before any real money. Never trades a real account." />
      <ErrorBox error={err} />
      {!d && !err && <Loading what="Loading the scoreboard" />}
      {d && (<>
        <Panel title="Status">
          <div className={`text-lg font-semibold ${d.enabled ? "text-accent-up" : "text-accent-warn"}`}>{d.enabled ? "RUNNING" : "OFF"}</div>
          <p className="text-sm mt-1">
            {d.enabled ? `Markets: ${(d.settings?.symbols?.length ? d.settings.symbols : ["the gold robot's market"]).join(", ")} · strategies ${(d.settings?.strategies ?? []).join(", ")} · ${d.settings?.risk_usd != null ? d.settings.risk_usd : `${d.settings?.risk_percent}% of demo equity`} per trade at the stop · max ${d.settings?.max_open} open · last run ${lagos(d.last_run)} Lagos`
              : `To turn it on: ${d.how_to_turn_on}.`}
          </p>
          <p className="text-xs mt-1">MT5 account: {d.account ? `${d.account.demo ? "DEMO" : d.account.demo === false ? "REAL (refused: paper only)" : "unknown"} · trading bridge ${d.account.trading_bridge ? "running" : "not running (paper only)"}` : "not reported (paper only)"}</p>
          {d.last_error && <p className="text-xs text-accent-down mt-1">Last error: {d.last_error}</p>}
        </Panel>

        <Panel title="Scoreboard (live forward results)">
          <Table head={["Strategy", "Signals", "Open", "Paper closed", "Win", "Paper total R", "Paper R / trade", "Demo closed", "Demo R", "Demo profit", "Blocked / rejected", "Verdict"]}
            rows={(d.strategies ?? []).map((r: Dict) => [r.strategy, r.signals, r.open, r.paper.closed, r.paper.win_rate != null ? `${Math.round(r.paper.win_rate * 100)}%` : "—",
              <span className={sgn(r.paper.total_r)}>{n(r.paper.total_r)}</span>, <span className={sgn(r.paper.expectancy_r?.mean)}>{n(r.paper.expectancy_r?.mean, 3)}</span>,
              r.demo.closed, <span className={sgn(r.demo.total_r)}>{n(r.demo.total_r)}</span>, <span className={sgn(r.demo.profit)}>{n(r.demo.profit)}</span>,
              `${r.blocked} / ${r.demo_rejected}`, <span className="text-xs">{r.verdict}</span>])} />
          <p className="text-[11px] text-base-muted mt-2">A strategy needs at least 30 closed trades before its result means much. Paper = SPARKZ's own fill at bid/ask; Demo = the real MT5 demo fill. Their difference shows the execution cost.</p>
        </Panel>

        <Panel title="Historical results of every strategy (stored studies, best first)">
          {h ? <Table head={["Strategy", "Market", "TF", "Trades", "R per trade", "Win %", "PF", "Status", "Note"]}
            rows={(h.strategies ?? []).map((r: Dict) => [r.strategy, r.market, r.timeframe, r.trades ?? "—",
              <span className={sgn(r.expectancy_r)}>{n(r.expectancy_r, 3)}{r.ci95 ? ` [${n(r.ci95[0], 2)}, ${n(r.ci95[1], 2)}]` : ""}</span>,
              r.win_rate_pct ?? "—", n(r.profit_factor), r.status, <span className="text-xs">{r.note ?? ""}</span>])} />
            : <p className="text-sm text-base-muted">Loading…</p>}
        </Panel>

        <Panel title="Recent forward trades">
          <Table head={["Opened (Lagos)", "Strategy", "Market", "Side", "Entry", "Stop", "Target", "Paper", "Demo"]} empty="No forward trade yet."
            rows={(d.trades ?? []).map((t: Dict) => [lagos(t.opened_at), t.strategy, t.symbol, t.side, n(t.entry, 3), n(t.stop, 3), n(t.target, 3),
              t.status === "BLOCKED" ? <span className="text-xs">blocked: {t.blocked_by}</span> : t.paper.status === "CLOSED" ? <span className={sgn(t.paper.r)}>{t.paper.reason} {n(t.paper.r)} R</span> : `open ${n(t.paper.open_r)} R`,
              <span className="text-xs">{t.demo ? `${t.demo.status}${t.demo.r != null ? ` ${n(t.demo.r)} R` : ""}${t.demo.profit != null ? ` (${n(t.demo.profit)})` : ""}${t.demo.why ? ` - ${t.demo.why}` : ""}` : "—"}</span>])} />
        </Panel>
      </>)}
      <p className="text-[10px] text-base-muted mt-4 tracking-wide">C-SPARKZ EMPIRE · demo forward test · never a real account</p>
    </Page>
  );
}
