# C-SPARKZ AI TRADER (SPARKZ-TRADER-V2): project status and briefing prompt

*Status as of 9 December 2026. Copy everything below the line into a new chat (Claude, ChatGPT, or a developer)
to bring them up to date. It describes what is built, what the tests showed, the rules the project follows, and
what is left.*

---

## Your role

You are joining an ongoing project as a senior trading-systems engineer. Read this briefing fully before
suggesting anything. Build on what exists; do not start a separate application. Be honest about results: this
project only keeps features that tested well, and it never presents an untested strategy as profitable.

## 1. What the project is

**C-SPARKZ AI TRADER** (code name SPARKZ-TRADER-V2) is a personal automated trading system.

**Owner and setup**
- The owner trades on an **Exness MetaTrader 5 (MT5)** account. It is a **$10,000 demo account** for now; real money is locked behind extra steps.
- Main market: **gold (XAUUSD)**. Also BTC, ETH and other markets the MT5 bridge watches.
- It runs on the owner's **Windows PC** (or a Windows VPS).
- The code lives in the GitHub repository `csparkzempire-sketch/sparkz-trader`, folder `SPARKZ-TRADER-V2/`.
- On the PC: `C:\Users\HomePC\Downloads\sparkz-trader`.

**How it runs**
- **START_SPARKZ.bat** starts everything:
  - it installs Python packages and rebuilds the dashboard when needed;
  - it restarts the server and the bridge so they run the newest code;
  - it prints the version it runs.
- **STOP_SPARKZ.bat** stops everything.
- **SETUP_SPARKZ.bat** asks the setup questions and writes `.env`.

## 2. Architecture (what exists)

```
Phone app (PWA, /app)      Web dashboard (React)        Telegram bot
            \                    |                        /
             +---------- FastAPI backend (Python) -------+
                 |            |             |           |
          Robots &        Risk engine    News centre   SQLite database
          assistant       (final say)    (app/news)    (trades, events, news)
                 \            |            /
                  MT5 bridge (bridge/mt5_bridge.py, mt5_trader.py) on the PC
                              |
                       Exness MetaTrader 5
```

- **Backend:** `SPARKZ-TRADER-V2/backend/app`, written in FastAPI with SQLAlchemy over SQLite. It has 350 automated tests (`pytest`).
- **Web dashboard:** `frontend/src/pages`, written in React, TypeScript and Tailwind, with lightweight-charts for the chart.
- **Phone app:** `frontend/src/mobile`, an installable PWA in black and gold. You can reach it from anywhere through a Cloudflare quick tunnel, and the link is sent on Telegram.
- **MT5 bridge:** a Python script next to MT5. It sends prices and account data to the server and carries out orders.
  - Each robot uses its own magic number: gold robot 26112026, multi-market 26112027, scalper 26112028.
  - Positions SPARKZ didn't open are never touched.
- **Telegram:** trade approvals, alerts, `/status`, `/pause`, `/resume`, `/live_off`, a weekly report, and the phone link.
- **Security:**
  - Dashboard password stored only as a PBKDF2 hash, login tokens, lockout after wrong passwords.
  - Real money needs `LIVE_SWITCH=armed` on the PC, a typed confirmation in the bridge window, and the password plus `LIVE` in the app.

## 3. What is built (features)

### Trading robots
1. **Gold daily robot** (preset `assistant_daily`).
   - Decides once a day on the daily candle using the multi-timeframe "assistant".
   - Its plan sets a real stop loss and take profit in MT5, with a 20-day time limit.
2. **Multi-market robot.**
   - Watches other markets from the bridge (BTC, ETH, EURUSD, ...).
   - Each market is set to Off, Ask me (you approve on the dashboard or Telegram) or Automatic.
3. **Demo scalper ("press" mode).**
   - **Demo accounts only.**
   - Trades with the trend; takes a small profit, then reopens with double the lots; ends the run on a stop loss, a change of character, or after 30 minutes.
   - Kept for demonstration only: it **lost money in every test**.
4. **The assistant** (`app/assistant`).
   - Nine strategy detectors: trend following, market structure (BOS / CHoCH), support & resistance, supply & demand, trendline break, S/R flip, range, liquidity sweep, scalping momentum.
   - Each gets a strategy fit %, plus the higher-timeframe bias and a plan (entry, stop, target).
   - Each setup comes with its history on the same chart.

### Risk engine (has the final say over every trade)
- **Lot size** is set so the stop loss costs a fixed % of equity (0.5 % recommended). A trade is skipped if even 0.01 lot risks more than the maximum.
- **Limits and stops:**
  - total open risk cap (3 %);
  - daily loss stop;
  - account drawdown stop;
  - trades per session;
  - pause after a losing streak.
- **Trade direction switch:** AUTO / BUY only / SELL only, for all robots.
- **Margin guard:**
  - no new trade if the margin level would fall below 1,000 %;
  - below 300 %, a Telegram alert, and the newest SPARKZ position is closed.
- **News risk monitor:**
  - **NORMAL**;
  - **CAUTION**: half risk for 120 minutes before and 60 after high-impact news; the scalper waits;
  - **RESTRICTED**: no new trades inside the news window (FOMC 60/90 minutes, CPI and NFP 45/45, others 30/30).
- **Account guard:** daily loss limit (3 %) and maximum drawdown (10 %) measured on MT5 equity for all robots together, saved on disk so a restart does not reset them; a drawdown halt needs a manual reset on the Bot screen.
- **Controls:** emergency stop, pause / resume, close one position, close all.
- Mandatory stop losses; no martingale and no unlimited grid in the recommended setup.

### Dashboard pages
- **Live**, **Trade history** (with "live vs the 18-year tests"), **Assistant**, **Multi-market robot**, **Scalper**, **Event log**, research pages (backtest, stress tests, walk-forward, parameter lab), **System**.
- **Chart:**
  - A clean chart with a **"Scan this chart"** button. The scan reads the whole chart and gives one answer: **ENTRY CONFIRMED** (BUY or SELL with entry, stop loss and take profit), **WAIT** (and which candle would confirm the setup), **CONFIRMED BUT RISKY**, or **NO TRADE**.
  - It checks each strategy and shows its CONFIRMED / WAITING status with its record on that chart.
  - It also shows the market's direction (bullish / bearish / consolidating) with its historical accuracy, a history-based "where price went after this reading" cone, trendlines, levels and zones.
  - It re-scans when a new candle closes.
- **Economic news** (newest):
  - **Calendar:** real economic calendar from Forex Factory, free; Lagos time (WAT) by default, with countdowns and impact colours.
  - **Actual values:** the released numbers of US data, from the free FRED API (needs a key).
  - **Headlines:** official ones (Fed, BLS, BEA, Treasury, ECB, Bank of England) plus CNBC and MarketWatch.
  - **Gold intelligence:** for each type of release, why it matters to gold and what has usually pushed gold up or down.
  - **AI analysis** with Claude (needs an Anthropic key; labelled "not a forecast"; capped at 40 a day).
  - **Alerts:** 60, 30, 15 and 5 minutes before, at the release, when the actual arrives, and on a surprise.
  - **Settings:** the news trading policy and the status of each data source.
  - Nothing is invented: missing values show "not available".
- A **version label** at the bottom left shows the code version and folder that is running.

### Phone app
- **Screens:** Home, Bot (start / pause / stop / emergency stop, the trade direction switch, margin level), Trade (positions with "close this position"), History, Stats.
- **Settings:** risk, scalper, margin guard, direction.
- **Real money switch:** only when it is armed on the PC.

## 4. What the tests showed (honest results)

All on real history (Dukascopy and Yahoo data), after spread costs:

- **Gold, BTC and ETH daily robots are the only setups that made money.**
  - Gold 2008–2026: 487 trades, +0.13R per trade.
  - BTC 2018–2026: 232 trades, about +0.25R per trade.
  - ETH 2018–2026: 206 trades, about +0.27R per trade.
  - The three together on one $10,000 account at 0.5 % risk: about **7.5 % a year**, worst drawdown about 5.8 %, worst month about −2.8 %, about 61 % of months positive.
  - At 1 % risk: about 14.5 % a year with a 10 % drawdown.
  - Not included: overnight swap, which matters on crypto, and worse live fills.
- **Everything intraday lost money:** scalping, grids, ladders, and "press and double the lots".
  - Doubling the lots after wins made losses worse and blew small accounts.
- **Splitting a trade into parts** (1R, 2R, trailing): 10–30 % less profit than one 2R exit. Not used.
- **The assistant's "confidence %" is not a probability:** higher agreement did not give better results (gold 55–65 %: +0.27R; 85 %+: +0.11R). It is now shown as "strategy agreement (not a probability)", next to the real historical result for that level.
- **The chart's direction call** (bullish / bearish / range) is about as right as chance on most markets. The page says so.
- **Earlier "chart map" percentages** were miscalibrated and were removed.
- **No strategy wins every day or month.** The gold robot lost money in 5 of 18 years; BTC and ETH lost in 2022.

## 5. Recommended setup today
- **Robots:** gold daily robot plus the BTC and ETH daily robots (automatic), all on the **demo** account.
- **Risk:** 0.5 % per trade, 1 % maximum, 3 % total.
- **Off:** the scalper.
- **On:** the news protection and the margin guard.

## 6. Project rules (keep following them)
- Develop on branch `claude/oanda-study`. Open a pull request, wait for the GitHub checks, and **merge only when the owner says "merge it"**.
- Never print, log or commit secrets: `.env`, the Telegram token, the bridge token, API keys, OANDA credentials.
- Do not commit candle data under `data/candles/`.
- **Real money stays locked** unless the owner completes the Phase F checklist. The scalper stays demo-only.
- **Test before building:** run the history test first; build into the live robots only what doesn't make results worse.
- **Never invent data:** no fake prices, news, forecasts or results; unavailable values are labelled.
- AI may explain and analyse, but **never places trades**. The risk engine has the final say.
- After each update, the owner runs `git pull` and `START_SPARKZ.bat`, then presses Ctrl + F5.

## 7. What is left to build or do

### Hybrid strategy selector (December 2026) - done
- `app/hybrid`: regime (8 labels), eligibility computed from the trade records, selector with stored decisions; gates the multi-market robot, the gold robot's MT5 orders and the demo scalper. See `docs/STRATEGY_AUDIT.md` and report section 30.
- The regime does NOT filter the validated daily robots: tested on 925 trades, every filter cut total profit by more than half.
- The multi-market robot now only trades (provisionally) validated markets (gold, BTC, ETH) on demo; others are SHADOW.

### PR #73 validation review (December 2026) - done, awaiting the owner
- Gold, BTC, ETH reclassified PROVISIONALLY_VALIDATED (demo and research only, not live-eligible).
- Stricter statistics (HAC / monthly / bootstrap, Bonferroni bar 2.96 for 33 configurations): gold 2.31 fails, BTC 2.95 fails by 0.01, ETH 3.16 passes.
- Swap sensitivity (report section 31): gold loses its edge at ~10 %/yr of swap on both sides (significance at ~2 %); BTC ~69 %, ETH ~92 %.
- Read-only collector `COLLECT_MT5_SPECS.bat`. Exness gold measured (10 Dec 2026): long ≈ 5.7 %/yr, short free -> gold falls to ≈ +0.091R per trade, t ≈ 1.67: fails the swap check. BTC long ≈ 5.4 %/yr (+0.243R, t 2.95) and ETH long ≈ 5.1 %/yr (+0.259R, t 3.06), shorts free: both pass the swap check. ETH now lacks only an independent verification; BTC is 0.01 short of the multiple-testing bar.
- Provenance fingerprint of the strategy code and evidence; `HYBRID_MODE=off` can no longer open real-account trades; VIDEO_STYLE_MODE refused for MT5.

### Phase 1 audit (December 2026) - done and still open
- Fixed: account-wide drawdown and daily-loss protection on MT5 equity, kept over restarts (H1, H2); "confidence" relabelled with real history (H4).
- Open: swap costs missing from the backtests (H3: now measured as a sensitivity test, broker rates pending); news sources not yet verified live (H5); gold spread unverified (M1); weak sub-strategies to test out-of-sample (M2); no walk-forward of the daily robots (M3); crash-path duplicate test (M4).
- Next planned: bridge reports swap rates and real spread, then a re-run of the portfolio test with them; walk-forward / out-of-sample tests; news analysis with Treasury yields and the dollar index; the 10-point analysis format.

### Must do (before real money)
1. **Pull and run the latest version on the PC**, and confirm in Economic news → News settings → Data sources that the live sources show "ok". Live fetching of the news sources has **not been verified yet**: the development environment could not reach them.
2. **Add free keys:** `FRED_API_KEY` for actual US numbers; for AI analysis, `ant auth login` or `ANTHROPIC_API_KEY`.
3. **Phase F checklist** (`docs/PHASE_F_CHECKLIST.md`):
   - run the drills: emergency stop, pause, MT5 closed, internet off, PC restart, wrong password, real-money lock;
   - then **2–3 months of demo trading** with the recommended setup;
   - then a go / no-go review: at least 20 demo trades, live results in line with history, no order errors.
4. **Overnight swap check:** with MT5 open and SPARKZ running, double-click `COLLECT_MT5_SPECS.bat` (read-only; e.g. `COLLECT_MT5_SPECS.bat XAUUSDm,BTCUSDm,ETHUSDm`) so the Exness swap rates reach `/api/costs/swaps`; the eligibility check then re-scores gold, BTC and ETH with them. Gold is the sensitive one (break-even ≈ 10 %/yr). Positions are held up to 20 days.

### Offered next (waiting for the owner's choice)
- **A. "Cautious demo" risk profile:** one tap; 0.25 % per trade, 1 % daily loss, 5 % drawdown, 3 positions.
- **B. AI Brain chat:** Claude explains the robots' state and the chart scan in plain words, and answers questions from the phone. It cannot trade.
- **C. Test "bigger risk on stronger signals"** on the 925 daily trades; build only if it beats fixed sizing.
- **D. Rename and reorganise the phone app as "C-SPARKZ AI TRADER"** (Overview, AI Brain, Scanner, Positions, Risk, History).

### Smaller gaps
- **Phone app:** the Economic news page exists only on the web dashboard (it does work at phone width); the phone app has no news screen yet.
- **News feed:** no per-headline AI summaries. The model would only see the headline, which risks invented details; the source's own summary is shown instead.
- **Reuters / Bloomberg / FT:** not integrated, because they need paid licences.
- **Push notifications:** news alerts are in-app and on Telegram only; the code is ready for push later.

## 8. Where to find things
- **Docs and reports:**
  - `README.md` explains every feature;
  - `reports/TECHNICAL_REPORT.md` has all the studies (sections 1–29);
  - `docs/PHASE_F_CHECKLIST.md` lists the checks before real money.
- **Settings:** `.env.example` lists every variable.
- **Code:**
  - `backend/app/assistant`: chart scan and setups;
  - `backend/app/news`: news centre;
  - `backend/app/risk`: risk engine, guard, portfolio;
  - `backend/app/approvals`: multi-market robot;
  - `backend/app/scalper`.
- **Pages:** `frontend/src/pages` (dashboard) and `frontend/src/mobile` (phone app).

### AI news performance (December 2026) - built, awaiting data
- Immutable event records with provenance; gold reaction measures; BUY / SELL / WAIT / NO_TRADE assessment (direction kept apart from after-cost results); look-ahead-free replay with a development / evaluation split; statistics with sample sizes.
- US November 2026 CPI (10 Dec): official figures equal the owner's pre-release reference estimates (IN LINE); no live record (PR #74 was not merged that day), no gold history for the day on the development machine, no recorded market consensus -> evaluation INCOMPLETE. By the engine's rules the decision would have been WAIT.
- Needed: gold MT5 history for 10 Dec (export script), historical events with pre-release consensus (CSV import), live records from future releases.
