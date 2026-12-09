# Strategy audit and the hybrid selector (December 2026)

All figures below come from the stored studies in `reports/studies/` and `reports/TECHNICAL_REPORT.md` (section in
brackets). R = the amount risked to the stop; results are after the modelled spread (and slippage where stated).
Overnight swap is in **no** test.

## 1. Every strategy in SPARKZ

| Strategy | Timeframe | Entry | Exit | Risk settings | History (after costs) | Status |
|---|---|---|---|---|---|---|
| **Daily assistant robot, gold** (`assistant_daily`) | 1d, decided at the daily close | the assistant's vote of 9 detectors says BUY/SELL with at least 55 % strategy agreement, and the plan's timeframe agrees | the plan's stop (per detector, beyond structure / EMA50 ∓ 0.5 ATR), target 2R (capped at a level ≥ 1.5R), 480 h time limit; SL/TP set in MT5 | 0.5 % of equity per trade (max 1 %), 1 position, total risk 3 %, account guard 3 % / day, 10 % drawdown | 2008–2026: 487 trades, +0.13R per trade, t = 2.36; last 40 %: +0.15R; 7/7 three-year windows positive; max drawdown 10.6R (§21, §28) | **VALIDATED** |
| **Daily robot, BTC** (multi-market, automatic) | 1d | same | same | APPROVAL_RISK_PERCENT 0.5 % | 2018–2026: 232 trades, +0.25R, t = 3.07; last 40 %: +0.32R; 4/4 windows; max DD 8.8R (§24, §28) | **VALIDATED** |
| **Daily robot, ETH** | 1d | same | same | same | 2018–2026: 206 trades, +0.27R, t = 3.16; last 40 %: +0.32R; 3/4 windows; max DD 5.2R (§24, §28) | **VALIDATED** |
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
- The multi-market robot now proposes and trades only markets whose daily robot is VALIDATED (gold, BTC, ETH).
  EURUSD and the other markets are SHADOW: their decisions are recorded, no proposal is made (they were allowed
  before). `HYBRID_MODE=off` restores the old behaviour while still recording decisions.
- The demo scalper now also waits in HIGH_VOLATILITY, NEWS_RISK, RANGING or UNCERTAIN 5-minute regimes and never
  scalps against the regime.
- The gold daily robot: unchanged in practice (VALIDATED, regime advisory); its opening orders now also pass the
  selector's data, eligibility, spread, news and account checks.
