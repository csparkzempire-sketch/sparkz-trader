"""The demo scalping robot: analysis -> cycle -> doubling adds with the stop moved up -> end -> next lot; the
demo-only lock on both sides; Start / Stop / pause; and the bridge's SCALP_OPEN / SCALP_CLOSE."""

from types import SimpleNamespace

import pandas as pd
import pytest

from app.execution.mt5_executor import OrderBook
from app.market.watch import WatchStore
from app.scalper.robot import ScalpConfig, ScalpRobot
from app.scalper.signals import SignalCfg, decide, features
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


def patch(sc, clock, side):
    """The analysis itself is tested below (signals.decide); here a fixed decision, one per 5m candle."""
    sc.frames = lambda: {"5m": pd.DataFrame({"timestamp": [int(clock.t // 300)]})}
    sc.analyse = lambda f=None: {"side": side, "trend": side, "reason": "trend UP; pullback to support confirmed: BUY"
                                 if side == 1 else "trend DOWN; pullback to resistance confirmed: SELL",
                                 "stop": 2650.0 - side * 3, "tp": 2650.0 + side * 6}
    sc.trend_against = lambda d: False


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
    sc = ScalpRobot(ScalpConfig(mode="ladder"), book=book, watch=w, executor_fn=lambda: ex, clock=clock,
                    path=tmp_path / "s.json")
    patch(sc, clock, 1)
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


def candles(closes, start="2026-10-01", freq="15min", wick=0.6):
    ts = pd.date_range(start, periods=len(closes), freq=freq, tz="UTC")
    opens = [closes[0]] + list(closes[:-1])
    return pd.DataFrame({"timestamp": ts, "open": opens, "high": [max(o, c) + wick for o, c in zip(opens, closes)],
                         "low": [min(o, c) - wick for o, c in zip(opens, closes)], "close": closes})


def zigzag(n, drift, swing=3.0, period=8):
    """A trending series with pullbacks (higher highs and higher lows when drift > 0)."""
    import math
    return [2600 + drift * i + swing * math.sin(2 * math.pi * i / period) for i in range(n)]


def test_follows_the_trend_and_waits_in_consolidation():
    up15 = features(candles(zigzag(200, 0.8)), "15m").iloc[-1]
    up1h = features(candles(zigzag(200, 2.0), freq="1h"), "1h").iloc[-1]
    dn15 = features(candles(zigzag(200, -0.8)), "15m").iloc[-1]
    dn1h = features(candles(zigzag(200, -2.0), freq="1h"), "1h").iloc[-1]
    flat15 = features(candles(zigzag(200, 0.0, swing=0.5)), "15m").iloc[-1]
    from app.scalper.signals import trend
    assert trend(up15, up1h)[0] == 1 and trend(dn15, dn1h)[0] == -1
    assert trend(up15, dn1h)[0] == 0 and "no clear trend" in trend(up15, dn1h)[1]      # timeframes disagree: wait
    d, why = trend(flat15, up1h)
    assert d == 0


def test_entry_needs_a_pullback_to_support_and_a_confirmation_candle():
    cfg = SignalCfg(adx_min=0)
    r15 = {"e20": 2650.0, "e50": 2640.0, "atr": 4.0, "adx": 30.0, "st_trend": 1, "st_sl": 2640.0, "st_sh": 2660.0,
           "close": 2655.0}
    r1h = {"e20": 2645.0, "e50": 2630.0, "close": 2655.0}
    far = candles([2660, 2661, 2662, 2663], freq="5min", wick=0.3)                         # never came back
    assert decide(far, r15, r1h, cfg)["side"] == 0 and "pullback" in decide(far, r15, r1h, cfg)["reason"]
    dip = candles([2655, 2652, 2650.5, 2653.5], freq="5min", wick=0.3)                     # dip to EMA20, bullish close
    res = decide(dip, r15, r1h, cfg)
    assert res["side"] == 1 and res["stop"] < 2650.2 and res["tp"] > 2653.5 and "BUY" in res["reason"]
    no_confirm = candles([2655, 2652, 2650.5, 2650.4], freq="5min", wick=0.3)
    assert decide(no_confirm, r15, r1h, cfg)["side"] == 0
    broken = candles([2655, 2645, 2638, 2652], freq="5min", wick=0.3)                      # closed below the swing low
    assert "structure not intact" in decide(broken, r15, r1h, cfg)["reason"]
    # a downtrend never buys: the same dip is not a buy signal
    r15d = {**r15, "st_trend": -1, "e20": 2640.0, "e50": 2650.0}
    r1hd = {"e20": 2630.0, "e50": 2645.0, "close": 2625.0}
    assert decide(dip, r15d, r1hd, cfg)["side"] != 1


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
    # after a loss: a pause before the next cycle
    e.clock.t += 300
    e.sc.tick()
    assert e.book.open_orders(None) == [] and "pause after a losing cycle" in e.sc.status
    e.clock.t += 31 * 60
    quote(e.w, 2650.0)                                       # fresh price and account report after the wait
    report(e)
    e.sc.tick()
    assert e.book.open_orders(None)[0]["kind"] == "SCALP_OPEN"


def test_trend_change_closes_the_cycle(env):
    e = env
    e.sc.start()
    e.sc.tick()
    fill(e, 2650.3, 0.01, 701)
    e.sc.tick()
    e.sc.trend_against = lambda d: True
    e.sc.tick()
    o = e.book.fetch()[0]
    assert o["kind"] == "SCALP_CLOSE" and "trend changed" in e.sc.cycle["close_reason"]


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
    e.sc.cycle = None
    e.sc.inflight = None
    e.book.cancel_queued("scalper")
    e.sc.tick()                                              # same 5m candle: analysed once
    assert e.book.open_orders(None) == []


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
    sc = ScalpRobot(ScalpConfig(mode="ladder"), book=e.book, watch=w, executor_fn=lambda: e.ex, clock=e.clock,
                    path=tmp_path / "x.json")
    patch(sc, e.clock, -1)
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
    again = ScalpRobot(ScalpConfig(mode="ladder"), book=e.book, watch=e.w, executor_fn=lambda: e.ex, clock=e.clock, path=tmp_path / "s.json")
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


# ------------------------------------------------------------------ press mode (the user's strategy)
@pytest.fixture
def press(env, tmp_path):
    e = env
    sc = ScalpRobot(ScalpConfig(), book=e.book, watch=e.w, executor_fn=lambda: e.ex, clock=e.clock,
                    path=tmp_path / "p.json", store=SimpleNamespace(symbol=None))
    patch(sc, e.clock, 1)
    sc.press_check = lambda d: None                      # the market still agrees (tested below)
    sc.m1_trend = lambda: 1
    e.sc = sc
    return e


def closed_leg(e, closed):
    for _ in range(2):
        report(e, closed=closed)
        e.sc.tick()


def test_press_takes_small_profits_and_doubles_until_the_market_turns(press):
    e = press
    assert e.sc.cfg.mode == "press"
    e.sc.start()
    e.sc.tick()
    o = fill(e, 2650.3, 0.01, 801)
    assert (o["volume"], o["sl"], o["tp"]) == (0.01, 2647.3, 2651.8)      # 1.5 $ take profit, 3 $ stop
    e.sc.tick()
    quote(e.w, 2652.0)
    closed_leg(e, {"801": 1.5})                                           # MT5 took the profit
    o2 = fill(e, 2652.3, 0.02, 802)
    assert (o2["volume"], o2["leg"], o2["tp"]) == (0.02, 1, 2653.8)
    e.sc.tick()
    closed_leg(e, {"801": 1.5, "802": 3.0})
    o3 = fill(e, 2652.3, 0.04, 803)
    assert o3["volume"] == 0.04
    e.sc.tick()
    e.sc.press_check = lambda d: "change of character (CHoCH) on the 1-minute structure"
    closed_leg(e, {"801": 1.5, "802": 3.0, "803": 6.0})
    h = e.sc.history[-1]
    assert e.sc.cycle is None and h["profit"] == 10.5 and h["wins"] == 3 and "CHoCH" in h["close_reason"]
    assert e.sc.lot == 0.01                                               # the next run starts at 0.01 again


def test_press_stop_loss_ends_the_run_and_a_turn_closes_the_open_trade(press):
    e = press
    e.sc.start()
    e.sc.tick()
    fill(e, 2650.3, 0.01, 901)
    e.sc.tick()
    closed_leg(e, {"901": 1.5})
    fill(e, 2650.3, 0.02, 902)
    e.sc.tick()
    closed_leg(e, {"901": 1.5, "902": -6.6})                              # the 0.02 trade hit its stop
    h = e.sc.history[-1]
    assert h["profit"] == -5.1 and h["close_reason"] == "stop loss" and e.sc.lot == 0.01
    # a new run; the 1-minute structure turns against it while a trade is open: closed at once
    e.clock.t += 31 * 60
    quote(e.w, 2650.0)
    report(e)
    e.sc.tick()
    fill(e, 2650.3, 0.01, 950)
    e.sc.tick()
    e.sc.m1_trend = lambda: -1
    e.sc.tick()
    assert e.book.fetch()[0]["kind"] == "SCALP_CLOSE" and "change of character" in e.sc.cycle["close_reason"]


def test_press_checks_time_trend_structure_and_seconds(press, tmp_path):
    e = press
    sc = ScalpRobot(ScalpConfig(), book=e.book, watch=e.w, executor_fn=lambda: e.ex, clock=e.clock,
                    path=tmp_path / "q.json", store=SimpleNamespace(symbol=None))
    sc.cycle = {"t0": e.clock.t, "d": 1}
    sc.frames = lambda: {"5m": pd.DataFrame(), "15m": pd.DataFrame(), "1h": pd.DataFrame()}
    sc.m1_trend = lambda: 1
    sc.ticks.extend([(e.clock.t - 20, 2650.0), (e.clock.t, 2650.6)])
    assert sc.press_check(1) is None
    sc.ticks.append((e.clock.t + 1, 2649.0))                              # the last seconds fell
    assert "seconds" in sc.press_check(1)
    sc.m1_trend = lambda: -1
    assert "CHoCH" in sc.press_check(1)
    e.clock.t += 31 * 60
    assert "time limit" in sc.press_check(1)


# ------------------------------------------------------------------ many markets
def test_many_markets_each_with_its_own_orders_comments_and_limit(env, tmp_path):
    from app.scalper.robot import ScalpManager, MARKET_BLOCK, ORDER_BASE
    e = env
    e.w.push("EURUSDm", {"bid": 1.0850, "ask": 1.0851}, {})
    e.w.push("BTCUSDm", {"bid": 90000.0, "ask": 90010.0}, {})
    m = ScalpManager(ScalpConfig(max_markets=2), book=e.book, watch=e.w, executor_fn=lambda: e.ex, clock=e.clock,
                     data_dir=tmp_path, store=SimpleNamespace(symbol=None))
    assert m.symbols() == ["XAUUSD", "BTCUSD", "EURUSD"]                 # gold first, then every watched market
    for s in m.symbols():
        r = m._robot(s)
        patch(r, e.clock, 1)
        r.press_distances = lambda: (1.5, 3.0)
    m.start()
    m.tick()
    orders = e.book.fetch()
    assert len(orders) == 2                                             # SCALP_MAX_MARKETS = 2 runs at once
    by = {o["symbol"]: o for o in orders}
    assert by["XAUUSDm"]["comment"] == "SPARKZ-S1" and by["XAUUSDm"]["id"] == ORDER_BASE + 1
    other = [o for o in orders if o["symbol"] != "XAUUSDm"][0]
    assert other["comment"].startswith("SPARKZ-S") and other["comment"] != "SPARKZ-S1"
    assert other["id"] > ORDER_BASE + MARKET_BLOCK - 1
    assert "markets already have a run open" in m.robots["EURUSD"].status
    snap = m.snapshot()
    assert snap["running"] and len(snap["markets"]) == 3 and len(snap["cycles_open"]) == 2
    m.paused = True
    assert all(r.paused for r in m.robots.values())
    assert m.cancel_queued() == 0 and m.stop()["running"] is False


def test_press_distances_are_dollars_on_gold_and_atr_elsewhere(env, tmp_path):
    e = env
    idx = pd.date_range(end=pd.Timestamp("2026-10-01 11:55", tz="UTC"), periods=60, freq="5min")
    e.w.push("EURUSDm", {"bid": 1.085, "ask": 1.0851},
             {"5m": [{"time": t.isoformat(), "open": 1.085, "high": 1.0855, "low": 1.0845, "close": 1.085} for t in idx]})
    eu = ScalpRobot(ScalpConfig(symbol="EURUSD"), book=e.book, watch=e.w, path=None, store=SimpleNamespace(symbol=None))
    tp, sl = eu.press_distances()
    assert tp == pytest.approx(0.4 * 0.001, rel=0.2) and sl == pytest.approx(2 * tp)
    assert ScalpRobot(ScalpConfig(), book=e.book, watch=e.w, path=None, store=SimpleNamespace(symbol=None)).press_distances() == (1.5, 3.0)
