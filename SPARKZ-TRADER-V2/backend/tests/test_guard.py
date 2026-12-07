"""Trade guard (BUY/SELL-only, margin level), closing one SPARKZ position, and the split-exit study's replay."""

from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from app.execution.mt5_executor import OrderBook
from app.positions import PositionError, close_newest, close_position, collect_results, list_positions
from app.risk.guard import TradeGuard


def book_with(equity=10_000.0, margin=0.0, features=("approvals", "scalper", "close_any"), **acc):
    b = OrderBook()
    b.set_account({"demo": True, "equity": equity, "margin": margin, "features": list(features), "symbol": "XAUUSDm",
                   "positions": [], "approved_positions": [], "scalp_positions": [], **acc})
    return b


def test_direction_modes_refuse_the_other_side_only():
    g = TradeGuard(book_with(), "buy_only")
    assert "BUY-only" in g.check("SELL", "XAUUSD") and g.check("BUY", "XAUUSD") is None
    g.direction = "sell_only"
    assert "SELL-only" in g.check("BUY", "XAUUSD") and g.check("SELL") is None
    g.direction = "auto"
    assert g.check("BUY") is None and g.check("SELL") is None


def test_margin_guard_refuses_a_trade_that_would_drop_the_level_below_the_minimum():
    g = TradeGuard(book_with(equity=10_000, margin=500), min_level=1000)          # level 2000 %
    assert g.check("BUY") is None
    assert g.check("BUY", extra_margin=400) is None                              # 10000 / 900 = 1111 %
    why = g.check("BUY", extra_margin=600)                                       # 10000 / 1100 = 909 %
    assert why and "margin guard" in why and "909%" in why
    g.min_level = 0
    assert g.check("BUY", extra_margin=60_000) is None                           # 0 = off
    assert TradeGuard(OrderBook(), min_level=1000).check("BUY") is None           # no MT5 report: not this check's call


def test_margin_alert_closes_the_newest_position_once_a_minute_and_tells():
    t = [1000.0]
    told, closed = [], []
    g = TradeGuard(book_with(equity=1000, margin=500), alert_level=300, clock=lambda: t[0])   # level 200 %
    g.notify, g.close_newest = told.append, lambda: closed.append(1) or "#9 BUY 0.02 XAUUSD"
    a = g.watch()
    assert a["level"] == 200.0 and closed == [1] and "200%" in told[0] and "#9" in told[0]
    t[0] += 30
    g.watch()
    assert closed == [1]                                                          # not twice within a minute
    t[0] += 31
    g.watch()
    assert closed == [1, 1]
    ok = TradeGuard(book_with(equity=10_000, margin=500), alert_level=300)
    ok.close_newest = lambda: pytest.fail("must not close above the alert level")
    assert ok.watch() is None


def test_from_env_and_settings_change_the_guard():
    g = TradeGuard.from_env(None, {"TRADE_DIRECTION": "SELL-ONLY", "MARGIN_MIN_LEVEL": "off", "MARGIN_ALERT_LEVEL": "250"})
    assert (g.direction, g.min_level, g.alert_level) == ("sell_only", 0.0, 250.0)
    assert TradeGuard.from_env(None, {}).snapshot()["min_level"] == 1000
    from app.settings_store import SettingsError, SettingsStore
    S = SimpleNamespace(runner=None, portfolio=None, scalper=None, approvals=None, approval_bot=None, guard=TradeGuard(None))
    st = SettingsStore(S, path=None, env={})
    st.apply({"TRADE_DIRECTION": "buy only", "MARGIN_ALERT_LEVEL": 400}, save=False)
    assert S.guard.direction == "buy_only" and S.guard.alert_level == 400
    assert st.current()["TRADE_DIRECTION"] == "buy_only"
    with pytest.raises(SettingsError):
        st.apply({"TRADE_DIRECTION": "both"}, save=False)


def _positions_book(**kw):
    return book_with(positions=[{"ticket": 101, "side": "BUY", "volume": 0.02, "price_open": 3573.0, "profit": 1.5}],
                     approved_positions=[{"ticket": 205, "symbol": "EURUSDm", "side": "SELL", "volume": 0.05,
                                          "price_open": 1.1, "profit": -2.0}],
                     scalp_positions=[{"ticket": 300, "symbol": "XAUUSDm", "side": "BUY", "volume": 0.01,
                                       "price_open": 3572.0, "profit": 0.3}], **kw)


def test_positions_are_listed_newest_first_and_one_closes_alone():
    b = _positions_book()
    pos = list_positions(b)
    assert [p["ticket"] for p in pos] == [300, 205, 101]
    assert pos[2]["symbol"] == "XAUUSDm" and pos[2]["source"] == "gold robot"
    r = close_position(101, b, via="test")
    assert r["closing"] and r["source"] == "gold robot"
    o = b.open_orders(owner="manual")
    assert len(o) == 1 and o[0]["kind"] == "CLOSE_TICKET" and o[0]["ticket"] == 101 and o[0]["any"] is True
    assert close_position(101, b)["message"] == "already closing"                 # never sent twice
    with pytest.raises(PositionError):
        close_position(999, b)                                                    # not a SPARKZ position
    assert close_newest(b).startswith("#300")                                     # the margin guard's pick
    b.report({"id": o[0]["id"], "status": "FILLED", "price": 3574.0, "message": "closed"})
    assert collect_results(b)[-1]["ticket"] == 101


def test_an_approved_trade_closes_through_its_proposal_and_an_old_bridge_is_refused():
    b = _positions_book()
    calls = []
    appr = SimpleNamespace(proposals={7: {"id": 7, "ticket": 205, "status": "OPEN"}},
                           close=lambda pid, via: calls.append(pid))
    r = close_position(205, b, appr)
    assert calls == [7] and "multi-market" in r["message"] and not b.open_orders(owner="manual")
    old = _positions_book(features=["approvals", "scalper"])
    with pytest.raises(PositionError, match="older version"):
        close_position(101, old)


def test_bridge_closes_any_sparkz_position_only_when_asked_and_never_others():
    from tests.test_approvals import FakeMT5, mt, trader
    m = FakeMT5()
    m.positions = [SimpleNamespace(ticket=5, magic=mt.MAGIC, symbol="XAUUSDm", type=0, volume=0.02),
                   SimpleNamespace(ticket=8, magic=mt.MAGIC_SCALP, symbol="XAUUSDm", type=1, volume=0.01),
                   SimpleNamespace(ticket=9, magic=123, symbol="XAUUSDm", type=0, volume=1.0)]
    t = trader(m)
    assert "already closed" in t.execute({"id": 1, "kind": "CLOSE_TICKET", "ticket": 5, "age_seconds": 0})["message"]
    r = t.execute({"id": 2, "kind": "CLOSE_TICKET", "ticket": 5, "any": True, "age_seconds": 0})
    assert r["status"] == "FILLED" and m.sent[-1]["position"] == 5 and m.sent[-1]["magic"] == mt.MAGIC
    r = t.execute({"id": 3, "kind": "CLOSE_TICKET", "ticket": 8, "any": True, "age_seconds": 0})
    assert r["status"] == "FILLED" and m.sent[-1]["type"] == 0                   # a SELL closes with a BUY
    n = len(m.sent)
    assert "already closed" in t.execute({"id": 4, "kind": "CLOSE_TICKET", "ticket": 9, "any": True,
                                          "age_seconds": 0})["message"] and len(m.sent) == n   # not SPARKZ: untouched


def test_split_exit_replay_rules():
    from app.research.scale_out import PLANS, replay
    t = pd.date_range("2025-01-01", periods=6, freq="1h", tz="UTC")
    def bars(rows):
        return pd.DataFrame({"timestamp": t[:len(rows)], "open": [r[0] for r in rows], "high": [r[1] for r in rows],
                             "low": [r[2] for r in rows], "close": [r[3] for r in rows]})
    up = bars([(100, 100.5, 99.8, 100.4), (100.4, 101.2, 100.3, 101.1), (101.1, 102.3, 101.0, 102.2)])
    assert replay(up, t[0], 1, 100, 99, PLANS["single"]) == pytest.approx(2.0)          # 2R target
    assert replay(up, t[0], 1, 100, 99, PLANS["halves"]) == pytest.approx(1.5)          # 1R + 2R halves
    both = bars([(100, 102.5, 98.5, 100)])                                               # stop and target together
    assert replay(both, t[0], 1, 100, 99, PLANS["single"]) == pytest.approx(-1.0)       # stop first
    gap = bars([(100, 100.2, 99.9, 100), (98.0, 98.5, 97.5, 98.2)])
    assert replay(gap, t[0], 1, 100, 99, PLANS["single"]) == pytest.approx(-2.0)        # gap: filled at the open
    # thirds: 1R and 2R parts, then the last third trails 1R behind the best close and stops out there
    run = bars([(100, 101.1, 99.9, 101.0), (101, 102.1, 100.9, 102.0), (102, 103.1, 101.9, 103.0),
                (103, 103.0, 101.5, 101.8)])
    r = replay(run, t[0], 1, 100, 99, PLANS["thirds_trail"])
    assert r == pytest.approx((1 + 2 + 2) / 3)                                         # trail at 103 - 1 = 102
