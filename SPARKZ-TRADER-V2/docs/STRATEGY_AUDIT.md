# Strategy audit and the hybrid selector (December 2026)

All figures below come from the stored studies in `reports/studies/` and `reports/TECHNICAL_REPORT.md` (section in
brackets). R = the amount risked to the stop; results are after the modelled spread (and slippage where stated).
Overnight swap is in **no** history test; its effect is measured separately as a sensitivity test (section 5).
Updated after the PR #73 validation review: gold, BTC and ETH are **PROVISIONALLY_VALIDATED** (demo and research
only, not live-eligible) until the open checks in section 6 are closed.

## 1. Every strategy in SPARKZ

| Strategy | Timeframe | Entry | Exit | Risk settings | History (after costs) | Status |
|---|---|---|---|---|---|---|
| **Daily assistant robot, gold** (`assistant_daily`) | 1d, decided at the daily close | the assistant's vote of 9 detectors says BUY/SELL with at least 55 % strategy agreement, and the plan's timeframe agrees | the plan's stop (per detector, beyond structure / EMA50 ∓ 0.5 ATR), target 2R (capped at a level ≥ 1.5R), 480 h time limit; SL/TP set in MT5 | 0.5 % of equity per trade (max 1 %), 1 position, total risk 3 %, account guard 3 % / day, 10 % drawdown | 2008–2026: 487 trades, +0.13R per trade, t = 2.36; last 40 %: +0.15R; 7/7 three-year windows positive; max drawdown 10.6R (§21, §28). Swap break-even ≈ 10 %/yr (§31) | **PROVISIONALLY_VALIDATED** |
| **Daily robot, BTC** (multi-market, automatic) | 1d | same | same | APPROVAL_RISK_PERCENT 0.5 % | 2018–2026: 232 trades, +0.25R, t = 3.07; last 40 %: +0.32R; 4/4 windows; max DD 8.8R (§24, §28). Swap break-even ≈ 69 %/yr | **PROVISIONALLY_VALIDATED** |
| **Daily robot, ETH** | 1d | same | same | same | 2018–2026: 206 trades, +0.27R, t = 3.16; last 40 %: +0.32R; 3/4 windows; max DD 5.2R (§24, §28). Swap break-even ≈ 92 %/yr | **PROVISIONALLY_VALIDATED** |
| Daily robot, EURUSD | 1d | same | same | same | 2008–2026: 521 trades, +0.053R (summary only) (§23) | SHADOW |
| Daily robot, GBPUSD / USDJPY / EURJPY / GBPJPY | 1d | same | same | same | −0.061R / +0.006R / −0.041R / −0.020R per trade (§23, §24) | SHADOW |
| Daily robot, oil / S&P 500 / Nasdaq | 1d | same | same | same | +0.026R / −0.047R / +0.037R per trade (§24) | SHADOW |
| Assistant on 4h, gold | 4h | same vote | same, shorter time limit | — | 2008–2026: 2,663 trades, +0.006R (§21) | SHADOW |
| Assistant on 15m, gold (`assistant` preset) | 15m | same vote | plan stop, 2R, 8 h | — | 2025: 569 trades, −0.067R (§17) | SHADOW |
| **Demo scalper, "press"** | seconds to 30 min | 1h + 15m trend agree, pullback confirmed | small TP / SL; after a win the next trade doubles (capped); a loss, CHoCH, trend change or 30 min ends the run | demo only (server + bridge), lot cap 1.28 | every TP/SL variant lost; doubling blew $1,000 accounts (§26.5) | **DEMO_ONLY** |
| Demo scalper, "ladder" | minutes | same analysis | adds at double lots in favour, stop moved up | demo only | lost on every account size (§26.1) | DEMO_ONLY |
| Scalper entries at a fixed 0.01 lot | 1m / 5m | trend analysis | 2R | — | 471 trades, −0.123R, t = −2.88 (§26.4) | basis for DEMO_ONLY |
| Five other scalps, structure scalping | 1m–1h | various | various | — | all negative after costs; 36/36 structure combinations lose (§16, §26.2) | research only |
| Grid presets (`fixed_grid`, `atr_grid`, `signal_grid`, `video_style`) | 15m | entries + grid adds against the position | basket target / loss limit | backtest only; refused when orders go to MT5 | negative out-of-sample and at the measured spread (summary 1–7, §10–11) | **RESEARCH_ONLY** |
| `multiplier_high_risk` (martingale-style 1, 2, 4, 8) | 15m | as the grid | as the grid | refused unless ALLOW_MULTIPLIER_SIZING, and always for MT5 | as the grids (§5, §10) | **RESEARCH_ONLY** |
| Lot escalation ("trend pyramid", "flip and increase") | various | — | — | not traded | lost (§20) | RESEARCH_ONLY |
| Split exits (1R / 2R / trailing) on the daily robots | 1d | — | — | not used | 10–30 % less total R than one exit (§29) | not adopted |
| Stand-alone range fade | 1h–1d | buy the range floor / sell the ceiling | middle of the range | — | lost on gold, BTC, ETH, EURUSD (chart scan replay) | SHADOW |
| Chart Scan setups (9 detectors on any chart) | any | per detector | per detector | advisory only, never trades | each detector's record is shown on the chart | advisory |

Per detector inside the daily robots (§21, §24): support & resistance carries most of the result (gold +0.19R over
277 trades, BTC +0.52R / 122, ETH +0.47R / 99); liquidity sweep lost on gold (−0.41R / 20) and BTC (−0.56R / 10);
trendline break and S/R flip are too few to judge. No detector is removed: the samples are too small to separate
skill from chance without an out-of-sample test (planned).

## 2. Requirements: what already existed, what was missing, what was built

| Requirement | Before this change | Now |
|---|---|---|
| Strategy selector (TREND_FOLLOWING / SCALPING / RANGE_STRATEGY / NO_TRADE) | missing | `app/hybrid/selector.py` |
| Market regime (8 labels) | partial: `app/market/regime.py` (5 labels), scan states | `app/hybrid/regime.py`, same indicators and thresholds |
| Eligibility from validation (OOS, walk-forward, costs, expectancy, drawdown, samples) | missing (studies existed, no rule) | `app/hybrid/eligibility.py`, computed from the trade records |
| Scalping DEMO_ONLY until validated | existed (server + bridge refuse real) | kept; the selector also requires a trending, calm regime and the trade with the trend |
| Position-increasing modules isolated | existed: grids / adds / multipliers refused for MT5 (config), scalper demo-only, lots reset after a loss | kept; listed as RESEARCH_ONLY in every decision; tests added |
| News restriction | existed (news risk monitor) | also gives the NEWS_RISK regime and NO_TRADE in the selector |
| High-volatility restriction | missing | blocks scalping / range strategies; advisory for the validated daily robots (see section 3) |
| Spread check | partial (stale price, order checks) | spread above 10 % of the risk to the stop = NO_TRADE |
| Invalid data | partial (stale feed) | too few candles, gaps / wrong order, bad prices, stale = NO_TRADE |
| Account risk in the decision | existed (account guard, risk manager) | the account guard's state is part of every decision; the risk manager still decides afterwards |
| Decision explanation | partial (assistant reasons) | every decision stored in `strategy_decisions` with regime, selected, reasons, rejected strategies, news, risk, invalidation conditions |
| Live permissions | locked (3 steps) | unchanged |

## 3. Does the regime help the validated robots? (report section 30)

The regime was tested as a filter on the 925 daily trades before being allowed to block any. Best result by regime:
**RANGING** (178 trades, +0.36R per trade). Every filter cut total profit by more than half:

| Filter | Trades | Total R | In-sample avg | Out-of-sample avg | Positive 3-year windows |
|---|---|---|---|---|---|
| none | 925 | **177.2** | +0.166 | +0.230 | 7/7 |
| trade with the regime | 455 | 73.7 | +0.085 | +0.279 | 7/7 |
| avoid HIGH_VOL / RANGING / UNCERTAIN | 500 | 72.3 | +0.072 | +0.251 | 6/7 |
| strong regime only | 162 | 24.1 | −0.024 | +0.365 | 6/7 |

Rule fixed before the test: adopt only with a higher average AND no lower total R, in- and out-of-sample. **None
was adopted.** The regime is recorded and shown with every decision but never blocks the validated daily robots.

## 4. What changed for trading
- The multi-market robot now proposes and trades only markets whose daily robot is (provisionally) validated: gold,
  BTC, ETH - on demo. On a real account only VALIDATED strategies may trade, and none is today.
  EURUSD and the other markets are SHADOW: their decisions are recorded, no proposal is made (they were allowed
  before). `HYBRID_MODE=off` restores the old behaviour while still recording decisions.
- The demo scalper now also waits in HIGH_VOLATILITY, NEWS_RISK, RANGING or UNCERTAIN 5-minute regimes and never
  scalps against the regime.
- The gold daily robot: unchanged on demo (PROVISIONALLY_VALIDATED, regime advisory); its opening orders now also pass
  the selector's data, eligibility, spread, news and account checks, and on a real account it is refused until it is
  VALIDATED.


## 5. Costs: what each test charges, and overnight swap (report section 31)

| Cost | Gold daily study | BTC / ETH daily studies | Live |
|---|---|---|---|
| Spread | 0.24 USD fixed per trade (measured Exness-like spread; `assistant_dukascopy_spread024`) | 0.03 % of price | broker's live spread; the selector refuses spreads above 10 % of the risk |
| Slippage | none modelled | 0.01 % of price (high-cost variant 0.2 % + 0.02 %: still positive, §24) | measured per fill in the execution report |
| Commission | none (the account type charges none; spread only) | none | none on this account type |
| Overnight swap | **not charged** | **not charged** | charged by the broker every night held |
| Weekend | gold: Wednesday triple swap covers it; crypto: charged daily incl. weekends | | |

**Broker swap specification.** Collected READ-ONLY by `bridge/collect_mt5_specs.py` (double-click
`COLLECT_MT5_SPECS.bat`), independent of trading: it attaches to the open MT5, calls only `symbol_select` /
`symbol_info` / `account_info` (through a proxy that refuses every other MT5 function), never imports the Trader,
works with BRIDGE_TRADE=false and EXECUTION_MODE=SIMULATION, and posts swap long / short, swap mode, triple-swap day,
contract size, point, digits, tick value / size, currencies, spread, calculation mode and bid / ask to
`POST /api/costs/swaps/report` (SPARKZ_BRIDGE_TOKEN; validated; stored apart from the trading account state). The
route is exempt from the dashboard login (like `/api/bridge/*`) because the collector authenticates with the bridge
token instead; reading the specs (`GET /api/costs/swaps`) still needs the dashboard login. Never
the login, password or account name. A trading bridge run with `--trade` also reports the same fields. The server keeps the latest in `data/symbol_specs.json` and shows
them at `/api/costs/swaps`. MT5's Python API gives **no trading-session table and no rollover time**, so rollover is
assumed at 21:00 UTC (00:00 UTC run as a check: same conclusions). The broker's own numbers from the Exness account
have **not** been received in this environment (no MT5 here): they arrive when the owner runs the updated bridge.

**Measured (Exness demo, Exness-MT5Trial10, 10 December 2026, read-only collector):** XAUUSDm swap long −627.4
points, short 0.0 (mode POINTS, triple day Wednesday, contract 100, spread 200 points). With the usual 0.001 price step
that is ≈ $62.7 per lot per night on longs, **≈ 5.7 % a year** at a gold price near $4,000 (5.2–6.0 % between $4,400 and
$3,800); shorts pay nothing. Re-scored with these rates, gold's history falls from +0.130R to **≈ +0.091R per trade,
t ≈ 1.67** (2× the swap: +0.052R). The average stays positive but the t-statistic is below 2: **gold fails the swap
check** and stays PROVISIONALLY_VALIDATED (it also fails the multiple-testing bar).
BTCUSDm swap long −1176.9 points, short 0.0; ETHUSDm long −34.9, short 0.0 (mode POINTS, triple day Friday, contract 1,
spreads 640 / 100 points; 0.01 price step assumed). That is ≈ $11.77 (BTC) and ≈ $0.35 (ETH) per 1-coin lot per night
on longs: **≈ 5.4 %/yr for BTC near $80,000** (7.2 % at $60,000, 3.6 % at $120,000) and **≈ 5.1 %/yr for ETH near
$2,500** (6.4 % at $2,000, 2.8 % at $4,500); shorts free. Re-scored: BTC +0.254R → **+0.243R, t 2.95** (2×: +0.232R);
ETH +0.267R → **+0.259R, t 3.06** (2×: +0.251R). **Both pass the swap check** at every price in those ranges: their
stops are wide compared with the price, so financing costs little per R. BTC stays PROVISIONALLY_VALIDATED on the
multiple-testing bar (2.95 vs 2.96). ETH now passes every automatic check; it lacks only the independent verification.

**Historical swaps are not available** (MT5 keeps no history; brokers change rates often). So instead of guessing,
every trade was charged assumed annual financing rates (`app/research/swap_sensitivity.py`), positive credits never
counted, on longs only, shorts only and both:

| Market | Original avg R (t) | Nights held (avg) | Over a weekend | Rate where avg R = 0 (both / long only / short only) | Rate where t < 2 (both) | Avg R at 10 %/yr both sides |
|---|---|---|---|---|---|---|
| Gold | +0.130R (2.36) | 11.0 | 74 % | **10.5 %** / 19.1 % / 23.5 % | **1.7 %** | +0.007R (t 0.12) |
| BTC | +0.254R (3.07) | 11.4 | 79 % | 68.7 % / 123.5 % / 155.0 % | 24.5 % | +0.217R (t 2.64) |
| ETH | +0.267R (3.16) | 12.2 | 83 % | 91.7 % / 163.5 % / 209.0 % | 33.8 % | +0.238R (t 2.82) |

Why gold is so sensitive: its stops are tight compared with the price (entry ÷ risk ≈ 60, against 13–18 for crypto),
so 1 %/yr of financing over 11 nights costs about 0.018R a trade, a seventh of gold's edge. The trades held longest
(8+ nights) make most of gold's profit and pay most of the swap. A financing cost of only a few % a year - the level
normally seen when the swap follows USD interest rates - would remove gold's statistical significance; ~10 %/yr on
both sides would remove the edge entirely. BTC and ETH keep a positive, significant edge unless the swap is very large.
**The decisive number is the broker's actual rate**, which the bridge now reports; the eligibility check then
re-scores the trades with it (section 6).

## 6. Statistical validation and promotion rules (app/hybrid/eligibility.py, stats.py)

| Item | What is done |
|---|---|
| Statistical test | t-statistic of the average R; the value used is the **smallest** of the plain t, the HAC (Newey-West, Bartlett, lags 4(n/100)^(2/9)) t, and the t of calendar-month sums. 95 % intervals from HAC and from a moving-block bootstrap (block ⌈n^(1/3)⌉, 5000 resamples, fixed seed) |
| Serial correlation | daily trades overlap (held ~11 nights): HAC widens the error for correlated neighbours; month sums treat clustered trades as one observation; the block bootstrap keeps runs together |
| Out-of-sample | chronological: the last 40 % of each market's trades, never used to choose anything, must average above 0 |
| Time stability | rolling 3-calendar-year windows, at least 60 % positive. This is **not** walk-forward optimisation: the settings were fixed before and are not refitted per window. A true refit-and-test walk-forward was not run (nothing is fitted per window) |
| Minimum sample | 100 trades |
| Drawdown | at most 25R peak-to-trough on the trade sequence |
| Multiple testing | 33 daily configurations were tried on this history (every `assistant_*` study, 3 regime filters, scale-out, 2 portfolio variants). Bonferroni one-sided α 0.05/33 → critical t 2.96. Conservative (the variants overlap) |
| Not on the average alone | every check above must pass; a positive average with a wide interval fails (tested) |
| Code version | `app/hybrid/provenance.py` fingerprints the strategy code (syntax tree without comments / strings), the parsed preset and the evidence files; recorded in `reports/studies/provenance.json` for commit 694394e. Checked: the strategy logic at 694394e / 752dad8 (when the trade files were produced) is identical to today's. Any change drops the status to provisional and a test fails until the study is re-run |

| Market | Plain t | HAC t (lags) | Monthly t (months) | Used t | HAC 95 % | Bootstrap 95 % | Last 40 % | Windows | Max DD | Multiple-testing (≥ 2.96) |
|---|---|---|---|---|---|---|---|---|---|---|
| Gold | 2.36 | 2.60 (5) | 2.31 (214) | **2.31** | +0.032 … +0.227 | +0.041 … +0.216 | +0.150 | 7/7 | 10.6R | **fails** |
| BTC | 3.07 | 3.40 (4) | 2.95 (102) | **2.95** | +0.108 … +0.401 | +0.121 … +0.406 | +0.320 | 4/4 | 8.8R | **fails by 0.01** |
| ETH | 3.16 | 3.80 (4) | 3.16 (95) | **3.16** | +0.130 … +0.405 | +0.140 … +0.406 | +0.317 | 3/4 | 5.2R | passes |

**Statuses.** PROVISIONALLY_VALIDATED = all core checks pass (sample, used t ≥ 2, bootstrap above 0, out-of-sample,
windows, drawdown): demo and research only, `live_eligible: false`. VALIDATED (the only live-eligible status) also
needs: the multiple-testing bar, a matching provenance fingerprint, the broker's current swap rates with 2× those rates
still leaving a positive average and 1× leaving t ≥ 2, and an independent check of costs and statistics recorded in
`reports/studies/verification.json` for that exact fingerprint. Today all three markets are PROVISIONALLY_VALIDATED;
gold and BTC could not become VALIDATED on this evidence even with cheap swaps (multiple testing).

## 7. Execution safety review

| Requirement | Finding | Evidence |
|---|---|---|
| Risk manager final authority | Gold robot: RiskManager sizes and can refuse every intent; then the executor chain guard → total risk → selector → news. Multi-market robot: its own guard (margin, direction, account guard), total-risk check, account problem, news and selector at approval; the bridge sizes from the approved risk and caps lots. Scalper: guard, account guard, news, selector, demo check, lot cap. The RiskManager class itself is used by the gold robot only; the other robots apply equivalent checks of their own | `test_the_risk_manager_still_decides_after_the_selector`, `test_portfolio_risk`, `test_guard`, `test_approvals` |
| Selector cannot be bypassed | every opening path calls it (approvals scan + approve, gold robot open, scalper open); closing is never gated | `test_hybrid` |
| HYBRID_MODE=off and live | **fixed in this review**: off used to skip the gate everywhere; now on a real account the eligibility rule always applies, so nothing that is not VALIDATED can open | `test_off_mode_records_but_does_not_gate_demo_and_never_opens_real_money` |
| Video / position-increasing cannot execute | grids, adds, non-fixed sizing, >1 position refused for MT5_DEMO and MT5_LIVE by the settings validator; **added**: VIDEO_STYLE_MODE itself refused for MT5; scalper demo-only on server and bridge, lots reset after a loss | `test_grids_multipliers_and_position_adding_are_refused_for_mt5`, `test_scalper_never_raises_lots_after_a_loss` |
| Emergency stop / pause blocks entries | gold robot emergency stop, multi-market robot (scan and approve refuse), scalper (no new cycle); saved over restarts | `test_mobile::test_emergency_stop…`, `test_control`, `test_validation_review::test_paused…` |
| Stops survive a disconnection | every SPARKZ order is sent with its SL (and TP) inside MT5, so the broker holds them if the PC, bridge or internet goes down; a silent bridge blocks new orders | `test_plan_exits`, `test_drills`, `test_a_restarted_assistant_robot_keeps_the_sl_and_tp_set_in_mt5` |
| Real money | locked (three separate steps); unchanged | `test_mt5_safety` |

## 8. Outstanding limitations
- Broker swap rates not yet received from the Exness account; historical swaps unknowable. Until received, no market can pass the swap check.
- No independent verification recorded.
- Gold's statistical edge fails the multiple-testing bar and is highly swap-sensitive; BTC sits on the bar (2.95 vs 2.96).
- Spread for gold is a fixed 0.24 assumption; no slippage modelled for gold.
- Bonferroni count (33) is an estimate of the configurations tried; earlier exploratory runs not saved as files are not counted.
- 3-year windows are a stability check, not a refit walk-forward.
- History is not a promise; no live profitability is claimed.
