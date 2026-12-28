# The scalper's demo trial

A measured test of the press scalper on a **demo** account. It gives your strategy a fair answer from real fills:
real spreads, real slippage, real timing. A backtest can't give you that. The trial records every run, stops itself
when losses pass set limits, and gives a verdict at a fixed finish line.

The trial never trades by itself. **START / STOP** on the Scalper page (or `/scalp_start`) is still the switch.
The scalper trades **demo accounts only**: the server and the MT5 bridge both refuse a real account. Real money
stays behind `PHASE_F_CHECKLIST.md`.

## How to run it
1. Dashboard > **Scalper** > **Start the demo trial**. This records the demo account's balance as the starting balance.
2. Press **START** on the same page, or send `/scalp_start` on Telegram.
3. Check it on that page, or send `/scalp_trial` on Telegram. Telegram also tells you when a safety stop triggers
   and when the trial ends.

## What it records (the scorecard)
Every run that closes while the trial is on is saved in `data/scalper_trial.json`. It keeps all runs, even after
the scalper's own history is trimmed.
- Totals: runs, runs won %, net, average per run, profit factor, worst drawdown, best and worst run.
- The trades inside the runs: trades won %.
- A breakdown per market and per closing reason.
- **Gold vs the backtest of the same settings:** taken from `reports/studies/scalp_press.json`
  (2025 gold, spread 0.24 + slippage 0.05, $1,000, start lot 0.01). For example, with the defaults
  (TP $1.5, SL $3, doubling), the backtest won 16.8 % of runs at −$3.44 per run, and it wiped out that
  $1,000 account in June 2025.
  If your settings were never backtested, the page says so. Other markets have no backtest; only their demo
  numbers count.

## The two things lot doubling needs
Lot sizing cannot create an edge. Each trade's expected result is its lot size times the expected result per lot,
and the lot size only depends on trades that already happened. So the scorecard checks the two conditions that
doubling needs:
1. **Edge at a fixed 0.01 lot.** Every trade's result is scaled to 0.01 lot, so a big lot can't hide or inflate
   anything. YES = positive with t ≥ 2. NO = zero or negative, and then no lot sizing can make money.
2. **Wins in streaks.** Every bigger trade of a press run follows a win. Is it a win more often than a run's first
   trade? YES = clearly (two-proportion z ≥ 2). NO = doubling after wins only adds risk.
Each needs at least 30 trades before it says anything.

## House-money doubling (`SCALP_SIZING=house`)
The press doubling (0.01, 0.02, 0.04 …) with a take profit smaller than the stop has a problem: every run that ends
on a stop loses more than all its wins combined. With TP $1.5 / SL $3, k wins then a stop is −(1.5 × 2^k + 1.5)
dollars. **House money** fixes that rule. The next, bigger trade may risk at most the run's banked profit plus
the first trade's risk (MT5's own `risk_at_stop`), so a run never loses more than its first trade could.
- With TP < SL it can never double: after a $1.5 win, the next trade at 0.02 would risk $6 but only $4.5 is
  allowed. That isn't a bug; it shows the maths.
- With TP ≥ 2 × SL it can. For example, TP $6 / SL $3 goes 0.01 → 0.02 → 0.04, and a stop on the 0.04 trade
  still ends the run at +$6.
- `SCALP_MAX_DOUBLINGS=3` banks the run after three bigger trades (0.01 → 0.08), then restarts at 0.01.
- Suggested trial settings: `SCALP_SIZING=house`, `SCALP_PRESS_TP=6`, `SCALP_PRESS_SL=3`, `SCALP_MAX_DOUBLINGS=3`.
  These were **never backtested**, so the page shows no backtest comparison for them, and only the demo counts.

## Basket mode (`SCALP_MODE=basket`)
This is the robot from the TikTok videos (Aureus EA, "HF AI Bot", "professor trader"), with one change: it
has a stop.

What those robots do:
- open many identical gold trades at once;
- close them together at a tiny profit;
- grow the lots with the balance;
- use very high leverage;
- set **no stop loss**.

In those videos, gold moving $5–15 against the stack would have wiped each account. The videos only show the ride up.

What SPARKZ does:
- **Same entries as the scalper.** The same trend and pullback analysis decides buy or sell.
- **N identical trades.** It opens `SCALP_BASKET_COUNT` trades (default 5) one after another. Each has the same
  take profit (`SCALP_BASKET_TP`, default $1 of gold price) and the same stop in MT5, so they close together.
- **Lots grow with the balance.** Each trade gets 0.01 lot for every `SCALP_BASKET_BALANCE_PER_001` dollars
  (default $200). The trial's lot cap still applies to each trade.
- **The basket stop.** It sits where all the trades together lose `SCALP_BASKET_STOP_PCT` of equity
  (default 5 %). If that would be closer than twice the take profit (or `SCALP_MIN_SL`), the lots are cut. If even
  0.01 lot doesn't fit, there is no basket.
- **It closes early on time or a turn.** The 30-minute time limit and a 15m trend change close the basket. There
  is no doubling inside a basket.
- **The trial counts each basket as one trade.** Its trades move together, so counting them separately would
  inflate the numbers. Win streaks are measured only on press runs.

One basket stop (5 %) is more than the trial's daily loss limit (3 %), so a stopped basket ends the day.
That's on purpose.

Numbers with the defaults on a $1,000 demo: 5 × 0.05 lot = $25 per $1 of gold, a take profit of +$25 at $1, and a
stop of −$50 at $2. It needs to win about two out of three baskets, plus costs, just to break even.

## Safety stops
| Stop | Default | What happens |
|---|---|---|
| Daily loss | 3 % of the starting balance (`SCALP_TRIAL_DAILY_LOSS_PCT`) | no new run until tomorrow (Lagos time, `SCALP_TRIAL_TZ`) |
| Losing streak | 10 losing runs in a row (`SCALP_TRIAL_LOSS_STREAK`) | no new run for 2 hours (`SCALP_TRIAL_STREAK_PAUSE_HOURS`) |
| Trial loss limit | 15 % of the starting balance (`SCALP_TRIAL_MAX_LOSS_PCT`) | the trial ends **FAILED** and the scalper is stopped |
| Lot cap | 0.32 lots (`SCALP_TRIAL_LOT_CAP`) | the press doubling stops doubling at the cap |

Each run already has its own stop loss in MT5. The robot checks these stops before every new run. A run that
is already open keeps its own stop loss and take profit.

## The finish line
After `SCALP_TRIAL_RUNS` runs (default 300) the trial ends and the scalper is stopped. The verdict comes from the
numbers. `t` is the average run result divided by its standard error.
- **PASSED:** a net profit with t ≥ 2. The result probably isn't luck. This earns a review, not real money.
- **FAILED:** a net loss, or the trial loss limit was reached.
- **NOT PROVEN:** a net profit with t below 2. It could be luck.
- Before 30 runs the page says "too early". After that it shows how things look so far, but the answer only comes
  at the finish line. **End trial** stops early, keeps the runs, and gives no verdict.

## API
- `GET /api/scalper/trial`: the scorecard.
- `POST /api/scalper/trial/start`: start a new trial. Optional body: `{"target_runs": 300}`.
- `POST /api/scalper/trial/end`: end the trial early.
