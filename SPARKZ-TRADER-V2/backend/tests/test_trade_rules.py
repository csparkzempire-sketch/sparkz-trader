"""Phase C trade rules: lot size from the current equity (0.25 %, never above 0.5 %), 2 trades per session, a pause
after 2 losses in a row, no trade without a stop, grids refused in MT5, and the indicator table."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from app.config import load_settings
from app.execution.order_intent import IntentType, OrderIntent
from app.market.instruments import get_instrument
from app.risk.drawdown import DrawdownTracker
from app.risk.risk_manager import RiskContext, RiskManager, session_of

NOW = datetime(2026, 12, 2, 9, 30, tzinfo=timezone.utc)                 # London session


def rm(**risk):
    s = load_settings("assistant_daily", env={}, overrides={"risk": risk} if risk else None)
    return RiskManager(s, get_instrument("XAUUSD"), DrawdownTracker(s.risk.initial_capital))


def ctx(equity=10_000.0, price=4000.0, broker=None, **kw):
    return RiskContext(equity, price, 0, 0.0, 0.0, 10, 0, None, True, broker_equity=broker, now=NOW,
                       session=session_of(NOW), **kw)


def opening(stop=None):
    meta = {"exits": {"stop": stop, "target": 4400.0}} if stop is not None else {}
    return OrderIntent(IntentType.OPEN_BASKET, "XAUUSD", "BUY", 0.01, "test", NOW, None, None, None, meta)


def test_lot_size_comes_from_the_current_equity():
    m = rm()
    d = m.check(opening(stop=3990.0), ctx())                         # 10 $ stop: 0.25% of 10,000 = 25 -> 0.02 lot
    assert d.allowed and d.lots == pytest.approx(0.02) and d.risk_usd == pytest.approx(20.0)
    d = m.check(opening(stop=3990.0), ctx(broker=40_000.0))          # MT5's equity is used when trading through it
    assert d.lots == pytest.approx(0.10)
    d = m.check(opening(stop=3990.0), ctx(equity=4_000.0))           # the target is below 0.01: the smallest lot,
    assert d.allowed and d.lots == pytest.approx(0.01)               # 10 $ = 0.25% <= 0.5%


def test_a_wide_stop_that_breaks_the_maximum_is_skipped():
    m = rm()
    d = m.check(opening(stop=3800.0), ctx())                         # 200 $ at 0.01 lot = 2% of 10,000
    assert not d.allowed and d.code == "RISK_TOO_HIGH" and "2.00%" in d.detail and "0.5%" in d.detail
    d = m.check(opening(stop=3800.0), ctx(equity=50_000.0))          # 200 $ = 0.4% of 50,000: fits
    assert d.allowed and d.lots == pytest.approx(0.01)
    d = rm(max_risk_percent=3.0).check(opening(stop=3800.0), ctx())  # a higher maximum chosen in the settings
    assert d.allowed and d.lots == pytest.approx(0.01)


def test_two_trades_per_session_and_a_pause_after_two_losses():
    m = rm()
    assert m.check(opening(stop=3990.0), ctx(session_trades=1)).allowed
    d = m.check(opening(stop=3990.0), ctx(session_trades=2))
    assert d.code == "SESSION_LIMIT" and "London" in d.detail
    d = m.check(opening(stop=3990.0), ctx(loss_streak=2, streak_pause_until=NOW + timedelta(hours=3)))
    assert d.code == "LOSS_STREAK"
    after = m.check(opening(stop=3990.0), ctx(loss_streak=2, streak_pause_until=NOW - timedelta(minutes=1)))
    assert after.allowed and after.lots == pytest.approx(0.02)        # never larger after losses (no martingale)
    assert rm(max_consecutive_losses=0).check(opening(stop=3990.0), ctx(loss_streak=5, streak_pause_until=NOW + timedelta(hours=3))).allowed


def test_no_plan_stop_uses_the_loss_limit_and_never_trades_without_one():
    d = rm().check(opening(), ctx())                                 # assistant_daily loss limit 60 = 0.6% > 0.5%
    assert d.code == "RISK_TOO_HIGH"
    d = rm(max_basket_loss_usd=40).check(opening(), ctx())
    assert d.allowed and d.lots == pytest.approx(0.01) and d.risk_usd == 40
    off = rm(risk_percent=0).check(opening(), ctx())                 # sizing off: the preset's lots, no extra check
    assert off.allowed and off.lots is None


def test_sessions():
    assert session_of(datetime(2026, 12, 2, 3, tzinfo=timezone.utc)).endswith("Asia")
    assert session_of(datetime(2026, 12, 2, 13, tzinfo=timezone.utc)).endswith("New York")
    assert session_of(datetime(2026, 12, 2, 22, tzinfo=timezone.utc)).endswith("late")


def test_grids_adds_and_multipliers_are_refused_when_orders_go_to_mt5():
    env = {"MARKET_DATA_PROVIDER": "BRIDGE", "EXECUTION_MODE": "MT5_DEMO"}
    with pytest.raises(ValueError, match="refuses grids"):
        load_settings("atr_grid", env=env)
    assert load_settings("atr_grid", env={}).grid.mode.value == "ATR"          # backtests keep them
    assert load_settings("assistant_daily", env=env).execution.mode == "MT5_DEMO"
    with pytest.raises(ValueError, match="cannot be above"):
        load_settings("assistant_daily", env={"RISK_PERCENT": "1", "MAX_RISK_PERCENT": "0.5"})


def test_robot_counts_session_trades_and_the_losing_streak():
    from app.engine.robot import Robot
    r = Robot(load_settings("assistant_daily", env={}), mode="PAPER")
    loss = lambda h: SimpleNamespace(opened_at=NOW - timedelta(hours=h + 1), closed_at=NOW - timedelta(hours=h), pnl=-10.0)
    r.completed = [SimpleNamespace(opened_at=NOW - timedelta(days=3), closed_at=NOW - timedelta(days=2), pnl=30.0),
                   loss(20), loss(2)]
    c = r._risk_ctx(4000.0, NOW)
    assert c.loss_streak == 2 and c.streak_pause_until == NOW - timedelta(hours=2) + timedelta(hours=24)
    r.completed.append(SimpleNamespace(opened_at=NOW - timedelta(minutes=20), closed_at=NOW - timedelta(minutes=5), pnl=5.0))
    c = r._risk_ctx(4000.0, NOW)
    assert c.loss_streak == 0 and c.session_trades == 1 and c.session.endswith("London")
    assert r.trade_rules()["max_trades_per_session"] == 2


def test_the_bridge_order_carries_the_maximum_risk():
    from app.execution.mt5_executor import MT5BridgeExecutor, OrderBook
    s = load_settings("assistant_daily", env={"MARKET_DATA_PROVIDER": "BRIDGE", "EXECUTION_MODE": "MT5_DEMO"})
    book = OrderBook()
    ex = MT5BridgeExecutor(get_instrument("XAUUSD"), s, book)
    book.set_account({"demo": True, "trade_allowed": True, "equity": 10_000.0, "balance": 10_000.0})
    it = opening(stop=3990.0)
    it.meta["max_risk"] = 50.0
    ex.submit(it, NOW)
    assert book.open_orders()[0]["max_risk"] == 50.0


def test_indicator_table_reads_the_market():
    from app.market.indicator_table import table
    n = 300
    c = 2000 + np.arange(n) * 1.5 + 40 * np.sin(np.arange(n) / 5)            # an uptrend with pullbacks
    df = pd.DataFrame({"timestamp": pd.date_range("2026-01-01", periods=n, freq="1D", tz="UTC"), "open": c - 1,
                       "high": c + 3, "low": c - 3, "close": c})
    t = table(df)
    assert t["ema20"] > t["ema50"] > t["ema200"] and t["atr"] > 0 and t["bb_lower"] < t["price"] < t["bb_upper"] + 10
    assert any("above the EMA200" in x for x in t["read"]) and t["support"] is not None
    assert table(df.head(30)) is None
