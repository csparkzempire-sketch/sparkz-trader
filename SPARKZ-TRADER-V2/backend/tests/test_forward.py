"""Demo forward test: paper and demo trades per strategy, safety (demo only, fixed risk, no doubling), follow-up and
the scoreboard. No MT5: the order book is the real in-memory one."""

from __future__ import annotations

from app.execution.mt5_executor import OrderBook
from app.forward.runner import FORWARD_BASE, ForwardTest, settings

ENV = {"FORWARD_TEST": "on", "FORWARD_RISK_USD": "5", "FORWARD_MAX_OPEN": "6"}
DEMO = {"demo": True, "features": ["approvals"], "equity": 10000}


def eng(name, side, stop, tp):
    return {"engine": name, "signal": {"side": side, "strategy": name, "plan": {"stop_loss": stop, "take_profit": [tp]}}}


def ok(_p):
    return {"checks": [{"check": "eligibility", "result": "FAIL", "detail": "measured here"}]}


def test_settings_default_off():
    s = settings({})
    assert s["enabled"] is False and s["risk_usd"] is None and s["risk_percent"] == 1.0 and "QUANT" in s["strategies"]


def test_default_risk_is_one_percent_of_demo_equity(tmp_path):
    book = OrderBook()
    ft = ForwardTest(tmp_path / "l.json", book=book, env={"FORWARD_TEST": "on"})
    ft.consider("XAUUSD", [eng("candlestick", "BUY", 1990, 2020)], {"bid": 2000, "ask": 2000.2}, DEMO, ok)
    assert book.open_orders("forward")[0]["risk"] == 100.0


def test_paper_and_demo_trade_opened_once(tmp_path):
    book = OrderBook()
    ft = ForwardTest(tmp_path / "l.json", book=book, env=ENV)
    q = {"bid": 2000.0, "ask": 2000.3}
    out = ft.consider("XAUUSD", [eng("candlestick", "BUY", 1990.0, 2020.0)], q, DEMO, ok)
    assert len(out) == 1 and out[0]["paper"]["status"] == "OPEN" and out[0]["entry"] == 2000.3
    o = book.open_orders("forward")[0]
    assert o["id"] == FORWARD_BASE + 1 and o["kind"] == "OPEN_PLAN" and o["risk"] == 5 and o["proposal"] >= 900000
    assert ft.consider("XAUUSD", [eng("candlestick", "BUY", 1990.0, 2020.0)], q, DEMO, ok) == []     # same setup
    assert ft.consider("XAUUSD", [eng("candlestick", "BUY", 1991.0, 2021.0)], q, DEMO, ok) == []     # one open per strategy
    assert len(ft.consider("XAUUSD", [eng("quant", "SELL", 2010.0, 1980.0)], q, DEMO, ok)) == 1       # another strategy


def test_never_real_and_paper_without_bridge(tmp_path):
    book = OrderBook()
    ft = ForwardTest(tmp_path / "l.json", book=book, env=ENV)
    t = ft.consider("XAUUSD", [eng("candlestick", "BUY", 1990, 2020)], {"bid": 2000, "ask": 2000.2},
                    {"demo": False, "features": ["approvals"]}, ok)[0]
    assert t["demo"]["status"] == "NOT_SENT" and "never trades real money" in t["demo"]["why"]
    assert not book.open_orders("forward") and t["paper"]["status"] == "OPEN"
    t2 = ft.consider("XAUUSD", [eng("quant", "BUY", 1990, 2020)], {"bid": 2000, "ask": 2000.2}, {"demo": True}, ok)[0]
    assert t2["demo"]["status"] == "NOT_SENT" and "--trade" in t2["demo"]["why"]


def test_blocked_by_risk_checks(tmp_path):
    ft = ForwardTest(tmp_path / "l.json", book=OrderBook(), env=ENV)

    def news(_p):
        return {"checks": [{"check": "news", "result": "FAIL", "detail": "CPI window"}]}
    t = ft.consider("XAUUSD", [eng("candlestick", "BUY", 1990, 2020)], {"bid": 2000, "ask": 2000.2}, DEMO, news)[0]
    assert t["status"] == "BLOCKED" and "CPI" in t["blocked_by"] and not ft.book.open_orders("forward")


def test_paper_close_and_demo_follow(tmp_path):
    book = OrderBook()
    ft = ForwardTest(tmp_path / "l.json", book=book, env=ENV)
    t = ft.consider("XAUUSD", [eng("candlestick", "BUY", 1990.0, 2020.0)], {"bid": 2000.0, "ask": 2000.0}, DEMO, ok)[0]
    oid = t["demo"]["order"]
    book.fetch()
    book.report({"id": oid, "status": "FILLED", "price": 2000.1, "volume": 0.01, "tickets": [77], "risk_at_stop": 5.0})
    acc = {**DEMO, "approved_positions": [{"ticket": 77, "comment": t["demo"]["comment"], "profit": 3.0}]}
    ft.follow({"XAUUSD": {"bid": 2005.0, "ask": 2005.2}}, acc)
    assert t["demo"]["status"] == "OPEN" and t["demo"]["profit"] == 3.0 and t["paper"]["open_r"] == 0.5
    ft.follow({"XAUUSD": {"bid": 2020.5, "ask": 2020.7}}, {**DEMO, "approved_positions": []})
    ft.follow({"XAUUSD": {"bid": 2020.5, "ask": 2020.7}}, {**DEMO, "approved_positions": []})
    assert t["paper"]["status"] == "CLOSED" and t["paper"]["r"] == 2.0 and t["paper"]["reason"] == "TARGET"
    assert t["demo"]["status"] == "CLOSED" and t["demo"]["r"] == 0.6 and t["status"] == "CLOSED"
    s = ForwardTest(tmp_path / "l.json", book=book, env=ENV)                       # restart: from disk
    row = next(r for r in s.scoreboard()["strategies"] if r["strategy"] == "CANDLESTICK")
    assert row["paper"]["closed"] == 1 and row["paper"]["total_r"] == 2.0 and row["demo"]["closed"] == 1
    assert "not enough trades" in row["verdict"]


def test_stop_loss_and_rejection(tmp_path):
    book = OrderBook()
    ft = ForwardTest(tmp_path / "l.json", book=book, env=ENV)
    t = ft.consider("XAUUSD", [eng("quant", "SELL", 2010.0, 1980.0)], {"bid": 2000.0, "ask": 2000.0}, DEMO, ok)[0]
    book.fetch()
    book.report({"id": t["demo"]["order"], "status": "REJECTED", "message": "market closed"})
    ft.follow({"XAUUSD": {"bid": 2010.0, "ask": 2010.3}}, DEMO)
    assert t["demo"]["status"] == "REJECTED" and t["paper"]["reason"] == "STOP" and t["paper"]["r"] == -1.03
    assert t["status"] == "CLOSED"


def test_risk_is_fixed_never_doubled(tmp_path):
    book = OrderBook()
    ft = ForwardTest(tmp_path / "l.json", book=book, env=ENV)
    for k in range(3):
        t = ft.consider("XAUUSD", [eng("quant", "SELL", 2010.0 + k, 1980.0)], {"bid": 2000.0, "ask": 2000.0}, DEMO, ok)[0]
        o = book.fetch()[0]
        assert o["risk"] == 5                                                                # same risk after losses
        book.report({"id": o["id"], "status": "REJECTED", "message": "test"})
        ft.follow({"XAUUSD": {"bid": 2012.0 + k, "ask": 2012.0 + k}}, DEMO)                  # each one loses
        assert t["paper"]["reason"] == "STOP"
    assert ft.cfg["risk_usd"] == 5
