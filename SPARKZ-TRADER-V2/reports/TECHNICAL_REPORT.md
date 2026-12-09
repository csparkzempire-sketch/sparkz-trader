# SPARKZ TRADER V2: Technical Report

*Market data + adaptive grid & basket simulator. Report date: 2026-10-01; §9.6 (long 1m study) and §16
(structure scalping and a setup-filter model) added 2026-10-02.*

Everything below is **simulation**: historical replays and synthetic scenarios, with simulated execution against a
PAPER ACCOUNT. No real order was ever placed, and nothing here can place one.

Results are stated as "configuration X produced Y over period Z under assumptions A". They are not forecasts.
Historical results, paper results, live market conditions and real execution are four different things.

Study outputs: `reports/studies/*.json`, produced by `python -m app.research.studies`, plus the long 1m study
(`fine_path_dukascopy_1m*.json`, `python -m app.research.fine_path_study`, §9.6) and the structure-scalping
studies (`scalp_structure_dukascopy.json`, `setup_model_dukascopy_*.json`, §16).

---

## Summary of findings

1. **The grid presets' backtest results are driven mainly by an assumption, not by the market.**
   OHLC candles do not say whether the high or the low came first inside a candle. That order decides whether a
   tight grid "buys the dip and sells the rebound" inside one candle.
   - On the same 2 months of XAUUSD 15m data, `video_style` ranges from **−$1,751 (stopped by the 20% drawdown
     halt)** to **+$4,194**, depending only on that assumption.
   - Using real 5m candles as the intrabar path narrows the range, but does not remove it.
2. **Every grid preset has the typical grid profile.** Win rates are 89–97%. Average win is about $10, average
   loss about $180–200. One losing basket erases about **20 average wins**. About a quarter of winning baskets sat
   through an open loss larger than 3× the profit they finally made.
3. **The grid presets are fragile to costs.** On the base period:
   - spread ×3 turns the ATR grid from +$985 to −$724;
   - spread ×3 plus slippage ×5 takes it to −$1,362.
4. **Walk-forward on 2.3 years of 1h data:** the ATR grid lost money in **all 4** out-of-sample test folds
   (average −6.7% per fold; worst test drawdown −19%).
   - The single-position baseline made small gains in 4 of 4 folds (+0.3% to +1.5%), always far below buy-and-hold
     in the rising folds.
   - On the 15m data (3 short folds) the ATR grid made +1.4% on average out-of-sample; `video_style` lost −1.4%.
     These folds are 7–11 days long and too short to judge.
5. **Synthetic stress:** the ATR grid loses money on average in normal (random walk), high-volatility, reversal
   and news-spike markets. It profits in steady trends, the regime where its entries follow the trend.
6. **Critical failure scenario:** a basket is open when price moves 6.3% against it without a bounce.
   - The basket loss limit caps the damage at about −$200 (2% of equity).
   - Without the limit, the same move costs −$828 (ATR grid) or −$2,068 (`video_style`, which then trips the
     20% account-drawdown halt).
7. **Long real-1m check (§9.6):** 2.7 years of Dukascopy XAUUSD 1m data (Jan 2024 → Oct 2026, gold +106%).
   - On the plain 15m OHLC path, adverse-first still shows up to **+$36,372** (`multiplier_high_risk`). With the
     real 1m candles as the intrabar path, the same run **loses $1,984**.
   - At the backtest's 0.30 spread, three presets stay positive on the 1m path, all thin: `atr_grid` up to
     +$3,805 (profit factor 1.16), `video_style` +$2,927 (1.07, adverse-first only), `fixed_grid` up to +$1,429.
   - Dukascopy's **measured spread is 0.54 median** (p90 0.79, p99 1.36), not 0.30. At 0.54, **every preset
     loses on the 1m path in every ordering** (−$906 to −$1,984), and 16 of 18 runs hit the 20% account
     drawdown halt.
8. **Structure scalping (§16):** a market-structure module (swings, BOS / CHoCH, Asia range, liquidity sweeps,
   no look-ahead) drives a 1m/5m scalping setup with a 15m bias, tested on the same 2.7 years at 0.54 spread.
   - All **36 parameter combinations lose**, in-sample (2024) and out-of-sample (2025-01 → 2026-10).
   - Before costs the setups break even (−0.09R to +0.05R per trade); spread and slippage cost 0.07–0.24R.
   - On 15m and 1h setups (§16.4) costs drop to 0.02–0.07R, but results scatter around zero and none is
     statistically distinguishable from chance (best t = 0.64).
   - A walk-forward **setup-filter model** (gradient boosting, retrained monthly on earlier trades only) cuts the
     1m setup's loss from −0.109R to −0.049R per trade, still negative. It mainly learned to avoid setups whose
     stop is small against the spread; a plain "bigger stops" rule did as well, and the model's rankings do not
     order real results.
9. Building V2 exposed **four ways a backtest can flatter a grid**. Each is fixed and covered by tests:
   - intrabar order (§9.2);
   - latency modelled by path interpolation (§9.4);
   - a risk refusal that skipped the loss-limit check (§7);
   - a thesis check too slow to ever trigger (§4).

**Conclusion:** on the data available, no grid configuration here shows evidence of a robust edge.
- The positive in-sample numbers depend on the intrabar-order assumption, low costs, or both.
- The longest out-of-sample test (1h, 2.3 years) is negative in every fold.
- The longest real-path test (1m, 2.7 years) is negative for every preset at the measured spread.
- Structure scalping is negative in every tested form, with or without a learned filter (§16).
- The system is built to make these failures visible, and it does.

---

## 1. Architecture

```
MarketDataProvider ─▶ MarketEngine ─▶ AdaptiveGridBasketStrategy ─▶ OrderIntent ─▶ RiskManager ─▶ SimulationExecutor
 mock / historical /    indicators,     analysis → entry → grid      OPEN / ADD /    pre-trade      spread, slippage,
 Yahoo / OANDA (read)   regime          → basket → target/limit      CLOSE           gate           commission, delay
                                              ▲                                                         │ Fill
                                              └──────────── on_fill ◀── Robot ◀─────────────────────────┘
                                                                          │
                                                   PaperAccount · EventLog · SQLite · WebSocket · dashboard
```

- **Separation.** The strategy only *decides*. It returns `OrderIntent`s and is told about fills afterwards.
  - It never imports a provider, a broker client or the executor; `tests/test_safety_and_risk.py` checks this by
    parsing the imports.
  - The broker provider has only GET endpoints for pricing, candles and instruments.
  - The only working execution adapter is `SimulationExecutor`. `LiveExecutionAdapter` raises on construction.
- **One engine.** `engine/robot.py::Robot` is used unchanged by both the backtest (`backtest/engine.py`) and paper
  trading (`paper/runner.py`).
  - A test checks that the paper engine's rolling-window indicator state equals the backtest's precomputed state
    on the same candle.
- **Providers** implement `get_latest_tick`, `get_candles` (closed candles only), `get_symbol_info`,
  `get_spread`, `get_market_status` and `subscribe_to_market_data`.
  - Mock (9 scenarios, simulated clock)
  - Historical (refuses bars beyond its cursor)
  - Yahoo (delayed; gold = GC=F future)
  - OANDA v20 (read-only; credentials from env only; token hidden in `repr` and errors)
- **Environments:** DEVELOPMENT, BACKTEST, PAPER. Setting `LIVE_TRADING_ENABLED=true` is rejected by validation.
- **Persistence:** SQLite via SQLAlchemy. Tables: runs, events, baskets, fills, equity. A failing database is
  counted in health, and never stops the robot.
- **API / UI:**
  - FastAPI routes for market, strategy, baskets, account, system and backtest, plus `/ws/live`.
  - React dashboard: Live, Event log, Backtest, Stress, Walk-forward, Parameter lab, System.
  - The always-visible **STOP ROBOT** button was verified in a browser: it stopped and then resumed the robot.

## 2. How the video-style strategy was modelled

`VIDEO_STYLE_MODE=true` loads `config/presets/video_style.yaml`:
- XAUUSD 15m;
- FIXED grid distance 2.0;
- LINEAR lots (0.01, 0.02, … 0.05);
- $10 basket target;
- max 5 positions;
- 2% basket loss limit.

These values reproduce the behaviour described in the reference video: small fixed spacing, growing size and a
small money target for the whole basket. **The video's actual rules are not public, and this is not its
algorithm.** The dashboard and presets say so wherever the mode appears. Entries reuse the documented baseline
trend rules, because the video does not specify its entry logic.

## 3. Entry logic

`strategy/analysis.py` + `strategy/entry_engine.py`, evaluated on **closed candles only**.

- **Direction** comes from three core rules:
  - BUY when EMA20 > EMA50, close > EMA20 and RSI > 50;
  - SELL is the mirror image.
- **Rule agreement** ("confidence") is the share of 7 directional checks that agree: the 3 core rules plus MACD
  histogram, EMA200 side, ±DI and recent return. It is labelled everywhere as *not a probability*.
- **Decision values:**
  - WAIT: warming up, high-volatility filter, uncertain regime, ADX < 20, agreement < 0.6, or optional EMA200
    misalignment.
  - NO_SIGNAL: the core rules disagree.
  - BUY / SELL: all conditions met.
- **Regime** (`market/regime.py`): WARMUP > HIGH_VOLATILITY > TRENDING_UP / TRENDING_DOWN / RANGING >
  LOW_VOLATILITY > UNCERTAIN, from ADX, ±DI, EMA slope and the volatility percentile.
- **Optional `RANGE_FADE` mode:** Bollinger band extremes in a RANGING market.

## 4. Grid logic

`strategy/grid_engine.py`. Re-entry levels are measured from the **last entry's trigger price**:

| Mode | Spacing | Notes |
|---|---|---|
| FIXED | `GRID_DISTANCE` price units | |
| ATR | `GRID_ATR_MULTIPLIER` × ATR at the last closed bar | spacing follows volatility |
| SIGNAL_CONFIRMED | ATR spacing | adds stop for good once a **closed bar** breaks the entry thesis |
| NONE | no adds | baseline |

**SIGNAL_CONFIRMED thesis:** the thesis breaks on a close beyond EMA50, an EMA20/50 cross, or an opposite trend
regime.
- *Finding:* the first version (EMA cross only) never triggered before the grid was full. With adds allowed
  inside one fast candle, a 0.5-ATR grid fills in one or two bars.
- The preset therefore also requires one closed bar between adds (`min_bars_between_adds: 1`).

**Path handling.** Within one tick, if the path crosses several levels (add, then loss limit, say), the level
reached first acts first. The strategy is called again for the rest of the path.

**Fill prices:**
- a level crossed continuously fills at the level;
- a level jumped over (candle-open gap, live poll) fills at the current price.

**Adds stop when:**
- max positions reached;
- `MAX_BASKET_DRAWDOWN` reached;
- the exposure or margin limit would be exceeded;
- the thesis breaks (SIGNAL_CONFIRMED);
- data is stale;
- EMERGENCY STOP is active.

## 5. Position-sizing logic

`strategy/position_sizing.py`, per entry number n:

| Mode | Lots for entry n |
|---|---|
| FIXED | base |
| LINEAR | n × base |
| PYRAMID | base, but adds only in the basket's favour |
| MULTIPLIER | base × mⁿ⁻¹ |

- **MULTIPLIER is HIGH RISK.** It is refused (`PermissionError`) unless `ALLOW_MULTIPLIER_SIZING=true`, and it is
  never the default.
  - It is listed in `high_risk_settings` and flagged in the UI.
  - In the critical scenario its exposure reached $81.7k on $10k equity, 6.2× the FIXED grid's.
- Sizes never depend on the previous basket's result: there is no martingale across baskets.

## 6. Basket logic

`strategy/basket_manager.py`. All positions opened in one cycle form one basket, which is managed and closed as a
whole.

- **Metrics tracked:**
  - average entry (fill prices, so costs are included);
  - floating P&L at the executable exit price (bid for BUY / ask for SELL, plus slippage), net of commissions;
  - target and loss-limit prices;
  - MAE, MFE, peak P&L and basket drawdown;
  - max lots, notional and margin.
- **Targets:**

  | Mode | Target |
  |---|---|
  | FIXED_PROFIT | USD |
  | PERCENT_EQUITY | % of equity at the basket's start |
  | ATR_TARGET | ATR × multiplier beyond the average entry |
  | RISK_MULTIPLE | loss limit × multiple |

- **Loss limit:** `MAX_BASKET_LOSS_PERCENT` of equity at the basket's start (and/or a USD cap). Every basket must
  have one (validation).
- **Recovery analysis** is *analytical only*: the move needed to break-even, target or loss limit (in price and
  ATR), and the extra lots that would bring break-even within 1 ATR. Nothing is ever added because of it.
- **Close → record → reset:**
  - the completed basket is stored and the account realizes P&L;
  - **cooldown**: the bar the basket closed in can never open a new one, then `COOLDOWN` more bars, plus
    `COOLDOWN_AFTER_LOSS` after a loss;
  - a new basket needs a fresh signal. No immediate re-entry after a win (tested).

## 7. Risk logic

`risk/risk_manager.py` is a pre-trade gate on every OPEN and ADD order. CLOSE orders are never blocked.

- **Refusal codes, in check order:**
  - STOPPED
  - DATA_STALE
  - POSITION_LIMIT (configurable, hard ceiling 20)
  - BASKET_DRAWDOWN
  - NO_EQUITY
  - DAILY_LOSS
  - COOLDOWN
  - EXPOSURE (notional / equity)
  - MARGIN (margin / equity)
- **On every tick:** account drawdown ≥ `MAX_ACCOUNT_DRAWDOWN` → close the basket and **halt** until a person
  resumes. This protection also acts during an emergency stop (tested).
- **EMERGENCY STOP** (button or API):
  - no new entries, no adds, no strategy processing;
  - pending simulated orders cancelled;
  - positions preserved and still marked to market.
- **Stale data** (paper): no price change for `STALE_AFTER_SECONDS`, a live feed's tick that old, or a closed
  market → no new positions. Open baskets keep being managed.
- *Bug found and fixed.* When the nearest level on a price path was a grid add and the risk gate refused it
  (e.g. DAILY_LOSS), the robot stopped processing that tick. A loss limit further along the same path was
  skipped. The robot now asks the strategy again after a refusal (`test_daily_loss_limit_blocks_new_baskets`).

## 8. Execution simulator

`execution/fill_engine.py` + `execution/simulator.py`:
- BUY fills at ask + slippage; SELL at bid − slippage.
- Spread: live quote, instrument default (XAUUSD 0.30) or override, × `SPREAD_MULTIPLIER`.
- Slippage: instrument default (XAUUSD 0.05), × `SLIPPAGE_MULTIPLIER`.
- Commission per lot per side.
- **Delay:** orders queue until `now + EXECUTION_DELAY_MS`. Paper trading fills at the first real tick after
  the delay. For the backtest, see §9.4.
- No partial fills, requotes or swap / overnight financing (see §13).

## 9. Backtesting methodology

### 9.1 Mechanics

- `HistoricalDataProvider` serves candles up to a cursor and refuses anything beyond it.
- Indicators are computed with backward-looking formulas only. A test truncates the series and checks that every
  earlier row is unchanged.
- **Decisions happen only at candle close.** Inside each candle the robot sees a price path.
- **Walk-forward windows** trade only inside their own dates. Indicators warm up on the preceding data.
- **End of data:** an open basket is closed at the last price and labelled `END_OF_DATA`.
- **Determinism:** the same inputs and seed give identical results.

### 9.2 Intrabar order (the dominant assumption)

The default synthetic path is open → extreme → extreme → close. While a basket is open, `INTRABAR_ORDER` decides
which extreme comes first:
- `FAVOURABLE_FIRST` (default)
- `RANDOM`
- `ADVERSE_FIRST`

*"Adverse first" looks pessimistic but flatters grids:* the grid adds at the dip and takes the target on the
rebound within one candle. On a driftless random walk (8 seeds) it turned the expected cost-driven loss into a
profit (+$249 mean vs −$387 for favourable-first). The default is therefore `FAVOURABLE_FIRST`, and every study
reports all three.

**Net P&L, XAUUSD 15m, 2026-07-29 → 2026-10-01** (Yahoo GC=F, 4,156 candles; buy-and-hold +4.5%; $10k start):

| Preset | Favourable first | Random | Adverse first | Max DD (fav.) | Loss-limit closes (fav.) |
|---|---|---|---|---|---|
| baseline (1 position, $10/$10) | +$54 | +$14 | −$56 | −1.2% | 115 of 237 |
| fixed_grid | +$475 | +$2,089 | +$2,226 | −8.9% | 11 |
| atr_grid | +$985 | +$1,526 | +$2,966 | −10.1% | 9 |
| signal_grid | +$744 | +$957 | +$793 | −7.5% | 8 |
| video_style | **−$1,751 (halted)** | +$1,202 | +$4,194 | −18.9% | 17 |
| multiplier_high_risk | **−$1,918 (halted)** | +$1,899 | +$3,618 | −20.2% | 17 |

Points to note:
- The baseline barely depends on the assumption: one position, symmetric target and stop.
- `signal_grid` depends on it least of the grids: at most one add per closed bar.
- `video_style` and multiplier sizing depend on it most.

### 9.3 Resolution check with real 5m candles

From 2026-08-27 (start of the 5m data) to 2026-10-01, a −10.2% fall in gold, the 15m decisions were re-run with
**real 5m candles as the intrabar path**:

| Preset | 15m OHLC path (fav. / random / adverse) | 5m path (fav. / random / adverse) |
|---|---|---|
| atr_grid | +1,253 / +1,267 / +1,890 | +1,311 / +1,197 / +981 |
| signal_grid | +790 / +1,044 / +1,032 | +1,014 / +1,023 / +1,033 |
| video_style | −1,235 / +883 / +2,630 | +10 / +1,407 / +2,580 |
| multiplier_high_risk | −596 / +1,322 / +2,210 | −10 / +786 / +868 |
| baseline | +74 / +54 / +54 | +74 / +54 / +54 |

- The 5m path stabilizes the ATR-spaced grids (about +$1.0k–1.3k in every ordering).
- `video_style` (2.0 spacing on a $4,200–4,700 instrument) still swings from +$10 to +$2,580: its grid is finer
  than even 5m candles resolve. Judging it would need tick or 1m data over a long period. Only 4 days of 1m data
  were available at the time; §9.6 repeats the check on 2.7 years of real 1m data.

### 9.4 Latency

*Two flawed models were found and replaced before reporting:*
- **Flaw 1:** filling at the next path point (up to 5 minutes later, at the candle extreme). This made all
  presets lose about $2,000 at 60 s.
- **Flaw 2:** interpolating along the synthetic path. This made 60 s of latency *profitable* for grids, because
  the path keeps moving the same way after every level cross.

**Final model:**
- the backtest inserts a price exactly where the path crosses a level, so a delayed order starts there;
- it fills at that price plus zero-mean noise (ATR × √(delay / candle length));
- averaged across scenarios and seeds this gives no systematic gain (tested);
- one 60 s run per preset is reported in §10.2, and its sign is within noise.

### 9.5 Report contents

Every backtest report contains:
- P&L and return;
- win rate, average win and loss, largest loss, profit factor, expectancy;
- max drawdown (% and $), worst floating P&L, losing streaks;
- positions per basket, max lots, notional, effective leverage, margin;
- time in market, costs paid (spread / slippage / commission);
- buy-and-hold over the same candles;
- MAE/MFE analysis (largest loss in average wins, winners that sat through >3× their profit);
- breakdowns by regime, direction and close reason;
- monthly P&L, the P&L distribution and the assumptions list.

**Profile, favourable-first, 15m:**

| Preset | Win rate | Avg win | Avg loss | Worst basket = N avg wins | Winners with MAE > 3× profit | Max notional | Max margin |
|---|---|---|---|---|---|---|---|
| baseline | 51% | $10.0 | −$10.0 | 1.0 | 0% | $4.7k | 0.5% |
| atr_grid | 97% | $10.5 | −$203 | 20.2 | 25% | $23.7k | 2.5% |
| video_style | 90% | $10.0 | −$183 | 20.3 | 24% | $70.9k | 8.6% |
| multiplier_high_risk | 88% | $10.0 | −$180 | 20.2 | 25% | $70.9k | 8.7% |

By regime at entry (atr_grid): TRENDING_UP baskets +$860 (128); TRENDING_DOWN +$125 (150).
`video_style` lost in both regimes: −$325 (up) and −$1,426 (down).

### 9.6 Long real-1m check (Dukascopy, 2.7 years) and the measured spread

**Data.** Dukascopy's free bid/ask feed (`download --source dukascopy --start 2024-01-01`), stored apart from
Yahoo's GC=F future. 977,051 one-minute mid candles, 2024-01-01 → 2026-10-01, no invalid rows; the 15m
decision candles (65,155) are resampled from them. The only missing weekdays are the three Good Fridays.
Gold rose **+106%** over the period ($2,035 → $4,182). OANDA was the planned source but could not be used (its
service is not offered in the requester's country). Summary: `reports/studies/dukascopy_download_summary.json`.

**Measured spread** (ask − bid at each 1m close, all 977k minutes):

| | Median | p90 | p99 | Backtest default |
|---|---|---|---|---|
| Dukascopy XAUUSD | **0.54** | 0.79 | 1.36 | 0.30 |

A bank feed's spread is usually tighter than a retail broker's, so 0.54 is itself likely optimistic.

**Method.** `python -m app.research.fine_path_study --source dukascopy --path 1m [--spread 0.54]`: every preset ×
every intrabar order on 15m decisions, with the plain 15m OHLC path and with the real 1m candles as the
intrabar path. Trading 2024-01-10 → 2026-10-01 (after 600 bars of warm-up), $10k start.

**Net P&L** (⛔ = stopped by the 20% account-drawdown halt; Fav. / Rand. / Adv. = intrabar order):

| Preset | 15m path @0.30 (Fav. / Rand. / Adv.) | 1m path @0.30 | 1m path @0.54 |
|---|---|---|---|
| baseline | −141 / −341 / −731 | −291 / −291 / −311 | −1,010 / −1,030 / −1,030 |
| fixed_grid | −579⛔ / +8,103 / +15,308 | −582⛔ / +201 / +1,429 | −928⛔ / −928⛔ / −906⛔ |
| atr_grid | −417⛔ / +10,653 / +18,107 | −432⛔ / +1,146 / +3,805 | −1,081⛔ / −1,078⛔ / −1,083⛔ |
| signal_grid | −1,472⛔ / +1,325 / +1,676 | −1,318⛔ / −1,321⛔ / −1,321⛔ | −1,250⛔ / −1,250⛔ / −1,249⛔ |
| video_style | −1,776⛔ / +2,118⛔ / +35,887 | −1,969⛔ / −1,152⛔ / +2,927 | −1,942⛔ / −1,934⛔ / −1,686⛔ |
| multiplier_high_risk | −1,869⛔ / −1,987⛔ / +36,372 | −1,976⛔ / −1,977⛔ / −1,984⛔ | −1,968⛔ / −1,972⛔ / −1,964⛔ |

**1m path @0.54, adverse-first** (the ordering that flatters grids most on the 15m path):

| Preset | Baskets | Win rate | Avg win | Avg loss | Largest basket loss | Max DD | Profit factor |
|---|---|---|---|---|---|---|---|
| baseline | 2,351 | 47.6% | $10.1 | −$10.0 | −$16 | −12.3% | 0.92 |
| fixed_grid | 1,109 | 95.0% | $10.0 | −$205 | −$227 | −20.0% ⛔ | 0.92 |
| atr_grid | 1,389 | 94.9% | $10.1 | −$202 | −$300 | −20.1% ⛔ | 0.92 |
| signal_grid | 1,261 | 94.7% | $10.1 | −$198 | −$325 | −20.1% ⛔ | 0.91 |
| video_style | 311 | 92.3% | $10.0 | −$190 | −$206 | −19.2% ⛔ | 0.63 |
| multiplier_high_risk | 205 | 89.8% | $10.0 | −$181 | −$201 | −20.0% ⛔ | 0.48 |

What it shows:
- **The 15m-path profits are an artefact of the intrabar assumption.** Random and adverse-first gains of
  +$8k to +$36k on the 15m path shrink to +$0.2k to +$3.8k, or become losses, once the real minutes are used.
- **Costs decide the rest.** At 0.30 the three surviving grids earn profit factors of 1.01–1.16. The extra
  0.24 per fill at 0.54 (baseline: $712 → $1,270 of spread over about 4,700 fills) turns all of them negative.
  With an average win near $10 and an average loss near $200, a grid needs about 95% wins just to break even;
  the cost increase pushes the win rate below that.
- **Why ordering still matters on the 1m path at 0.30** (`atr_grid` −$432 / +$1,146 / +$3,805). Basket by
  basket, the three runs are identical for most of the period (the first 54 baskets match exactly; about 1,800
  baskets open at the same times until February 2026). The gap has two sources:
  - **Same-minute round trips.** The ordering still applies inside each 1m candle. In fast minutes (several
    moved $14–15; the median 1m range is $1.0, p99 $8.3) adverse-first lets the grid add at the minute's low
    and reach the target at its high. Baskets whose target filled in the same minute as their last add:
    2 (favourable-first), 30 (random), 52 (adverse-first). Eight of them turned a loss-limit close (about
    −$210) into a +$10 target (about +$1,400 in total).
  - **The 20% account-drawdown halt.** Favourable-first crossed it on 2026-02-24 and stopped trading; random
    came within 1.4 points (worst −18.6%) and adverse-first reached −13.2%. After that date the two survivors
    made +$1,295 and +$2,809 that the halted run could not.
  Neither is a code defect: the 1m path still does not resolve these grids in fast minutes, so adverse-first
  and random are optimistic there, and **favourable-first is the figure to use on the 1m path**. A run that
  ends within a couple of points of the halt is close to a coin toss.
- **The baseline** (single position, $10 target and stop) never halts; it loses about $1,000 at 0.54 against
  about $300 at 0.30, i.e. roughly the extra spread it pays.

## 10. Stress-test results

### 10.1 Synthetic market scenarios

3,000 15m bars, mean of 3 seeds, $10k start. "Full grids" = baskets that reached max positions.

| Scenario | atr_grid mean | worst DD | full grids | loss-limit closes | video_style mean | worst DD | halts |
|---|---|---|---|---|---|---|---|
| normal (random walk) | −$51 | −6.1% | 116 | 16 | +$37 | −8.7% | 0 |
| trend_up | +$3,053 | −2.0% | 94 | 2 | +$1,962 | −5.6% | 0 |
| trend_down | +$1,665 | −2.1% | 90 | 1 | +$1,560 | −2.7% | 0 |
| sideways | +$404 | −4.6% | 96 | 3 | **−$809** | −12.4% | 0 |
| high_vol (3×) | **−$1,757** | **−20.0%** | 154 | 49 | **−$1,938** | **−20.2%** | 3 of 3 |
| spike (8 ATR) | +$259 | −5.7% | 121 | 12 | +$51 | −10.8% | 0 |
| reversals | **−$1,280** | −17.5% | 106 | 50 | +$164 | −8.8% | 0 |
| news_spikes | **−$1,216** | −16.4% | 123 | 35 | **−$907** | −20.1% | 1 |
| adverse_trend (one-way up) | +$5,830 | −0.3% | 1 | 0 | +$6,383 | −2.0% | 0 |

- `adverse_trend` is profitable because the trend-following entries go *with* it. The scenario is adverse only to
  a basket opened against it, which is what the critical failure scenario (§12) forces.
- Strong steady trends are the only clearly favourable conditions. Random, volatile, reversing and shock markets
  lose. The high-volatility runs hit the 20% account halt.

### 10.2 Execution stress on real XAUUSD 15m (favourable-first)

| Preset | Base | Spread ×3 | Slippage ×5 | Both | 60 s latency* |
|---|---|---|---|---|---|
| baseline | +$54 | −$109 | −$96 | −$182 | +$80 |
| atr_grid | +$985 | **−$724** | +$25 | **−$1,362** | +$14 |
| fixed_grid | +$475 | −$373 | +$150 | −$217 | +$684 |
| signal_grid | +$744 | +$102 | +$329 | +$266 | +$1,094 |
| video_style | −$1,751 | −$1,866 | −$1,641 | −$1,776 | −$1,854 |

\* One noise draw each (see §9.4). Differences of a few hundred dollars are within noise.

## 11. Walk-forward results

Chronological rolling folds of train → validation → test.
- Parameters are chosen on **validation** from at most 4 hand-picked candidates.
- Each test window is used once.
- Only test rows are out-of-sample.

| Study | Folds | Avg test return | Profitable test folds | Worst test DD | Test baskets |
|---|---|---|---|---|---|
| atr_grid, 1h, 2024-06 → 2026-10 (spacing 0.5/1.0 ATR × max pos 3/5) | 4 | **−6.7%** | **0 / 4** | −19.0% | 599 |
| baseline, 1h, same period | 4 | +0.9% | 4 / 4 | −1.0% | 510 |
| atr_grid, 15m (same space) | 3 | +1.4% | 2 / 3 | −3.2% | 107 |
| video_style, 15m (distance 2 / 4) | 3 | −1.4% | 1 / 3 | −6.5% | 147 |

**1h test folds** (strategy vs buy-and-hold):

| Test fold | atr_grid | baseline | Buy-and-hold |
|---|---|---|---|
| 2025-06-30 → 2025-10-21 | −3.7% | +0.6% | +26.9% |
| 2025-10-21 → 2026-02-18 | −3.5% | +1.2% | +16.8% |
| 2026-02-18 → 2026-06-10 | −4.8% | +1.5% | −17.0% |
| 2026-06-10 → 2026-10-01 | −14.9% | +0.3% | +1.9% |

- The chosen parameters changed between folds: no stable best setting.
- **Parameter lab (15m, atr_grid; 6 candidates: spacing 0.5/1.0 × target $5/10/20):**
  - validation chose spacing 1.0 ATR with a $20 target;
  - on the untouched test period (2026-09-21 → 10-01) that made +2.1% on 24 baskets, with buy-and-hold −4.2%;
  - train/validation rank correlation was 0.83;
  - one 10-day period with 24 baskets proves nothing. It is reported as a single observation.

## 12. Failure scenarios

**Critical failure scenario** (`backtest/stress_test.py::critical_failure`, synthetic). The setup:
- the strategy is run on an uptrend until it holds a basket;
- from that bar, price falls 6.3% over 80 bars without a meaningful bounce;
- the full bar-by-bar path is in the report and the Stress page, including floating P&L, exposure, margin,
  positions, break-even distance, MAE and account drawdown.

| Variant (atr_grid unless noted) | Outcome | Realized | Worst floating | Max exposure | Max margin | Break-even distance | Account DD | Bars open |
|---|---|---|---|---|---|---|---|---|
| as configured | LOSS_LIMIT | −$204 | −$194 | $13.2k | 1.3% | 10.2 ATR | 2.1% | 19 |
| no close at loss limit | still open at end | **−$828** | −$828 | $13.2k | 1.3% | **44.5 ATR** | 8.2% | 81 |
| LINEAR sizing | LOSS_LIMIT | −$197 | −$152 | $39.5k | 4.1% | 2.3 ATR | 5.2% | 7 |
| MULTIPLIER ×2 (HIGH RISK) | LOSS_LIMIT | −$205 | −$191 | **$81.7k** | 8.1% | 1.4 ATR | 2.0% | 6 |
| video_style, no close at limit | ACCOUNT_DRAWDOWN halt | **−$2,068** | −$2,013 | $39.6k | 4.6% | 39.3 ATR | **20.2%** | 68 |

- Larger sizing reaches the money loss limit sooner, in fewer bars, so its realized loss is no bigger. Its
  exposure, margin and drawdown along the way are 3–6× higher.
- Without a hard basket limit, a grid's loss grows with the trend. Here it was stopped only by the account halt.

**Other failure modes covered by tests:**
- a gap through the loss limit (realized loss is larger than the limit and shown as such);
- stale data;
- provider errors (logged and throttled, never fatal);
- the account halt;
- emergency stop with pending orders.

## 13. Known limitations

- **Data.**
  - Gold is the Yahoo GC=F future, a proxy for spot XAUUSD (contract rolls, different hours).
  - Yahoo: 15m covers about 2 months; 5m about 5 weeks; 1m only a few days (plus the daily archive).
  - Dukascopy (§9.6): 2.7 years of real 1m bid/ask, spot XAUUSD. It is one bank feed: its spread (0.54 median)
    is likely tighter than a retail broker's; an MT5 export (`import-csv --source mt5`) shows a given broker's.
  - Backtests still use **one constant spread** per run (0.30 default, `--spread` / `execution.spread_override`
    to change it). Real spreads widen at session opens, rollover and news (p99 1.36).
  - The OANDA provider is implemented and tested against a fake client, but **was not run against a real
    account** (the token available was invalid, and OANDA is not offered in the requester's country).
- **Intrabar path.** The order of highs and lows is unknown, and grid results depend on it heavily (§9.2–9.3).
  Real 1m candles narrow this a lot (§9.6), but the ordering still moves the ATR and fixed grids on the 1m
  path at 0.30 spread; tick data, or a check of what else the ordering setting affects, would settle it.
- **Execution.** No partial fills, requotes, stop-outs, weekend swap or financing. A gap is filled at the next
  price with normal spread; real spreads widen at gaps and news.
- **Latency model** (backtest) is a statistical approximation (§9.4).
- **Sample size.** The 15m windows give 7–11-day walk-forward folds. The 1h run is longer, but the presets were
  designed for 15m.
- **Paper persistence.** A restart begins a new paper account. Earlier sessions stay in SQLite but are not resumed.
- **ML.** The only model is the research setup filter (§16.3); the trading engine has no ML component.
  scikit-learn is a dependency for that study only.
- **Scalping study.** One instrument, one data feed, a constant spread, fills at the stop level plus fixed
  slippage; the stop is assumed whenever stop and target share a 1m candle. Real scalping fills are worse in
  fast markets.
- **"VIDEO_STYLE_MODE"** is an approximation from a description, not the video's code.

## 14. Setup instructions

See `README.md` for full details. In short:

```bash
cd SPARKZ-TRADER-V2
cp .env.example .env                       # never commit .env; real env variables take precedence
cd backend && pip install -r requirements.txt
python -m pytest                           # 115 tests
python -m app.cli download --timeframe 15m # also 5m, 1m, 1h
python -m app.cli backtest --preset atr_grid
python -m app.research.studies             # regenerates reports/studies/*.json (~6 min)
python -m app.cli download --source dukascopy --start 2024-01-01   # 2.7 years of 1m + 15m (rate-limited: hours)
python -m app.research.fine_path_study --source dukascopy --path 1m [--spread 0.54]   # §9.6 (~75 min)
python -m app.research.scalp_study --source dukascopy --split 2025-01-01               # §16.2 (~3 min)
python -m app.research.scalp_study --tfs 15m,1h --min-trades 50                        # §16.4 (~2 min)
python -m app.research.setup_model --tf 1m --swing-n 3 --variant choch --rr 2.0         # §16.3 (~2 min)
uvicorn app.main:app --port 8000           # API + paper loop (MOCK data by default)
cd ../frontend && npm install && npm run build   # served by the API at http://localhost:8000
#   or: npm run dev  → http://localhost:5173
```

**Broker market data:** set `MARKET_DATA_PROVIDER=BROKER`, `OANDA_API_TOKEN`, `OANDA_ACCOUNT_ID` and
`OANDA_ENVIRONMENT=practice` in the environment. Read-only either way.

## 15. Test results

`python -m pytest` in `backend/`: **115 passed** (about 55 s).

| File | Tests | Covers |
|---|---|---|
| test_basket_cycle.py | 16 | fill costs, ATR/fixed grid spacing, several adds in one move, max positions, LINEAR lots, target close and reset, loss limit (continuous and gap), no reopen after a win, longer cooldown after a loss, no-signal, volatility filter, signal-confirmed stop, pyramid, basket-drawdown stop, recovery analysis is informational |
| test_safety_and_risk.py | 21 | live trading rejected, live adapter refuses, MULTIPLIER gated and flagged, hard position ceiling, mandatory loss limit, strategy never imports broker/executor, broker has no order methods, exposure, margin, daily loss, emergency stop (positions kept, orders cancelled, resume), manual close, account halt until resume, halt during emergency stop, stale data, PAPER ACCOUNT label, env mapping, `.env` loader, secret redaction in logs, time helpers |
| test_execution.py | 6 | spread multiplier and override, slippage, commission, round-trip cost, delay fills at the later price, latency gives no systematic gain |
| test_backtest.py | 9 | no look-ahead in features, provider refuses future bars, accounting consistency, no trades in warm-up, no overlapping baskets, report contents, intrabar path order, intrabar sensitivity, determinism |
| test_market_data.py | 10 | mock candles on timeframe boundaries, Yahoo drops the forming candle, OANDA quotes and complete-only candles, token never in errors or repr, credentials from env, OHLC validation, regimes, entry rules, paper state = backtest state, warm-up never trades |
| test_paper.py | 3 | paper loop trades and persists to SQLite, stale data blocks and recovers, provider errors are throttled and never fatal |
| test_stress_walkforward.py | 7 | critical failure shows the loss, execution stress costs more, parameter-lab cap, chronological folds, lab split, windows never trade outside their dates, finer-candle intrabar path |
| test_oanda_history.py | 4 | OANDA history paging without gaps or duplicates, end date, separate store per source, start required |
| test_archive.py | 4 | daily write-once archive of 1m/5m candles |
| test_mt5_import.py | 3 | MT5 export into its own store, server time → UTC, spread in price units, point size, missing-store hint |
| test_dukascopy.py | 10 | bi5 decoding, mid + spread, flats dropped, 0-based month in URL, HTTP errors reported, 429 retried and day files cached, mis-scaled prices rejected, 1m + 15m stores, website CSV exports (GMT and local time), 1-minute check |
| test_structure_scalp.py | 12 | pivots, swings known only after confirmation, BOS/CHoCH, no look-ahead under truncation, sweeps, Asia range known after 07:00, 15m bias from closed candles only, trade costs exact, stop assumed when stop and target share a candle, short with a gap through the stop, too-small risk skipped, session filter |
| test_setup_model.py | 3 | model features unchanged when later candles are removed (1m and 5m setups), walk-forward trains only on trades exited before the test month |
| test_api.py | 7 | dashboard panels, read endpoints, emergency stop / resume, restart validation, backtest job, lab guard, WebSocket push |

The frontend type-checks and builds (`tsc -b && vite build`). It was checked in headless Chromium:
- the live page with an open basket;
- a backtest run;
- the phone layout;
- STOP ROBOT → STOPPED → RESUME.

## 16. Market structure, a scalping setup and a setup-filter model

*Research code in `app/research/`; results in `reports/studies/scalp_structure_dukascopy.json` and
`setup_model_dukascopy_{1m,5m}.json`. Data: Dukascopy XAUUSD 1m (§9.6). Spread 0.54, slippage 0.05 per fill,
$100 risked per trade.*

### 16.1 Market structure (`structure.py`)

- **Swing high / low:** a pivot that is the extreme of `n` candles on each side. It is used only from the
  candle that confirms it (`n` candles later), never earlier.
- **Trend, BOS, CHoCH:** the trend changes only on a candle CLOSE beyond the last confirmed swing. A close beyond
  it in the trend's direction is a break of structure (BOS); the first close against the trend is a change of
  character (CHoCH) and flips the trend.
- **Sessions and liquidity:** Asia 00–07, London 07–12, New York 12–21 UTC; the day's Asia range is known from
  07:00. A liquidity sweep is a wick through the last swing or the Asia high/low with the close back inside.
- Tests: truncating the series leaves every earlier row unchanged; swings appear only after confirmation;
  BOS/CHoCH on a hand-built series.

### 16.2 The scalping setup (`scalp.py`)

Long (short mirrored): last closed 15m candle bullish; a CHoCH up on the 1m or 5m setup chart (a pullback
turning back up), optionally after a liquidity sweep of a low; signal between 07:00 and 20:00 UTC. Entry at the
next 1m open at the ask; stop below the lowest low of the last 30 setup candles (minus 0.20); target at
1, 1.5 or 2 × risk; time stop after 120 minutes; one trade at a time. Exits are checked on every 1m candle at
the bid; when the stop and target share a candle the stop is assumed.

**Study (`scalp_study.py`):** 36 combinations (setup chart 1m/5m × swing size 2/3/5 × with/without sweep ×
target 1/1.5/2R), chosen on 2024 and judged on 2025-01 → 2026-10.

| Setup chart | Trades (in / out of sample) | Net R per trade, in-sample | Net R per trade, out-of-sample | Gross R (before costs), OOS | Cost per trade | Average stop |
|---|---|---|---|---|---|---|
| 1m | 1,361–2,832 / 2,208–5,002 | −0.205 to −0.241 | −0.101 to −0.150 | −0.020 to +0.016 | 0.11–0.24R | $3.4–7.2 |
| 5m | 266–607 / 238–693 | −0.147 to −0.192 | −0.020 to −0.107 | −0.029 to +0.054 | 0.07–0.12R | $6.4–10.2 |

- **All 36 combinations lose** in both periods (out-of-sample −$0.9k to −$73k at $100 per trade).
- The in-sample choice (5m chart, swing size 2, CHoCH, 2R) made −0.064R per trade out of sample over 690 trades
  (−$4,431, win rate 40.7%, profit factor 0.86); 2025 −0.101R, 2026 +0.045R.
- **The signals carry about no edge before costs**, and the costs are a large share of a scalp's risk: on 1m
  charts 11–24% of the stop on every trade. Larger setups (5m) lose less because their stops are larger.

### 16.3 A setup-filter model (`setup_model.py`)

- **Features** (21, known when the setup appears): direction, hour, weekday, session; stop size against ATR and
  against the spread; size of the structure break; body of the signal candle; pullback depth; recent sweep;
  distance to the Asia high/low; 15- and 60-minute momentum; RSI; age and slope of the 15m trend; distance to
  the 15m swing; the day's range so far.
- **Label:** each setup's net R, simulated on its own (overlapping trades allowed), after spread and slippage.
- **Model:** `HistGradientBoostingRegressor` (depth 3, learning rate 0.03, 200 iterations, at least 200 trades
  per leaf), deliberately small for a noisy target.
- **Walk-forward:** from 2025-01, each month is predicted by a model trained on all earlier trades whose exit
  happened before the month began (a purge; tested). A setup is traded when its predicted R is above 0; the
  chosen setups are then traded one at a time, like the unfiltered setup, over the same months.

| Setup | Labelled trades | Unfiltered (OOS) | Filtered, predicted R > 0 | > 0.05 | > 0.10 |
|---|---|---|---|---|---|
| 1m, swing 3, CHoCH, 2R | 8,802 | 3,500 trades, −0.109R, −$38,205 | 566, −0.049R, −$2,790 | 289, −0.088R | 131, −0.022R |
| 5m, swing 2, CHoCH, 2R | 1,404 | 690 trades, −0.064R, −$4,431 | 90, −0.109R, −$980 | 39, +0.008R | 16, +0.211R |

What it shows:
- **No filtered version is reliably profitable.** The only positive figures come from 16–39 trades.
- **The model does not rank setups by outcome.** Mean out-of-sample R by prediction quintile (lowest to highest):
  1m −0.177 / −0.079 / −0.165 / −0.120 / −0.074; 5m −0.017 / −0.045 / −0.008 / −0.125 / −0.118 (backwards).
  The 1m rank correlation (0.20) is misleading: a losing trade's R is −1 minus its cost share, which the model
  can predict from the stop size without predicting direction.
- **A trivial rule matches it.** Taking the same number of 1m setups with the largest stops (in spreads) gave
  +0.029R against the model's −0.049R. That rule picks its cut-off from the whole test period, so it is not a
  tradable result, but it shows the model's gain is mostly cost avoidance. Both lose in 2025.

### 16.4 The same setup on 15m and 1h

`python -m app.research.scalp_study --tfs 15m,1h --min-trades 50` (`scalp_structure_dukascopy_15m-1h.json`).
Each setup timeframe gets its own settings: 15m setups use a 1h bias, a 20-candle stop window, an 8-hour
maximum hold and stops up to $40; 1h setups use a 4h bias, a 12-candle window, a 2-day hold and stops up to
$80. Targets 1.5, 2 or 3R; same costs; chosen on 2024, judged on 2025-01 → 2026-10.

| Setup chart | Trades (in / out of sample) | Net R per trade, in-sample | Net R per trade, out-of-sample | OOS combinations > 0 | Cost per trade |
|---|---|---|---|---|---|
| 15m | 102–240 / 126–351 | −0.110 to −0.287 (all 18 negative) | −0.047 to +0.065 | 8 of 18 | about 0.04–0.07R |
| 1h | 28–66 / 22–87 | −0.156 to +0.064 | −0.130 to +0.075 | 9 of 18 | about 0.02R |

- **Costs stop being the problem:** about 0.02R per trade on 1h setups (average stop $37), against 0.11–0.24R
  on 1m scalps.
- **But there is no edge to keep.** Before costs, the setups are still around zero. Every 15m combination
  lost in 2024; the out-of-sample figures scatter around zero, and settings that won in-sample lost
  out-of-sample (1h, swing 3, CHoCH, 3R: +0.064R → −0.045R).
- **Nothing is statistically distinguishable from chance.** The in-sample choice (1h, swing 2, sweep + CHoCH,
  3R) made +0.075R per trade out of sample (70 trades, +$526, profit factor 1.13), with a standard error of
  0.178R (t = 0.42). It lost in 2025 (−0.034R) and won in 2026 (+0.191R); its longs lost and its shorts won,
  in a market that rose 106%. The best 15m figure (+0.065R, 126 trades) has t = 0.64. A t-statistic near 2
  would be needed before calling any of these an edge.
- **Too little data at these timeframes.** 2.7 years give only 22–87 one-hour trades out of sample. Judging
  them would need more history (Dukascopy's gold feed goes back many years; a longer download is rate-limited
  and would take most of a day).

**Conclusion:** on 2.7 years of real 1m gold data at the measured spread, the structure setups have no edge
that survives costs: scalps (1m/5m) lose clearly, with or without a learned filter, and the 15m/1h versions are
indistinguishable from zero. Larger timeframes remove the cost problem but leave too few trades to show an
edge in this period.

## 17. The market assistant on real history

`python -m app.assistant.study --source dukascopy --spread 0.54` replays the assistant (nine detectors, six
timeframes, live settings: min confidence 55 %, execution timeframe 15m) over Dukascopy XAUUSD 1m candles from
2 Feb to 9 Sep 2025 (215 trading days, 244,695 candles; the first 30 days warm up the indicators). Every timeframe
sees only candles closed at the decision time. A decision every hour (3,576 decisions, 1,960 BUY/SELL calls);
calls are traded one at a time at the next 1m open with the assistant's stop, a 2R target and an 8 hour time stop,
at bid/ask with a 0.54 spread. Nothing was tuned on this data. Results: `reports/studies/assistant_dukascopy.json`.

| | trades | win % | net R / trade | gross R / trade | net USD (0.01-lot basis) |
|---|---|---|---|---|---|
| all | 569 | 39.4 | −0.067 | +0.027 | −3,804 |
| confidence 55–65 % | 155 | 32.9 | −0.198 | −0.084 | −3,063 |
| confidence 65–75 % | 153 | 41.8 | −0.047 | +0.055 | −720 |
| confidence 75–85 % | 105 | 46.7 | +0.064 | +0.151 | +671 |
| confidence 85 %+ | 156 | 38.5 | −0.044 | +0.025 | −693 |
| trend following | 237 | 47.7 | +0.014 | +0.048 | +340 |
| support/resistance | 268 | 32.8 | −0.130 | +0.011 | −3,495 |
| liquidity sweep | 45 | 33.3 | −0.191 | −0.083 | −860 |

t-statistic of the net mean −1.41 (standard error 0.048 R); profit factor 0.87; every quarter negative net
(Q1 −0.030, Q2 −0.088, Q3 −0.073 R). New York session +0.039 R, London −0.168 R. Other strategies gave fewer than
10 trades each.

Reading: before costs the calls are a coin toss (+0.027 R, well inside noise); the spread (0.093 R per trade on an
average 16.7 USD stop) turns that into a loss. Confidence does not rank the calls monotonically (85 %+ is worse
than 75–85 %), so the 75–85 % band and the New York result are most likely noise after this many cuts and should not
be used as filters without fresh data. Like the earlier studies, this finds no edge: the assistant is a structured
description of the market, not a forecast, and it should stay in paper trading. Limits: 8 months of one market regime
(a strong 2025 gold uptrend, which explains the long bias, 392 of 569 trades), one exit rule.

## 18. A pre-registered search for a strategy that survives the spread

`python -m app.research.edge_search` (`app/research/edge_search.py`) runs a fixed list of 17 strategies plus
buy-and-hold on Dukascopy XAUUSD 1h candles from Jan 2008 to Oct 2026 (113,437 candles, downloaded from the
monthly hourly files with `dukascopy.download_1h`). The protocol was written before any result was seen:

- periods: development 2008–2018 (every strategy), validation 2019–2022 (only development passes), holdout
  2023–2026 (only validation passes, looked at once);
- pass rule: net Sharpe ≥ 0.5, alpha t-stat ≥ 2 (alpha = return not explained by holding gold, from a
  regression of daily returns on gold's), and ≥ 30 trades;
- costs: half the 0.54 spread plus 0.10 slippage per unit at every change of position;
- families: Donchian channel breakouts (20/55/100 days, plus a long-only 55), EMA crosses (10/50, 20/100,
  50/200), time-series momentum (21/63/126/252 days), RSI-2 daily mean reversion, walk-forward
  hour-of-day seasonality (t ≥ 2 and t ≥ 3), and session breakouts (London, New York, Asia range).

**Result: no strategy passed development, so none reached validation or the holdout.** Best development
Sharpe after costs: EMA 50/200 at 0.20 (alpha t 0.78, 10 trades); buy-and-hold was 0.27.

Over the whole 2008–2026 period (reference only, not a test), in USD at 0.01 lot:

| | net | gross | Sharpe | alpha t | positive years |
|---|---|---|---|---|---|
| buy and hold | +3,042 | +3,042 | 0.48 | — | 13/19 |
| EMA 20/100 | +2,643 | +2,688 | 0.26 | 0.79 | 11/19 |
| momentum 126 days | +2,598 | +2,709 | 0.30 | 1.03 | 10/19 |
| Donchian 55 long-only | +2,465 | +2,488 | 0.39 | 0.50 | 12/19 |
| hour-of-day seasonality (t ≥ 2) | −11,130 | +2,824 | −5.9 | −29.3 | 1/19 |
| London breakout | −2,959 | +573 | −0.79 | −3.7 | 4/19 |
| Asia range → London breakout | −1,359 | +1,771 | −0.66 | −3.1 | 3/19 |

Reading:

- The slow trend and momentum strategies make money over 2008–2026, but less than holding gold. Their alpha is
  indistinguishable from zero: they earn by being long gold during a long bull market, not by timing it.
- The intraday patterns (hour of day, session breakouts) are real before costs. Seasonality earns +2,824 gross
  over about 10,000 trades, roughly 0.28 per trade. But a round trip costs about 0.74 at a 0.54 spread, so the
  spread turns them into large losses. They would need a total cost below about 0.25 per round trip, which is
  not realistic for retail gold.
- Together with sections 9–17: in every test of this project, the gold strategies that trade often lose to the
  spread, and the ones that trade rarely do not beat holding gold. Nothing found here is a tradable edge.
  Results: `reports/studies/edge_search.json`.

## 19. The same search on EURUSD, GBPUSD and USDJPY

`python -m app.research.edge_search --symbol EURUSD` (and `GBPUSD`) runs the same 17 strategies, periods and pass
rule as section 18 on Dukascopy 1h candles from January 2008 to October 2026. Costs are typical retail figures:
EURUSD spread 1.2 pips with 0.2 slippage, GBPUSD 1.5 pips with 0.3. Results are in
`reports/studies/edge_search_eurusd.json` and `edge_search_gbpusd.json`. USDJPY (spread 1.5 pips, slippage 0.3) is
in `edge_search_usdjpy.json`.

**No strategy passed in any of the three markets.**

- GBPUSD RSI-2 mean reversion was the only one in either market to pass development: Sharpe 0.61, alpha t 2.01,
  150 trades, +541 USD at 0.01 lot. It then failed validation (2019–2022): Sharpe −0.37, −96 USD. With 17
  strategies tried, one pass at t ≈ 2 is what chance alone predicts, and this is the case the three-period
  protocol is designed to catch.
- Best full-period results (reference only, not a test): EURUSD 126-day momentum +546 USD over 19 years
  (alpha t 0.88; holding EURUSD lost 342); GBPUSD EMA 20/100 +413 USD (alpha t 0.54; holding GBPUSD lost 646).
  These are small amounts, indistinguishable from chance.
- The intraday patterns repeat the gold picture: positive before costs and large losses after them. EURUSD
  hour-of-day seasonality made +1,389 gross and lost 2,794 net; its break-even spread is about 0.13 pips.
- USDJPY: no strategy reached the development bar; the best was 63-day momentum (dev Sharpe 0.28, alpha t 1.05).
  Full period (reference only): 63-day momentum +629 USD at 0.01 lot over 19 years (alpha t 1.53), while simply
  holding USDJPY made +440. Hour-of-day seasonality made +383 gross and lost 2,257 net.

Across gold, EURUSD, GBPUSD and USDJPY: nothing in this search is a tradable edge for a retail account.

## 20. Lot-escalation robots: the "trend pyramid" from a social-media video, and "flip and increase"

`python -m app.research.lot_escalation` (`app/research/lot_escalation.py`) simulates both robots on Dukascopy
XAUUSD 1m candles from 1 January to 9 September 2025, on a real account model:

- costs: the broker's measured 0.24 spread plus 0.05 slippage per fill;
- account: 1:2000 leverage, a new trade is refused when free margin would go negative, and the broker stops the
  account out when equity reaches 0 (negative balance protection);
- trend filter: a cycle starts on a 15-minute boundary in the direction of the 4h EMA20/50 and the 1h close
  against its EMA50, using closed candles only;
- within each 1-minute candle the adverse extreme is processed first;
- two tests per robot and starting balance: one run over the whole period, and a fresh account started every
  7 days and run for 30 days (32 starts).

The video (TikTok, "$5 too 24$ Millions") shows a gold buy of 0.02 lot, then 0.35 at +5.3, then 0.55 at +14.8,
with a target about +40, on an Exness XAUUSDm account.

| robot | lots | result over 8 months | fresh 30-day accounts blown |
|---|---|---|---|
| video pyramid (0.02 per $5, then ×17.5, ×27.5; no stop) | as in the video | blown in the first cycle at $5, $100, $1k, $10k | 100 % |
| video pyramid with a $5 stop that trails | as in the video | blown in the first cycle | 100 % |
| pyramid, equal adds every $5, $10 stop that trails | 0.01 per $100 | $1k blown on 9 Apr; $10k blown on 1 May | 22 % ($1k), median −77 % |
| same pyramid, small lots | 0.01 per $1,000 | $1k → $1,195; $10k → $9,200; 19 % of cycles win | 0 %; median +0.9 % ($1k) / −2.8 % ($10k); worst −34 % |
| flip ×2 every $3, $1 target, up to 8 or 12 flips | 0.01 per $100 | 94–96 % of cycles win; every account blown within days | 100 % |
| flip ×1.5 every $5, $2 target, up to 6 flips | 0.01 per $100 | $100 blown on 9 Feb; $1k blown on 8 Jan | 84–100 % |
| flip ×2 every $3, small lots | 0.01 per $1,000 | 98 % of cycles win; $1k and $10k blown in January | 100 % |
| flip ×2 every $10, $3 target, up to 6 flips, small lots | 0.01 per $1,000 | 98 % of cycles win; blown on 10 January | 41–47 %; the others median +19 % |

Reading:

- At the video's sizing, gold's ordinary $2–5 pullbacks wipe the account on the first trade. The clip shows a move
  that happened to go the right way.
- With small lots, the pyramid is ordinary trend following. It stays alive but makes about nothing (+19 % at
  $1k, −8 % at $10k over a strong gold bull market), and a month can still lose a third of the account.
- The flip robots win 94–98 % of their cycles and are still wiped out. One choppy stretch takes 6–8 flips, the
  lots grow to 64–128 times the start, and that single cycle loses more than all the small wins made. This is
  how they look perfect on video for days or weeks.
- Neither robot is fit for a real account. The simulator is research only; it is not connected to the robot or
  the MT5 bridge. Results: `reports/studies/lot_escalation.json`.

### 20.1 Compounding scalps toward a target (the user's reading of the video)

A closer look at the video, at 2 frames a second:

- The first clip grows $1.01 to about $9,178 with 7 identical positions open at a time. Each takes about $0.5–1.4
  per 0.01 lot. They are sells and buys in turn, all within 4374–4383, and the lots per position rise with the
  balance (0.01 → 0.03 → 0.09 → 0.50). The margin level reads 116 % at $3,754, about $2 from a stop-out.
- The second clip is the "$5 to $24 Millions" one. Its final screens show balance $5.00 with equity
  $24,059,466, dozens of 2-lot buys from about 4326, and a margin of $8.2 million. A later screen shows a
  $24,839,750 balance under a $39,934.41 title. Those positions imply roughly 9,000+ lots opened from $5,
  beyond brokers' per-order and per-account limits.

The user described the method as: read the trend and a target, set a stop, keep scalping small profits in that
direction, reopen at once, and raise the lots as the balance grows, until the target or the stop. Simulated
with `Compound`: 7 slots, a $25 target, a $10 stop and a $1 scalp, with the same trend filter, costs and
account model as above. Sizing is 2 % or 10 % of the balance at the stop, or the video's "half the available
margin". The control holds the same positions to the target or the stop, with no scalping.

| robot | $1,000 | $10,000 | target reached first | needed to break even |
|---|---|---|---|---|
| compounding scalps, 2 % risk | blown 11 Mar | blown 18 Jul | 33 % / 28 % | 29.5 % |
| compounding scalps, 10 % risk | blown 11 Mar | blown 1 May | 33 % | 29.5 % |
| compounding scalps, video margin | blown on the first campaign | blown on the first campaign | — | — |
| hold to target (control), 2 % risk | blown 23 Jun | $10,000 → $8,759 | 28 % / 30 % | 29.5 % |

Reading:

- Everything rests on the first step, knowing where price is going. The trend read reaches a $25 target before
  a $10 stop 28–33 % of the time, about the 29.5 % a coin toss needs at this target and stop.
- Scalping on the way does not help. The $10,000 account made about 24,000 scalps, and each reopening pays
  the spread again (0.34 per round trip against a $1 scalp). That turned a small loss (the control, −12 %)
  into a wiped-out account.
- With small accounts, 0.01 lot × 7 positions is already more than 2 % risk, so the sizing cannot shrink as
  losses come. This is why $1,000 accounts are blown even at "2 %".
- At the video's margin use (margin level near 200 %), one ordinary pullback of a few dollars stops the
  account out, as in sections 20's other video variants.

## 21. The market assistant on slower timeframes, 2008–2026

`python -m app.assistant.study --base-tf 1h --execution-tf 4h|1d` replays the unchanged assistant over Dukascopy
1h candles from 2008 to 2026, with candles 1h, 4h and 1d built from them and the first year used as warm-up.
Setup:

- the broker's measured 0.24 spread plus 0.05 slippage;
- the assistant's own stop and a 2R target, with a time stop of 5 days (4h) or 20 days (daily);
- exits checked on 1h candles, the stop first when a candle touches both;
- swap is not charged.

Nothing was tuned: the assistant, its 55 % confidence threshold and the exits are those of sections 16–17.
Results: `reports/studies/assistant_dukascopy_4h.json` and `assistant_dukascopy_1d.json`.

| execution timeframe | trades | win % | net R / trade | gross R / trade | t | years positive | longs / shorts (R) |
|---|---|---|---|---|---|---|---|
| 15m (section 17, 2025, 0.24 spread) | 569 | 40.8 | −0.037 | +0.015 | −0.76 | — | — |
| 4h | 2,663 | 38.4 | +0.006 | +0.051 | 0.24 | 10/19 | +0.042 / −0.039 |
| 1d | 488 | 45.5 | **+0.130** | +0.144 | **2.38** | 14/19 | +0.203 / +0.045 |

Reading:

- Costs shrink with the timeframe: about 0.05 R per trade on 15m, 0.045 R on 4h, and 0.014 R on the daily
  chart (average risk 55 price units).
- 4h is break-even. Its longs make what its shorts lose, the pattern of riding gold's rise rather than timing
  it.
- The daily assistant is the first result in this project that is positive after costs with t above 2:
  - 14 of 19 years are positive, the profit factor is 1.28, and it made +6,359 USD with every trade risking
    100 USD (about +3,500 USD at a fixed 0.01 lot, where the typical stop of 55 USD of price move risks about 55 USD);
  - its shorts are slightly positive in a market that rose about 4×.
- It is not proven:
  - three timeframes were tried, so t = 2.38 is only just past a multiple-testing bar of about 2.4;
  - most of the profit is on the long side of a long bull market;
  - the confidence bands are not ordered (55–65 % did best);
  - there is no untouched holdout, because the decision to study slower timeframes came after the 15m and 4h
    results.

The honest next step is a forward test: `config/presets/assistant_daily.yaml` runs the assistant on the daily
chart on the MT5 demo, reading 1h, 4h and 1d candles as in this study. It sets a 60 USD loss limit at 0.01 lot,
near the study's typical stop, and a 2× ATR target. At about 27 trades a year, it needs a year or more of
forward trades before the result means anything.

## 22. Following the highest-ranked strategy instead of the vote

The assistant ranks its nine strategies by **fit %** (how well current conditions suit each one). Decision rule
`TOP_STRATEGY` (`ASSISTANT_DECISION=TOP_STRATEGY`, `app/assistant/engine.py`) trades the setup of the
highest-ranked strategy among the top N that has one near the execution timeframe, unless the higher timeframes
point the other way; the vote's confidence no longer decides. Same study as section 21 (daily chart, 1h/4h/1d
candles, 2008–2026, spread 0.24, the plan's stop, 2R target, 480 h time stop, plans risking up to 1000 USD of price
move as in section 21):

| rule | trades | win % | net R per trade | t | net USD (risking 100 USD a trade) | worst drawdown | positive years |
|---|---|---|---|---|---|---|---|
| VOTE (section 21, the default) | 488 | 45.5 | +0.130 | 2.38 | +6,359 | −8.4 % | 14 / 19 |
| TOP_STRATEGY, top 1 | 195 | 44.6 | +0.143 | 1.79 | +2,795 | −6.5 % | 13 / 18 |
| TOP_STRATEGY, top 3 | 435 | 43.7 | +0.058 | 1.08 | +2,538 | −12.7 % | 12 / 18 |

Results: `reports/studies/assistant_dukascopy_1d_top1.json` and `_top3.json`.

- Top 1 earns about the same per trade (+0.01 R more) but trades 40 % as often (about 11 a year), so it made
  less in total and its evidence is weaker (t 1.8, below the 2 usually asked for). Top 3 is worse than the vote
  on every line.
- The difference between top 1 and the vote is far smaller than the uncertainty of either.
- In both, the trades where the vote was unsure (55–65 % confidence) lost money (−0.16 R for top 1, −0.08 R for
  top 3; +0.27 R in the vote); following one strategy without the others' agreement adds weak trades.

Correction: the first version of this section compared the vote (plans risking up to 1000) with TOP_STRATEGY
runs that used the study script's default cap of 80, which dropped the trades with wider stops. The table above
uses the same cap for all three; the conclusion did not change.

The vote stays the default; `TOP_STRATEGY` is available for a side-by-side demo test and is not recommended
over the vote on this evidence.

## 23. The daily assistant on EURUSD, GBPUSD and USDJPY

The same study as section 21 (daily robot, 1h/4h/1d candles built from Dukascopy hourly candles, 2008–2026, the
plan's stop, 2R target, 20-day time stop, nothing tuned), with typical retail costs: EURUSD spread 1.2 pips plus
0.2 slippage, GBPUSD 1.5 + 0.3, USDJPY 1.5 + 0.3. Results: `reports/studies/assistant_eurusd_1d.json`,
`assistant_gbpusd_1d.json`, `assistant_usdjpy_1d.json`.

| market | trades | win % | net R per trade | gross R | t | worst drawdown (R x 100 USD) | positive years |
|---|---|---|---|---|---|---|---|
| gold (section 21) | 488 | 45.5 | +0.130 | +0.144 | 2.38 | −8.4 % | 14 / 19 |
| EURUSD | 521 | 40.9 | +0.053 | +0.069 | 0.98 | −17.3 % | 13 / 18 |
| GBPUSD | 534 | 38.6 | −0.061 | −0.046 | −1.22 | −44.1 % | 6 / 18 |
| USDJPY | 527 | 41.2 | +0.006 | +0.028 | 0.11 | −32.3 % | 7 / 18 |

None of the three currency pairs shows an edge: every t is far below 2, and GBPUSD loses even before costs. The
gold result does not carry over to currencies. (A first run of this study charged gold's 0.05 slippage, 500
pips on EURUSD, and is not reported; the study now takes the slippage per market.)

This is why trades on other markets are not automatic: `app/approvals` (the Trade approvals page) only
PROPOSES them, and each one needs your approval. Crypto, indices, stocks and commodities other than gold are
untested.


## 24. The daily assistant on crypto, oil, yen crosses and US indices

The study of sections 21 and 23 (daily robot, 1h/4h/1d candles from Dukascopy hourly candles, the plan's stop, 2R
target, 20-day time stop, nothing tuned) on seven more markets. Prices were checked against Yahoo for the scale of
each feed (`app/market/dukascopy.py`). Costs: EURJPY spread 1.8 pips + 0.3 slippage, GBPJPY 2.5 + 0.4; for markets
whose price moved a lot the costs are a share of the price (`ScalpParams.spread_pct`): Bitcoin 0.03 % + 0.01 %,
Ethereum 0.05 % + 0.01 %, S&P 500 and Nasdaq 0.01 % + 0.005 %. Dukascopy's own crypto spreads are wider (median
about 0.2 % for Bitcoin and 0.27 % for Ethereum), so both were run again at 0.2 % / 0.3 %. Results:
`reports/studies/assistant_<market>_1d.json` (`_highcost` for the second runs).

| market | from | trades | win % | net R | gross R | t | worst drawdown | positive years | long / short R |
|---|---|---|---|---|---|---|---|---|---|
| Gold (section 21) | 2008– | 488 | 45.5 | +0.130 | +0.144 | 2.38 | -8.4 % | 14 / 18 | +0.203 / +0.045 |
| Bitcoin | 2018– | 232 | 48.3 | +0.254 | +0.262 | 3.07 | -7.9 % | 8 / 9 | +0.354 / +0.142 |
| Bitcoin, high costs (0.2 % spread) | 2018– | 232 | 45.7 | +0.163 | +0.204 | 2.02 | -8.3 % | 7 / 9 | +0.256 / +0.052 |
| Ethereum | 2018– | 206 | 50.0 | +0.264 | +0.273 | 3.11 | -4.0 % | 7 / 8 | +0.379 / +0.128 |
| Ethereum, high costs (0.3 % spread) | 2018– | 209 | 48.3 | +0.221 | +0.267 | 2.63 | -4.9 % | 7 / 8 | +0.341 / +0.083 |
| EUR/USD (section 23) | 2008– | 521 | 40.9 | +0.053 | +0.069 | 0.98 | -17.3 % | 13 / 18 | +0.005 / +0.095 |
| GBP/USD (section 23) | 2008– | 534 | 38.6 | -0.061 | -0.046 | -1.22 | -44.1 % | 6 / 18 | -0.054 / -0.068 |
| USD/JPY (section 23) | 2008– | 527 | 41.2 | +0.006 | +0.028 | 0.11 | -32.3 % | 7 / 18 | +0.058 / -0.050 |
| EUR/JPY | 2008– | 549 | 37.2 | -0.041 | -0.023 | -0.8 | -28.1 % | 8 / 18 | -0.045 / -0.038 |
| GBP/JPY | 2008– | 529 | 39.3 | -0.020 | -0.001 | -0.39 | -29.1 % | 10 / 18 | +0.029 / -0.074 |
| S&P 500 | 2013– | 365 | 41.1 | -0.047 | -0.035 | -0.78 | -24.8 % | 5 / 14 | +0.100 / -0.242 |
| Nasdaq 100 | 2013– | 328 | 45.7 | +0.037 | +0.045 | 0.47 | -20.4 % | 10 / 14 | +0.180 / -0.184 |

(Worst drawdown with every trade risking 100 USD on a 10,000 USD account; positive years counts years with 5+ trades.)

Reading:

- **Bitcoin and Ethereum are positive and clear the usual bar** (t 3.1 each), still positive with Dukascopy's wide
  spreads (t 2.0 and 2.6), positive in most years (2022 was the losing year for both), and the SHORT trades are
  positive too, so the result is not only the long rise of crypto. Most of it comes from support/resistance setups.
- They are **not two independent confirmations**: Bitcoin and Ethereum move together. And with twelve markets
  tested, one or two passing t = 2 by luck is expected; t ≈ 3 on both is less likely to be luck, not impossible.
- **EUR/JPY, GBP/JPY, the S&P 500 and the Nasdaq show no edge**, like the dollar pairs (section 23).
- **US oil (WTI)**, 2012–2026 at a 0.04 % spread + 0.01 % slippage: 410 trades, 42.0 % won, +0.026 R (gross
  +0.043 R), t 0.43, worst drawdown −25.9 %, 11 of 15 years positive: no edge (`assistant_lightcmdusd_1d.json`).

What this supports: crypto daily (Bitcoin, Ethereum) next to gold daily as the markets worth forward-testing; the
currency pairs and US indices not traded automatically. Forward-testing on demo is still the next step for all
of them: the history studies were chosen after gold's result, and live costs (crypto spreads, weekend gaps,
swap) can differ from these assumptions.

## 25. A break-even stop does not help

Same daily studies as sections 21 and 24 (gold, Bitcoin, Ethereum, same costs), with one change: once price has gone
X R in the trade's favour, the stop moves to the entry, used from the next hourly candle on
(`ScalpParams.breakeven_at_r`). A trade freed earlier lets the next signal in, so trade counts differ.

| market | no break-even | X = 0.5 | X = 1.0 | X = 1.5 |
|---|---|---|---|---|
| gold: trades, net R, t, total R | 488, +0.130, 2.38, 63 | 642, +0.061, 1.63, 39 | 524, +0.118, 2.38, 62 | 499, +0.133, 2.51, 66 |
| Bitcoin | 232, +0.254, 3.07, 59 | 293, +0.162, 2.71, 47 | 242, +0.179, 2.41, 43 | 236, +0.217, 2.71, 51 |
| Ethereum | 206, +0.264, 3.11, 54 | 284, +0.199, 3.31, 57 | 219, +0.241, 3.06, 53 | 211, +0.259, 3.11, 55 |

The result per trade falls in almost every case (trades that come back to the entry before reaching the target are
closed at zero instead of winning), the total changes by a few R either way with no direction common to the three
markets, and the worst drawdown is lower for Bitcoin at X = 0.5 but higher for gold and Ethereum. The robot keeps
its exits: the plan's stop loss and take profit (set in MT5) and the 20-day time limit. Results:
`reports/studies/assistant_<market>_1d_be05.json`, `_be10`, `_be15`.

## 26. Scalping with rising lots, and five other scalping ideas (gold 1m, Jan–Sep 2025)

### 26.1 The user's scalping robot (`app/research/scalp_ladder.py`)

**How a cycle works:**
- Analysis: the 1h/4h trend (§20's filter), checked every 5 minutes.
- Opening trade: stop loss $3 and take profit $6 from the first entry.
- Adds: a new trade of **double the lots** every $2 in favour, up to 3. The stop then moves to the previous entry.
- Exit: everything closes at the take profit, at the stop, or after 30 minutes.
- Lot after the cycle: **doubles after a winning cycle**, and returns to 0.01 after a loss.

**Conditions:** spread 0.24, slippage 0.05, leverage 1:2000, stop before target inside a candle. Results are the whole run plus fresh 30-day accounts started every 7 days. 2025 was a strong bull year, and the robot only traded with the trend, so these are friendly conditions.

| robot ($3 / $6) | $100 | $1,000 | $10,000 |
|---|---|---|---|
| doubling adds + doubling after wins (the request) | blown 3 Jan | blown 23 Jan; 91 % of 30-day accounts blown | $0 on 8 Sep |
| same, first lot capped at 0.08 | blown 3 Jan | blown 23 Jan | $512 |
| doubling after wins only | blown 3 Jan | blown 28 Jan | $4,167 (lot reached 10.24) |
| doubling adds only | blown 7 Jan | blown 14 Feb | $2,923 |
| fixed 0.01, no adds (control) | blown 17 Jan | blown 8 May | $7,645 |

- With a $5 stop and a $10 target the picture is the same. The request's robot on $10,000 ended at $1,452, and 72 % of $1,000 months were blown.
- The best single month was +302 % on $100, with 97 % of $100 months blown.
- The control loses about $0.32 per cycle at 0.01 lot, mostly spread and slippage.
- Doubling does not change the sign of the result. It makes the losses larger and arrive sooner.

### 26.2 Five other short scalps (`app/research/scalp_ideas.py`)

The rules and the pass rule were written before any result was seen:
- **Signals:** taken on 5m closes; the trade opens on the next 1m open.
- **Exits:** stop loss and take profit in multiples of the 5m ATR(14); 30 minutes at most.
- **Size:** fixed 0.01 lot, one trade at a time.
- **Pass rule:** average R > 0 with t ≥ 2, and positive in both Jan–May and Jun–Sep.

| idea | trades | avg R (0.24 spread) | t | avg R (0.40 spread) |
|---|---|---|---|---|
| trend + RSI pullback, TP 1.5 / 2 ATR | 467 / 457 | −0.08 / −0.07 | −1.4 / −1.1 | −0.15 / −0.14 |
| trend + 20-candle breakout | 1,459 / 1,319 | −0.12 / −0.11 | −3.9 / −3.1 | −0.19 / −0.18 |
| London / New York opening-range breakout | 334 / 334 | −0.04 / 0.00 | −0.6 / 0.0 | −0.10 / −0.06 |
| Asia-range breakout | 132 / 132 | −0.25 / −0.24 | −2.5 / −2.1 | −0.32 / −0.31 |
| Bollinger fade with no trend, TP 1 / 1.5 ATR | 1,342 / 1,300 | −0.21 / −0.22 | −8.1 / −7.2 | −0.28 / −0.29 |

**Result: none passed.** The best was the opening-range breakout at a 2 ATR target: exactly 0.00 R per trade at a 0.24 spread, and negative at 0.40. This matches §16 and §18: on gold, minutes-long trades do not earn back the spread.

### 26.3 What was built anyway

At the user's request, the scalping robot (`app/scalper/robot.py`) was built as described.
- It trades **DEMO accounts only**: the server refuses it on a real account, and so does the bridge, even with `--live`.
- It has its own magic number and `--max-scalp-lots` (default 1.28).
- It starts stopped, with Start/Stop on the dashboard and on Telegram.

### 26.4 Following the trend: the scalper's new analysis (`app/research/scalp_trend.py`)

On demo, the user saw the scalper keep selling while gold rose. On the 2025 data, the old rule (4h EMA20/50 plus the 1h close vs its EMA50) pointed **against the 15-minute market structure at 34.6 % of its entry checks**. A slow trend reading lags the market the user sees.

**The new analysis** (`app/scalper/signals.py`):
- The 1h EMAs and the 15m structure must agree on the trend.
- It waits while the 15m ADX is below 20.
- It enters only after a pullback to the 15m EMA20 zone, with the swing intact and a confirming 5m candle.
- Stop loss beyond the pullback (1.5–8 $), target at 2R.
- It closes when the 15m structure turns against the trade, after 30 minutes at most, and pauses 30 minutes after a loss.

| run (Jan–Sep 2025) | cycles | buys / sells | win % | result |
|---|---|---|---|---|
| fixed 0.01, no costs | 481 | 303 / 178 | 46.6 | −0.03 R per trade (t −0.7) |
| fixed 0.01, 0.24 spread + 0.05 slippage | 471 | 297 / 174 | 42.7 | −0.12 R per trade (t −2.9), −$208 |
| requested ladder, $1,000 | 332 | 212 / 120 | 17.8 | blown on 9 Jul |
| requested ladder, $10,000 | 472 | 297 / 175 | 20.8 | −$1,046 (old rule: $0 on 8 Sep) |

What changed and what didn't:
- **Fixed:** the robot now trades with the trend in every case, and waits in a range.
- **Not fixed:** the entries carry no edge even before costs, and the spread makes them losing.
- The ladder loses less than with the old rule, but still loses. The scalper stays demo only.

### 26.5 "Pressing" winners: close at a small profit, reopen at double the lots (`app/research/scalp_press.py`)

The user's strategy, as described:
- Analysis: the trend on several timeframes (§26.4: 1h + 15m agree, no consolidation, a confirmed pullback starts a run).
- First trade: 0.01 lot with a small take profit (TP) and a stop loss (SL).
- Pressing: after every profit, the next trade opens at once at **double the lots** (0.02, 0.04 …, capped at 1.28).
- End of a run: a stop loss, a change of character on the 1-minute structure, the 15m trend changing or consolidating, or 30 minutes.

**Conditions:** gold 1m, Jan–Sep 2025; spread 0.24 plus slippage 0.05 per fill; reopening at the take-profit price without delay (the most favourable assumption for this style). Seconds data is not stored, so the 1-minute structure is the fastest view in the test. The live robot also checks the last 30 seconds of prices.

| TP / SL ($) | trades won | fixed 0.01, $10,000 | pressing (doubling), $10,000 | pressing, $1,000 |
|---|---|---|---|---|
| 1 / 3 | 58.6 % | −$454 | −$4,520 | blown 13 Feb |
| 1.5 / 3 | 50.5 % | −$359 | −$1,462 | blown 8 Jun |
| 2 / 3 | 44.6 % | −$282 | −$442 | −$442 (median month −12 %) |
| 2 / 4 | 46.7 % | −$289 | −$720 | blown 25 Jul |
| 1 / 1.5 | 49.2 % | −$433 | −$2,035 | blown 21 May |

- **Why it loses.** With a 1 $ take profit and a 3 $ stop, a trade nets about +0.66 $ when it wins and −3.34 $ when it loses (costs of 0.34 per round trip). It needs to win **83.5 %** of trades just to break even, and it won 58.6 %. At 1.5 / 3 the break-even is 74 %, against 50.5 % won.
- **What doubling does.** A run ends with its largest trade at risk, so a single stop loss after a few profits costs more than all of them together. The best single months were +31 % to +37 %. The median month lost money in every version.
- **What was built.** The live scalper's default mode is now press (`SCALP_MODE=press`), **demo accounts only**, exactly as described. The earlier mode stays as `SCALP_MODE=ladder`.

- **Many markets (built on request):** the press scalper runs on gold and every market the bridge watches at the same time (`SCALP_MARKETS`, `SCALP_MAX_MARKETS`), with take profit and stop in units of each market's 5-minute ATR outside gold.
  - No minute-level history exists here for those markets, so they are untested at this speed.
  - The daily tests (§23–24) found no edge on EURUSD, GBPUSD or USDJPY.

## 27. The chart's price action map, tested out of sample (`app/research/pa_calibration.py`)

The map (`app/assistant/pa_map.py`) gave each of its two scenarios a percentage: how often, on the same chart, earlier structures with the same trend continued first. One forecast was replayed every 24 hours over the last 5 years of gold 1h, using only the 1,500 candles before that moment. What happened next was then recorded: a close beyond the continuation level first, or beyond the reversal level first.

| forecast "continues" | cases | forecast | what happened |
|---|---|---|---|
| up to 50 % | 398 | 44.2 % | 57.3 % continued |
| 50–55 % | 318 | 52.8 % | 60.7 % |
| 55–60 % | 370 | 57.6 % | 59.7 % |
| 60–65 % | 431 | 62.7 % | 63.6 % |
| over 65 % | 291 | 67.6 % | 66.3 % |

**Score** (Brier, lower is better): the map 0.2417; always forecasting the base rate (61.3 % continued) 0.2371; a coin flip 0.25.

- The percentages added **nothing beyond the base rate**, and the low ones were wrong more often than right.
- Even the base rate is not a trading edge: the two levels are at different distances, and costs come on top.
- **The map now shows no percentage per scenario.** It shows the base rate, labelled as a base rate and not a trade signal, and the two paths show the levels to watch.

## 28. The recommended setup as one account (`app/research/portfolio_daily.py`)

**Trades:** the daily gold robot (2008–2026, 488 trades), BTC daily (2018–2026, 232) and ETH daily (2018–2026, 206), from the history studies, after costs.

**Run as one account with the live rules:**
- risk from the equity at entry, in steps of 0.01 lot, skipped if 0.01 lot would lose more than the maximum;
- a 3 % total risk limit;
- gold's 24 h pause after 2 losses in a row.

**Drawdown note:** drawdown is measured on closed trades. Floating losses in between make it somewhat deeper.

| 2018–2026, all three | $1,000 | $5,000 | $10,000 | $50,000 |
|---|---|---|---|---|
| 0.5 % risk (max 1 %): yearly | 3.8 % | 8.5 % | 7.5 % | 8.3 % |
| max drawdown | 5.2 % | 5.0 % | 5.8 % | 5.5 % |
| worst month | −2.0 % | −2.6 % | −2.8 % | −2.9 % |
| profitable months | 63 % | 63 % | 61 % | 65 % |
| longest losing run (trades) | 10 | 9 | 12 | 12 |
| trades skipped: 0.01 lot too big | 376 | 100 | 35 | 0 |
| 1 % risk (max 2 %, total 4 %): yearly / max drawdown | — | 12.9 % / 11.0 % | 14.5 % / 10.1 % | — |

**Gold alone, 2008–2026, 0.5 % risk:** about 1.5–1.8 % a year with a 3 % drawdown. On $1,000, 455 of 488 trades are skipped because 0.01 lot is too big.

**Without gold's pause after 2 losses:** returns are about the same and the drawdown is a little deeper, so the pause stays on.

**Reading:**
- The combination is steadier than any one market: roughly 6 months in 10 profitable, and a worst month of about −3 % at 0.5 % risk.
- Most of the return comes from BTC and ETH.
- Small accounts skip many trades, because 0.01 lot is already more than 1 % risk on wide daily stops.

**Not included, so expect less live:**
- overnight swap, which can be large on crypto CFDs held up to 20 days;
- worse fills;
- the fact that 2018–2026 was a strong period for BTC and ETH.


## 29. Split exits ("position stacking") on the daily robots (`app/research/scale_out.py`)

**Question:** does closing a trade in parts (1/3 at 1R, 1/3 at 2R, 1/3 trailing) beat the single 2R exit? Splitting
one position into several smaller ones changes nothing by itself (10 × 0.02 lot = one 0.20 lot); only managing the
parts differently can.

**Method:** the same 925 entries (gold 2008–2026, BTC 2018–2026, ETH 2018–2026: the portfolio study's trades)
replayed on Dukascopy 1h candles with each exit plan. Stop first when a candle touches both; a gap through the stop
fills at the open; the trail moves only at candle closes; 480-hour time limit; each trade keeps its study cost (the
spread is paid once per lot, so splitting does not change it). The single-exit replay reproduces the study's trade
result within 0.05R for 88–95 % of trades.

| plan | gold R | BTC R | ETH R | all R | per trade | win % | max DD (R) |
|---|---|---|---|---|---|---|---|
| single exit at 2R (live today) | **65.9** | **58.7** | **55.5** | **180.2** | **0.195** | 47.6 | 10.3 |
| 1/3 at 1R, 1/3 at 2R, 1/3 trailing 1R | 54.4 | 43.4 | 54.6 | 152.3 | 0.165 | 52.0 | 10.5 |
| 1/3 at 1R, 2R, 3R | 55.8 | 51.2 | 55.3 | 162.3 | 0.175 | 48.3 | 10.3 |
| 1/2 at 1R, 1/2 at 2R | 42.5 | 37.5 | 46.4 | 126.4 | 0.137 | 51.2 | 11.5 |

**Reading:**
- Every split plan earned **less** (−10 % to −30 % of the total R). Taking part of the profit at 1R wins more often
  but gives up the trades that run to 2R, and those pay for the losses.
- Drawdowns and losing streaks did not get smaller.
- **Decision:** the live robots keep the single exit. Split exits were not built into them.

## 30. The market regime as a filter on the daily robots (`app/research/regime_filter.py`)

**Question:** should the hybrid selector's regime (STRONG / WEAK BULLISH / BEARISH, RANGING, HIGH_VOLATILITY,
UNCERTAIN; `app/hybrid/regime.py`, the assistant's own indicators and thresholds) be allowed to block the daily
robots' trades?

**Method:** the 925 trades of the gold, BTC and ETH daily robots (section 28), each labelled with the regime of the
last daily candle closed before its entry. Three filters fixed in advance; chronological 60 / 40 split per market and
3-year walk-forward windows. Adoption rule, also fixed in advance: higher average R AND no lower total R than no
filter, in-sample and out-of-sample, with at least as many positive windows.

| regime at entry | trades | avg R |
|---|---|---|
| UNCERTAIN | 221 | +0.157 |
| RANGING | 178 | **+0.362** |
| WEAK_BULLISH | 177 | +0.263 |
| WEAK_BEARISH | 159 | +0.022 |
| STRONG_BULLISH | 94 | +0.178 |
| STRONG_BEARISH | 70 | +0.077 |
| HIGH_VOLATILITY | 26 | +0.225 |

| filter | trades | total R | in-sample avg | out-of-sample avg | positive windows |
|---|---|---|---|---|---|
| none | 925 | **177.2** | +0.166 | +0.230 | 7/7 |
| with the regime's direction | 455 | 73.7 | +0.085 | +0.279 | 7/7 |
| avoid HIGH_VOL / RANGING / UNCERTAIN | 500 | 72.3 | +0.072 | +0.251 | 6/7 |
| strong regime only | 162 | 24.1 | −0.024 | +0.365 | 6/7 |

**Reading:**
- The robots' best trades come in RANGING markets (mostly support / resistance setups): a "trend only" rule throws
  away their best trades.
- Every filter cut total profit by more than half. The higher out-of-sample averages of the narrow filters come with
  far fewer trades and a worse in-sample result: not a stable improvement.
- **No filter was adopted.** In the hybrid selector the regime is advisory for the validated daily robots: recorded
  and shown, never blocking. It does restrict the short-term strategies (scalping, range), which have no validated
  edge in any regime.

## 31. Overnight swap sensitivity and stricter validation of the daily robots (`app/research/swap_sensitivity.py`, `app/hybrid/eligibility.py`)

**Question:** the daily robots hold trades for about 11 nights, but no history test charged overnight swap. How much
financing can each absorb, and do their statistics survive a stricter test?

**Swap data.** Historical swap rates are not available (MT5 keeps none; brokers change them). The trading bridge now
reports the broker's current specification (`symbol_info`: swap long / short, mode, triple day, contract size, point),
kept in `data/symbol_specs.json` and shown at `/api/costs/swaps`. The primary source is the read-only collector
`bridge/collect_mt5_specs.py` (`COLLECT_MT5_SPECS.bat`), which needs no trading bridge and cannot call any order
function; it posts to `POST /api/costs/swaps/report` (bridge token, strict validation, NaN / infinity refused). No MT5 is available in the development environment,
so the Exness numbers are not in this report.

**Method (fixed beforehand).** Each trade of `portfolio_trades_{XAUUSD,BTCUSD,ETHUSD}.json` is charged
`nights x rate / 365 x entry / |entry - stop|` R, for rates 0-40 %/yr, on longs only, shorts only and both. Nights =
rollovers at 21:00 UTC between entry and exit; gold Monday-Friday with Wednesday x3, crypto every day. Credits are
never counted. Results in `reports/studies/swap_sensitivity.json`.

| Market | Trades | Original avg R / total R / t | Avg nights | Entry ÷ risk | Break-even rate (avg R = 0): both / long / short | t falls below 2 (both) | At 5 %/yr both | At 10 %/yr both | At 20 %/yr both |
|---|---|---|---|---|---|---|---|---|---|
| XAUUSD | 487 | +0.130 / 63.2 / 2.36 | 11.0 | 60 | 10.5 / 19.1 / 23.5 % | 1.7 % | +0.068R | +0.007R | −0.116R |
| BTCUSD | 232 | +0.254 / 59.0 / 3.07 | 11.4 | 18 | 68.7 / 123.5 / 155.0 % | 24.5 % | +0.236R | +0.217R | +0.180R |
| ETHUSD | 206 | +0.267 / 55.1 / 3.16 | 12.2 | 13 | 91.7 / 163.5 / 209.0 % | 33.8 % | +0.253R | +0.238R | +0.209R |

Rollover at 00:00 UTC instead changes the break-even rates by under 3 %. Gold's longest holds (8+ nights, 272 trades)
make all of its profit and carry most of the swap: at 20 %/yr both buckets turn negative.

**Stricter statistics.** The t used is now the smallest of plain, HAC (Newey-West) and month-sum t; a moving-block
bootstrap interval must lie above 0; a Bonferroni bar (critical t 2.96 for 33 configurations tried) is required for
VALIDATED. Gold: used t 2.31 (fails the bar); BTC 2.95 (fails by 0.01); ETH 3.16 (passes). Bootstrap 95 % intervals:
gold +0.041 … +0.216R, BTC +0.121 … +0.406R, ETH +0.140 … +0.406R.

**Provenance.** The study's strategy code, preset and evidence are fingerprinted (`app/hybrid/provenance.py`,
`reports/studies/provenance.json`); the logic at the evidence commits 694394e / 752dad8 equals today's.

**Conclusion.** Gold, BTC and ETH are PROVISIONALLY_VALIDATED (demo and research only). Gold's edge is fragile: a
swap of a few % a year removes its significance and ~10 %/yr both sides removes the edge. BTC and ETH absorb large
swaps. Promotion to VALIDATED needs the broker's actual swaps (2x must leave a positive average), the multiple-testing
bar, a matching fingerprint and an independently recorded check (`docs/STRATEGY_AUDIT.md` section 6).
