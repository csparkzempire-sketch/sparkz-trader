# Phase F: checks before any real money

The robots run on your PC with MT5. These checks prove, on your **demo** account, that they behave when things go wrong. Then a few months of demo trading show whether live results match the history tests. Tick each item; repeat the whole list after any big change.

## 1. Drills on the demo account (about an hour)

- [ ] **Emergency stop with a trade open.**
  1. Wait until a robot has a demo trade open, or approve one on the Multi-market robot page.
  2. In the phone app, go to **Bot → EMERGENCY STOP**, tick "also close every SPARKZ trade", and confirm.
  3. Expected: the trade is closed in MT5 within seconds, the app shows *EMERGENCY STOP*, Telegram tells you, and no new trade opens.
  4. **START** brings trading back.
- [ ] **Pause keeps open trades.**
  1. Send **/pause** on Telegram while a trade is open.
  2. Expected: the trade stays in MT5 with its stop loss and take profit, and no new trade opens.
  3. **/resume** ends the pause.
- [ ] **MT5 closed.**
  1. Close the MT5 terminal while SPARKZ runs.
  2. Expected: within a minute the app's Bot screen and Telegram **/status** say "no recent report from the MT5 bridge", and nothing opens.
  3. Reopen MT5: window 2 reconnects by itself and trading resumes.
- [ ] **Internet off for 2 minutes** (unplug the cable or turn off Wi-Fi).
  - Expected: open trades keep their stop loss and take profit inside MT5, and nothing new opens.
  - When the connection is back, everything resumes without a restart.
- [ ] **PC restart with a trade open.**
  - Expected: after START_SPARKZ.bat, the trade is still in MT5 with its levels, the robot finds it again (the event log says so), and no duplicate order is sent.
- [ ] **Wrong password 5 times** on the phone app.
  - Expected: "locked for 15 minutes" and a Telegram alert.
- [ ] **Real-money lock.** With `LIVE_SWITCH=off`, the app's Settings → Real money shows *not armed on the PC* and offers no switch.

## 2. Demo forward test (2–3 months)

- Run the **recommended setup**: gold daily + BTC and ETH daily (automatic), 0.5 % risk, scalper off.
- Expect about **6–7 trades a month** in total. Some weeks have none.
- Every week, look at **Trade history → Live vs the 18-year tests**:
  - *"too few trades to judge"* is normal for the first ~10 trades of each market;
  - *"in line with history"* is what you want;
  - *"below what history expects"* means stop and look closer (costs, fills, the market).
- Also check the Telegram weekly report.

## 3. Go / no-go for real money

Go only if **all** of these are true:
- [ ] Every drill above worked.
- [ ] At least 20 demo trades in total, and no market shows *"below what history expects"*.
- [ ] No unexplained order errors in the event log (refused orders, duplicates, missing stop losses).
- [ ] You can afford to lose the money you put in.
- [ ] You start **small**: a fraction of what you plan to use, at 0.5 % risk per trade.

Then, on the PC:
1. Run SETUP_SPARKZ.bat and answer *y* to "allow switching to REAL money".
2. Log MT5 into the real account.
3. Restart SPARKZ, type the confirmation in window 2, and switch on in the app (password + `LIVE`).

**Switch back to demo at once** (one tap, or Telegram `/live_off`) if:
- live results drift below the expected range;
- the account falls more than the worst drawdown in the portfolio test (see the README);
- anything behaves differently from the demo.

## What to expect, honestly

- No strategy wins every day, week or month. The recommended robots lost money in some years of the tests: gold in 5 of 18, BTC and ETH in 2022.
- Losing runs of 5–8 trades happened.
- The test numbers are history, not a promise. Live results are usually somewhat worse.
