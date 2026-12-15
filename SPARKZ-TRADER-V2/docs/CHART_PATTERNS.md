# Chart pattern intelligence (SHADOW mode)

## Audit: what already existed (reused, not duplicated)
| Need | Existing component | How it is used |
|---|---|---|
| Swing highs / lows without look-ahead | `app/research/structure.pivots`, `Context.ph_conf / pl_conf` (a pivot is usable only from its confirming candle) | the only source of pivots |
| BOS / CHoCH, trend | `structure.structure` (`ctx.st`) | structure evidence on breakout / retest candles |
| Liquidity sweeps | `structure.sweeps`, candlestick `price_action` | unchanged; formation boundary sweeps added |
| Candlestick patterns | `app/market/candlestick_intelligence` | confirmation on the breakout and retest candles |
| Trend / regime / S-R / volatility | candlestick `context.context_at`, `direction_of`, `hybrid.regime` | market context, H1 / H4 direction |
| Compression / expansion, FVG | candlestick `price_action` | not re-implemented |
| Two-point trendline break | `assistant/detectors.trendline_break` | left as is (assistant strategy); formations use fitted multi-pivot lines |
| Candles (MT5 closed bars) | `api/chart._load` | API input |
| Risk rule, guard, news, stop | `plan.risk_check`, account guard, `NewsRiskMonitor`, control pause / emergency | gates |
| Eligibility | `hybrid/eligibility.registry` | `CHART_PATTERN` registered as **SHADOW** |

Missing before this work: every chart formation (double top / bottom, head and shoulders, wedges, flags, pennants,
triangles, rectangles, channels), multi-pivot line fitting, breakout / retest / failure state, measured targets.

## Module `backend/app/market/chart_patterns/`
| File | Role |
|---|---|
| `geometry.py` | significant pivots (zig-zag of confirmed swings, min swing 1 ATR), a PROVISIONAL developing pivot, least-squares lines, settings |
| `formations.py` | the 18 formations, definitions at the top of the file |
| `breakout.py` | breakout / breakdown, boundary sweep, retest (reclaimed resistance / lost support), failed breakout / false breakdown, invalidation, expiry, tick-volume ratio |
| `plan.py` | entry zone and trigger (AGGRESSIVE / CONSERVATIVE), structural stop, measured TP1 / TP2, R:R, expiry |
| `decision.py` | H4 / H1 / M15 / M5 combination, candlestick and structure confirmation, grouped evidence, BUY / SELL / WAIT / NO_TRADE |
| `memory.py` | every formation recorded with its outcome for both entry styles; similarity search; backtest report |

Every tolerance is in ATR (`CP_*` settings), so the same rules work on gold, BTC, ETH and forex.
Settings: `CHART_ENTRY_STYLE` (CONSERVATIVE default | AGGRESSIVE), `CHART_TIMEFRAMES` (default `4h,1h,15m,5m`),
`CHART_VALID_CANDLES` (4), `CP_MIN_SWING_ATR` (1.0), `CP_TOL_ATR` (0.5), `CP_FLAT_ATR` (0.5), `CP_BREAK_ATR` (0.2),
`CP_RETEST_ATR` (0.3), `CP_MIN_POLE_ATR` (3.0), `CP_EXPIRY_CANDLES` (40), `CANDLE_MIN_RR` (1.5).

## Look-ahead protection
- A pivot is used only from the candle that confirms it (n candles later). The newest, unconfirmed swing is a
  PROVISIONAL pivot; a formation using it is PROVISIONAL and never tradable.
- Breakout, retest and failure read candles after the last pivot up to the decision candle only.
- A test checks that formations at row i are identical with and without the later candles.
- History labels outcomes with later candles, and comparable look-ups only count cases resolved before "now".

## Breakout confirmation
Close beyond the boundary by >= 0.2 ATR, a body >= 0.4 ATR and >= 50 % of the candle, closing in the outer half,
in the formation's bias direction (either side for bilateral formations and channels). A wick through with the close
inside is a boundary sweep, not a breakout. After the breakout: a retest within 0.3 ATR that closes on the breakout
side is held (CONSERVATIVE entry); a close back inside by 0.2 ATR = failed breakout / false breakdown. Displacement
(body >= 1 ATR), RSI and MT5 tick volume (ratio to its median; activity only, not exchange volume) are reported.
Spread above 20 % of ATR blocks the decision.

## Decision evidence (each move counted once)
Evidence is grouped by the candles that produced it; each group counts its strongest item only. A breakout candle
that is also a bearish engulfing and a CHoCH is one group (Case A in the brief). Groups: geometry, breakout candle,
retest candle, later structure, H1, H4 (trend or H4 formation, one group), prior trend, volatility, history.
WAIT always states the pattern, resistance, support, preferred bias, the confirmation required, the invalidation
and the timeframe; bilateral formations list both the BUY and SELL condition. NO_TRADE states the exact reason.

## Backtest on local gold history (Dukascopy mid candles, cost 0.34 per trade assumed)
`python -m app.market.chart_patterns.memory` -> `reports/studies/chart_patterns.json` (30 s).
Outcome: TP1 (measured move) before the structural stop within 60 candles; else the close after 60 candles; in R.

| | 15m (Jan-Sep 2025) | 1h (Sep 2016 - Oct 2026) |
|---|---|---|
| Formations recorded | 1,311 | 4,344 |
| Pattern x style rows with 30+ trades | 6 | 22 |
| 95 % CI above 0 | none | symmetrical triangle, AGGRESSIVE: n 355, +0.33 R [0.14, 0.51]; holdout (after Oct 2022) +0.50 R [0.17, 0.83], n 138 |
| 95 % CI below 0 | none | head and shoulders (both styles), ascending channel CONSERVATIVE |

Interpretation: 66 pattern x style combinations were tested, so one positive interval can be luck; the same setup
on 15m was negative in its holdout (-0.16 R, n 38). It is a candidate for forward (shadow) observation, not a
validated strategy. The conservative (retest) entry did not beat the aggressive entry overall: fewer trades, and the
best moves often do not come back. Most formations alone are not an edge after costs.

## Limitations
- Mid prices; the cost is assumed, not the broker's spread history; no slippage model.
- History labels each formation with its geometry at detection; live re-detection can adjust lines slightly later.
- Pattern geometry uses fixed ATR thresholds; borderline shapes can flip between neighbouring names.
- 15m history is 8 months; 1h is ten years but one instrument (gold). BTC / ETH / forex need their own history scan.
- Cup and handle, rounding and triple tops / bottoms (in the reference images) are not implemented.
- MT5 tick volume is shown as activity only; it does not change the score.
