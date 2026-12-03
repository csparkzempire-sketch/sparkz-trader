"""Phase F drills, automated: MT5 goes silent (PC asleep, terminal closed, bridge stopped) -> no robot opens a trade;
MT5 comes back -> trading resumes by itself; the emergency stop blocks everything and cancels what was waiting."""

from types import SimpleNamespace

import pytest

import app.execution.mt5_executor as mx
from app.config import load_settings
from app.execution.mt5_executor import MT5BridgeExecutor, OrderBook
from app.market.instruments import get_instrument
from app.scalper.robot import ScalpConfig, ScalpRobot
from tests.test_approvals import setup  # noqa: F401  (fixture)


class Clock:
    t = 1_000_000.0

    def __call__(self):
        return self.t


GOOD = {"demo": True, "trade_allowed": True, "connected": True, "symbol_tradable": True, "tick_age_seconds": 1.0,
        "equity": 10_000.0, "balance": 10_000.0, "features": ["approvals", "scalper"]}


def test_disconnect_drill_every_robot_refuses_then_recovers(setup):
    clock = Clock()
    book = OrderBook(clock=clock)
    s = load_settings("assistant_daily", env={"MARKET_DATA_PROVIDER": "BRIDGE", "EXECUTION_MODE": "MT5_DEMO"})
    ex = MT5BridgeExecutor(get_instrument("XAUUSD"), s, book)
    sc = ScalpRobot(ScalpConfig(), book=book, executor_fn=lambda: ex, clock=clock, path=None,
                    store=SimpleNamespace(symbol=None))
    book.set_account(GOOD)
    assert ex.account_problem() is None and sc.problem() is None
    # 1. MT5 goes silent: after ACCOUNT_TTL seconds without a report, nothing may open
    clock.t += mx.ACCOUNT_TTL + 1
    assert "no recent account report" in ex.account_problem() and "no recent report" in sc.problem()
    # 2. MT5 open but disconnected from the broker, or prices frozen
    book.set_account({**GOOD, "connected": False})
    assert "not connected" in ex.account_problem()
    book.set_account({**GOOD, "tick_age_seconds": 400})
    assert "s old" in ex.account_problem()
    # 3. back to normal: trading resumes by itself
    book.set_account(GOOD)
    assert ex.account_problem() is None and sc.problem() is None
    # the multi-market robot refuses an approval while the bridge is silent
    m = setup.m
    p = m.scan()[0]
    setup.t[0] += 10_000
    with pytest.raises(Exception, match="bridge|report|price"):
        m.approve(p["id"])


def test_emergency_drill_is_covered():
    """The emergency stop itself (blocks new orders, cancels waiting ones, closes SPARKZ trades on request) is
    drilled in tests/test_mobile.py::test_emergency_stop_cancels_waiting_orders_and_can_close_sparkz_trades and the
    pause across restarts in tests/test_control.py."""
    import tests.test_control as tc
    import tests.test_mobile as tm
    assert hasattr(tm, "test_emergency_stop_cancels_waiting_orders_and_can_close_sparkz_trades")
    assert hasattr(tc, "test_pause_both_robots_saved_across_a_restart")
