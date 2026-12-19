# SPARKZ TRADER V2

**SPARKZ Trader 1.0.0** · [Changelog](../CHANGELOG.md) · All rights reserved, see [LICENSE](../LICENSE)

**Broker-connected market data + adaptive grid & basket simulator.**

Real (or synthetic) prices go in. A grid/basket strategy decides. Every order is **simulated** against a
**PAPER ACCOUNT**. There is no route to a real order anywhere in this code:

- `live_trading_enabled` is rejected by the configuration;
- the broker provider has only read endpoints;
- the only working execution adapter is the simulator.

> Results in this repository describe specific periods under stated assumptions. They are not forecasts,
> and nothing here claims the strategy makes money. Read `reports/TECHNICAL_REPORT.md` before reading any number.

## Architecture

```
MarketDataProvider ──ticks/candles──▶ MarketEngine ──MarketState──▶ AdaptiveGridBasketStrategy
 (mock · historical · Yahoo ·                (indicators, regime)           │ analysis → entry → grid → basket
  OANDA read-only)                                                         ▼
                                                                     OrderIntent
                                                                           │
                                         RiskManager (pre-trade gate: limits, cooldown, stale data, stop)
                                                                           │
                                         ExecutionAdapter = SimulationExecutor (spread, slippage, delay)
                                                                           │ Fill
                                     PaperAccount ◀── Strategy.on_fill ◀───┘      EventLog ─▶ SQLite / WebSocket
```

The same `Robot` (in `engine/robot.py`) runs both the backtest (`backtest/engine.py`, closed candles plus an
intrabar price path) and paper trading (`paper/runner.py`, a live provider polled every few seconds).

## Layout

```
backend/app/
  config.py                  settings, safety validation, env-variable mapping, presets
  market/providers/          base.py (interface), mock, historical, yahoo, broker (OANDA, read-only)
  market/                    instruments, indicators, regime, market_engine, history store, sessions
  strategy/                  analysis, entry_engine, grid_engine, position_sizing, basket_manager, strategy
  risk/                      risk_manager (pre-trade gate), drawdown, exposure, margin
  execution/                 order_intent, fill_engine, simulator (SimulationExecutor; LiveExecutionAdapter refuses)
  paper/                     account (PAPER ACCOUNT), positions, trades, runner (live loop + stale-data guard)
  engine/                    robot (orchestrator, status machine, emergency stop), event_log, health
  backtest/                  engine, metrics, stress_test, walk_forward (+ parameter lab)
  database/                  SQLAlchemy models + repository (runs, events, baskets, fills, equity)
  api/ + main.py             FastAPI routes and the /ws/live WebSocket
  research/studies.py        the studies behind the technical report
  cli.py                     command line
backend/tests/               pytest suite
config/presets/              baseline, fixed_grid, atr_grid, signal_grid, video_style, multiplier_high_risk
frontend/                    React + Vite + TypeScript + Tailwind + Recharts dashboard
reports/                     TECHNICAL_REPORT.md and study outputs
```

## Run it

```bash
cd SPARKZ-TRADER-V2
cp .env.example .env              # optional; real env variables take precedence
cd backend && pip install -r requirements.txt

python -m pytest                   # test suite
python -m app.cli presets          # list presets
python -m app.cli download --timeframe 15m          # XAUUSD from Yahoo (GC=F futures as a proxy)
python -m app.cli backtest --preset atr_grid
python -m app.cli backtest --preset video_style --set execution.intrabar_order=RANDOM
python -m app.cli stress --preset atr_grid
python -m app.cli walk-forward --preset atr_grid --space grid.atr_multiplier=0.5,1.0
python -m app.cli lab --preset atr_grid --space grid.atr_multiplier=0.5,1.0 --space target.fixed_usd=5,10,20

uvicorn app.main:app --port 8000   # API + paper loop (MOCK data unless MARKET_DATA_PROVIDER says otherwise)
cd ../frontend && npm install && npm run dev        # dashboard on http://localhost:5173
#   or: npm run build — the API then serves frontend/dist on http://localhost:8000
```

### Market data

| Provider | `MARKET_DATA_PROVIDER` | What it is |
|---|---|---|
| Mock | `MOCK` | Synthetic prices (scenarios: normal, trends, sideways, high_vol, spike, reversals, news_spikes, adverse_trend). Labelled "not market data". |
| Historical | `HISTORICAL` | Stored candles replayed (`data/candles/`). |
| Yahoo | `YAHOO` | Delayed public data; gold is the GC=F future. No real bid/ask: the instrument's typical spread is used. |
| Broker | `BROKER` | OANDA v20 practice or live account. Real bid/ask and candles. Read-only. Needs `OANDA_API_TOKEN` and `OANDA_ACCOUNT_ID` in the environment. |
| MT5 bridge | `BRIDGE` | Quotes and closed 1m candles pushed from your own MetaTrader 5 terminal by `bridge/mt5_bridge.py` (a broker demo works). Real broker bid/ask. Read-only. Needs `SPARKZ_BRIDGE_TOKEN` on both sides. |

Credentials are read only from environment variables. They are never placed in the frontend, the repository,
logs or reports, and `repr()` hides the token.

### Market assistant (multi-timeframe, multi-strategy analysis before every trade)

`app/assistant` reads **1d, 4h, 1h, 15m, 5m and 1m** candles with nine strategies before the robot may open a
trade:

| Strategy | Setup it looks for |
|---|---|
| Trend following | EMA20 > EMA50 > EMA200 (or the reverse), ADX >= 20, price beyond EMA20 |
| Market structure | break of structure (BOS, continuation) or change of character (CHoCH, reversal) |
| Support & resistance | rejection at a level made of several confirmed swing points |
| Supply & demand | price back in a fresh zone: the base candle before an impulsive candle |
| Trendline break | close through the line through the last two lower highs / higher lows |
| S/R flip | a broken level retested from the other side |
| Range trading | ADX < 20, price at a Bollinger band extreme with RSI stretched |
| Liquidity sweep | a wick through a swing point / the Asia range with the close back inside |
| Scalping momentum | 1m/5m: EMA9/21 with a 20-candle breakout, only if the stop is at least 3 spreads |

Every value at a candle uses only candles up to it (a swing point counts once the candles that confirm it
have closed); tests check this by removing later candles. For the latest candles it reports:

- **strategy fit %**: how well each strategy's conditions match the market now, weighted across timeframes,
  as a share of the total (the Assistant page shows it as bars);
- **higher-timeframe bias** from the 1d / 4h / 1h trend and structure;
- **decision** BUY / SELL / WAIT with a **confidence**: active setups vote, weighted by strength, timeframe,
  fit and agreement with the bias. BUY or SELL needs `ASSISTANT_MIN_CONFIDENCE` (default 55%), a setup near
  the robot's timeframe to time the entry, and no opposing bias; otherwise WAIT with the reasons;
  with `ASSISTANT_DECISION=TOP_STRATEGY` the robot instead follows the **highest-ranked strategy** (by fit %)
  among the top `ASSISTANT_TOP_STRATEGIES` (default 1) that has a setup near the robot's timeframe, unless the
  bias points the other way (history results: technical report, section 22);
- **trade plan**: entry, stop, target of the strongest agreeing setup;
- **how long it usually takes**: the same detector's earlier setups on the same timeframe, measured on candles
  before now: how often the target came first, the average result after the spread, and the minutes to target
  or stop (25th / median / 75th percentile).

These are measurements of past and present prices, not predictions.

How the robot uses it (paper trading):

- `SPARKZ_PRESET=assistant` (entry mode `ASSISTANT`): the assistant's decision opens the trade (one position,
  no grid);
- any other preset with `ASSISTANT_GATE=true` (the default): a rule-based entry is held back unless the
  assistant says the same side;
- backtests have no multi-timeframe feed and run without it. Measure the assistant on history instead:
  `python -m app.assistant.study --source dukascopy --start 2025-01-01` (every BUY/SELL traded with the
  plan's stop, a 2R target, an 8-hour time stop and the real spread; by confidence band, strategy and quarter);
- `GET /api/assistant` and the dashboard's **Assistant** page (summary on the Live page) show the latest
  analysis, refreshed every 30 seconds. With the MT5 bridge it uses all six timeframes (the bridge also sends
  1h / 4h / daily history); with a single-timeframe feed it builds the higher timeframes from it.

### Live prices from MetaTrader 5 (MT5 bridge, read-only)

For a broker that offers MetaTrader 5 (OANDA is not available everywhere), a small script on the computer
running MT5 pushes its quotes to the V2 server. It only reads prices (`symbol_info_tick`, `copy_rates_from_pos`);
a test checks that it contains no order call. The MetaTrader5 Python package runs on Windows only.

1. Pick a long random secret, e.g. `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
2. Start V2 with the bridge as its data source (same computer, or a server the bridge can reach):

   ```powershell
   $env:MARKET_DATA_PROVIDER = "BRIDGE"
   $env:SPARKZ_BRIDGE_TOKEN = "<secret>"
   cd SPARKZ-TRADER-V2/backend; uvicorn app.main:app --port 8000
   ```

3. With MT5 open and logged in, in another window:

   ```powershell
   pip install MetaTrader5
   $env:SPARKZ_BRIDGE_TOKEN = "<secret>"
   python SPARKZ-TRADER-V2/bridge/mt5_bridge.py --symbol XAUUSD --server http://127.0.0.1:8000
   ```

   `--symbol` is the broker's name for gold (XAUUSD, XAUUSDm, GOLD, ...). MT5 reports times in the broker's
   server time: the bridge detects the offset while the market is open; otherwise pass `--utc-offset 3`
   (server time minus UTC, in hours). At start it sends about two weeks of closed 1-minute candles so the
   indicators are ready at once, then a quote every 2 seconds.

The paper loop then trades the PAPER ACCOUNT on your broker's real bid/ask (`GET /api/bridge/status` shows
what has arrived). `GET /api/bridge/spread` reports your broker's real spread: from every distinct live
quote, and from the spread MT5 records on each 1-minute candle (sent with the start-up history, so it has
numbers even while the market is closed), with the median, 90th/99th percentile and a split by session (UTC),
next to the 0.54 the backtests assume. Rerun a study with your figure, e.g.
`python -m app.research.scalp_study --tfs 15m,1h --spread <median>`. If the quotes stop (terminal closed, weekend), the market shows as closed and new positions
are blocked until they return. The server rejects pushes without the secret, malformed prices, and times in
the future (the usual sign of a wrong `--utc-offset`).

### Trade history and assistant backtest pages

- **Trade history** lists every closed SPARKZ trade on the robot's market for one account type (MT5 demo, MT5 real,
  paper simulation), across restarts (from the SQLite database), with won / lost, win rate, best / worst, the
  balance after each trade, and the running total against the starting balance: the MT5 balance when the
  robot first synced to it. `GET /api/trades?mode=MT5_DEMO`.
- **Assistant backtest** runs the assistant robot over hourly gold history (free Dukascopy data, downloaded and
  stored on first use, then topped up) for a 1h, 4h or 1d robot, with your spread, confidence threshold and
  decision rule: the study of the technical report, sections 21–22, from the dashboard. `POST /api/backtest/assistant`.
  The older Backtest, Stress tests, Walk-forward and Parameter lab pages test the grid / basket presets.

### Chart page: a clean chart and a Scan button

The dashboard's **Chart** page shows live candles only (5m, 15m, 1h, 4h, 1d). Nothing is drawn until you press
**Scan this chart** (`GET /api/chart/scan?symbol=...&tf=...`, `backend/app/assistant/scan.py`). The scan reads the
whole chart and shows:

0. **What the market says now** (top of the page), from every strategy at once
   (`backend/app/assistant/setups.py`): supply & demand, price action (BOS / CHoCH), support & resistance, S/R flip,
   trendline break, liquidity sweep, trend following and range. Each one is:
   - **CONFIRMED BUY / SELL:** its entry candle has closed on one of the last 3 candles, the trade has not reached
     its stop or target, and price has not run more than half the risk past the entry. You get the entry, stop loss
     and take profit. Supply & demand needs the candle in the zone to close in the zone's direction.
   - **WAITING:** price is near the setup (a fresh zone, a level touched 2+ times, the swing whose break is a BOS /
     CHoCH, a trendline), and the scan names the candle that would confirm it.
   - **—:** nothing near.
   Each strategy's record on this chart (the same rule replayed on past candles, after the spread) is next to it.
   The overall answer is ENTRY CONFIRMED only for a confirmed setup that suits the market's state (with the trend; in
   a range, not a trend setup), has not lost money on this chart, and is not contradicted by another confirmed
   setup; otherwise WAIT (a setup forming), CONFIRMED BUT RISKY, or NO TRADE. The scan re-runs by itself when a new
   candle closes.
1. **What the market is doing:** BULLISH, BEARISH or CONSOLIDATING, from the swing structure (last BOS / CHoCH),
   EMA20 vs EMA50, the close vs EMA50 and ADX, with the evidence and the higher timeframes' reading.
   **Was it right before?** The same rule applied to every past candle of this chart (only the candles known at the
   time): how often price then moved 1 ATR in that direction before 1 ATR against it within 10 candles (for a range:
   still inside it), next to the same figure for any candle. Gold lines drawn ahead of the last candle show where
   price actually went 10 candles after those past readings (typical, and 1 in 4 further / less far).
2. **The trend plan** (in the JSON as `plan`; the page shows the setups above instead): in a trend, entry at the close, stop beyond the last confirmed swing (0.2 ATR of
   room), take profit 2x the risk, capped at the next support / resistance level. The same plan replayed on this
   chart's past candles of the same state gives its record after the spread and a verdict. In a range: WAIT, with
   the range edges whose break starts a new trend (fading the range edges lost money on gold, BTC, ETH and EURUSD at
   1h / 4h / 1d when this was built).
3. **The strategy that fits,** with the assistant's ranking and its own plan as a second opinion.
4. The drawings: trendlines, support / resistance, supply / demand zones, the range, swing points and BOS / CHoCH.

A scan is a reading of this chart's own history, not a promise. On the markets checked when this was built, the
trend / range reading was about as often right as any candle (no better than chance); the page says so when that
is the case. Tested to make money after costs: only the gold, BTC and ETH daily robots.

**Markets:** the robot's market (live from MT5); any market your MT5 bridge watches (`--watch`, live broker prices);
and, from Yahoo Finance (free, no account; chart only, never traded), forex, commodity futures (gold, silver, oil,
gas), index futures (S&P 500, Nasdaq, Dow), stocks (Apple, Nvidia, Tesla, ...) and crypto (Bitcoin, Ethereum, ...),
plus any Yahoo symbol you type (`AAPL`, `BTC-USD`, `EURUSD=X`, `CL=F`, `^GSPC`). Yahoo is delayed about 10-20
minutes for stocks and futures, has no bid/ask (the setups assume a typical spread for the kind of market), and
stocks only move in their exchange's hours. The list is in `backend/app/market/catalog.py`.

For live broker prices on more markets, add `--watch` to the bridge with your broker's names:

```
python bridge\mt5_bridge.py --symbol XAUUSDm --server http://127.0.0.1:8010 --trade --watch EURUSDm,GBPUSDm,USDJPYm
```

`--watch` sends market data only (`POST /api/bridge/watch`); the robot still trades only `--symbol`.
On the robot's market the chart also draws the robot's own SPARKZ trades (entry arrow, exit with the result,
and the open trade's entry, target and loss limit).

**Structure alerts:** a new BOS or CHoCH on a closed candle of a watched market goes to the Event log (type
`STRUCTURE`), the Chart page and Telegram. Timeframes: `CHART_ALERT_TFS` (default `1h,4h,1d`; `off` disables).
`GET /api/chart?symbol=EURUSD&tf=1h` returns the same data as JSON.


`GET /api/chart` still returns the full label set (setups, levels, the price action map in `pa`) as JSON for
other tools; the page no longer draws it.

### Economic news & market intelligence (dashboard: Economic news)

A page for the releases, central banks and headlines that move gold and the dollar, connected to the robots' risk
engine. Everything comes from real sources; a value a source does not give is shown as "not available", never
estimated. Code: `backend/app/news/` (providers, centre, risk, ai, gold notes), API `backend/app/api/news.py`
(`/api/news/...`), page `frontend/src/pages/NewsPage.tsx`.

**Sections:** News overview (next major release with countdown, high-impact events, today's events, XAUUSD headline
sentiment, gold volatility from real 1h candles, the gold robot's news mode) · Economic calendar (today / tomorrow /
this week / next week / recently released, impact and currency filters, red / orange / green impact, live countdowns,
actual vs forecast vs previous) · Gold market intelligence (US data, Federal Reserve, other central banks and
geopolitics: why each matters, what has tended to support or pressure gold, what to watch, next and last release) ·
Live financial news (headline, time, source, category, instruments, official release vs news report, link) · AI news
analysis (pre-news and post-news) · News alerts · News settings (timezone, alerts, news trading policy, source status).
Times default to **Africa/Lagos (WAT)**; change it in News settings.

**Data sources and keys** (put keys in `.env`; they never reach the browser; restart with START_SPARKZ.bat):

| What | Source | Key | Cost |
|---|---|---|---|
| Calendar: events, times, impact, forecast, previous | Forex Factory weekly export (`nfs.faireconomy.media`) | none | free |
| Calendar with actual values (alternative) | Financial Modeling Prep, `NEWS_CALENDAR_PROVIDER=fmp` + `FMP_API_KEY` | yes | paid plan (the economic calendar is not in FMP's free plan, per third-party comparisons - check FMP's pricing) |
| Actual values of US releases (CPI, core CPI, PPI, PCE, NFP, unemployment, claims, retail sales, GDP, earnings) | FRED (St. Louis Fed), `FRED_API_KEY` | yes | free: https://fredaccount.stlouisfed.org/apikeys |
| Headlines | Federal Reserve, BLS, BEA, US Treasury, ECB, Bank of England (official RSS), CNBC, MarketWatch (public RSS) | none | free |
| More headlines | Finnhub `FINNHUB_API_KEY` (its economic calendar is premium and not used) | yes | free tier |
| AI analysis and headline sentiment | Claude (Anthropic API): `ant auth login` on the PC, or `ANTHROPIC_API_KEY` | yes | pay per use; capped by `NEWS_AI_MAX_PER_DAY` (default 40) |

Reuters, Bloomberg and the Financial Times have no free public feed and are not integrated. A FRED actual is shown
only when FRED published a new observation on the release day (computed from the official series and labelled so);
until then the actual stays "pending" / "not available". Sources are checked every few minutes; a failing or stale
source (calendar older than 3 h, headlines older than 1 h) is shown on the page with its last error.

**AI analysis** (Claude, model `NEWS_AI_MODEL`, default `claude-opus-5-5`): for an event it writes what is scheduled
or happened, why it matters for gold, the expectation (only the calendar's forecast), result vs expectation, a
possible bullish and bearish gold scenario, expected volatility, variables to watch and a short interpretation. It
gets only the values above, SPARKZ's notes and the loaded headlines, and is told not to add numbers or news. Every
output is labelled "AI analysis - not an official forecast" with the model and time. High-impact USD releases are
analysed automatically once before and once after the release; others with the button. It never trades.

**News risk monitor** (`backend/app/news/risk.py`; settings in News settings, defaults in `.env`):
- **NORMAL:** normal strategy and risk limits.
- **CAUTION** (high-impact event for the market's currencies within 120 min before / 60 after): new trades of the
  gold robot and the multi-market robot use `NEWS_CAUTION_RISK_SCALE` x the risk (default 0.5; if even 0.01 lot is
  too big for the reduced risk, the trade is skipped); the demo scalper waits.
- **RESTRICTED** (inside the event's window: default 30/30 min; FOMC 60/90, CPI and NFP 45/45, PCE 30/30; switch
  any group off): no new position.
- Open positions keep their stop loss and take profit and are managed as usual. The news never opens, closes or
  enlarges a trade and never removes a stop. If the calendar cannot be loaded, "if the calendar cannot be loaded"
  decides: allow (default, shown as "news protection NOT active"), caution, or restrict.

**Alerts:** in the page (and on Telegram if switched on) 60 / 30 / 15 / 5 minutes before and at the release, then
when the actual arrives and when it is far from the forecast; FOMC, CPI, NFP, PCE, all high-impact events for chosen
currencies, optional geopolitical and central-bank headlines. Each alert is raised once (stored with a unique key).

**Database:** tables `economic_events`, `news_event_history` (every change of forecast / actual / time),
`financial_news`, `news_sources`, `news_analysis`, `news_alerts`, `news_user_preferences` in the same SQLite file,
created at start and kept for later study.

### Candlestick intelligence (SHADOW mode)
The "Candlestick intelligence" page recognises 55 candlestick patterns and 34 price-action events on CLOSED candles
(H4 direction, H1 structure, M15 setup, M5 confirmation), scores them (WEAK / MODERATE / STRONG / VERY_STRONG, with the
breakdown) and gives one BUY / SELL / WAIT / NO_TRADE with a structural entry zone, stop, targets, R:R and an expiry.
WAIT always says what must happen; NO_TRADE says exactly why. It is registered as SHADOW: nothing is executed, the hybrid
selector and the risk manager are unchanged. The gold history backtest found no pattern reliably profitable on its own
after costs. Details: `docs/CANDLESTICK_INTELLIGENCE.md`. Rebuild the pattern memory with
`python -m app.market.candlestick_intelligence.memory` (from `backend/`).

### Analysis desk (manual trading)
"Analysis desk" analyses every market the MT5 bridge watches every 2 minutes and tells you the direction (from H1+M15
structure, H1 quant trend and the daily strategy bias) and only the setups with evidence behind them: the daily
trend-following setup on gold, BTC and ETH (PROVEN in testing) and the 1-hour gold triangle breakout (PROMISING). Each
setup has entry, stop, targets, lot size for your MT5 account, expiry and what cancels it, and is drawn on the
dashboard chart and, with the SPARKZ_Desk expert (`INSTALL_MT5_DESK.bat`), on your MT5 charts. It never places an
order: you place the trade yourself. New ACTIVE setups are also sent to Telegram. Details: `docs/ANALYSIS_DESK.md`.

### Demo forward test
"Demo forward test" trades every strategy (daily trend-following, chart patterns, quant, candlesticks) side by side on
the MT5 DEMO account and on paper, with a scoreboard per strategy next to its historical result. Off by default
(`FORWARD_TEST=on` in .env); a real account is always refused. Details: `docs/FORWARD_TEST.md`.

### SPARKZ Unified Market Intelligence (SUMI)
The "Unified intelligence" page runs every engine (validated daily strategy, quantitative, candlestick, momentum, chart
pattern, market structure, economic news, cross-market, historical) on ONE market snapshot, groups their evidence so the
same price move is counted once, and gives one deterministic BUY / SELL / WAIT / NO_TRADE. Only an eligible (validated)
strategy can produce BUY / SELL; unvalidated engines' setups are recorded as shadow signals. The orchestrator never
places orders; proposed plans go through a common dry-run risk authorisation. Decisions and snapshots are stored and can
be replayed. Architecture, results and deployment: `docs/SUMI.md`.

### SPARKZ QUANT - quantitative market intelligence (SHADOW mode)
The "SPARKZ Quant" page analyses markets from numbers only (no chart): data validation, volatility (ATR, realised,
EWMA, Parkinson / Garman-Klass / Rogers-Satchell, instrument-relative percentiles), swings with left/right
confirmation, regression slopes, z-scores, autocorrelation, regimes, historical analogues and a BUY / SELL / WAIT /
NO_TRADE assessment with a structural plan and broker-spec position sizing, plus a consolidated view of all engines.
Probabilities are shown only for models that passed out-of-sample validation AND were approved by the owner;
otherwise "PROBABILITY NOT YET VALIDATED". Research: `python -m app.quant.research` (7 min). Results and the
comparison with the technical engines: `docs/SPARKZ_QUANT.md`.

### Chart pattern intelligence (SHADOW mode)
The "Chart patterns" page finds 18 chart formations (double top / bottom, head and shoulders and inverse, rising /
falling wedges, bullish / bearish flags, pennants and rectangles, ascending / descending / symmetrical triangles,
ascending / descending / horizontal channels) from confirmed swings only, tracks each one as PROVISIONAL, DEVELOPING,
BREAKOUT_PENDING, CONFIRMED, FAILED or EXPIRED, draws its boundaries on the chart and combines it with the candlestick
engine, market structure and H4 / H1 / M5 into one BUY / SELL / WAIT / NO_TRADE with entry, structural stop, measured
targets and expiry. Entry style: `CHART_ENTRY_STYLE=CONSERVATIVE` (breakout + retest, default) or `AGGRESSIVE`.
Registered as SHADOW: nothing is executed. Details and the gold backtest: `docs/CHART_PATTERNS.md`.

### AI news intelligence (Economic news page)

`backend/app/news/intel/` reads a release with its economic meaning (CPI: headline and core together), takes official
figures from the BLS API (or labelled figures you type in), and checks the gold reaction on the live MT5 feed before
saying BUY, SELL, WAIT or NO TRADE (MANUAL signals only; DEMO AUTO not enabled; LIVE refused). Missing or stale data
always gives WAIT. Three pathways (`pathways.py`): MACRO_NEWS_REACTION (the release's meaning, confirmed by the
market), POST_NEWS_MOMENTUM and REVERSAL (price-action signals that can act on an IN LINE or MIXED release only when
the market's own structure confirms them under stricter rules - labelled as price action, never as a news surprise).
Every WAIT / NO_TRADE carries a reason code; each BUY / SELL is also recorded as a hypothetical signal (no order).
See `docs/INCIDENT_2026-12-10_CPI.md`. Gold feed check, read-only: double-click `CHECK_MT5_FEED.bat` (or `CHECK_MT5_FEED.bat XAUUSD`) -
it lists the gold symbols your MT5 really has, reads the live tick and 1-minute candles, and confirms the SPARKZ
server receives the same symbol. The price bridge must run with `BRIDGE_SYMBOL` set to the exact Market Watch name.

### AI news performance (Economic news page)

`backend/app/news/perf/` makes every news decision checkable. Each economic event is an immutable, hash-checked
record (`reports/news_perf/records.jsonl` shipped, `data/news_perf/records.jsonl` on the PC) whose every figure
says what it is (official actual, recorded consensus, reference estimate, previous, revised previous), where it
came from and when, and whether it was captured LIVE, existed BEFORE the release, or was retrieved AFTER it. The
tab shows the event history, actual vs forecast, gold's reaction at 1 / 3 / 5 / 15 / 30 / 60 minutes and 4 hours
(change, %, direction, excursions, reversal, persistence), the original decision and its assessment, and the
statistics with sample sizes and 95 % intervals. LIVE decisions and research REPLAYS are never mixed; replays use
only candles closed at each minute. Missing records or prices are shown as INCOMPLETE, never filled in.
On the PC: `python bridge/export_mt5_history.py --date 2026-12-10` (read-only) saves gold's MT5 history for a
release day; `python -m app.news.perf.cli import-sessions` (from backend/) turns the engine's own session files
into LIVE records. No automatic calibration: see the policy on the tab.

### Hybrid strategy selector (INTELLIGENT HYBRID mode)

`backend/app/hybrid/` decides, for a market at a moment, which strategy may act - TREND_FOLLOWING (the validated
daily robots), SCALPING, RANGE_STRATEGY or NO_TRADE - and records why in the `strategy_decisions` table. The risk
manager and every existing check still decide the trade afterwards; the selector never sizes or opens anything.
- **Eligibility comes from the stored evidence** (`eligibility.py`, `stats.py`): PROVISIONALLY_VALIDATED needs at
  least 100 trades, a positive average after costs with t >= 2 (the smallest of plain, HAC and monthly t), a
  block-bootstrap interval above 0, a positive last 40 % (out-of-sample), at least 60 % positive 3-year windows and a
  drawdown of at most 25R. VALIDATED - the only live-eligible status - also needs the multiple-testing bar, a matching
  code/evidence fingerprint (`provenance.py`), the broker's current swap rates passing at 2x, and an independent
  check recorded in `reports/studies/verification.json`. Today: gold, BTC and ETH daily PROVISIONALLY_VALIDATED
  (demo / research only); scalping DEMO_ONLY (−0.12R per trade); stand-alone range trading and other markets SHADOW
  (recorded, never executed); grids, martingale and lot escalation RESEARCH_ONLY (refused for MT5).
- **Swap costs**: `COLLECT_MT5_SPECS.bat` (read-only, never trades; `python bridge/collect_mt5_specs.py --symbols
  XAUUSDm,BTCUSDm,ETHUSDm`) reads each symbol's MT5 swap specification and sends it to `POST /api/costs/swaps/report`;
  `GET /api/costs/swaps` shows it; the history has no
  swap, so `python -m app.research.swap_sensitivity` shows the rate each robot can absorb (gold ≈ 10 %/yr, BTC ≈ 69 %,
  ETH ≈ 92 %, charged on both sides; report section 31). Dashboard: Assistant page, "Overnight swap costs".
- **Regime** (`regime.py`): STRONG / WEAK BULLISH or BEARISH, RANGING, HIGH_VOLATILITY, NEWS_RISK, UNCERTAIN. Tested
  as a filter on the daily robots' 925 trades (report section 30): it would have cut total profit by more than half,
  so for them it is advisory only. It restricts scalping (trend and calm only, with the trend).
- **NO_TRADE also when:** the candles are invalid or stale, the news monitor says RESTRICTED, the account guard has
  a problem, or the spread is above 10 % of the risk to the stop.
- **Where:** the multi-market robot's proposals and approvals, the gold robot's opening orders (MT5), the demo
  scalper. Dashboard: Assistant page, "Hybrid strategy selector" (status, evidence, latest decisions, decide now).
  API `/api/hybrid/status`, `/api/hybrid/decisions`, `/api/hybrid/decide`. `HYBRID_MODE=off` records decisions
  without gating on demo; a real account always needs a VALIDATED strategy. Full audit of every strategy: `docs/STRATEGY_AUDIT.md`.

### Trade direction, margin guard, closing one position

- **Trade direction** (phone app, Bot screen; or `TRADE_DIRECTION` in `.env`): **AUTO** (default: each robot
  follows its analysis), **BUY only** or **SELL only**. It applies to the gold robot, the multi-market robot and the
  demo scalper. Open trades are never closed or reversed by it; a scalper run stops pressing when its side is
  switched off.
- **Margin guard** (`app/risk/guard.py`): no new trade if the margin level (equity / used margin) would fall below
  `MARGIN_MIN_LEVEL` (default 1000 %). Below `MARGIN_ALERT_LEVEL` (default 300 %), Telegram is told and the newest
  SPARKZ position is closed, one a minute, until the level is back above it. Exness force-closes far lower (margin
  call 60 %, stop out 0 %); 0 turns either rule off. Both are in the phone's Settings.
- **Account guard** (`app/risk/account_guard.py`): measured on MT5 EQUITY for all robots together and saved in
  `data/account_guard.json`, so a restart does not reset it. Daily loss: no new trade from any robot once equity is
  `ACCOUNT_DAILY_LOSS_PERCENT` (default 3) below the UTC day's start, until 00:00 UTC. Drawdown: no new trade once
  equity is `ACCOUNT_MAX_DRAWDOWN_PERCENT` (default 10) below its high point, until you press **Reset the high point**
  on the phone's Bot screen (also needed after a deposit or withdrawal). Telegram is told once; `/status` shows both.
  Open trades are not closed by it (the emergency stop does that).
- **Strategy agreement, not "confidence":** the assistant's percentage is the share of its strategies' votes that
  agree, not a chance of winning - in the daily history tests higher agreement did not give better results. The
  app now calls it "strategy agreement (not a probability)" and shows, for daily markets with a history study, how
  trades at the same agreement level actually did (`app/assistant/calibration.py`).
- **Close one position:** phone app, Trade screen: tap a position, then **Close this position**. Only positions
  SPARKZ opened are listed (gold robot, multi-market robot, scalper). `GET /api/positions`,
  `POST /api/positions/{ticket}/close`. Needs the bridge from this version (START_SPARKZ.bat now restarts it).
- **Split exits** (one trade closed in parts at 1R / 2R / trailing) were tested on the gold, BTC and ETH daily
  robots and earned 10-30 % less than the single exit, so the robots keep the single exit (report section 29).

### Multi-market robot: other markets, Off / Ask me / Automatic

Each market the bridge watches has a mode on the **Multi-market robot** page: **Off** (not scanned), **Ask me**
(a proposal you approve, the default) or **Automatic** (placed by itself, with every check of a manual approval,
and you are told on Telegram). The gold robot's own market is Off here unless you switch it on (that could double
the position). Modes are saved in `data/approvals.json`; `APPROVAL_DEFAULT_MODE` sets new markets' mode.

### Scalper (demo only)

**Press mode (`SCALP_MODE=press`, the default): the strategy you described.**
- A run starts only when the trend analysis below agrees.
- The first trade is 0.01 lot, with a small take profit `SCALP_PRESS_TP` (1.5 $) and a stop loss `SCALP_PRESS_SL` (3 $), both set in MT5.
- When MT5 takes the profit, the next trade opens at once at double the lots (0.02, 0.04 …, up to `SCALP_LOT_CAP`), as long as everything still agrees:
  - the 1h + 15m trend is unchanged and not consolidating;
  - no change of character (CHoCH) on the 1-minute structure;
  - the last `SCALP_SECONDS_WINDOW` (30) seconds of MT5 prices are not moving against it.
- The run ends on a turn (the open trade is closed), on a stop loss, or after 30 minutes. The next run starts at 0.01.
- Tested on 2025 gold: it lost in every version, and doubling made it lose more (technical report §26.5). That's why it is demo only.
- **Close first, then double:** each trade is closed in profit by its own take profit in MT5. Only then is the trend checked again and the next, bigger trade opened. Two trades of a run are never open together.
- **Many markets at once (`SCALP_MARKETS=all`, the default):**
  - The scalper runs on gold and on every market the MT5 bridge watches (`BRIDGE_WATCH`: EURUSD, BTCUSD …), each with its own analysis and lot ladder, at most `SCALP_MAX_MARKETS` (4) runs at once.
  - For a fixed set, use a list such as `SCALP_MARKETS=XAUUSD,EURUSD,BTCUSD`.
  - Outside gold, the take profit and stop are `SCALP_PRESS_TP_ATR` (0.4) and `SCALP_PRESS_SL_ATR` (0.8) × the market's 5-minute ATR.
  - Other markets have no 1-minute candles from the bridge, so their fastest structure is the 5-minute one and their prices arrive every 5 seconds.
  - These markets have no minute-level test: only gold has minute history here.

The earlier version (`SCALP_MODE=ladder`):

The scalping robot you asked for (Scalper (demo) page; Telegram `/scalp_start`, `/scalp_stop`; `app/scalper/robot.py`).

**How it trades:**
- Analysis (`app/scalper/signals.py`), at every closed 5-minute candle while flat:
  - **Follow the trend:** the 1h EMAs and the 15m market structure must agree. In an uptrend it only buys, in a downtrend it only sells.
  - **Wait in consolidation:** no trade while the 15m ADX is below `SCALP_ADX_MIN` (20).
  - **Enter at a level:** only after a pullback to support (15m EMA20 zone, structure intact), confirmed by a 5m candle closing beyond the previous one. Resistance and a bearish candle in a downtrend.
- First trade: the stop loss goes beyond the pullback (`SCALP_MIN_SL` to `SCALP_MAX_SL`, 1.5–8 $) and the take profit at `SCALP_RR` (2) × that distance, both set in MT5.
- Adds: a trade of double the lots each time price moves `SCALP_STEP` (2 $) further its way, up to `SCALP_MAX_ADDS` (3). The stop loss of the whole cycle then moves up to the previous entry.
- End of a cycle: at the take profit, at the stop loss, when the 15m structure turns against it ("trend changed"), or after `SCALP_MAX_MINUTES` (30). After a losing cycle it pauses `SCALP_COOLDOWN_MINUTES` (30).
- Next lot: doubles after a winning cycle (up to `SCALP_LOT_CAP`, 1.28), and goes back to 0.01 after a loss.

**Safety:**
- **DEMO accounts only:** the server and the bridge both refuse a real account, even with MT5_LIVE and `--live`. Each trade is capped by the bridge's `--max-scalp-lots` / `BRIDGE_MAX_SCALP_LOTS`.
- It starts **stopped**. The pause switch and the news filter apply to it.
- Tested first on real 2025 gold: it lost on every account size, and so did five other scalping ideas (technical report §26).

### News filter

No NEW trade, of the gold robot or the multi-market robot, from `NEWS_MINUTES_BEFORE` (30) minutes before to
`NEWS_MINUTES_AFTER` (30) after high-impact news for the currencies the market depends on (a pair's two currencies;
gold, oil, crypto and US indices: USD). Calendar: the free Forex Factory weekly export, read at most hourly. If it
cannot be read the filter blocks nothing and says so. In Automatic mode a blocked proposal waits and is placed after
the news if it is still valid. Closing is never blocked. Upcoming events are listed on the Multi-market robot page.
The daily robots decide at the daily close, which rarely falls on news, so the filter seldom acts. See
`backend/app/market/news.py`.

### Recommended setup (SETUP_SPARKZ.bat asks first)

These are the only robots that held up after costs in the 2008–2026 tests (technical report §21, §24 and §28):
- the **daily gold robot** (`assistant_daily`);
- the multi-market robot on **BTCUSD and ETHUSD**, daily timeframe and **automatic** (`APPROVAL_AUTO_MARKETS=BTCUSD,ETHUSD`, `APPROVAL_DEFAULT_MODE=off`).

**Risk:** 0.5 % per trade (`RISK_PERCENT`, `APPROVAL_RISK_PERCENT`), never above 1 % (`MAX_RISK_PERCENT`), with a 3 % total risk limit.

**Off:** the scalper (`SCALPER=off`), because every intraday version lost.

A market you set yourself in the app (off / ask / auto) keeps your choice. Before any real money, follow `docs/PHASE_F_CHECKLIST.md`.

**What to expect** (technical report §28: all three together on one account, 2018–2026, 0.5 % risk, after costs, without swap):
- about **7–8 % a year**;
- a **worst fall of about 6 %**;
- a **worst month of about −3 %**;
- about **6 months in 10 profitable**;
- losing runs of up to 12 trades;
- at 1 % risk, about 14 % a year with a fall of about 10 %.

Small accounts skip many trades, because 0.01 lot is too big for the risk limit. Live results are usually worse (swap on crypto, fills). No guarantee: history is not a promise.

### Login, live updates, settings and real money from the phone

- **Login** (`app/auth.py`):
  - The dashboard password is kept only as a PBKDF2-SHA256 hash (`SPARKZ_DASHBOARD_PASSWORD_HASH`, written by `SETUP_SPARKZ.bat`).
  - Logging in gives the phone or browser a signed token valid `SPARKZ_SESSION_DAYS` (7). The password itself is not sent again.
  - **5 wrong passwords** from one device lock it for 15 minutes. **20 wrong passwords** in an hour lock every login for an hour. Telegram is told.
  - There's a limit of 600 requests a minute per device.
  - *Sign out everywhere* (app Settings) ends every session.
- **Live updates:** the phone app receives every change within a second (`/ws/mobile`) and falls back to checking every 5 s if the connection drops.
- **Settings from the phone** (app Settings, `/api/settings`, `app/settings_store.py`):
  - What you can change: gold robot risk, the total risk limit, the scalper (mode, markets, take profit and stop, lot cap, run length, seconds view) and the multi-market robot's risk and open trades.
  - Each value is checked before it applies, all or nothing. Changes apply at once, are kept over `.env` after a restart (`data/settings_overrides.json`), and are logged and sent to Telegram. *Reset* goes back to `.env`.
- **Real money from the phone** (`app/live_switch.py`). Only possible when it is **armed on the PC**:
  - `LIVE_SWITCH=armed`: the setup asks.
  - The MT5 bridge (window 2) asks you to type `I ACCEPT THE RISK` at every start. Press Enter for demo only.
  - Switching ON then needs your password again (with the lockout) and the word `LIVE`.
  - Switching OFF is one tap, or Telegram `/live_off`.
  - After a restart it is OFF. Telegram is told each time.
  - The scalper stays demo only.

### Trade rules: the risk manager approves every gold robot trade

`app/risk/risk_manager.py`: the AI (the tested assistant) proposes, the risk manager decides. Every new trade must pass these checks; closing a trade is never blocked.

- **Lot size from your current equity.**
  - The lots are chosen so that the stop loss costs about `RISK_PERCENT` (0.25 %) of the equity. That's MT5's equity when trading through the bridge.
  - Lots are rounded down to 0.01, and the smallest lot is 0.01.
  - If even 0.01 lot would lose more than `MAX_RISK_PERCENT` (0.5 %), the trade is **skipped** and the reason is logged.
  - Lots are never raised after a loss: no martingale, no grid, no averaging down.
  - The bridge checks the money at risk again with MT5's own `order_calc_profit`.
- **At most `MAX_TRADES_PER_SESSION` (2) trades per session.** Sessions (UTC): Asia 00–07, London 07–12, New York 12–21, late 21–24.
- **After `MAX_CONSECUTIVE_LOSSES` (2) losing trades in a row**, no new trade for `LOSS_STREAK_PAUSE_HOURS` (24 h).
- **Never without a stop loss.** The plan's stop is used, or else the robot's basket loss limit, which must fit under the maximum.
- **No grid, adds or multipliers on MT5.** With `EXECUTION_MODE=MT5_DEMO` or `MT5_LIVE`, the server refuses to start with a grid, adds or lot multipliers. Those stay for backtests only.
- **Explained with numbers:** every decision shows its indicators, as numbers and in plain words, on the phone app's Bot screen (`app/market/indicator_table.py`): EMA 20/50/200, RSI 14, MACD, ATR 14, Bollinger Bands, support and resistance.

**What this means for the daily robot.**
- Its stops are wide: the median since July 2025 is about **$200**. 0.01 lot then risks about $200, which is 2 % of $10,000.
- With a 0.5 % maximum, a $10,000 account takes only about 1 in 10 of those trades. It needs about $50,000 for most of them.
- To trade more of them on a smaller account, raise `MAX_RISK_PERCENT` in the setup. You choose the risk.

### SPARKZ phone app (installable, black and gold)

Open **`/app`** on the SPARKZ address: `http://127.0.0.1:8010/app` on the PC, or the phone link Telegram sends (`/link`). Then install it:
- **Android Chrome:** menu ⋮ → *Install app*.
- **iPhone Safari:** Share → *Add to Home Screen*.

It is a PWA built from `frontend/mobile.html` and `frontend/src/mobile`, served by the same server, behind the same dashboard password.

**Screens:**
- **Home:** equity, balance, floating and today's P&L, gold price, robot state, open trades, account type and server.
- **Bot (AI control centre):** **START / PAUSE / RESUME / STOP / EMERGENCY STOP**, the scalper switch (demo), what the AI decided and why, and live activity from every robot.
- **Trade:** laid out like the MT5 phone app: balance, equity, margin, free margin, margin level, and every SPARKZ position with entry → current price, profit, S/L, T/P and ticket.
- **History:** closed trades of all three robots, filtered by robot.
- **Stats:** win rate, net profit, profit factor, max drawdown, average win and loss, equity curve, and results by robot.
- **Settings (gear):** account and broker server, the multi-market robot's off / ask / auto per market, the scalper's settings, and sign out.

**Commands** (`app/api/bot.py`, `POST /api/bot/...`):
- **PAUSE:** no new trades. Open trades keep their stop loss and take profit.
- **STOP:** the same until START, and the scalper is switched off.
- **EMERGENCY STOP:** blocks every new order and cancels orders not yet sent to MT5. With the box ticked, or `EMERGENCY_CLOSE_POSITIONS=true`, it also closes every SPARKZ trade. Positions you opened yourself are never touched.

**Where the figures come from:** MT5 through the bridge (`GET /api/mobile/summary`, refreshed every 3 s) and the robots' own trade records (`GET /api/mobile/history`). The paper account is labelled SIMULATION.

**Safety:**
- The phone only sends commands. Trading runs on the PC with MT5, so closing the app or losing signal changes nothing.
- Real money can only be switched on at the PC.

### Pause from your phone (Telegram) and the dashboard on your phone

**One pause switch for both robots** (`app/control.py`): Telegram **/pause** (or the button from **/menu**), or
**PAUSE ALL TRADING** on the dashboard: no new trade from the gold robot or the multi-market robot until **/resume**
(or RESUME TRADING). Open trades keep their stop loss and take profit in MT5. The pause is saved and survives a
restart. Other Telegram commands: **/status** (robots, open trades, total risk, MT5 balance), **/link**, **/help**.
Only `TELEGRAM_CHAT_ID` is obeyed.

**Permanent address and sparkz-trader.vercel.app**: `SETUP_FIXED_ADDRESS.bat` gives SPARKZ a fixed https address on your own domain, and the Vercel site opens it. See `docs/FIXED_ADDRESS.md`.

**Dashboard on your phone from anywhere** (`phone/phone_access.py`): with `PHONE_ACCESS=on` (SETUP_SPARKZ.bat asks),
START_SPARKZ.bat opens a free Cloudflare quick tunnel to the dashboard (window "SPARKZ 3 - phone access") and sends
its https address to Telegram; **/link** gives it any time (it changes at each start). It refuses to run without
`SPARKZ_DASHBOARD_PASSWORD` (10+ characters): every page and button then asks for it. `cloudflared` is used from
PATH or downloaded once into `tools/`.

### Live vs history

The Trade history page compares each market's live closed trades (the gold robot's, and every market of the
multi-market robot) with its history study: average R and win rate against the range history expects for that many
trades (± 2 standard errors), with a verdict: too few to judge (under 10), in line, below what history expects (look
closer) or above (likely luck). R is what the trade risked to its stop when it opened. The Sunday report includes
it. `GET /api/trades/vs-history`, `backend/app/engine/vs_history.py`.

### Weekly report on Telegram

Every Sunday at 18:00 UTC (`WEEKLY_REPORT_DAY`, `WEEKLY_REPORT_HOUR`; `WEEKLY_REPORT=off` disables it) one Telegram
message sums up the week: the gold robot's and the multi-market robot's closed trades (count, wins, net), the
markets and their modes, open trades, the MT5 balance and its change since the last report, the total risk now,
and the gold robot against its history study. Preview it or send it now on the Trade history page. See
`backend/app/weekly_report.py`.

### Total risk limit

Before any new trade, of the gold robot or the multi-market robot, the server adds up what every open SPARKZ trade
would lose at its stop loss (the gold robot's basket to its stop; each multi-market trade at its `APPROVAL_RISK`)
and refuses the new trade if the total would go above `TOTAL_RISK_PERCENT` (default 3 %) of the MT5 equity. Closing
is never blocked. Shown on the Multi-market robot page. Separate from the daily loss stop, which counts losses
already made today. See `backend/app/risk/portfolio.py`.

### Stop loss and take profit in MT5

The assistant robot (`assistant`, `assistant_daily` presets) trades its plan as the history studies did: the
plan's stop loss and take profit are the trade's exits AND are set in MT5 on the order, so MT5 closes the trade at
them even if your PC is off (`assistant.use_plan_exits`, on by default). A trade that reaches neither closes after
`assistant.max_hold_hours` (8 h on 15m, 20 days on the daily robot). If MT5 refuses the levels (too close to the
price), the order is sent with the protective stop instead. After a restart the robot reads the levels back from
MT5. On the Chart page, dashed PLAN lines are the assistant's analysis; solid SPARKZ SL / TP lines are a real trade.

### Trade approvals: other markets, only with your permission

The **Trade approvals** page: the assistant scans every market the MT5 bridge watches (`BRIDGE_WATCH` /
`--watch`: forex, crypto, indices, stocks, commodities, as your broker names them) and, when an `APPROVAL_TF`
candle (default `1d`) closes with a clear BUY or SELL, **proposes** the trade: entry, stop loss, take profit,
confidence, the strategies behind it. Nothing is placed until you press **Approve** on the dashboard or on the
proposal's Telegram message (only your `TELEGRAM_CHAT_ID` counts).

On approval it checks again (not expired; the MT5 account is fit to trade, with the same checks and daily loss stop
as the robot; at most `APPROVAL_MAX_OPEN` open; the price is fresh, still between stop and target, has not run more
than half the risk past the entry, and still offers 1:1) and sends one market order. The bridge sizes it from MT5's
own contract data so the stop loss costs about `APPROVAL_RISK` in the account currency (never above
`--max-approval-lots`, default 0.1) and sets the stop loss and take profit in MT5 (magic 26112027, comment
`SPARKZ-A<id>`). You can close it early from the page. Needs `EXECUTION_MODE=MT5_DEMO` (or `MT5_LIVE`) and the
bridge with `--trade`. Settings: `APPROVALS`, `APPROVAL_TF`, `APPROVAL_RISK`, `APPROVAL_MAX_OPEN`,
`APPROVAL_MIN_CONFIDENCE`, `APPROVAL_EXPIRY_MINUTES`, `APPROVAL_MAX_DRIFT_R`, `APPROVAL_INCLUDE_ROBOT_SYMBOL`,
`APPROVAL_TELEGRAM_BUTTONS`; see `backend/app/approvals/manager.py`.

Evidence: the daily assistant is positive on gold (not yet proven) and shows no edge on EURUSD, GBPUSD or USDJPY
(technical report, section 23); other markets are untested. That is why these trades need your approval.

### 24/7 on a Windows VPS

`VPS_GUIDE.md`: rent a Windows VPS, install MT5 / Python / Node.js, copy SPARKZ with your `.env` and `data`, set
`BRIDGE_MT5_PATH` (SETUP_SPARKZ.bat) so the bridge opens MT5 itself, run `AUTOSTART_SPARKZ.bat` (a Startup shortcut
to START_SPARKZ.bat; double-click again to remove it) and Windows auto-logon, so it all comes back after a restart.
Only one SPARKZ per MT5 account.

### One-click start on Windows

In the `SPARKZ-TRADER-V2` folder:

- **`START_SPARKZ.bat`**: double-click to start. On the first run it asks a few questions (demo or paper, gold's
  MT5 name, chart markets, Telegram) and saves them in `SPARKZ-TRADER-V2\.env`, which stays on your computer
  (it is in `.gitignore`). Then it opens the server (window "SPARKZ 1 - server"), the MT5 bridge ("SPARKZ 2 -
  MT5 bridge") and the dashboard. It builds the dashboard first if `frontend\dist` is missing, and does not
  start a second copy of anything already running.
- **`STOP_SPARKZ.bat`**: stops both. An open SPARKZ trade stays in MT5 with its stop loss.
- **`SETUP_SPARKZ.bat`**: change the saved settings, then stop and start again.

The server and the bridge read the same `.env`, so the bridge password is generated once and never typed.
`.env` keys for the bridge: `BRIDGE_SYMBOL`, `BRIDGE_WATCH`, `BRIDGE_SERVER`, `BRIDGE_TRADE`, `BRIDGE_UTC_OFFSET`
(command-line options still win). A real account still needs `--live` and the typed confirmation: it can never
come from the file. MT5 must be open and logged in, with Algo Trading on.

### Orders on your MT5 account: demo or real (opt-in)

By default every order is simulated. With `EXECUTION_MODE=MT5_DEMO` or `MT5_LIVE` the paper loop sends the robot's
approved orders to your own MetaTrader 5 terminal through the bridge (`--trade`):

| | server | bridge | trades |
|---|---|---|---|
| simulation (default) | `EXECUTION_MODE=SIMULATION` | without `--trade` | nothing in MT5 |
| demo account | `EXECUTION_MODE=MT5_DEMO` | `--trade` | demo only; refuses a real account |
| real account | `EXECUTION_MODE=MT5_LIVE` | `--trade --live` (type `I ACCEPT THE RISK`) | real or demo |

```
# server (window 1)
$env:MARKET_DATA_PROVIDER = "BRIDGE"; $env:EXECUTION_MODE = "MT5_DEMO"; $env:SPARKZ_PRESET = "assistant"
$env:SPARKZ_BRIDGE_TOKEN = "<secret>"
python -m uvicorn app.main:app --port 8010
# bridge (window 2, MT5 open and logged in, Algo Trading button ON)
$env:SPARKZ_BRIDGE_TOKEN = "<secret>"
python bridge\mt5_bridge.py --symbol XAUUSDm --server http://127.0.0.1:8010 --trade
```

- A real account trades only when both sides allow it; otherwise the bridge stops at start and the server refuses
  to queue orders. Both re-check the account before every order.
- Each order is at most `MAX_LIVE_LOTS` (default 0.01, hard ceiling 0.1) on the server and `--max-lots` on the
  bridge. Each opening order carries a protective stop loss in MT5 at twice the basket loss limit.
- Daily loss stop: no new trade once the MT5 equity is `LIVE_DAILY_LOSS_PERCENT` (default 3 %) below its first
  value of the UTC day (as first seen by the server that day); closing trades always goes through.
- Orders not collected within 30 s are dropped, never sent late; an order id is never executed twice.
- SPARKZ positions carry their own magic number; positions you open by hand are never touched.
- If MT5 closes the position (protective stop, or you close it in MT5), the robot books the basket as closed
  (`BROKER_CLOSED`).
- STOP ROBOT blocks new orders and cancels uncollected ones; open positions stay in MT5 with their stop.
- The Live page shows the MT5 account (DEMO/REAL, balance, equity, today's change against the daily stop, SPARKZ
  positions) next to the robot's ledger.
- Every study in `reports/` lost money after costs. Run demo first, and real money only with money you can lose.

#### Checks before every new MT5 trade

The server and the bridge check these separately. Either one can refuse a new trade; closing a trade is never blocked.
- **Connection:** MT5 must be connected to the broker.
- **Symbol:** the symbol must be open for new trades.
- **Fresh price:** MT5's latest price must be under 60 s old (`BRIDGE_MAX_TICK_AGE`).
- **Algo trading:** it must be on.
- **Account:** the account type must be allowed (demo, or real only with MT5_LIVE plus `--live`).
- **Daily loss stop:** it must not have been reached.
- **MT5's own checks:** the bridge then runs `order_check` (margin, volume, stop levels) and `order_calc_profit` (the money lost at the stop loss, reported with each fill) before `order_send`.

**Never sent twice:**
- Every order has an id unique to the server run.
- The bridge saves the ids it has handled in `data/bridge_done_orders.json` before sending, so a restart never repeats one.
- An order whose position already exists in MT5 (same comment) is reported, not resent.

**Reconnection:** if MT5 is closed or stops answering, the bridge re-attaches by itself.

All checks at a glance: `GET /api/execution/checks`.

### Telegram alerts

Set `TELEGRAM_BOT_TOKEN` (from @BotFather) and `TELEGRAM_CHAT_ID` before starting the server. You then get a
message for:

- trades opened, added and closed;
- orders MT5 refused (including the daily loss stop);
- a basket MT5 closed by itself;
- emergency stop, halt and resume;
- the bridge or MT5 going quiet, and coming back;
- positions taken over from MT5 after a restart.

Repeated messages of the same kind are limited to one every 5 minutes; trades are never limited. To check it:
`GET /api/execution/alerts`, and `POST /api/execution/alerts/test` sends a test message. Sending never slows
or stops the robot. `TELEGRAM_ALERTS=POSITION_OPENED,BASKET_CLOSED` narrows what is sent.

### MT5 sync

With `EXECUTION_MODE=MT5_DEMO` or `MT5_LIVE`:

- The robot's account starts from the MT5 balance, read from the bridge's first account report before any trade
  (`SYNC_MT5_BALANCE=false` turns this off).
- SPARKZ positions still open in MT5 while the robot holds none, for example after a restart, are taken over as
  one basket and managed by the robot (`ADOPT_MT5_POSITIONS=false` turns this off). This happens only after two
  fresh account reports since the robot's last fill, and only when they are all in one direction.

### Running online (always on, open from your phone)

`SPARKZ-TRADER-V2/Dockerfile` builds one web service: the dashboard plus the API. The MT5 bridge on your PC
then pushes to the online address instead of `127.0.0.1`.

1. Render: New → Blueprint → this repository. It reads `render.yaml`, a Docker web service on the always-on
   starter plan. In Render's dashboard, set the secret values:
   - `SPARKZ_BRIDGE_TOKEN`;
   - `SPARKZ_DASHBOARD_PASSWORD`. Online, every dashboard request needs it: the page asks once and remembers
     it on that device. The bridge keeps using its own token;
   - optionally `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`.
2. Bridge on your PC:
   `python bridge\mt5_bridge.py --symbol XAUUSDm --server https://<your-service>.onrender.com --trade`.
3. Optional, the dashboard on Vercel: a NEW Vercel project with root directory `SPARKZ-TRADER-V2/frontend`
   (`frontend/vercel.json`) and the environment variable `VITE_API_BASE=https://<your-service>.onrender.com`.
   Add the Vercel address to `CORS_ORIGINS` on Render. The existing Vercel project, which builds the original
   SPARKZ TRADER from the repository root, is not changed.

The robot's state lives in memory and in SQLite on the service. A redeploy starts a new paper ledger, and with
MT5 sync it picks up the MT5 balance and any open SPARKZ positions again.

### Long fine-grained history from OANDA (read-only)

With `OANDA_API_TOKEN` and `OANDA_ACCOUNT_ID` set, and `api-fxpractice.oanda.com` allowed:

```bash
python -m app.cli download --source oanda --timeframe 15m --start 2024-01-01
python -m app.cli download --source oanda --timeframe 1m  --start 2024-01-01   # ~150 requests, a few minutes
python -m app.cli backtest --source oanda --preset video_style --path 1m      # 1m candles as the intrabar path
python -m app.research.fine_path_study --source oanda --path 1m               # every preset x every intrabar order
```

OANDA candles are spot XAU_USD and are kept in their own store (`data/candles/oanda/`). They are never mixed
with Yahoo's GC=F futures, which trade at a different price level. The download also reports the broker's
real spread (median and 90th/99th percentile), to check the backtest's 0.30 spread assumption.

### Long fine-grained history from Dukascopy (free, no account)

Dukascopy publishes free bid/ask history with UTC timestamps. With `datafeed.dukascopy.com` allowed:

```bash
python -m app.cli download --source dukascopy --start 2024-01-01   # stores 1m AND 15m (resampled from the 1m)
python -m app.research.fine_path_study --source dukascopy --path 1m
```

The download fetches two small files per day (bid and ask, about 1,000 days from 2024 to now), stores mid
candles in `data/candles/dukascopy/`, drops flat zero-volume minutes (weekends) and reports the real
spread (median and 90th/99th percentile of the 1m close spread). Without network access to the feed,
export the data from the Dukascopy website ("Historical Data Feed": XAUUSD, 1 minute, one BID and one ASK
CSV file) and import it:

```bash
python -m app.cli import-dukascopy --bid XAUUSD_Candlestick_1_M_BID.csv --ask XAUUSD_Candlestick_1_M_ASK.csv
```

Dukascopy's spread is a bank feed's and is usually tighter than a retail broker's; an MT5 export from
the broker you would actually use shows that broker's spread.

### Market structure and a structure scalping setup (research)

`app/research/structure.py` reads market structure from candles without look-ahead: swing highs/lows (a pivot
counts only once its right-hand candles have closed), trend, break of structure (BOS), change of character
(CHoCH), the Asia session range and liquidity sweeps. `app/research/scalp.py` turns it into a scalping setup:
15m structure bias, a 1m/5m CHoCH in the bias direction (optionally after a liquidity sweep), stop beyond the
pullback, fixed-R target, London/New York hours only, one trade at a time, exits checked on every 1m candle
at the real bid/ask spread (stop assumed when stop and target share a candle).

```bash
python -m app.research.scalp_study --source dukascopy --split 2025-01-01 --spread 0.54
python -m app.research.scalp_study --tfs 15m,1h --min-trades 50    # same setup on 15m/1h (1h/4h bias, wider stops)
```

Every parameter combination is run; the best on the in-sample period (before `--split`) is reported on the
out-of-sample period after it, next to all the others (`reports/studies/scalp_structure_<source>.json`).

`app/research/setup_model.py` adds a model that filters these setups: a shallow gradient-boosting regressor
(scikit-learn) predicts each setup's net R from features known when it appears (session, stop size against
ATR and spread, break strength, momentum, higher-timeframe trend age and slope, Asia range), retrained every
month on earlier trades only (purged: no outcome overlaps the test month). Setups predicted to beat their
costs are traded one at a time and compared with the unfiltered setup on the same months:

```bash
python -m app.research.setup_model --tf 1m --swing-n 3 --variant choch --rr 2.0 --start 2025-01-01
```

### Long fine-grained history from an MT5 export

Where OANDA is not available (it does not serve every country), any broker's MetaTrader 5 history works.
In MT5: View > Symbols (Ctrl+U) > Bars, pick XAUUSD, choose M1 (then M15) from 2024-01-01, Request, then
Export Bars. Import each file into its own `mt5` store:

```bash
python -m app.cli import-csv XAUUSD_M15.csv --source mt5 --timeframe 15m --tz Etc/GMT-2
python -m app.cli import-csv XAUUSD_M1.csv  --source mt5 --timeframe 1m  --tz Etc/GMT-2
python -m app.research.fine_path_study --source mt5 --path 1m
```

`--tz` is the broker server's zone (MT5 exports use server time; many brokers run GMT+2, written
`Etc/GMT-2`, or GMT+3 in summer). If the export has a `<SPREAD>` column, the import reports its median and
90th/99th percentile in price units; pass `--point 0.001` when the broker quotes XAUUSD with 3 digits
(the default 0.01 is for 2 digits).

### Daily candle archive

Yahoo keeps 1-minute gold candles for only 7 days and 5-minute candles for 60. Run
`python -m app.cli archive` once a day and every completed UTC day is saved as its own write-once
file, `data/archive/XAUUSD/<1m|5m>/<YYYY-MM-DD>.csv.gz`, at about 21 kB a day. The history
then grows past Yahoo's limit. `load_history` merges the archive in automatically, so backtests can use it
(e.g. `path_candles=load_history("XAUUSD", "1m")` as the intrabar price path).

A daily routine commits the archive to the `market-data` branch, not `main`.
`python -m app.cli archive-status` shows the coverage.

### Safety controls

- **STOP ROBOT** (dashboard header, always visible) or `POST /api/system/emergency-stop`:
  - stops new entries, grid adds and all strategy processing;
  - cancels pending simulated orders;
  - keeps positions as they are and keeps marking them.
  Only a person can resume.
- **Account drawdown limit:** closes the basket and halts until resumed.
- **Stale data:** no new positions until fresh prices arrive.
- **Risk gate:** every OPEN and ADD order must pass these limits; closes are never blocked.
  - max positions (hard ceiling 20)
  - basket loss, basket drawdown and daily loss
  - exposure and margin
  - cooldown
- **MULTIPLIER sizing:** refused unless `ALLOW_MULTIPLIER_SIZING=true`; flagged HIGH RISK everywhere.

### VIDEO_STYLE_MODE

`VIDEO_STYLE_MODE=true` loads `config/presets/video_style.yaml`: XAUUSD 15m, a fixed 2.0 grid, LINEAR lots,
a $10 basket target and max 5 positions. It approximates the behaviour described in the reference video.
It is **not** that video's proprietary algorithm, whose rules are not public.
