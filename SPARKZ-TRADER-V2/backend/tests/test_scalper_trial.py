"""The scalper's demo trial: scorecard, safety stops (daily loss, losing streak, trial loss), lot cap, finish line and
verdict, the comparison with the backtest of the same settings, the robot hooks, the API and Telegram."""

import json
from types import SimpleNamespace

import pandas as pd
import pytest

from app.execution.mt5_executor import OrderBook
from app.scalper.robot import ScalpConfig, ScalpManager
from app.scalper.trial import ScalpTrial, TrialConfig, backtest_baseline, t_stat
from tests.test_scalper import Clock, Ex, closed_leg, fill, patch, quote, report, watch_with


def acc(demo=True, balance=1000.0):
    return {"demo": demo, "trade_allowed": True, "features": ["approvals", "scalper"], "balance": balance,
            "equity": balance, "scalp_positions": [], "scalp_closed": {}}


@pytest.fixture
def trial(tmp_path):
    clock = Clock()
    book = OrderBook(clock=clock)
    book.set_account(acc())
    t = ScalpTrial(TrialConfig(target_runs=40, daily_loss_pct=3, max_loss_pct=10, loss_streak=4,
                               streak_pause_hours=2, lot_cap=0.08), book=book, clock=clock,
                   path=tmp_path / "trial.json", scalp_cfg=ScalpConfig())
    return SimpleNamespace(t=t, clock=clock, book=book, path=tmp_path / "trial.json")


def run(e, profit, legs=(), symbol="XAUUSD", minutes=3):
    e.clock.t += 60 * minutes
    e.t.record({"symbol": symbol, "side": "BUY", "id": len(e.t.runs) + 1,
                "opened_at": pd.Timestamp(e.clock.t - 120, unit="s", tz="UTC").isoformat(),
                "profit": profit, "close_reason": "stop loss" if profit <= 0 else "take profit",
                "legs": [{"volume": v, "profit": p} for v, p in legs] or [{"volume": 0.01, "profit": profit}]})


def test_not_started_changes_nothing(trial):
    e = trial
    assert e.t.block() is None and e.t.lot_limit() is None
    run(e, -5.0)
    assert e.t.runs == [] and e.t.snapshot()["state"] == "NOT_STARTED"


def test_scorecard_records_runs_and_legs_and_survives_a_restart(trial):
    e = trial
    e.t.begin()
    assert e.t.start_balance == 1000.0 and e.t.lot_limit() == 0.08
    run(e, 4.5, legs=[(0.01, 1.5), (0.02, 3.0)])
    run(e, -3.3)
    run(e, 1.2, symbol="EURUSD")
    s = e.t.snapshot()
    o = s["overall"]
    assert (o["runs"], o["net_usd"], o["runs_won_pct"], o["trades"]) == (3, 2.4, 66.7, 4)
    assert o["profit_factor"] == round(5.7 / 3.3, 2) and o["max_drawdown_usd"] == 3.3
    assert {m["symbol"] for m in s["markets"]} == {"XAUUSD", "EURUSD"}
    assert s["verdict"]["state"] == "TOO_EARLY"
    again = ScalpTrial(book=e.book, clock=e.clock, path=e.path)
    assert again.state == "RUNNING" and len(again.runs) == 3 and again.cfg.lot_cap == 0.08


def test_a_run_opened_before_the_trial_is_not_counted(trial):
    e = trial
    e.t.begin()
    e.t.record({"symbol": "XAUUSD", "opened_at": "2000-01-01T00:00:00+00:00", "profit": 9.0, "legs": []})
    assert e.t.runs == []


def test_daily_loss_limit_blocks_until_tomorrow(trial):
    e = trial
    e.t.begin()
    run(e, -15.0)
    assert e.t.block() is None
    run(e, -16.0)                                          # 31 > 3 % of 1,000
    assert "daily loss limit" in e.t.block()
    e.clock.t += 24 * 3600                                 # the next Lagos day
    assert e.t.block() is None


def test_losing_streak_pauses_then_lets_it_go_on(trial):
    e = trial
    e.t.begin()
    for _ in range(4):
        run(e, -0.5)
    assert "4 losing runs in a row" in e.t.block()
    e.clock.t += 2 * 3600 + 1
    assert e.t.block() is None


def test_trial_loss_limit_fails_the_trial_and_stops_the_scalper(trial):
    e = trial
    e.t.begin()
    for _ in range(4):
        e.clock.t += 24 * 3600                             # spread over days: no daily stop
        run(e, -26.0)
    assert e.t.state == "FAILED" and "trial loss limit" in e.t.end_reason and e.t.want_stop
    assert e.t.block() is None and e.t.lot_limit() is None  # the trial is over; the scalper's own switch decides
    assert e.t.snapshot()["verdict"]["state"] == "FAILED"


def test_finish_line_verdicts():
    def finished(profits):
        c = Clock()
        b = OrderBook(clock=c)
        b.set_account(acc(balance=100_000))
        t = ScalpTrial(TrialConfig(target_runs=len(profits), loss_streak=1000), book=b, clock=c, path=None)
        t.begin()
        for p in profits:
            c.t += 3600
            t.record({"symbol": "XAUUSD", "opened_at": "9999", "profit": p, "legs": []})
        return t
    win = finished([2.0, -1.0, 1.5, 0.5] * 10)
    assert win.state == "PASSED" and "Phase F" in win.end_reason and win.want_stop
    assert finished([1.0, -1.0, -0.5] * 10).state == "FAILED"
    lucky = finished([30.0] + [-0.5] * 39)
    assert lucky.state == "NOT_PROVEN"
    assert t_stat([1.0]) is None and t_stat([1.0, 1.0]) is None


def test_ended_early_has_no_verdict_and_a_new_trial_starts_clean(trial):
    e = trial
    e.t.begin()
    run(e, 5.0)
    assert e.t.end()["verdict"]["state"] == "ENDED"
    with pytest.raises(ValueError):
        e.t.end()
    assert e.t.begin(target_runs=50)["progress"] == {"runs": 0, "target": 50}


def test_real_account_refused(trial):
    e = trial
    e.book.set_account(acc(demo=False))
    with pytest.raises(ValueError, match="DEMO"):
        e.t.begin()


def test_waits_for_a_balance(tmp_path):
    c = Clock()
    b = OrderBook(clock=c)
    t = ScalpTrial(book=b, clock=c, path=None)
    t.begin()
    assert "balance" in t.block()
    b.set_account(acc(balance=500))
    assert t.block() is None and t.start_balance == 500


def test_backtest_baseline_matches_the_scalpers_settings(tmp_path):
    b = backtest_baseline(ScalpConfig())                   # press TP 1.5, SL 3, doubling: the real study file
    assert b["variant"] == "tp1.5_sl3_doubling" and b["runs"] > 0 and b["avg_run_usd"] < 0
    assert backtest_baseline(ScalpConfig(press_tp=9.9)) is None
    (tmp_path / "x.json").write_text(json.dumps({"variants": {}}))
    assert backtest_baseline(ScalpConfig(), tmp_path / "x.json") is None


# ------------------------------------------------------------------ hooked into the real scalper
@pytest.fixture
def manager(tmp_path):
    clock = Clock()
    book = OrderBook(clock=clock)
    book.enabled = True
    w = watch_with(1, clock)
    ex = Ex()
    a = acc()
    book.set_account(a)
    m = ScalpManager(ScalpConfig(markets="XAUUSD"), book=book, watch=w, executor_fn=lambda: ex, clock=clock,
                     data_dir=tmp_path, store=SimpleNamespace(symbol=None))
    m.trial = ScalpTrial(TrialConfig(target_runs=100, lot_cap=0.02, loss_streak=100), book=book, clock=clock,
                         path=tmp_path / "trial.json", scalp_cfg=m.cfg)
    r = m._robot("XAUUSD")
    patch(r, clock, 1)
    r.press_check = lambda d: None
    r.m1_trend = lambda: 1
    e = SimpleNamespace(clock=clock, book=book, w=w, ex=ex, sc=r, m=m, acc=a)
    return e


def test_press_run_is_recorded_lots_are_capped_and_the_trial_stops_new_runs(manager):
    e = manager
    e.m.trial.begin()
    e.m.start()
    e.m.tick()
    fill(e, 2650.3, 0.01, 801)
    e.sc.tick()
    quote(e.w, 2652.0)
    closed_leg(e, {"801": 1.5})
    o2 = fill(e, 2652.3, 0.02, 802)
    assert o2["volume"] == 0.02
    e.sc.tick()
    closed_leg(e, {"801": 1.5, "802": 3.0})
    o3 = fill(e, 2652.3, 0.02, 803)
    assert o3["volume"] == 0.02                              # would be 0.04: the trial's lot cap
    e.sc.tick()
    closed_leg(e, {"801": 1.5, "802": 3.0, "803": -6.0})
    t = e.m.trial
    assert len(t.runs) == 1 and t.runs[0]["profit"] == -1.5 and t.runs[0]["trades"] == 3
    assert t.runs[0]["leg_profits"] == [1.5, 3.0, -6.0]
    assert e.m.snapshot()["trial"]["progress"]["runs"] == 1
    # a safety stop: the next run waits, with the reason on the robot
    t.pause_until, t.pause_reason = e.clock.t + 3600, "test pause"
    e.clock.t += 31 * 60
    quote(e.w, 2650.0)
    report(e)
    e.m.tick()
    assert "demo trial: test pause" in e.sc.status and not e.book.fetch()
    # the trial ends itself (failed): the manager stops the scalper on its next tick
    t.want_stop = True
    e.m.tick()
    assert e.m.running is False


def test_api_and_telegram(manager, monkeypatch):
    from fastapi.testclient import TestClient
    from app.api.state import STATE
    from app.approvals.telegram_bot import TelegramApprovals
    from app.main import app
    e = manager
    monkeypatch.setattr(STATE, "scalper", e.m)
    c = TestClient(app)
    assert c.get("/api/scalper/trial").json()["state"] == "NOT_STARTED"
    assert c.post("/api/scalper/trial/end").status_code == 400
    j = c.post("/api/scalper/trial/start", json={"target_runs": 120}).json()
    assert j["state"] == "RUNNING" and j["progress"]["target"] == 120
    bot = TelegramApprovals("tok", "42", http=SimpleNamespace(post=lambda *a, **k: None))
    bot.scalper = e.m
    assert "RUNNING" in bot.command("scalp_trial") and "0 of 120 runs" in bot.command("scalp_trial")
    assert c.post("/api/scalper/trial/end").json()["state"] == "ENDED"


# ------------------------------------------------------------------ house money and the two conditions
def test_house_money_lots(tmp_path):
    from app.scalper.robot import ScalpRobot
    r = ScalpRobot(ScalpConfig(sizing="house", press_tp=6, press_sl=3), path=None, store=SimpleNamespace(symbol=None))
    run_ = {"start_lot": 0.01, "sl_dist": 3.0, "legs": [{"volume": 0.01, "risk_at_stop": 3.0, "profit": 6.0}]}
    assert r.house_lot(run_, 0.02)[0] == 0.02                  # budget 6 + 3 = 9 -> 0.03 allowed, 0.02 wanted
    run_["legs"].append({"volume": 0.02, "risk_at_stop": 6.0, "profit": 12.0})
    lot, how = r.house_lot(run_, 0.04)
    assert lot == 0.04 and how["budget"] == 21.0               # a stop now costs 12: the run still ends +6
    small = {"start_lot": 0.01, "sl_dist": 3.0, "legs": [{"volume": 0.01, "risk_at_stop": 3.0, "profit": 1.5}]}
    assert r.house_lot(small, 0.02)[0] == 0.01                 # TP 1.5 < SL 3: it can never double
    gold = {"start_lot": 0.01, "sl_dist": 3.0, "legs": [{"volume": 0.01, "profit": 6.0}]}
    assert r.house_lot(gold, 0.02)[1]["risk_per_lot"] == 300.0  # no MT5 figure: gold's 100 oz per lot
    other = ScalpRobot(ScalpConfig(sizing="house", symbol="EURUSD"), path=None, store=SimpleNamespace(symbol=None))
    assert other.house_lot({"start_lot": 0.01, "legs": [{"volume": 0.01, "profit": 1}]}, 0.02)[0] == 0.01


def test_house_money_run_and_max_doublings_through_the_robot(manager):
    e = manager
    r = e.sc
    r.cfg = ScalpConfig(markets="XAUUSD", sizing="house", press_tp=6, press_sl=3, max_doublings=2)
    e.m.trial.cfg.lot_cap = 1.0
    e.m.trial.begin()
    e.m.start()
    e.m.tick()
    o = e.book.fetch()[0]
    e.book.report({"id": o["id"], "status": "FILLED", "price": 2650.3, "volume": 0.01, "tickets": [1], "risk_at_stop": 3.0})
    r.tick()
    quote(e.w, 2656.0)
    closed_leg(e, {"1": 6.0})
    o2 = e.book.fetch()[0]
    assert o2["volume"] == 0.02 and r.cycle["house"]["budget"] == 9.0
    e.book.report({"id": o2["id"], "status": "FILLED", "price": 2656.3, "volume": 0.02, "tickets": [2], "risk_at_stop": 6.0})
    r.tick()
    closed_leg(e, {"1": 6.0, "2": 12.0})
    o3 = e.book.fetch()[0]
    assert o3["volume"] == 0.04
    e.book.report({"id": o3["id"], "status": "FILLED", "price": 2656.3, "volume": 0.04, "tickets": [3], "risk_at_stop": 12.0})
    r.tick()
    closed_leg(e, {"1": 6.0, "2": 12.0, "3": 24.0})
    h = r.history[-1]
    assert r.cycle is None and h["profit"] == 42.0 and "banked after 2" in h["close_reason"]
    row = e.m.trial.runs[-1]
    assert row["leg_lots"] == [0.01, 0.02, 0.04] and row["sizing"] == "house"


def test_conditions_edge_and_streaks():
    from app.scalper.trial import conditions
    assert conditions([])["fixed_lot_edge"]["state"] == "TOO_EARLY"
    # 40 runs: the first trade wins half the time; trades after a win win 90 %
    rows = []
    for i in range(40):
        if i % 2:
            rows.append({"leg_profits": [-3.0], "leg_lots": [0.01]})
        else:
            rows.append({"leg_profits": [1.5, 3.0 if i % 20 else -6.0], "leg_lots": [0.01, 0.02]})
    c = conditions(rows, min_n=15)
    assert c["streaks"]["first_won_pct"] == 50.0 and c["streaks"]["after_win_won_pct"] == 90.0
    assert c["streaks"]["state"] == "YES"
    assert c["fixed_lot_edge"]["state"] == "NO"                # 0.02 lot results are scaled to 0.01
    flat = [{"leg_profits": [1.0, 1.0 if i % 2 else -1.0], "leg_lots": [0.01, 0.01]} for i in range(40)]
    assert conditions(flat)["streaks"]["state"] == "NO"


def test_no_backtest_baseline_for_house_money():
    assert backtest_baseline(ScalpConfig(sizing="house")) is None
    assert backtest_baseline(ScalpConfig(max_doublings=3)) is None


# ------------------------------------------------------------------ basket mode
def basket_env(manager, balance=1000.0, **kw):
    e = manager
    e.book.set_account({**e.acc, "balance": balance, "equity": balance})
    e.sc.cfg = ScalpConfig(markets="XAUUSD", mode="basket", **kw)
    return e


def test_basket_plan_sizes_from_the_balance_and_puts_the_stop_at_the_equity_limit(manager):
    e = basket_env(manager, balance=1000.0, basket_count=5, basket_tp=1.0, basket_stop_pct=5, basket_per_001=200)
    p = e.sc.basket_plan()                                      # no trial running: no trial lot cap
    # 1000 / 200 = 0.05 lot per trade; 5 x 0.05 lot = $25 per $1; 5 % of 1000 = 50 -> stop 2 $ away
    assert (p["lot"], p["sl_dist"], p["stop_money"]) == (0.05, 2.0, 50.0)
    e.m.trial.begin()                                           # the trial's lot cap (0.02 in this fixture)
    assert e.sc.basket_plan()["lot"] == 0.02
    e.m.trial.end()
    e.sc.cfg = ScalpConfig(markets="XAUUSD", mode="basket", basket_count=5, basket_tp=1.0, basket_stop_pct=5,
                           basket_per_001=100)
    e.book.set_account({**e.acc, "balance": 4000.0, "equity": 4000.0})
    p = e.sc.basket_plan()                                      # 0.4 lot: stop 1 $ < 2 $ -> lots cut to 0.2
    assert p["lot"] == 0.2 and p["sl_dist"] == 2.0
    e.book.set_account({**e.acc, "balance": 10.0, "equity": 10.0})
    with pytest.raises(ValueError, match="too big"):
        e.sc.basket_plan()                                      # 5 x 0.01 lot cannot fit a 5 % stop on $10


def test_basket_opens_n_identical_trades_and_books_them_as_one_run(manager):
    e = basket_env(manager, balance=1000.0, basket_count=3, basket_tp=1.0, basket_stop_pct=6, basket_per_001=500)
    e.m.trial.begin()
    e.m.start()
    e.m.tick()
    sent = []
    for i in range(3):
        o = e.book.fetch()[0]
        sent.append(o)
        e.book.report({"id": o["id"], "status": "FILLED", "price": 2650.3, "volume": o["volume"], "tickets": [70 + i]})
        e.sc.tick()
    assert [o["leg"] for o in sent] == [0, 1, 2] and {o["volume"] for o in sent} == {0.02}
    assert len({(o["sl"], o["tp"]) for o in sent}) == 1                         # same stop and take profit
    assert sent[0]["tp"] == round(2650.3 + 1.0, 3) and sent[0]["sl"] == round(2650.3 - 10.0, 3)  # 60 / (3 x 0.02 x 100)
    assert not e.book.fetch() and len(e.sc.cycle["legs"]) == 3
    report(e, positions=[{"comment": "SPARKZ-S1", "profit": 1.0}])
    e.sc.tick()
    closed_leg(e, {"70": 1.9, "71": 1.9, "72": 1.8})                          # MT5 took the profit on all three
    h = e.sc.history[-1]
    assert e.sc.cycle is None and h["profit"] == 5.6 and h["mode"] == "basket"
    row = e.m.trial.runs[-1]
    assert row["sizing"] == "basket" and row["trades"] == 3 and row["leg_lots"] == [0.02, 0.02, 0.02]


def test_basket_refused_leg_keeps_the_basket_smaller_and_conditions_count_it_once(manager):
    e = basket_env(manager, balance=1000.0, basket_count=4, basket_per_001=1000, basket_stop_pct=5)
    e.m.start()
    e.m.tick()
    o = e.book.fetch()[0]
    e.book.report({"id": o["id"], "status": "FILLED", "price": 2650.3, "volume": 0.01, "tickets": [1]})
    e.sc.tick()
    o = e.book.fetch()[0]
    e.book.report({"id": o["id"], "status": "REJECTED", "message": "price moved"})
    e.sc.tick()
    assert e.sc.cycle["target"] == 1 and not e.book.fetch()
    from app.scalper.trial import conditions
    rows = [{"sizing": "basket", "leg_profits": [1.0, 1.0], "leg_lots": [0.01, 0.01]}] * 40
    c = conditions(rows)
    assert c["fixed_lot_edge"]["trades"] == 40 and c["streaks"]["first_trades"] == 0
