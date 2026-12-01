"""News filter: currencies per market, the window around high-impact events, fail-safe, robot and approvals."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.market.news import NewsFilter, currencies_of, parse

NOW = datetime(2026, 12, 4, 13, 10, tzinfo=timezone.utc)                    # 13:30 UTC: US jobs report


def calendar():
    return [
        {"title": "Non-Farm Employment Change", "country": "USD", "date": "2026-12-04T08:30:00-05:00", "impact": "High"},
        {"title": "German Factory Orders", "country": "EUR", "date": "2026-12-04T07:00:00+00:00", "impact": "Medium"},
        {"title": "BOJ Policy Rate", "country": "JPY", "date": "2026-12-05T03:00:00Z", "impact": "High"},
        {"title": "bad row", "country": "USD", "date": "not a date", "impact": "High"},
    ]


def nf(env=None, fetch=None, now=NOW):
    return NewsFilter(env=env or {}, fetch=fetch or calendar, clock=lambda: now)


def test_currencies_per_market():
    assert currencies_of("EURJPYm") == {"EUR", "JPY"} and currencies_of("XAUUSD") == {"USD"}
    assert currencies_of("BTCUSDm") == {"USD"} and currencies_of("USOILm") == {"USD"} and currencies_of("US30m") == {"USD"}
    assert currencies_of("DE40") == {"EUR"} and currencies_of("UK100") == {"GBP"} and currencies_of("AAPLm") == {"USD"}


def test_window_around_a_high_impact_event():
    f = nf()
    assert len(f.events) == 0 and f.check("XAUUSD") and "Non-Farm" in f.check("XAUUSD")     # 20 min before
    assert "in 20 min" in f.check("BTCUSD")
    assert f.check("EURGBP") is None                                          # EUR news is only Medium
    assert nf(now=NOW + timedelta(minutes=45)).check("EURUSD") is not None   # 25 min after: still waits
    assert nf(now=NOW + timedelta(minutes=51)).check("EURUSD") is None       # 31 min after: free
    assert nf(now=NOW - timedelta(minutes=11)).check("EURUSD") is None       # 31 min before: free
    assert nf({"NEWS_IMPACT": "High,Medium"}, now=datetime(2026, 12, 4, 7, 10, tzinfo=timezone.utc)).check("EURUSD")
    assert nf({"NEWS_FILTER": "off"}).check("XAUUSD") is None
    assert len(parse(calendar())) == 3                                        # the bad row is skipped
    up = nf().upcoming(["USDJPY"], hours=48)
    assert [e["title"] for e in up] == ["Non-Farm Employment Change", "BOJ Policy Rate"]


def test_calendar_unavailable_blocks_nothing_and_says_so():
    def down():
        raise ConnectionError("offline")
    f = nf(fetch=down)
    assert f.check("XAUUSD") is None and "not available" in f.status()["error"]


def test_robot_order_and_approval_wait_for_the_news():
    from app.execution.mt5_executor import OrderBook
    from tests.test_portfolio_risk import T, demo_robot
    from app.execution.order_intent import IntentType, OrderIntent
    book = OrderBook()
    book.set_account({"demo": True, "trade_allowed": True, "equity": 1000.0, "balance": 1000.0})
    r = demo_robot(book)
    r.executor.news_check = nf().check
    r.executor.submit(OrderIntent(IntentType.OPEN_BASKET, "XAUUSD", "BUY", 0.01, "x", T), T)
    (_, why), = r.executor.rejected
    assert why.startswith("news filter") and book.fetch() == []


def test_automatic_mode_waits_for_the_news_then_places(monkeypatch):
    import app.approvals.manager as mgr
    from tests.test_approvals import NOW as A_NOW, ApprovalConfig, ApprovalManager, FakeExecutor, OrderBook, report, watch_with
    t = [A_NOW.timestamp()]
    book = OrderBook(clock=lambda: t[0])
    book.set_account({"demo": True, "features": ["approvals"]})
    w = watch_with(clock=lambda: t[0])
    told = []
    m = ApprovalManager(ApprovalConfig(), book=book, watch=w, executor_fn=lambda: FakeExecutor(), clock=lambda: t[0],
                        path=None, notify=SimpleNamespace(proposal=lambda p: None, message=told.append))
    monkeypatch.setattr(mgr, "Assistant", lambda conf: SimpleNamespace(analyze=lambda f, sp, tf: report()))
    event = datetime.fromtimestamp(t[0], timezone.utc) + timedelta(minutes=10)
    m.news = NewsFilter(env={}, fetch=lambda: [{"title": "FOMC", "country": "USD", "date": event.isoformat(), "impact": "High"}],
                        clock=lambda: datetime.fromtimestamp(t[0], timezone.utc))
    m.set_mode("EURUSD", "auto")
    p = m.scan()[0]
    assert p["status"] == "PENDING" and p["news_wait"] and book.fetch() == [] and any("waits for the news" in x for x in told)
    t[0] += 30 * 60                                                          # 20 min after the event: still waiting
    book.set_account({"demo": True, "features": ["approvals"]})
    w.push("EURUSDm", {"time": datetime.fromtimestamp(t[0], timezone.utc).isoformat(), "bid": 1.10, "ask": 1.1001}, {}, 5)
    m.tick()
    assert p["status"] == "PENDING"
    t[0] += 15 * 60                                                          # 35 min after: placed
    book.set_account({"demo": True, "features": ["approvals"]})
    w.push("EURUSDm", {"time": datetime.fromtimestamp(t[0], timezone.utc).isoformat(), "bid": 1.10, "ask": 1.1001}, {}, 5)
    m.tick()
    assert p["status"] == "SENT" and len(book.fetch()) == 1
