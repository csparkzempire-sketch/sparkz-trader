# Analysis desk (manual trading)

SPARKZ analyses the markets; **you** place the trades in MT5. Nothing in the desk sends an order.

## What it shows

For every market the MT5 bridge watches (plus the robot's market), every `DESK_EVERY` seconds (default 120):

- **Direction**: three views are compared: H1 + M15 market structure, H1 quant trend, and the daily strategy bias.
  BULLISH / BEARISH needs at least two views agreeing and none against; otherwise LEANING BULLISH / BEARISH, MIXED or
  NEUTRAL.
- **Key levels**: support, resistance, last swing high and swing low.
- **Setups**: only strategies whose tests were positive are shown (strategies that lost in testing are hidden):

| Setup | Markets | Grade | Evidence |
|---|---|---|---|
| Daily trend-following | XAUUSD, BTCUSD, ETHUSD | PROVEN (provisionally validated) | gold 487 trades +0.13R, BTC 232 +0.25R, ETH 206 +0.27R |
| 1-hour symmetrical triangle breakout (aggressive) | XAUUSD | PROMISING | 355 trades +0.33R, 95% CI [0.14, 0.51] |

Grades are read from the stored study reports (`reports/studies/`), never typed in by hand. A market without such
evidence gets the direction and levels only, with no setup.

Setup states:

- **ACTIVE**: the signal is live now. Entry, stop, TP1, TP2, risk:reward, expiry, what cancels it, lot size.
- **HELD**: the signal exists but the hybrid selector or news filter is holding it. Don't take it.
- **DEVELOPING**: a triangle is forming. It gives "BUY if a 1h candle closes above X" / "SELL if below Y" with the stop
  and targets ready, and when the pattern expires.
- **DATA_PROBLEM**: price data is stale or broken; nothing is shown.

## Lot size

Sized from your MT5 equity and the broker specification of the exact broker symbol (e.g. `XAUUSDm`), at your risk %
(capped by the max risk %). If even the minimum lot would risk too much, the desk says **no trade at this equity** and
shows the minimum equity needed. It never rounds up. Daily gold stops are wide: 0.01 lot can lose about $110, so at 1% risk
you need roughly $11,000 of equity. Run `COLLECT_MT5_SPECS.bat` once so the specifications are known.

## Drawings

- **Dashboard**: open "Analysis desk", click a market; the chart shows the entry, stop, targets, triangle lines and the
  key levels (15m / 1h / 4h / 1d).
- **MT5**: the `SPARKZ_Desk` expert draws the same lines on your MT5 chart. It contains no trading code.

### Install the MT5 drawing tool (once)

1. Run `INSTALL_MT5_DESK.bat`. It copies `SPARKZ_Desk.mq5` into every MT5 terminal and saves your bridge token for it
   (`Common\Files\sparkz_desk.txt`; the token is never printed).
   It lists every MT5 it installed into. If yours is not listed (a portable MT5, or SPARKZ_Desk doesn't appear in
   MetaEditor), open MT5 → File → Open Data Folder, copy that folder's path, and run
   `INSTALL_MT5_DESK.bat "that folder"` from Command Prompt. In MetaEditor, right-click Experts → Refresh.
2. In MT5 press **F4** (MetaEditor), open `Experts\SPARKZ_Desk.mq5`, press **F7** (compile).
3. MT5 → Tools → Options → Expert Advisors → tick **Allow WebRequest for listed URL** and add `http://127.0.0.1:8010`.
4. Drag **SPARKZ_Desk** from the Navigator onto each chart (for example `XAUUSDm`). Allow Algo Trading isn't needed.

SPARKZ must be running (`START_SPARKZ.bat`). The expert refreshes every 60 seconds and refuses to draw if the chart
symbol isn't the exact broker symbol SPARKZ analysed.

## Settings (.env)

| Variable | Default | Meaning |
|---|---|---|
| `DESK` | on | `off` turns the desk off |
| `DESK_EVERY` | 120 | seconds between sweeps (minimum 60) |

## API

- `GET /api/desk`: all markets
- `GET /api/desk/{symbol}?tf=1h`: one market with the chart candles
- `GET /api/bridge/desk/{broker_symbol}`: plain-text lines for the MT5 expert (bridge token required)

## Limits

PROVEN means positive in historical tests, not a guarantee. Expect losing streaks: the daily strategy won 45-50% of its
test trades (gold 45%, BTC 48%, ETH 50%) and makes its money from the larger winners. Use the demo forward test to confirm it on live prices.
