"""Total risk limit across the gold robot and the multi-market robot."""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.config import load_settings
from app.engine.robot import Robot
from app.execution.mt5_executor import OrderBook
from app.execution.order_intent import IntentType, OrderIntent
from app.market.providers.base import Tick
from app.risk.portfolio import PortfolioRisk, total_risk_percent

T = datetime(2026, 11, 20, 12, tzinfo=timezone.utc)


def test_setting():
    assert total_risk_percent({}) == 3.0 and total_risk_percent({"TOTAL_RISK_PERCENT": "off"}) == 0.0
    assert total_risk_percent({"TOTAL_RISK_PERCENT": "5"}) == 5.0 and total_risk_percent({"TOTAL_RISK_PERCENT": "x"}) == 3.0


def approvals_with(n_open, risk=10.0):
    props = {k: {"id": k, "symbol": f"M{k}", "side": "BUY", "status": "OPEN", "risk_per_trade": risk} for k in range(n_open)}
    return SimpleNamespace(proposals=props, cfg=SimpleNamespace(risk=risk))


def test_open_trades_count_against_the_equity_cap():
    book = OrderBook()
    book.set_account({"equity": 1000.0})                     # 3 % = 30
    pr = PortfolioRisk(3.0, book, approvals_fn=lambda: approvals_with(2))
    assert pr.open_risk() == 20.0 and pr.check(10.0, "a third") is None
    why = pr.check(10.01, "a bigger one")
    assert why and "total risk limit" in why and "30.00" in why
    assert PortfolioRisk(0.0, book, approvals_fn=lambda: approvals_with(9)).check(1e6, "x") is None   # off
    snap = pr.snapshot()
    assert snap["cap"] == 30.0 and snap["used_pct"] == pytest.approx(66.7) and len(snap["items"]) == 2


def demo_robot(book):
    s = load_settings("assistant", env={}, overrides={"market": {"provider": "BRIDGE"}, "execution": {"mode": "MT5_DEMO"},
                                                     "risk": {"risk_percent": 0}})
    import app.execution.mt5_executor as mx
    r = Robot(s, mode="PAPER")
    r.executor.book = book
    r.last_tick = Tick("XAUUSD", T, 2000.0, 2000.3)
    return r


def test_the_gold_robot_is_refused_when_the_total_would_pass_the_cap():
    book = OrderBook()
    book.set_account({"demo": True, "trade_allowed": True, "equity": 1000.0, "balance": 1000.0})
    r = demo_robot(book)
    pr = PortfolioRisk(3.0, book, robot_fn=lambda: r, approvals_fn=lambda: approvals_with(1))   # 10 already at risk
    r.executor.portfolio_check = pr.check_robot_intent

    def intent(stop):
        return OrderIntent(IntentType.OPEN_BASKET, "XAUUSD", "BUY", 0.01, "plan", T, None, None, None,
                           {"exits": {"side": "BUY", "stop": stop, "target": 2100.0}})
    assert pr.robot_intent_risk(intent(1980.0)) == pytest.approx(20.3)      # (2000.3 - 1980) x 1 USD per 0.01 lot
    r.executor.submit(intent(1980.3), T)                                     # 20 + 10 = 30: fits exactly
    assert book.fetch() and not r.executor.rejected
    r.executor.submit(intent(1970.0), T)                                     # 30.3 + 10: too much
    (_, why), = r.executor.rejected
    assert "total risk limit" in why and len(book.open_orders()) == 1


def test_an_open_robot_basket_counts_with_its_stop():
    book = OrderBook()
    r = demo_robot(book)
    from tests.test_plan_exits import assistant_driver, plan_report
    d = assistant_driver(plan_report())                                      # BUY at 2000, stop 1990
    d.bar(2000.0, "BUY")
    d.tick(2000.0)
    pr = PortfolioRisk(3.0, book, robot_fn=lambda: d.robot)
    risk = pr.robot_risk()
    # 0.02 lot (0.25% of the 10,000 paper equity at a 10 $ stop): about 20.4 at risk
    assert risk == pytest.approx(20.4, abs=0.4) and pr.items()[0]["source"] == "gold robot"


def test_approval_refused_by_the_total_limit():
    from tests.test_approvals import ApprovalConfig, ApprovalManager, FakeExecutor, NOW, report, watch_with
    import app.approvals.manager as mgr
    book = OrderBook(clock=lambda: NOW.timestamp())
    book.set_account({"demo": True, "features": ["approvals"], "equity": 300.0})     # 3 % = 9 < 10 per trade
    m = ApprovalManager(ApprovalConfig(), book=book, watch=watch_with(), executor_fn=lambda: FakeExecutor(),
                        clock=lambda: NOW.timestamp(), path=None)
    orig = mgr.Assistant
    mgr.Assistant = lambda conf: SimpleNamespace(analyze=lambda f, sp, tf: report())
    try:
        m.portfolio = PortfolioRisk(3.0, book, approvals_fn=lambda: m)
        p = m.scan()[0]
        with pytest.raises(mgr.ApprovalError, match="total risk limit"):
            m.approve(p["id"])
        assert book.fetch() == []
    finally:
        mgr.Assistant = orig
