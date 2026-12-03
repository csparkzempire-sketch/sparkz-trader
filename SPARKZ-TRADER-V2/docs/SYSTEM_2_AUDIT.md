# SPARKZ TRADER 2.0: Phase A audit and integration plan

The spec was checked against the code on `main` after PR #56. The plan extends this repository and starts no new project.

## 1. What already exists

| Spec item | Already in SPARKZ | Where |
|---|---|---|
| FastAPI control centre | Yes | `backend/app/main.py`, `backend/app/api/*` |
| WebSocket live updates | Yes (`/ws/live`) | `main.py` |
| MT5 on the Windows PC | Yes: the bridge runs next to MT5 and talks to the server over HTTP with a token | `bridge/mt5_bridge.py`, `bridge/mt5_trader.py` |
| Demo-account check | Yes: refuses REAL unless `--live` plus a typed confirmation | `mt5_trader.py` `is_demo` |
| Algo-trading-off, stale-order, max-lot checks | Yes | `mt5_trader.py` |
| SL/TP set in MT5 on the order | Yes (plan exits) | assistant robot + bridge |
| Broker confirmation before "filled" | Yes: fills come from the MT5 retcode | `/api/bridge/orders/result` |
| Duplicate protection | Partial: per-order ids; the bridge's "done" set is in memory only | `mt5_trader.py` |
| Multi-timeframe analysis, BUY/SELL/WAIT with confidence, SL, TP, R:R, reasons | Yes: 9 strategies, vote | `app/assistant` |
| EMA, RSI, ATR, ADX | Yes | `app/market/indicators.py` |
| MACD, Bollinger Bands, EMA 20/50/200 | Some strategies use them; not yet in one indicator table | `app/assistant` |
| Independent risk checks | Yes: total risk limit, daily loss, drawdown stop, margin, max lots | `app/risk/*` |
| News filter | Yes (Forex Factory; fails safe) | `app/market/news.py` |
| Pause / resume / emergency stop | Yes: one switch, saved, Telegram + dashboard | `app/control.py` |
| Time stop | Yes (20 days on daily) | `assistant.max_hold_hours` |
| Restart reconciliation | Partial: notices a closed MT5 position and unknown SPARKZ positions | `engine/robot.py` |
| Trade history, analytics, equity curve | Yes (Trades page, weekly report, live-vs-history) | `api/trades.py`, `weekly_report.py` |
| Database / audit trail | Partial: SQLite (runs, events, baskets, fills, equity) | `app/database` |
| Backtest, walk-forward, stress test | Yes | `app/backtest` |
| Mobile access | Partial: responsive dashboard over a Cloudflare tunnel, one password | `phone/` |
| Telegram alerts and controls | Yes | `app/approvals/telegram_bot.py` |

## 2. Gaps against the spec

1. **Risk-based lot size (0.25 %)**: the gold robot trades a fixed 0.01 lot. Multi-market trades are sized from a fixed amount (`APPROVAL_RISK`). The bridge already uses MT5 contract data for those, but no percentage of equity and no `order_calc_profit` / `order_check` margin test exists yet.
2. **Session limits**: no "2 trades per session" rule and no "stop after 2 losses in a row" rule.
3. **Separate START / STOP / EMERGENCY STOP**: PAUSE exists. Emergency stop with an optional "close open positions" setting does not.
4. **Bot activity feed**: an event log exists but no plain "Analysing XAUUSD / Risk check passed / Order executed" stream for the phone.
5. **Spec endpoints**: `/api/bot/*`, `/api/account/summary`, `/api/trades/open`, `/api/analytics` and `/api/settings` don't exist under those names. The data mostly does.
6. **Login**: one shared password. No JWT, password hashing or rate limiting.
7. **Installable PWA**: no manifest or service worker, and no black-and-gold mobile theme.
8. **Settings screen**: settings are only in `.env` and presets, not editable and validated from the phone.
9. **Duplicate guard after a bridge restart**: the done-set needs saving to disk, plus a check of existing MT5 orders by comment before sending.
10. **Audit tables**: AI decisions, risk rejections, bot commands and settings changes aren't all stored.
11. **Connection recovery / stale price block**: the bridge reconnects, but the server should refuse orders when the last tick is older than N seconds and report this.
12. **Trailing stop / break-even**: not active. The study found break-even didn't help, so it would be optional and off by default.

## 3. Conflicts to decide

* **A. 0.25 % risk vs. the gold daily stop distance.** The daily plan's stop is typically several tens of dollars of gold price away. 0.01 lot (MT5's usual minimum) at a $40–$90 stop risks about $40–$90, which is 0.4–0.9 % of $10,000. A strict 0.25 % cap would therefore refuse most daily gold trades on a $10k account. Phase B measures this with MT5's own numbers. Options: (1) allow the minimum lot even if it is above 0.25 %, up to the 0.5 % max, and refuse beyond that; (2) refuse and skip the trade; (3) raise the cap.
* **B. "AI".** The decision engine today is the deterministic 9-strategy assistant, the only version with a positive 18-year test on gold daily (+0.13 R, t = 2.38). An LLM in the loop has no tested edge and would make results unreproducible. Proposal: keep the tested engine as the decision maker and add the indicator table and the plain-language reasons. Optionally, an LLM can explain a decision but never makes one.
* **C. Demo-only.** The spec says demo only by default, with a separate authorization for live. Today live already needs `EXECUTION_MODE=MT5_LIVE` plus bridge `--live` plus a typed confirmation, and it is off by default. Proposal: keep that and add a server-side lock so the phone can never switch to live.
* **D. Grid code.** Grid, basket and multiplier modes still exist from V1 research (multiplier is refused unless forced). The spec forbids them in trading. Proposal: hard-block grid, adds and multiplier whenever execution is MT5, and keep them only for backtests.

## 4. Build order (one PR per phase)

* **B. MT5 integration hardening**
  * stale-tick block;
  * broker interface;
  * account verification report (server, demo, symbol, trade allowed);
  * persisted idempotency on the bridge;
  * `order_calc_profit` risk and `order_check` margin before every order.
* **C. Risk manager v2 and engine**
  * percent-of-equity sizing (decision A);
  * 0.25 % / 0.5 % limits;
  * 2 trades per session;
  * stop after 2 losses;
  * grid hard-block in MT5 (D);
  * every order through one `approve()` that logs its reason;
  * the indicator table (EMA 20/50/200, RSI, MACD, ATR, BB, support/resistance) on each decision;
  * the activity feed.
* **D. Mobile PWA**
  * black-and-gold installable app with Dashboard, AI control, Open trades, History, Analytics and Settings;
  * START / PAUSE / RESUME / STOP / EMERGENCY STOP.
* **E. Integration**
  * `/api/bot/*` and the other spec endpoints;
  * login with hashed password and JWT;
  * rate limiting;
  * WebSocket events for decisions, orders and risk alerts;
  * the audit tables.
* **F. Testing**
  * unit tests for all of the above;
  * bridge reconnection and emergency-stop drills;
  * a backtest with the new risk rules;
  * demo forward test.

The trading engine runs on the Windows PC with MT5. The phone only sends commands and reads state, so a lost phone connection never affects trading.

## Progress

* **Decisions (user):**
  * A: lot size from current equity, starting from 0.01 lot, never raised after a loss; "flip and increase" is not traded;
  * B: the tested assistant decides;
  * C: a live switch on PC and phone, with the PC arming live first;
  * D: grid modes blocked in MT5 trading.
* **Phase B, done:**
  * stale price, disconnected terminal and closed-symbol blocks (server and bridge);
  * MT5 `order_check` and `order_calc_profit` before every opening order;
  * order uid per server run;
  * bridge done-file and MT5-comment duplicate guard;
  * bridge auto-reconnect;
  * `GET /api/execution/checks`.
* **Broker interface:** `ExecutionAdapter` (`app/execution/simulator.py`). The simulator and `MT5BridgeExecutor` implement it, and another broker adds one more.
* **Phase D, done:**
  * the SPARKZ phone app at `/app` (installable PWA, black and gold) with Home, Bot, Trade, History, Stats and Settings;
  * `/api/bot/*` (START / PAUSE / RESUME / STOP / EMERGENCY STOP, with an optional close of SPARKZ trades);
  * `/api/mobile/summary` and `/api/mobile/history`;
  * margin and margin level from the bridge.
* **Still to do:**
  * login with hashed password + JWT and rate limiting;
  * WebSocket push for the app;
  * a settings editor with server validation;
  * the live-trading switch armed on the PC.
* **Phase C, done:**
  * the risk manager sizes every gold robot trade from the current equity (`RISK_PERCENT` / `MAX_RISK_PERCENT`; skipped when even 0.01 lot is above the maximum);
  * 2 trades per session;
  * a 24 h pause after 2 losses in a row;
  * no trade without a stop;
  * grids, adds and multipliers refused when orders go to MT5;
  * an indicator table on every decision, shown in the phone app with the rules.
* **Measured:** the daily robot's stop is about $200 (median since July 2025), so 0.01 lot = 2 % of a $10,000 account. The maximum risk setting decides how many daily trades a small account can take.
* **Phase E, done:**
  * login with a hashed password, signed 7-day tokens, a lockout and Telegram alerts after wrong passwords, and a request rate limit;
  * `/ws/mobile` live updates;
  * settings from the phone, checked, applied at once, saved and reset;
  * the real-money switch, armed on the PC (`LIVE_SWITCH` + the bridge's typed confirmation at every start), on with password + `LIVE`, off in one tap or with Telegram `/live_off`.
* **Phase F, done in code:**
  * automated disconnect drill (`tests/test_drills.py`);
  * `docs/PHASE_F_CHECKLIST.md` (hands-on drills, demo forward test, go/no-go);
  * the portfolio backtest of the recommended setup (report §28);
  * the chart map's percentages tested out of sample and removed (report §27).
* **Left to you:** the drills on your demo account and 2–3 months of demo trading.

