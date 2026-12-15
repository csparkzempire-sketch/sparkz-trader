# SPARKZ UNIFIED MARKET INTELLIGENCE (SUMI)

One snapshot, every engine, grouped evidence, one deterministic decision. The orchestrator never places orders.
New strategies stay SHADOW_MODE; analytical outputs are MANUAL SIGNALS; DEMO AUTO stays disabled; LIVE stays locked.
The hybrid selector and strategy eligibility decide who may trade; the risk manager has the final say.

## 1. Architecture report (audit of the current code, branch `claude/oanda-study`, PR #74 open)
| Area | Exists and works (checked in code + tests) | Incomplete / needs improvement | Integration |
|---|---|---|---|
| A Quantitative (`app/quant`) | ATR, realised / EWMA / range volatility, percentiles, swings (left/right confirmation), HH/LL, regression slopes, z-score, momentum, regimes, analogues, calibrated-forecast research | no forecast passed validation for direction; analogues not validated | engine `quant` (group C) + `historical` (F) |
| B Candlestick (`market/candlestick_intelligence`) | 55 patterns, confirmation, strength, memory, MTF decision | no pattern reliably positive after costs | engine `candlestick` (A) |
| C Chart patterns (`market/chart_patterns`) | 18 formations, breakout / retest / failure, memory | one 1h candidate only | engine `chart_pattern` (B) |
| D Market structure (`research/structure`, `assistant/context`, candlestick `price_action`) | BOS / CHoCH, swings, sweeps, S/R, FVG, order-block candidates, breakout-retest | was not exposed as an engine | engine `market_structure` (B) - new thin reading |
| E Momentum | slopes, persistence (quant), exhaustion events (candlestick) | no single momentum view | engine `momentum` (A) - new thin reading |
| F Economic news (`news/centre`, `news/risk`, `news/intel`) | calendar with actual / forecast / previous, 28 indicator types (CPI, core CPI, NFP, PCE, PPI, FOMC, GDP, retail, PMI, unemployment, central banks), surprise reading, RESTRICTED / CAUTION windows, CPI intelligence with market confirmation | DXY only with a configured feed; no Treasury-yield feed; only 2 recorded performance events | engine `news` (D) + `cross_market` (E) |
| G Historical memory | candlestick / chart / quant memories, news-performance records, trade DB, quant model registry | spread over separate stores | `sumi/memory` (decisions, snapshots, shadow signals, risk rejections) + a catalogue of the others |
| H Risk | RiskManager (gold robot), account guard, TradeGuard (direction / margin level), PortfolioRisk (total risk), news risk monitor, emergency stop / pause, broker-spec sizing (quant) | three execution pathways with different control sets (below) | common `risk/authorise.py` (dry run) |
| Validated strategy | assistant daily robot = TREND_FOLLOWING, PROVISIONALLY_VALIDATED for gold (stored evidence) | - | engine `validated_strategy` (S) - the only source of BUY / SELL |

Components kept independent: every engine keeps its own module, API and page; the robots keep their own risk checks;
the memories keep their own formats. SUMI only reads them.

### Execution pathways (controls found in the code)
| Control | Gold robot (`engine/robot`) | Multi-market approvals (`approvals/manager`) | Scalper (`scalper/robot`, demo only) | SUMI `authorise` (dry run) |
|---|---|---|---|---|
| Emergency stop / pause | yes (RiskManager STOPPED) | yes (paused) | yes | yes |
| Strategy eligibility (selector) | yes (robot_selector_gate) | yes (scan + approve) | yes (SCALPING) | yes |
| Lot size from equity, RISK_TOO_HIGH | yes (RiskManager) | in the bridge from `risk` USD | demo rules | yes (exact broker spec) |
| Total risk limit | yes | yes | - | yes |
| Spread | data / spread checks | quote freshness | yes | yes (20 % ATR) |
| Slippage | fill model | drift limit (0.5 R) | - | yes (10 % of stop) |
| Margin | yes (MARGIN) + guard | guard | guard | yes |
| Drawdown / account guard | yes | yes (guard) | yes | yes |
| News | via selector / monitor | yes | yes | yes |
| Real account | LIVE locked | LIVE locked | demo only | refused (LIVE locked) |
The pathways are broadly equivalent; the differences (e.g. the scalper's demo-only rules) were left as they are.
`authorise()` is the common interface new code should use; existing robots were not rewired (to avoid breaking them).

## 2. Implementation map
```
MT5 bridge / watch / robot feed ──► snapshot.live() ──► canonical snapshot (UTC, closed candles M1..D1, quote, spread,
news centre / monitor / intel   ──►                        ATR, quality, exact broker spec, session, account, safety,
account (ORDERS), STATE safety  ──►                        news, DXY / yields or UNAVAILABLE)  ──► memory (gzip)
                                                                  │
            ┌───────────────┬──────────────┬──────────────┬───────┴───────┬───────────────┬────────────────┐
     validated_strategy   quant (C)   candlestick (A)  momentum (A)  chart_pattern (B)  structure (B)  news (D) cross (E) historical (F)
            └───────────────┴──────────────┴──────────────┴───────┬───────┴───────────────┴────────────────┘
                                         EngineResult (contract.py) ×9
                                                                  │
                         orchestrator.assess: groups → evidence (UNCALIBRATED) → condition → timeframes →
                         eligibility (selector) → decision → risk/authorise (dry run) → memory.record
                                                                  │
                                        /api/sumi/assessment → "Unified intelligence" page
```

## 3. Unified decision methodology (deterministic, `app/sumi/orchestrator.py`)
1. NO_TRADE for safety: emergency stop / pause, account guard, unusable 1h or 15m data (missing, duplicate, invalid,
   stale), live price older than 30 s (feed disconnected), spread above 20 % of the 15m ATR, news RESTRICTED window,
   weekend closure (non-crypto), or the risk checks refusing an eligible signal (RISK_REJECTED).
2. BUY / SELL only when an ELIGIBLE strategy (VALIDATED / PROVISIONALLY_VALIDATED in the stored evidence; today the
   daily TREND_FOLLOWING robot) has an actionable entry that the hybrid selector does not hold. Conflicting evidence
   is listed but is not a veto: the strategy was validated as it is, and a regime filter cut its results in testing.
3. WAIT otherwise, always with preferred direction, entry conditions, price level, timeframe, expiry and invalidation:
   SELECTOR_HELD, SHADOW_SIGNAL_ONLY (an unvalidated engine's setup, recorded as a shadow signal), DEVELOPING_SETUP,
   NO_SETUP.
No LLM computes any number or permission. The same snapshot + code versions reproduce the same decision (replay).

## 4. Evidence aggregation
Groups: A price action + candlesticks (candlestick, momentum), B chart geometry + structure (chart_pattern,
market_structure), C quantitative (quant), D economic (news), E cross-market (DXY / yields), F historical (analogues).
Inside a group, agreeing engines count once (warning shown); disagreeing engines make the group MIXED. Unavailable
engines are listed as missing information, never as neutral. Groups A-C all come from the same candles: a warning says
so whenever two or more of them agree. Weights: none. The research found no engine with a validated edge and measured
correlations between engines (quant vs candle/chart direction agreement 37 %, correlation -0.29), so any weighting
would be invented: the aggregation is labelled UNCALIBRATED and only describes (lean = more bullish or bearish groups).
Multi-timeframe: each engine states its timeframe and horizon; slower (H1 / D1) and faster (M15) majority views are
compared and a conflict is explained; it lowers confidence (shadow setups wait) but does not veto the validated daily
strategy. Market condition: STRONG/WEAK BULLISH/BEARISH, RANGING, HIGH_VOLATILITY, VOLATILITY_EXPANSION /
CONTRACTION, MEAN_REVERTING, TRANSITIONING, UNCERTAIN - informative, no universal regime veto.
News: the economic expectation (what the release has tended to mean for gold) and the actual market reaction are
kept separate; a mixed or neutral release does not block the other engines; RESTRICTED windows still block.

## 5. Historical memory and learning
`data/sumi/`: decisions.jsonl (every decision once per M15 candle or decision change, with code versions and the
snapshot hash), snapshots/ (replayable), shadow.jsonl (shadow signals), risk.jsonl (risk rejections); a catalogue
links the other memories. Restart-safe (re-read from disk; a half-written line is skipped). Learning is offline:
`python -m app.sumi.research` and `python -m app.quant.research` compare against the baseline with chronological /
walk-forward / out-of-sample tests and costs; models need `approved: true` by hand; nothing promotes itself.

## 6. Results (python -m app.sumi.research, 6.5 min; reports/sumi/comparison.json)
XAUUSD, 2016-09-08 to 2026-10-30, the same costs (spread + 2 x slippage):

| System | Trades | /year | Win | Expectancy R [95 % CI] | PF | Max DD (R) | Sharpe* | Stop-outs |
|---|---|---|---|---|---|---|---|---|
| A existing validated daily strategy | 276 | 27 | 44.6 % | **+0.140 [-0.004, 0.284]** | 1.30 | 10.6 | 0.60 | 42 % |
| B quant model | 2,708 | 267 | 44.4 % | -0.029 [-0.070, 0.012] | 0.94 | 181.5 | -0.43 | 46 % |
| B quant rule | 397 | 39 | 44.1 % | +0.005 [-0.099, 0.109] | 1.01 | 23.2 | 0.03 | 41 % |
| C candlestick + chart patterns | 2,074 | 205 | 39.7 % | -0.059 [-0.115, -0.002] | 0.91 | 177.8 | -0.63 | 59 % |
| D economic news | - | - | - | 2 recorded events: not testable | | | | |
| E unified final decisions | = A (evidence shown, not a veto) | | | +0.140 | | | | |
| E ablation: A + consensus filter | 253 | 25 | 42.3 % | +0.090 [-0.060, 0.240] | 1.19 | 11.9 | 0.37 | |
| E ablation: 2-of-3 group composite | 2,172 | 214 | 44.3 % | -0.027 [-0.071, 0.017] | 0.94 | 97.8 | -0.38 | 42 % |
*annualised from per-trade R.

The consensus filter removed 23 trades that had averaged +0.69 R: filtering the validated strategy by the other
engines made it worse - so it is not used. Combining weak engines (2-of-3 composite) stays negative after costs.
The unified system is NOT claimed superior; it is a transparent layer around the one validated strategy.

Shadow replay (the real orchestrator on 309 historical snapshots, Feb-Sep 2025, twice a day): BUY 95, SELL 22
(the daily strategy's setups while they stay open), WAIT 105 (54 developing setups, 3 shadow-only signals, 48 no
setup), NO_TRADE 87 (data-quality rejections: gaps in the local Dukascopy history). Shadow signals' 8-hour outcomes:
chart pattern 1 target / 2 stops, quant 2 still open - far too few to judge; live shadow recording continues.

## 7. Tests
`tests/test_sumi.py` (21) + API test: every engine alone, missing engines, stale data and disconnection, contradictory
outputs, correlated evidence, timeframe conflicts, mixed news, high volatility (no veto), regime transition, historical
similarity, probability status, BUY, SELL, WAIT (shadow, developing), NO_TRADE (emergency, guard, spread, news),
signal expiry, risk rejection, eligibility, look-ahead (closed candles only), deterministic replay, shadow recording,
restart recovery (state from disk, half-written line).

## 8. Limitations
- No DXY / Treasury-yield feed is configured: group E is UNAVAILABLE (shown as missing, never neutral).
- News engine: only two recorded events; the historical replay could not replay the calendar.
- The aggregation is UNCALIBRATED by design until engines earn validated weights.
- Shadow replay rejected 28 % of snapshots for gaps in the local history (live MT5 data is the real test).
- The robots keep their own risk paths; `authorise()` is common for SUMI and new code only.
- The validated daily strategy's interval just touches zero over 2016-2026 (+0.14 R, [-0.004, 0.284]); it stays
  PROVISIONALLY_VALIDATED (demo / manual), as before.

## 9. Deployment (Windows PC, `C:\Users\HomePC\Downloads\sparkz-trader`)
1. After the owner merges PR #74: `git checkout main` and `git pull`.
2. Backend dependencies (once): `cd SPARKZ-TRADER-V2\backend` then `pip install -r requirements.txt`.
3. Frontend (once per update): `cd ..\frontend`, `npm install`, `npm run build`.
4. Optional research files (local, not committed; the engines work without them, the history panels then say
   "not available"): from `backend\`, with the Dukascopy candles in `data\candles\dukascopy\`:
   `python -m app.market.candlestick_intelligence.memory`, `python -m app.market.chart_patterns.memory`,
   `python -m app.quant.research`, `python -m app.sumi.research`.
5. Broker specifications (for sizing): with MT5 open, `python bridge\collect_mt5_specs.py` (now also reports lot
   limits). Optional DXY: set `NEWS_DXY_SYMBOL` and start the bridge with `--watch` for that symbol.
6. Start as before (the existing start script / VPS service). Open the dashboard: "Unified intelligence".
7. Nothing changes in trading permissions: DEMO AUTO stays disabled, LIVE stays locked, new strategies SHADOW.
