"""The demo scalping robot: analysis -> cycle -> doubling adds with the stop moved up -> end -> next lot; the
demo-only lock on both sides; Start / Stop / pause; and the bridge's SCALP_OPEN / SCALP_CLOSE."""

from types import SimpleNamespace

import pandas as pd
import pytest

from app.execution.mt5_executor import OrderBook
from app.market.watch import WatchStore
from app.scalper.robot import ScalpConfig, ScalpRobot, trend_from
from tests.test_mt5_safety import SafeMT5, trader
from tests.test_mt5_execution import mt

T0 = pd.Timestamp("2026-10-01 12:00", tz="UTC").timestamp()


class Clock:
    def __init__(self):
        self.t = T0

    def __call__(self):
        return self.t


class Ex:
    def __init__(self):
        self.problem = None

    def account_problem(self):
        return self.problem


def bars(n, start, step, freq):
    idx = pd.date_range(end=pd.Timestamp("2026-10-01 11:00", tz="UTC"), periods=n, freq=freq)
    return [{"time": t.isoformat(), "open": start + i * step, "high": start + i * step + 1,
             "low": start + i * step - 1, "close": start + i * step} for i, t in enumerate(idx)]


def watch_with(direction=1, clock=None):
    w = WatchStore(clock=clock)
    step = 2.0 * direction
    w.push("XAUUSDm", {"bid": 2650.0, "ask": 2650.3}, {"1h": bars(80, 2500, step, "1h"), "4h": bars(80, 2400, 2 * step, "4h")})
    return w


def quote(w, bid):
    w.push("XAUUSDm", {"bid": bid, "ask": round(bid + 0.3, 2)}, {})


@pytest.fixture
def env(tmp_path):
    clock = Clock()
    book = OrderBook(clock=clock)
    book.enabled = True
    w = watch_with(1, clock)
    ex = Ex()
    sc = ScalpRobot(ScalpConfig(), book=book, watch=w, executor_fn=lambda: ex, clock=clock, path=tmp_path / "s.json")
    acc = {"demo": True, "trade_allowed": True, "features": ["approvals", "scalper"], "balance": 1000, "equity": 1000,
           "scalp_positions": [], "scalp_closed": {}}
    book.set_account(acc)
    return SimpleNamespace(clock=clock, book=book, w=w, ex=ex, sc=sc, acc=acc)


def fill(e, price, volume, ticket):
    o = e.book.fetch()[0]
    e.book.report({"id": o["id"], "status": "FILLED", "price": price, "volume": volume, "tickets": [ticket]})
    return o


def report(e, positions=(), closed=None):
    e.book.set_account({**e.acc, "scalp_positions": list(positions), "scalp_closed": closed or {}})


def test_trend_from_closed_candles():
    up = [2400 + i for i in range(80)]
    assert trend_from(up, up) == 1 and trend_from(up[::-1], up[::-1]) == -1 and trend_from(up[:10], up) == 0


def test_stopped_by_default_then_a_full_winning_cycle_doubles_the_next_lot(env):
    e = env
    e.sc.tick()
    assert e.book.open_orders(None) == [] and not e.sc.running
    e.sc.start()
    e.sc.tick()
    o = fill(e, 2650.3, 0.01, 501)
    assert (o["kind"], o["side"], o["volume"], o["sl"], o["tp"]) == ("SCALP_OPEN", "BUY", 0.01, 2647.3, 2656.3)
    assert o["comment"] == "SPARKZ-S1" and o["leg"] == 0
    e.sc.tick()
    assert e.sc.cycle["state"] == "OPEN"
    # +2 $: an add of DOUBLE the lots, and the stop loss moves up to the first entry
    quote(e.w, 2652.4)
    e.sc.tick()
    add = fill(e, 2652.7, 0.02, 502)
    assert (add["volume"], add["move_sl"], add["sl"], add["leg"]) == (0.02, 2650.3, 2650.3, 1)
    e.sc.tick()
    assert e.sc.cycle["stop"] == 2650.3 and len(e.sc.cycle["legs"]) == 2
    # MT5 hits the take profit: positions gone, deal history gives the profit
    report(e, closed={"501": 6.0, "502": 7.2})
    e.sc.tick()
    report(e, closed={"501": 6.0, "502": 7.2})
    e.sc.tick()
    h = e.sc.history[-1]
    assert e.sc.cycle is None and h["profit"] == 13.2 and h["close_reason"] == "take profit"
    assert e.sc.lot == 0.02


def test_a_loss_sends_the_lot_back_to_001_and_the_time_limit_closes(env):
    e = env
    e.sc.lot = 0.08
    e.sc.start()
    e.sc.tick()
    o = fill(e, 2650.3, 0.08, 601)
    assert o["volume"] == 0.08
    e.sc.tick()
    e.clock.t += 31 * 60
    e.sc.tick()
    close = e.book.fetch()[0]
    assert close["kind"] == "SCALP_CLOSE" and close["comment"] == "SPARKZ-S1"
    e.book.report({"id": close["id"], "status": "FILLED", "price": 2649.0, "volume": 0.08, "tickets": [601]})
    e.sc.tick()
    for _ in range(2):
        report(e, closed={"601": -10.4})
        e.sc.tick()
    assert e.sc.history[-1]["profit"] == -10.4 and "time limit" in e.sc.history[-1]["close_reason"]
    assert e.sc.lot == 0.01


def test_lot_cap_and_one_cycle_per_five_minute_slot(env):
    e = env
    e.sc.cfg.lot_cap = 0.04
    e.sc.lot = 0.04
    e.sc.cycle = {"id": 9, "t0": e.clock.t, "side": "BUY", "legs": []}
    e.sc._finish(5.0, "take profit")
    assert e.sc.lot == 0.04                                  # doubled but capped
    e.sc.start()
    e.sc.tick()
    o = fill(e, 2650.3, 0.04, 1)
    assert o["volume"] == 0.04
    e.sc.tick()
    assert e.sc.last_slot == int(e.clock.t // 300)


def test_real_account_paused_or_downtrend(env, tmp_path):
    e = env
    e.sc.start()
    e.book.set_account({**e.acc, "demo": False})
    e.sc.tick()
    assert e.book.open_orders(None) == [] and "DEMO accounts only" in e.sc.status
    e.book.set_account(e.acc)
    e.sc.paused = True
    e.sc.tick()
    assert e.book.open_orders(None) == [] and "paused" in e.sc.status
    e.sc.paused = False
    w = watch_with(-1, e.clock)
    sc = ScalpRobot(ScalpConfig(), book=e.book, watch=w, executor_fn=lambda: e.ex, clock=e.clock, path=tmp_path / "x.json")
    sc.start()
    sc.tick()
    assert e.book.open_orders(None)[0]["side"] == "SELL"


def test_refused_first_trade_and_saved_state(env, tmp_path):
    e = env
    e.sc.start()
    e.sc.tick()
    o = e.book.fetch()[0]
    e.book.report({"id": o["id"], "status": "REJECTED", "message": "MT5 order check: No money"})
    e.sc.tick()
    assert e.sc.cycle is None and e.sc.history[-1]["state"] == "FAILED"
    again = ScalpRobot(ScalpConfig(), book=e.book, watch=e.w, executor_fn=lambda: e.ex, clock=e.clock, path=tmp_path / "s.json")
    assert again.running and again.history[-1]["state"] == "FAILED"


# ------------------------------------------------------------------ bridge side
class ScalpMT5(SafeMT5):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.modified = []

    def order_send(self, req):
        if req.get("action") == 6:                           # TRADE_ACTION_SLTP
            self.modified.append(req)
            for p in self.positions:
                if p.ticket == req["position"]:
                    p.sl = req["sl"]
            return SimpleNamespace(retcode=10009, comment="done", price=0, volume=0, order=0)
        res = super().order_send(req)
        if "position" not in req:
            p = self.positions[-1]
            p.symbol, p.tp = req["symbol"], req.get("tp", 0.0)
        return res


def scalp(**kw):
    return {"id": 3_000_000_001, "kind": "SCALP_OPEN", "symbol": "XAUUSDm", "side": "BUY", "volume": 0.01,
            "sl": 2647.0, "tp": 2656.0, "comment": "SPARKZ-S4", "leg": 0, "cycle": 4, "age_seconds": 0, **kw}


def test_bridge_scalp_open_add_moves_stops_and_close_only_touches_the_cycle():
    m = ScalpMT5()
    t = trader(m)
    r = t.execute(scalp())
    assert r["status"] == "FILLED" and m.sent[-1]["magic"] == mt.MAGIC_SCALP and m.sent[-1]["comment"] == "SPARKZ-S4"
    assert t.execute(scalp(id=3_000_000_002))["message"].startswith("already open")      # never twice
    r2 = t.execute(scalp(id=3_000_000_003, volume=0.02, leg=1, sl=2650.0, move_sl=2650.0))
    assert r2["status"] == "FILLED" and len(m.modified) == 1 and m.positions[0].sl == 2650.0
    other = t.execute(scalp(id=3_000_000_004, comment="SPARKZ-S5"))
    assert other["status"] == "FILLED"
    acc = t.account_payload()
    assert len(acc["scalp_positions"]) == 3 and "scalper" in acc["features"]
    c = t.execute({"id": 3_000_000_005, "kind": "SCALP_CLOSE", "symbol": "XAUUSDm", "comment": "SPARKZ-S4", "age_seconds": 0})
    assert c["status"] == "FILLED" and len(c["tickets"]) == 2
    assert [p.comment for p in m.positions] == ["SPARKZ-S5"]


def test_bridge_refuses_the_scalper_on_a_real_account_even_with_live_and_caps_lots():
    m = ScalpMT5(demo=False)
    t = trader(m, allow_real=True)
    r = t.execute(scalp())
    assert r["status"] == "REJECTED" and "DEMO accounts only" in r["message"] and m.sent == []
    t2 = trader(ScalpMT5(), max_scalp_lots=0.04)
    assert "max-scalp-lots" in t2.execute(scalp(volume=0.08))["message"]


def test_telegram_scalp_commands(env):
    from app.approvals.telegram_bot import TelegramApprovals
    bot = TelegramApprovals("tok", "42", http=SimpleNamespace(post=lambda *a, **k: None))
    assert "off" in bot.command("scalp_start")
    bot.scalper = env.sc
    assert "STARTED" in bot.command("scalp_start") and env.sc.running
    assert "STOPPED" in bot.command("scalp_stop") and not env.sc.running
