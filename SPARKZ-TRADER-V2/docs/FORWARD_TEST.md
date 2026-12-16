# Demo forward test

Every SPARKZ strategy traded side by side on the MT5 DEMO account (and on paper), so each one proves itself on live
prices, real fills and real costs before any real money. Off by default. A real account is always refused.

## Strategies
| Strategy | Engine | Timeframe | Historical result (stored studies) |
|---|---|---|---|
| TREND_FOLLOWING | assistant daily robot | 1d | gold 487 trades +0.13 R (PF 1.28); BTC 232 trades +0.25 R; ETH 206 trades +0.27 R (no swap charged) |
| CHART_PATTERN | chart-pattern engine | 15m (1h candidate) | 1h symmetrical-triangle breakout +0.33 R (one of 66 tested); all formations together negative |
| QUANT | SPARKZ Quant | 1h | trend rule +0.005 R (break-even); model -0.029 R |
| CANDLESTICK | candlestick engine | 15m | negative after costs (with chart patterns -0.059 R) |
The demo scalper (SCALPING, -0.12 R after costs) has its own page and is not part of this test.

## How it works
Every 60 s, for each market: the unified snapshot is built, the engines run, and each strategy with an actionable
BUY / SELL (and no open forward trade of its own on that market, and a setup it has not traded before) gets:
- a PAPER trade: filled at the current ask / bid, closed at the stop (a gap fills worse) or the target;
- a DEMO trade (MT5 demo account + trading bridge running): the same stop and target as an OPEN_PLAN order;
  MT5 sizes it from its own contract data. MT5 comments `SPARKZ-A9xxxxx`.
Every check of the common risk authorisation must pass (emergency stop, account guard, news window, spread, sizing,
margin, exposure, BUY/SELL-only mode) except strategy eligibility, which this test measures.
Risk per trade: `FORWARD_RISK_USD` if set, else `FORWARD_RISK_PERCENT` (1) % of the demo equity; never raised after a
loss. One open trade per strategy and market; at most `FORWARD_MAX_OPEN` (6) in total.

## Turn it on (Windows, Command Prompt)
```
cd /d C:\Users\HomePC\Downloads\sparkz-trader\SPARKZ-TRADER-V2
echo FORWARD_TEST=on>> .env
echo FORWARD_SYMBOLS=XAUUSDm,BTCUSDm,ETHUSDm>> .env
STOP_SPARKZ.bat
START_SPARKZ.bat
```
MT5 must be logged into a DEMO account and START_SPARKZ.bat must start the trading bridge (EXECUTION_MODE=MT5_DEMO,
set in SETUP_SPARKZ.bat). Every market in FORWARD_SYMBOLS must be watched by the bridge. Open "Demo forward test" on
the dashboard. To stop it: change the line to `FORWARD_TEST=off` and restart.

## Reading the results
A strategy needs at least 30 closed trades before its result means much: daily gold gives about 2-3 trades a month,
so its verdict takes months; the 15m / 1h engines take weeks. Paper vs demo shows the real execution cost.
