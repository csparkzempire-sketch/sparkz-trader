# SPARKZ QUANT — Quantitative Market Intelligence Engine (QMIE)

SHADOW_MODE. Numbers only: no chart is rendered or read. DEMO AUTO stays disabled, LIVE stays locked; the hybrid
selector, strategy eligibility (`QUANT` = SHADOW), news protection, account guard, emergency stop and the risk
manager are unchanged and keep the final say.

## 1. Repository audit (before building)
| Area | What exists | Used / gap |
|---|---|---|
| Historical data | Dukascopy mid candles in `data/candles/dukascopy`: XAUUSD 1m and 15m (Jan–Sep 2025, 245k / 16k), XAUUSD 1h (2008–2026, 113k), EURUSD, GBPUSD, USDJPY, EURJPY, GBPJPY 1h (2008–2026, ~117k each), BTCUSD / ETHUSD 1h (2017–2026), oil, S&P 500, Nasdaq 1h; bid/ask tick cache 2025 | all read-only; 5m / 30m / 4h / 1d built by resampling |
| Data quality (measured by `app/quant/data.validate` over the full files) | no duplicates, no impossible OHLC; missing candles outside market closures: XAUUSD 1h 1.8 %, XAUUSD 15m 2.2 %, EURUSD 1h 0.4 %, BTCUSD 1h 10.7 % (Dukascopy's crypto feed has weekend gaps although crypto trades 24/7) | live windows above 2 % missing are rejected |
| Live data | MT5 bridge: robot feed (1m bars + ticks), watched markets 5m–1d closed candles (`api/chart._load`), broker symbol specs (`costs/swaps.SPECS`), account equity / free margin / leverage (`ORDERS.account_report`) | reused; lot limits (`volume_min/step/max`) added to the read-only spec collector |
| Indicators | `market/indicators`: EMA, RSI, ATR, ADX/DI, MACD, Bollinger, 20-candle realised vol, ATR percentile | ATR reused; the rest added in `quant/features.py` |
| Structure / swings | `research/structure`: symmetric pivots, BOS / CHoCH, sweeps | quant swings add separate left/right windows, labels, magnitude, strength |
| Regime | `hybrid/regime`: EMA/ADX regime for the selector | kept; quant regime is a separate statistical description |
| Statistical models | one gradient-boosting setup filter (`research/setup_model`); scikit-learn 1.9 and SciPy available; no statsmodels / arch / hmmlearn | GARCH(1,1) and a Gaussian HMM written in NumPy/SciPy for research |
| Backtesting | strategy engine, walk-forward, stress tests; pattern memories (candlestick, chart pattern) | a common simulator for the A/B/C/D comparison |
| Missing before | realised-vol family (EWMA, range estimators, percentiles), rolling regression slopes / R² / efficiency, z-scores, autocorrelation, variance ratio, drawdown, semi-deviations, calibrated forecasts, analogues, data validation, broker-spec sizing | built here |

## 2. Modules (`backend/app/quant/`)
| File | Content |
|---|---|
| `data.py` | data validation (order, duplicates, OHLC, finite, missing vs market closures, stale, exact symbol, broker spec) |
| `features.py` | volatility, trend, statistics features (definitions in the file header); volatility and trend classifications |
| `swings.py` | swings with left/right confirmation, HH/LH/HL/LL, magnitude (abs, %, ATR), duration, strength, major/minor |
| `regime.py` | deterministic regimes with evidence, data quality, timestamp, invalidation; change-point test |
| `models.py` | outcome labels with costs, Brier / log loss / reliability / AUC, validation rule, GARCH, HMM, registry |
| `research.py` | walk-forward study, volatility models, HMM and feature ablations, analogue database, A/B/C/D comparison |
| `analogues.py` | live analogue query without leakage |
| `sizing.py` | lots from the exact broker spec (tick size/value, lot limits, spread, slippage, commission, margin, swap) |
| `decision.py` | BUY / SELL / WAIT / NO_TRADE with one vote per correlated feature family, plan and sizing |
| `consolidate.py` | quant + candlestick + chart pattern + structure + news, without adding correlated votes |
| `store.py` | observation log and the offline review (proposals only) |

API: `/api/quant/intelligence`, `/api/quant/consolidated`, `/api/quant/study`, `/api/quant/models`.
Dashboard: "SPARKZ Quant". Settings: `QUANT_TIMEFRAME` (1h), `QUANT_CONFIRM_TIMEFRAME` (15m), `CANDLE_MIN_RR` (1.5).

## 3. Key definitions
- Volatility level from the instrument's OWN trailing distribution (percentile of 20-candle realised volatility in its
  last 2,000 candles): LOW <= 20th, HIGH >= 80th, EXTREME >= 97th; expansion / contraction from rv20 / rv100 (1.3 / 0.75).
- Normalised slope tz_n = OLS slope of ln(close) over n candles x n / (rv20 x sqrt(n)).
- Trend: STRONG when |tz50| >= 2, R2 >= 0.5, efficiency >= 0.3 and tz20 agrees; WEAK when |tz50| >= 0.75;
  RANGING when |tz50| < 0.75 and efficiency < 0.2; CHANGING_REGIME when tz20 and tz100 disagree and both |.| >= 1.
- Outcome for forecasts: UP / DOWN = the close h candles later beyond the entry by more than the trading cost.
- Validation (all required, out of sample): pooled Brier skill > 0 with fold-bootstrap 95 % CI above 0; positive in
  >= 70 % of folds; every decile with >= 200 cases within 0.05 of the observed frequency. Then the owner must set
  `approved: true` by hand in `reports/quant/model_registry.json`; until both, the dashboard shows
  PROBABILITY NOT YET VALIDATED.
- No look-ahead: every feature is a trailing window (a test truncates the data and compares); swings count only
  after their right-hand candles close; folds are purged (training outcomes end before the test fold) with an
  embargo of h candles; analogues only use outcomes known before now.

## 4. Results (python -m app.quant.research; 7 minutes; reports/quant/study.json)
### Forecasts (logistic regression; base-rate comparison; chronological walk-forward)
| Market | TF | Horizon | P(up) Brier skill [95 % CI] | P(down) | Status |
|---|---|---|---|---|---|
| XAUUSD | 1h | 8 | -0.001 [-0.004, 0.002] | 0.000 | NOT_VALIDATED |
| XAUUSD | 1h | 24 | -0.004 [-0.010, 0.001] | -0.004 | NOT_VALIDATED |
| XAUUSD | 15m | 3 | -0.018 | -0.019 | NOT_VALIDATED |
| XAUUSD | 5m | 5 | -0.002 | -0.002 | NOT_VALIDATED |
| XAUUSD | 1m | 5 | **+0.009 [0.004, 0.014]** | **+0.009 [0.004, 0.016]** | VALIDATED (not approved) |
| XAUUSD | 1m | 15 / 30 | +0.001 / -0.001 | +0.002 / -0.001 | NOT_VALIDATED |
| EURUSD, GBPUSD, USDJPY, BTCUSD | 1h | 8 | -0.009 … -0.001 | -0.002 … +0.002 | NOT_VALIDATED |

The one validated case (gold 1m, 5 candles) predicts *whether price will move beyond costs*, not *which way*: when its
up and down probabilities are compared, the directional calls are right only 47 % of the time (4 % of candles
called). It is a volatility forecast in disguise, so it is not used for BUY / SELL. Gradient boosting was worse than
logistic regression everywhere it was tried (e.g. XAUUSD 1h: -0.007), so it is not used. Ridge expected-return R2 is
negative out of sample on every series. Quantile intervals (10-90 %) covered 76 % (1h) and 71 % (15m) vs 80 % nominal.

### Volatility, HMM, ablations, analogues (XAUUSD 1h, next-8-hour realised variance, QLIKE)
GARCH(1,1) 0.691 < Rogers-Satchell 0.710 < Garman-Klass 0.712 < Parkinson 0.736 < EWMA 0.766 < rv20; GARCH beats RS in
only 60 % of folds, so the live expected move uses Rogers-Satchell (the simple estimator) unless GARCH wins clearly.
2-state HMM: +0.00002 log-loss improvement, not reliable -> not used. Removing any one feature group changes Brier skill
by less than 0.002 (no group carries skill). Measured correlated families (|rho| >= 0.7): rv20/vol_pct/rs20;
tz20/ret_20/EMA20 distance/z20/momentum t; tz50/ret_60/EMA stack/z100/semi-deviation; tz100/EMA slow/percentile;
autocorrelation/variance ratio. Analogue up-share as a probability: Brier skill -0.051 -> NOT_VALIDATED (context only).

### A / B / C / D on XAUUSD 1h, Sep 2016 – Oct 2026, identical execution (cost 0.40 per trade)
| Approach | Trades | /year | Win | Expectancy R [95 % CI] | PF | Max DD (R) | Positive years |
|---|---|---|---|---|---|---|---|
| A existing technical detectors | 3,420 | 337 | 36.7 % | -0.070 [-0.115, -0.025] | 0.89 | 263 | 27 % |
| B quant model (out-of-sample probabilities) | 2,708 | 267 | 44.4 % | -0.029 [-0.070, 0.012] | 0.95 | 182 | 36 % |
| B quant rule (strong trend, not extreme vol) | 397 | 39 | 44.1 % | +0.005 [-0.099, 0.109] | 1.01 | 23 | 55 % |
| C candlestick + chart patterns | 2,074 | 205 | 39.7 % | -0.059 [-0.115, -0.002] | 0.91 | 178 | 36 % |
| D C filtered by the quant model | 989 | 98 | 39.4 % | -0.079 [-0.159, 0.002] | 0.88 | 126 | 45 % |
| D ablation: C filtered by the trend rule | 1,111 | 110 | 41.5 % | -0.044 [-0.120, 0.031] | 0.93 | 86 | 27 % |
| D A filtered by the quant model | 3,166 | 312 | 34.9 % | -0.103 [-0.150, -0.056] | 0.85 | 338 | 9 % |
| Benchmark: random direction on C's timing | 2,066 | 204 | 38.6 % | -0.080 [-0.139, -0.020] | 0.88 | 173 | 27 % |
| Benchmark: always long on C's timing | 2,102 | 207 | 38.4 % | -0.088 [-0.147, -0.029] | 0.87 | 238 | 27 % |

Conclusion: no approach shows a positive edge after costs. The quantitative model does not improve the technical
engines (D is not better than C). The deterministic quant trend rule is the only one at break-even (+0.005 R, wide
interval) with the smallest drawdown. By regime, C loses most in RANGING markets (-0.145 R [-0.25, -0.04]). The
candlestick/chart signals and the quant model agree on direction only 37 % of the time (correlation -0.29): they are
not redundant, but agreement between them is not an edge either. Quantitative trading is NOT shown to be superior.

## 5. Limitations
- Mid prices from Dukascopy; costs are assumed (spread + 2 x slippage), no broker spread history; no swap in the
  comparison; one position at a time.
- Gold intraday history (1m / 5m / 15m) covers only Jan–Sep 2025: monthly folds are few.
- Dukascopy BTC/ETH data has weekend gaps; live MT5 crypto (24/7) will be validated separately.
- Model stability is reported per fold (share of positive folds), not by coefficient drift.
- The analogue database and models are trained on local data up to Oct 2026; the live feed (MT5 broker prices) may
  differ slightly.
- Live sizing needs the broker spec for the exact symbol (run `bridge/collect_mt5_specs.py`; it now also reports
  volume_min / volume_step / volume_max); without it sizing is NOT_AVAILABLE.
