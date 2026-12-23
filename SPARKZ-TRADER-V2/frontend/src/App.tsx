import { lazy, Suspense, useEffect, useState } from "react";
import { ErrorBox } from "./components/ui";
import LoginDialog from "./components/LoginDialog";
import LivePage, { StatusWord } from "./pages/LivePage";
import type { Kind } from "./pages/ResearchPage";
// every other page loads on first visit, so the dashboard opens faster (the Live page is the start page)
const AssistantPage = lazy(() => import("./pages/AssistantPage"));
const ChartPage = lazy(() => import("./pages/ChartPage"));
const CandlesPage = lazy(() => import("./pages/CandlesPage"));
const ChartPatternsPage = lazy(() => import("./pages/ChartPatternsPage"));
const QuantPage = lazy(() => import("./pages/QuantPage"));
const SumiPage = lazy(() => import("./pages/SumiPage"));
const ForwardPage = lazy(() => import("./pages/ForwardPage"));
const DeskPage = lazy(() => import("./pages/DeskPage"));
const NewsPage = lazy(() => import("./pages/NewsPage"));
const TradesPage = lazy(() => import("./pages/TradesPage"));
const ApprovalsPage = lazy(() => import("./pages/ApprovalsPage"));
const ScalperPage = lazy(() => import("./pages/ScalperPage"));
const AssistantBacktestPage = lazy(() => import("./pages/AssistantBacktestPage"));
const EventsPage = lazy(() => import("./pages/EventsPage"));
const ResearchPage = lazy(() => import("./pages/ResearchPage"));
const SystemPage = lazy(() => import("./pages/SystemPage"));
import { useLive } from "./hooks/useLive";
import { get, post } from "./services/api";

const NAV: [string, string][] = [["live", "Live"], ["desk", "Analysis desk"], ["sumi", "Unified intelligence"], ["forward", "Demo forward test"], ["chart", "Chart"], ["candles", "Candlestick intelligence"], ["patterns", "Chart patterns"], ["quant", "SPARKZ Quant"], ["news", "Economic news"], ["approvals", "Multi-market robot"], ["scalper", "Scalper (demo)"], ["trades", "Trade history"], ["assistant", "Assistant"], ["events", "Event log"],
  ["assistant-backtest", "Assistant backtest"], ["run", "Backtest"], ["stress", "Stress tests"],
  ["walk-forward", "Walk-forward"], ["lab", "Parameter lab"], ["system", "System"]];

function StopButton({ stopped, onDone }: { stopped: boolean; onDone: (e: string | null) => void }) {
  const [busy, setBusy] = useState(false);
  const act = async () => {
    if (!stopped && !confirm("PAUSE ALL TRADING: no new trades from the gold robot or the multi-market robot until you resume (here or with /resume on Telegram). Open trades keep their stop loss and take profit in MT5.")) return;
    setBusy(true);
    try { await post(stopped ? "/api/control/resume" : "/api/control/pause"); onDone(null); }
    catch (e) { onDone((e as Error).message); }
    finally { setBusy(false); }
  };
  return stopped ? (
    <button onClick={act} disabled={busy} className="px-4 py-2 border border-base-border text-sm font-semibold hover:bg-base-tint">RESUME TRADING</button>
  ) : (
    <button onClick={act} disabled={busy} className="px-5 py-2.5 bg-[#b3261e] text-white text-sm font-bold tracking-[0.12em] shadow-lg hover:bg-[#9a1f18]">PAUSE ALL TRADING</button>
  );
}

/** Where the robot's orders go: simulated, the MT5 demo, or a real MT5 account. */
function ModeBadge({ kind, accountType }: { kind?: string; accountType?: string }) {
  const base = "text-[11px] font-bold tracking-[0.14em] px-2 py-1 border";
  if (kind === "MT5_LIVE" && accountType === "REAL")
    return <span className={`${base} border-accent-down text-accent-down`}>REAL MT5 ACCOUNT · REAL MONEY · 0.01 LOT CAP</span>;
  if (kind === "MT5_DEMO" || kind === "MT5_LIVE")
    return <span className={`${base} border-accent-up text-accent-up`}>MT5 {accountType === "REAL" ? "REAL" : "DEMO"} ACCOUNT · ORDERS GO TO MT5</span>;
  return <span className={`${base} border-accent-warn text-accent-warn`}>PAPER ACCOUNT · SIMULATION · NO ORDERS IN MT5</span>;
}

function Version() {
  const [v, setV] = useState<{ version?: string; commit?: string; folder?: string; dashboard_built?: string } | null>(null);
  useEffect(() => { get("/api/system/version").then(setV).catch(() => setV(null)); }, []);
  if (!v) return null;
  return <div className="mb-2 text-base-muted break-all" title={v.folder}>SPARKZ Trader {v.version ?? ""} · {v.commit ?? "?"}<br />{v.dashboard_built && <>dashboard built {new Date(v.dashboard_built).toLocaleString("en-GB", { timeZone: "Africa/Lagos", day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" })}<br /></>}{v.folder}</div>;
}

/** Privacy, terms and the cookie choice: in the sidebar (desktop) and at the bottom of the page (phones). */
function SiteLinks() {
  return (
    <nav aria-label="Site" className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-base-muted">
      <a href="/privacy" className="hover:text-base-text underline-offset-2 hover:underline">Privacy</a>
      <a href="/terms" className="hover:text-base-text underline-offset-2 hover:underline">Terms</a>
      <button type="button" data-cookie-settings className="hover:text-base-text underline-offset-2 hover:underline">Cookie settings</button>
    </nav>
  );
}

/** An address like #something-old that is not a dashboard page: say so and offer the way back. */
function UnknownPage() {
  return (
    <div className="px-4 md:px-6 py-10 max-w-xl">
      <h1 className="text-3xl mb-2">Page not found</h1>
      <p className="text-base-muted mb-5">This dashboard page doesn't exist or has moved.</p>
      <a href="#live" className="inline-block px-5 py-2.5 bg-accent-brand text-white font-bold">Go to the Live page</a>
    </div>
  );
}

export default function App() {
  const [page, setPage] = useState(() => location.hash.slice(1) || "live");
  const { data, conn, lastUpdate } = useLive();
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { const f = () => setPage(location.hash.slice(1) || "live"); addEventListener("hashchange", f); return () => removeEventListener("hashchange", f); }, []);
  useEffect(() => {          // each dashboard page gets its own browser-tab title
    const name = NAV.find(([id]) => id === page)?.[1] ?? "Page not found";
    document.title = `${name} | SPARKZ Trader`;
  }, [page]);
  const stopped = !!(data?.emergency_stop || data?.halted);
  return (
    <div className="min-h-full md:grid md:grid-cols-[13rem_minmax(0,1fr)]">
      <aside className="bg-base-side/90 border-r border-base-border md:min-h-screen">
        <div className="px-4 py-5">
          <div className="font-display text-xl leading-tight">Sparkz Trader <span className="text-accent-brand">V2</span></div>
          <div className="text-[11px] text-base-muted mt-1">Market data + grid &amp; basket simulator</div>
        </div>
        <nav className="flex md:flex-col overflow-x-auto px-2 pb-3 gap-0.5">
          {NAV.map(([id, name]) => (
            <a key={id} href={`#${id}`} className={`px-3 py-2 text-sm whitespace-nowrap ${page === id ? "bg-base-tint text-base-text border-l-2 border-accent-brand" : "text-base-muted hover:text-base-text"}`}>{name}</a>
          ))}
        </nav>
        <div className="hidden md:block px-4 py-3 border-t border-base-border text-[10px]">
          <Version />
          <a href="https://csparkz-empire.vercel.app" target="_blank" rel="noopener noreferrer" className="block font-semibold tracking-wide text-base-muted hover:text-base-text">Powered by C-SPARKZ EMPIRE</a>
          <SiteLinks />
        </div>
      </aside>
      <main className="min-w-0">
        <div className="sticky top-0 z-10 bg-base-bg/90 backdrop-blur border-b border-base-border px-4 md:px-6 py-2.5 flex flex-wrap items-center gap-x-5 gap-y-2">
          <ModeBadge kind={data?.execution?.kind} accountType={data?.execution?.account_type} />
          {data && <span className="scale-75 origin-left -my-2"><StatusWord s={data.status} /></span>}
          <span className="text-xs text-base-muted">
            {conn === "live" ? "● live" : conn === "polling" ? "● polling" : conn === "offline" ? "○ offline" : "connecting"}
            {lastUpdate ? ` · ${new Date(lastUpdate).toLocaleTimeString()}` : ""}
            {data?.health ? ` · health ${data.health.overall}` : ""}
          </span>
          <span className="ml-auto"><StopButton stopped={stopped} onDone={setErr} /></span>
        </div>
        {err && <div className="px-4 md:px-6 pt-3"><ErrorBox error={err} /></div>}
        <Suspense fallback={<div className="px-4 md:px-6 py-8 text-sm text-base-muted" role="status">Loading…</div>}>
        {page === "live" && <LivePage d={data} />}
        {page === "chart" && <ChartPage />}
        {page === "candles" && <CandlesPage />}
        {page === "patterns" && <ChartPatternsPage />}
        {page === "quant" && <QuantPage />}
        {page === "sumi" && <SumiPage />}
        {page === "forward" && <ForwardPage />}
        {page === "desk" && <DeskPage />}
        {page === "news" && <NewsPage />}
        {page === "trades" && <TradesPage />}
        {page === "approvals" && <ApprovalsPage />}
        {page === "scalper" && <ScalperPage />}
        {page === "assistant-backtest" && <AssistantBacktestPage />}
        {page === "assistant" && <AssistantPage />}
        {page === "events" && <EventsPage live={data} />}
        {(["run", "stress", "walk-forward", "lab"] as Kind[]).includes(page as Kind) && <ResearchPage key={page} kind={page as Kind} />}
        {page === "system" && <SystemPage live={data} />}
        {!NAV.some(([id]) => id === page) && <UnknownPage />}
        </Suspense>
        <footer className="md:hidden px-4 py-4 mt-6 border-t border-base-border text-xs"><SiteLinks /></footer>
      </main>
      <LoginDialog />
    </div>
  );
}
