"""The assistant robot trades its plan: the plan's stop loss and take profit are the exits, set in MT5 too."""

import importlib.util
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.config import load_settings
from app.execution.mt5_executor import MT5BridgeExecutor, OrderBook
from app.execution.order_intent import IntentType, OrderIntent
from app.market.instruments import get_instrument
from tests.conftest import T0, Driver


def plan_report(side="BUY", entry=2000.0, stop=1990.0, target=2020.0):
    return {"action": side, "confidence_pct": 80.0, "higher_timeframe_bias": "BULLISH", "reasons": ["test"],
            "plan": {"action": side, "strategy": "trend_following", "tf": "15m", "entry": entry, "stop": stop,
                     "target": target}}


def assistant_driver(report, **assistant):
    s = load_settings("assistant", env={}, overrides={"assistant": assistant} if assistant else None)
    d = Driver(s)
    d.robot.strategy.assistant_fn = lambda: report
    return d


def test_the_plan_take_profit_closes_the_trade():
    d = assistant_driver(plan_report())
    d.bar(2000.0, "BUY")
    d.tick(2000.0)
    b = d.basket
    assert b is not None and (b.plan_stop, b.plan_target) == (1990.0, 2020.0)
    assert b.target_exit_price(None, 0) == 2020.0 and b.stop_exit_price(None, 0) == 1990.0
    d.path(2010.0, 2019.0)
    assert d.basket is not None                                   # not yet
    d.path(2021.0, 2021.0)
    assert d.basket is None and d.robot.completed[-1].close_reason == "TARGET"


def test_the_plan_stop_loss_closes_the_trade():
    d = assistant_driver(plan_report(side="SELL", stop=2010.0, target=1980.0))
    d.bar(2000.0, "SELL")
    d.tick(2000.0)
    d.path(2005.0, 2011.0, 2011.0)
    assert d.basket is None and d.robot.completed[-1].close_reason == "LOSS_LIMIT"


def test_time_limit_closes_a_trade_that_reached_neither():
    d = assistant_driver(plan_report())                          # preset: 8 hours
    d.bar(2000.0, "BUY")
    d.tick(2000.0)
    d.tick(2001.0, seconds=3600)
    assert d.basket is not None
    d.tick(2001.0, seconds=8 * 3600)
    d.tick(2001.0)
    assert d.basket is None and d.robot.completed[-1].close_reason == "TIME_STOP"


def test_plan_exits_off_or_a_plan_on_the_wrong_side_keeps_the_robot_limits():
    d = assistant_driver(plan_report(), use_plan_exits=False)
    d.bar(2000.0, "BUY")
    d.tick(2000.0)
    assert d.basket.plan_stop is None
    d2 = assistant_driver(plan_report(stop=2005.0))              # stop above the price for a BUY: not used
    d2.bar(2000.0, "BUY")
    d2.tick(2000.0)
    assert d2.basket.plan_stop is None and d2.basket.plan_target is None


def test_mt5_order_carries_the_plan_sl_and_tp():
    s = load_settings("assistant", env={"MARKET_DATA_PROVIDER": "BRIDGE", "EXECUTION_MODE": "MT5_DEMO"})
    book = OrderBook()
    book.set_account({"demo": True, "trade_allowed": True, "equity": 1000.0, "balance": 1000.0})
    ex = MT5BridgeExecutor(get_instrument("XAUUSD"), s, book)
    it = OrderIntent(IntentType.OPEN_BASKET, "XAUUSD", "BUY", 0.01, "plan", T0, None, None, None,
                     {"exits": {"side": "BUY", "stop": 1990.0, "target": 2020.0}})
    ex.submit(it, T0)
    o = book.fetch()[0]
    assert (o["sl_price"], o["tp_price"]) == (1990.0, 2020.0) and o["protective_distance"] > 0


SPEC = importlib.util.spec_from_file_location("mt5_trader_pe", Path(__file__).resolve().parents[2] / "bridge" / "mt5_trader.py")
mt = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mt)


class FakeMT5:
    ACCOUNT_TRADE_MODE_DEMO, POSITION_TYPE_BUY = 0, 0

    def __init__(self, refuse_first=False):
        self.sent, self.refuse_first = [], refuse_first

    def symbol_info(self, s): return SimpleNamespace(digits=2, filling_mode=1)
    def symbol_info_tick(self, s): return SimpleNamespace(bid=2000.0, ask=2000.3)
    def account_info(self): return SimpleNamespace(trade_mode=0, trade_allowed=True)
    def terminal_info(self): return SimpleNamespace(trade_allowed=True)
    def last_error(self): return (1, "x")
    def positions_get(self, **kw): return ()

    def order_send(self, req):
        self.sent.append(dict(req))
        if self.refuse_first and len(self.sent) == 1:
            return SimpleNamespace(retcode=mt.INVALID_STOPS, comment="Invalid stops")
        return SimpleNamespace(retcode=10009, price=req["price"], volume=req["volume"], order=1, comment="done")


def order(**kw):
    return {"id": 1, "kind": "OPEN", "side": "BUY", "volume": 0.01, "protective_distance": 120.0, "age_seconds": 0, **kw}


def test_bridge_sets_sl_and_tp_in_mt5():
    m = FakeMT5()
    r = mt.Trader(m, "XAUUSDm", "http://x", "t", post=None, get=None, log=lambda s: None).execute(
        order(sl_price=1990.0, tp_price=2020.0))
    assert r["status"] == "FILLED" and (m.sent[0]["sl"], m.sent[0]["tp"]) == (1990.0, 2020.0)


@pytest.mark.parametrize("kw, sl, tp", [
    ({}, 1880.3, None),                                          # an older server: protective stop only
    ({"sl_price": 2001.0, "tp_price": 2020.0}, 1880.3, 2020.0),  # the stop is already passed: protective stop
])
def test_bridge_falls_back_to_the_protective_stop(kw, sl, tp):
    m = FakeMT5()
    mt.Trader(m, "XAUUSDm", "http://x", "t", post=None, get=None, log=lambda s: None).execute(order(**kw))
    assert m.sent[0]["sl"] == sl and m.sent[0].get("tp") == tp


def test_bridge_retries_without_levels_mt5_refuses():
    m = FakeMT5(refuse_first=True)
    r = mt.Trader(m, "XAUUSDm", "http://x", "t", post=None, get=None, log=lambda s: None).execute(
        order(sl_price=1999.0, tp_price=2000.5))
    assert r["status"] == "FILLED" and len(m.sent) == 2 and "tp" not in m.sent[1] and m.sent[1]["sl"] == 1880.3
