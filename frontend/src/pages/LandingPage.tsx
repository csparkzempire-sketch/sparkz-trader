import { Link } from "react-router-dom";

/** The public front page: what Sparkz Trader is, in plain words, and ONE call to action (open the research desk). */
export default function LandingPage() {
  return (
    <div className="min-h-screen flex flex-col">
      <header className="px-4 md:px-10 py-5 border-b border-base-border bg-base-side/80 backdrop-blur">
        <div className="max-w-5xl mx-auto flex items-center justify-between">
          <span className="font-display text-xl">Sparkz Trader</span>
          <span className="text-xs font-semibold uppercase tracking-[0.12em] text-accent-brass">Paper desk · research</span>
        </div>
      </header>

      <main className="flex-1 px-4 md:px-10">
        <section className="max-w-5xl mx-auto pt-14 md:pt-24 pb-12">
          <p className="text-sm font-semibold uppercase tracking-[0.14em] text-accent-brass mb-4">FX research · backtesting · paper trading</p>
          <h1 className="text-4xl md:text-6xl leading-[1.08] max-w-3xl">Test your trading ideas honestly, before you risk real money.</h1>
          <p className="mt-6 text-lg text-base-text/90 max-w-2xl leading-relaxed">
            Sparkz Trader pulls real market data, estimates probabilities with machine-learning models, runs backtests
            that charge spread, commission and slippage, and paper trades the result. No real money ever moves.
          </p>
          <Link to="/overview"
            className="mt-9 inline-flex items-center gap-2 px-7 py-3.5 bg-accent-brand text-white text-base font-bold tracking-wide shadow-lg hover:opacity-90">
            Open the research desk <span aria-hidden="true">→</span>
          </Link>
        </section>

        <section aria-label="What you can do" className="max-w-5xl mx-auto grid gap-4 md:grid-cols-3 pb-16">
          {[
            ["Read the market", "Candlestick charts with moving averages, RSI, MACD, Bollinger Bands and a market-regime label."],
            ["Backtest with real costs", "Every simulated trade pays the spread, commission and slippage, so results aren't flattered."],
            ["Paper trade it", "Paper accounts follow the strategy live with no money at risk, so you see how it behaves."],
          ].map(([t, d]) => (
            <div key={t} className="border border-base-border bg-base-panel/85 p-5">
              <h2 className="text-xl mb-2">{t}</h2>
              <p className="text-base-text/85 leading-relaxed">{d}</p>
            </div>
          ))}
        </section>
      </main>

      <footer className="px-4 md:px-10 py-6 border-t border-base-border bg-base-side/80 text-sm text-base-muted">
        <div className="max-w-5xl mx-auto flex flex-col md:flex-row md:items-center gap-3 md:justify-between">
          <p>Paper trading and research only. Not investment advice. Past performance doesn't guarantee future results.</p>
          <nav aria-label="Site" className="flex flex-wrap gap-x-5 gap-y-2">
            <a href="/privacy" className="hover:text-base-text underline-offset-2 hover:underline">Privacy policy</a>
            <a href="/terms" className="hover:text-base-text underline-offset-2 hover:underline">Terms</a>
            <button type="button" data-cookie-settings className="hover:text-base-text underline-offset-2 hover:underline">Cookie settings</button>
          </nav>
        </div>
      </footer>
    </div>
  );
}
