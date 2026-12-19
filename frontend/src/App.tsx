import { lazy, Suspense, useEffect, useState } from "react";
import { BrowserRouter, Link, NavLink, Navigate, Route, Routes, useLocation } from "react-router-dom";
import LandingPage from "./pages/LandingPage";
import NotFoundPage from "./pages/NotFoundPage";
import { AppStateProvider } from "./hooks/useAppState";
// each desk page loads on first visit, so the landing page opens fast
const OverviewPage = lazy(() => import("./pages/OverviewPage"));
const MarketPage = lazy(() => import("./pages/MarketPage"));
const PredictionPage = lazy(() => import("./pages/PredictionPage"));
const BacktestPage = lazy(() => import("./pages/BacktestPage"));
const TradesPage = lazy(() => import("./pages/TradesPage"));
const PaperTradingPage = lazy(() => import("./pages/PaperTradingPage"));
const RiskPage = lazy(() => import("./pages/RiskPage"));
const ResearchPage = lazy(() => import("./pages/ResearchPage"));
const ModelLabPage = lazy(() => import("./pages/ModelLabPage"));

/** Browser-tab title and search description for every page (the static index.html carries the defaults). */
const META: Record<string, [string, string]> = {
  "/": ["Sparkz Trader | Honest FX research, backtesting and paper trading",
    "Test FX strategies honestly before risking money: market data, AI probability estimates, cost-aware backtests and paper trading."],
  "/overview": ["Overview | Sparkz Trader", "Latest price, market regime, your last model and backtest, and the paper account at a glance."],
  "/market": ["Market data and indicators | Sparkz Trader", "Candlestick charts with moving averages, RSI, MACD and Bollinger Bands for FX and crypto."],
  "/prediction": ["AI prediction | Sparkz Trader", "Model probability estimates for the next move, framed honestly as probabilities, not certainties."],
  "/backtest": ["Backtesting | Sparkz Trader", "Cost-aware backtests with spread, commission and slippage, and the full equity curve."],
  "/trades": ["Trades | Sparkz Trader", "Every simulated trade from the backtests and paper accounts."],
  "/paper": ["Paper trading | Sparkz Trader", "Paper-trading accounts that follow the strategy with no real money at risk."],
  "/research": ["Research | Sparkz Trader", "Research reports and studies behind the strategies."],
  "/risk": ["Risk | Sparkz Trader", "Drawdown, exposure and risk limits for the paper desk."],
  "/model-lab": ["Model Lab | Sparkz Trader", "Train, evaluate and compare classification models."],
};

function usePageMeta() {
  const { pathname } = useLocation();
  useEffect(() => {
    const [title, desc] = META[pathname] ?? ["Page not found | Sparkz Trader", "This page doesn't exist."];
    document.title = title;
    document.querySelector('meta[name="description"]')?.setAttribute("content", desc);
  }, [pathname]);
}

/** Old addresses used "#/market"; send them to "/market". */
function LegacyHashRedirect() {
  const h = typeof window !== "undefined" ? window.location.hash : "";
  if (h.startsWith("#/")) return <Navigate to={h.slice(1)} replace />;
  return null;
}

const NAV_ITEMS = [
  { to: "/overview", label: "Overview", exact: true },
  { to: "/market", label: "Market" },
  { to: "/prediction", label: "AI Prediction" },
  { to: "/backtest", label: "Backtesting" },
  { to: "/trades", label: "Trades" },
  { to: "/paper", label: "Paper Trading" },
  { to: "/research", label: "Research" },
  { to: "/risk", label: "Risk" },
  { to: "/model-lab", label: "Model Lab" },
];

function Brand() {
  return (
    <div>
      <Link to="/" className="font-display text-[1.35rem] leading-tight text-base-text">Sparkz Trader</Link>
      <div className="text-xs font-semibold uppercase tracking-[0.12em] text-accent-brass mt-1">Paper desk · research</div>
      <div className="mt-4 h-[5px] border-t-2 border-b border-base-text" aria-hidden="true" />
    </div>
  );
}

// Desktop (md and up): a fixed sidebar. Phones: the same sidebar slides in
// over the page from a menu button in the top bar, and closes on navigation.
function Sidebar({ open, onClose }: { open: boolean; onClose: () => void }) {
  return (
    <>
      <div
        className={`fixed inset-0 z-30 bg-base-text/50 md:hidden ${open ? "" : "hidden"}`}
        onClick={onClose}
        aria-hidden="true"
      />
      <aside
        id="app-nav"
        className={`fixed inset-y-0 left-0 z-40 w-64 max-w-[85vw] transform transition-transform duration-200
          md:static md:z-auto md:w-56 md:max-w-none md:translate-x-0 md:transition-none
          shrink-0 border-r border-base-border bg-base-side/85 backdrop-blur flex flex-col
          ${open ? "translate-x-0" : "-translate-x-full"}`}
      >
        <div className="px-4 py-5 border-b border-base-border flex items-start justify-between">
          <Brand />
          <button
            onClick={onClose}
            className="md:hidden -mr-1 p-1 text-base-muted hover:text-base-text"
            aria-label="Close menu"
          >
            <svg width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.8">
              <path d="M5 5l10 10M15 5L5 15" strokeLinecap="round" />
            </svg>
          </button>
        </div>
        <nav className="flex-1 py-3 overflow-y-auto">
          {NAV_ITEMS.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.exact}
              className={({ isActive }) =>
                `block px-4 py-2.5 md:py-2 text-sm border-l-2 transition-colors ${
                  isActive
                    ? "border-accent-brass text-base-text bg-base-tint/80 font-semibold"
                    : "border-transparent text-base-muted hover:text-base-text hover:bg-base-panel/70"
                }`
              }
            >
              {item.label}
            </NavLink>
          ))}
        </nav>
        <div className="px-4 py-3 border-t border-base-border text-xs text-base-muted leading-relaxed">
          Paper trading only. No real-money orders are placed. Historical performance does not guarantee future
          results.
          <a href="https://csparkz-empire.vercel.app" target="_blank" rel="noopener noreferrer" className="mt-2 block font-semibold tracking-wide text-base-muted hover:text-base-text">Powered by C-SPARKZ EMPIRE</a>
          {__APP_VERSION__ && <div className="mt-1">Version {__APP_VERSION__}</div>}
          <nav aria-label="Site" className="mt-2 flex flex-wrap gap-x-3 gap-y-1">
            <a href="/privacy" className="hover:text-base-text hover:underline">Privacy</a>
            <a href="/terms" className="hover:text-base-text hover:underline">Terms</a>
            <button type="button" data-cookie-settings className="hover:text-base-text hover:underline">Cookie settings</button>
          </nav>
        </div>
      </aside>
    </>
  );
}

function TopBar({ onMenu }: { onMenu: () => void }) {
  const { pathname } = useLocation();
  const current = NAV_ITEMS.find((i) => (i.exact ? pathname === i.to : pathname.startsWith(i.to)));
  return (
    <header className="md:hidden sticky top-0 z-20 flex items-center gap-3 px-4 h-14 border-b border-base-border bg-base-side/90 backdrop-blur">
      <button
        onClick={onMenu}
        className="-ml-1 p-1.5 text-base-text"
        aria-label="Open menu"
        aria-controls="app-nav"
      >
        <svg width="22" height="22" viewBox="0 0 22 22" fill="none" stroke="currentColor" strokeWidth="1.8">
          <path d="M3 6h16M3 11h16M3 16h16" strokeLinecap="round" />
        </svg>
      </button>
      <span className="font-display text-lg leading-none">Sparkz Trader</span>
      {current && <span className="text-sm text-base-muted truncate">· {current.label}</span>}
    </header>
  );
}

function Shell() {
  const [menuOpen, setMenuOpen] = useState(false);
  const { pathname } = useLocation();

  useEffect(() => setMenuOpen(false), [pathname]);
  useEffect(() => {
    if (!menuOpen) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setMenuOpen(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [menuOpen]);

  return (
    <div className="flex h-screen overflow-hidden">
      <Sidebar open={menuOpen} onClose={() => setMenuOpen(false)} />
      <main className="flex-1 min-w-0 overflow-y-auto">
        <TopBar onMenu={() => setMenuOpen(true)} />
        <Suspense fallback={<div className="px-4 md:px-6 py-8 text-sm text-base-muted" role="status">Loading…</div>}>
          <Routes>
            <Route path="/overview" element={<OverviewPage />} />
            <Route path="/market" element={<MarketPage />} />
            <Route path="/prediction" element={<PredictionPage />} />
            <Route path="/backtest" element={<BacktestPage />} />
            <Route path="/trades" element={<TradesPage />} />
            <Route path="/paper" element={<PaperTradingPage />} />
            <Route path="/research" element={<ResearchPage />} />
            <Route path="/risk" element={<RiskPage />} />
            <Route path="/model-lab" element={<ModelLabPage />} />
            <Route path="*" element={<NotFoundPage />} />
          </Routes>
        </Suspense>
      </main>
    </div>
  );
}

function Root() {
  usePageMeta();
  const { pathname } = useLocation();
  return (
    <>
      <LegacyHashRedirect />
      {pathname === "/" ? <LandingPage /> : <Shell />}
    </>
  );
}

export default function App() {
  return (
    <AppStateProvider>
      <BrowserRouter>
        <Root />
      </BrowserRouter>
    </AppStateProvider>
  );
}
