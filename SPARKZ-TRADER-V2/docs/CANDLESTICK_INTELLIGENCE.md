# Candlestick Intelligence - audit and implementation plan (December 2026)

## Audit
- **No candlestick recognition existed** (no hammer / doji / engulfing / star / marubozu code anywhere).
- Reused instead of duplicated:
  - `app/assistant/context.build` - ATR, EMA 20/50/200, ADX, RSI, 20-candle range, and the no-look-ahead
    structure from `app/research/structure.py` (confirmed swings, trend, BOS / CHoCH events, liquidity sweeps);
  - `app/hybrid/regime.classify` - the market regime;
  - `app/hybrid/eligibility.registry` - the strategy gets a status there (SHADOW), so the selector and
    eligibility rules see it like any other strategy;
  - `app/api/chart._load` - closed MT5 candles (5m ... 1d) for any watched market, live quote and spread;
  - the risk manager's sizing rule (`RISK_TOO_HIGH` when the smallest lot would lose more than the maximum risk);
  - the news risk monitor (RESTRICTED windows), the account guard and the emergency stop;
  - local historical candles (`data/candles/dukascopy/XAUUSD_15m|1h.csv.gz`) for the pattern memory.

## Module `backend/app/market/candlestick_intelligence/`
| File | Role |
|---|---|
| `geometry.py` | per-candle measures (body, wicks, range, ratios, ATR-normalised strength, runs) |
| `patterns.py` | candlestick patterns, vectorised over a whole series (each returns a boolean per candle) |
| `price_action.py` | pin bar, inside / outside bar, fakey, sweeps, BOS / CHoCH, FVG, displacement, order blocks, breakout-retest, failed breakout, S/R rejection, compression / expansion, momentum runs, exhaustion |
| `context.py` | trend, regime, support / resistance and location, volatility, momentum, higher-timeframe direction |
| `plan.py` | entry zone, trigger, structural stop, structural targets, R:R, validity, invalidation, risk check |
| `decision.py` | deterministic score (WEAK / MODERATE / STRONG / VERY_STRONG with its breakdown) and one structured BUY / SELL / WAIT / NO_TRADE per cycle, never a bare "no trade" |
| `signals.py` | persistent signal register with expiry (time, missed entry, invalidation, structure, spread, stale, news) |
| `memory.py` | historical pattern memory: every past occurrence with its context and outcome; comparable look-up |

Rules: only CLOSED candles give confirmed patterns (the forming candle is analysed separately as PROVISIONAL);
nothing uses a later candle for a decision; outcomes in the memory use later candles only to LABEL the past.
Status: SHADOW_MODE - signals are shown (MANUAL) and recorded, never executed; DEMO AUTO off; LIVE locked.

## What was built (implementation)
- **55 candlestick patterns**: 15 single, 16 two-candle, 14 three-candle, 10 continuation (`patterns.INFO`); **34 price-action
  events** (`price_action.DIR`). Every definition is written at the top of its file, in ATR terms (A = ATR14 of the candles
  BEFORE the candle, so a candle never measures itself).
- **Timeframes** (env `CANDLE_TIMEFRAMES`, default `4h,1h,15m,5m`): H4 direction, H1 structure (and H1 levels as further
  targets), M15 setup, M5 confirmation, M1 optional entry. Only closed candles; the forming M15 candle is shown as PROVISIONAL.
- **Gates, in order**: emergency stop / pause -> account guard -> fewer than 120 closed candles or stale data (last M15 candle
  ended > 2 candles ago, live quote > 30 s) -> spread > 20 % of the M15 ATR -> news RESTRICTED -> (patterns) -> expired ->
  strength below STRONG -> not confirmed -> M5 disagrees -> H1 and H4 both against -> no structural target -> R:R < 1.5 ->
  entry missed (price > 0.25 ATR beyond the zone or at the first target) -> price through the stop -> risk rule -> signal
  register (an ended signal is never re-offered) -> BUY / SELL.
- **Every WAIT** carries `wait`: preferred direction, exact price condition, confirmation candle, timeframe, invalidation,
  expiry. **Every NO_TRADE** carries a reason code and the exact reason. **Every outcome** carries `signal`: the 18 fields.
- **Integrations**: `CANDLESTICK` registered as **SHADOW** in the hybrid eligibility registry (`may_execute` is False on
  every account); news risk monitor, account guard, emergency stop, MT5 equity and the risk rule feed the decision; the MT5
  chart feed (`app/api/chart._load`) gives the candles. Nothing is sent to the executor; the risk manager is unchanged.
  Gold's provisional eligibility is untouched.
- **API**: `GET /api/candles/intelligence?symbol=`, `/api/candles/patterns`, `/api/candles/history`, `/api/candles/backtest`,
  `/api/candles/signals`. **Dashboard**: "Candlestick intelligence" page.
- **Memory**: `python -m app.market.candlestick_intelligence.memory` rebuilds `data/candlestick/memory_*.json.gz` (gitignored)
  and `reports/studies/candlestick_patterns.json`. Comparable look-ups only count cases whose outcome was already KNOWN at the
  decision time (`resolved <= now`). Fewer than 30 cases = "not reliable", shown for information only. No parameter is
  changed automatically from outcomes.

## Backtest on local gold history (Dukascopy mid candles, cost 0.34 per trade assumed)
Outcome per occurrence: +1.5 ATR before -1 ATR within 16 candles (a candle touching both counts as a loss), else the close
after 16 candles; net of cost, in R.

| Timeframe | Candles | Occurrences | Patterns with 30+ cases | Reliably positive (95 % CI above 0) | Reliably negative |
|---|---|---|---|---|---|
| 15m (Jan-Sep 2025) | 16,318 | 6,791 | 36 | **0** | 6 |
| 1h (Sep 2016 - Oct 2026) | 60,000 | 24,155 | 40 | **0** | 15 |

Best by point estimate (none significant): 15m inside-bar continuation up +0.14 R (n 71, CI -0.15..0.44); 1h morning star
+0.07 R (n 205, CI -0.10..0.24). Bullish / bearish engulfing on 1h: -0.10 / -0.14 R over ~2,800 cases each. Conclusion:
**candlestick patterns alone are not an edge on gold after costs**; they are used as evidence and context only, which is
why the strategy stays SHADOW.

## Limitations
- Mid prices; the cost is an assumption, not the broker's real spread history.
- 15m history is 8 months; the 1h test is longer but the outcome rule is one fixed rule, not the live plan's structural exits.
- Pattern definitions are fixed thresholds; borderline candles can flip between neighbouring patterns.
- The live decision needs the MT5 feed with closed 5m/15m/1h/4h candles; with Yahoo or a closed market it reports DATA_STALE.
- In-context samples (aligned location + higher timeframes agreeing) are mostly under 30 cases: not reliable yet.
