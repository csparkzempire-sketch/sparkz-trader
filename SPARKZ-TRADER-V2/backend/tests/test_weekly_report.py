"""Weekly Telegram report: content, once per week on the chosen day, balance change, API."""

from datetime import datetime, timedelta, timezone

from app.weekly_report import WeeklyReport, build, schedule

NOW = datetime(2026, 11, 29, 18, 5, tzinfo=timezone.utc)          # a Sunday


def robot_trades(balance=1050.0):
    t = lambda d: (NOW - timedelta(days=d)).isoformat()
    return {"symbol": "XAUUSD", "mode": "MT5_DEMO", "currency": "USD",
            "trades": [{"closed_at": t(2), "pnl": 40.0}, {"closed_at": t(3), "pnl": -20.0}, {"closed_at": t(20), "pnl": 5.0}],
            "summary": {"trades": 3, "win_rate_pct": 66.7, "net": 25.0},
            "open_trade": None, "now": {"mt5_balance": balance, "mt5_equity": balance}}


def approvals():
    return {"market_modes": [{"symbol": "BTCUSD", "mode": "auto"}, {"symbol": "EURUSD", "mode": "ask"}],
            "history": [{"id": 4, "side": "BUY", "symbol": "BTCUSD", "status": "CLOSED", "profit": 12.5,
                         "close_reason": "take profit", "closed_at": (NOW - timedelta(days=1)).isoformat(),
                         "created_at": (NOW - timedelta(days=4)).isoformat()}],
            "active": [], "pending": [], "summary": {"currency": "USD"}}


def test_message_sums_up_the_week():
    msg = build(NOW, NOW - timedelta(days=7), robot_trades(), approvals(), {"percent": 3.0, "open_risk": 10.0, "cap": 31.5},
                1000.0)
    assert "2 trade(s), 1 won, net +20.00 USD" in msg                    # the 20-day-old trade is not this week
    assert "Since the start: 3 trades" in msg and "BTCUSD auto" in msg
    assert "#4 BUY BTCUSD: +12.50 USD (take profit)" in msg
    assert "MT5 balance 1,050.00 USD" in msg and "+50.00 USD since the last report" in msg
    assert "Total risk now: 10.00 of 31.50" in msg


def test_sent_once_per_week_on_the_chosen_day(tmp_path):
    sent, clock = [], [NOW - timedelta(days=1)]                          # Saturday: not yet
    w = WeeklyReport(lambda: (robot_trades(), approvals(), None, "1d"), sent.append, path=tmp_path / "w.json",
                     env={}, clock=lambda: clock[0])
    assert not w.tick()
    clock[0] = NOW
    assert w.tick() and len(sent) == 1
    assert not w.tick()                                                  # same week: once
    w2 = WeeklyReport(lambda: (robot_trades(1100.0), approvals(), None, "1d"), sent.append, path=tmp_path / "w.json",
                      env={}, clock=lambda: NOW + timedelta(days=7))
    assert w2.tick() and "+50.00 USD since the last report" in sent[-1]  # 1,100 against the 1,050 saved last week


def test_schedule_setting_and_failure_kept():
    assert schedule({}) == (True, 6, 18)
    assert schedule({"WEEKLY_REPORT": "off", "WEEKLY_REPORT_DAY": "Friday", "WEEKLY_REPORT_HOUR": "21"}) == (False, 4, 21)
    def boom(text):
        raise RuntimeError("Telegram is not set up")
    w = WeeklyReport(lambda: (None, None, None, "1d"), boom, path=None, env={}, clock=lambda: NOW)
    assert not w.tick() and "not set up" in w.last_error


def test_api_preview(monkeypatch):
    import os
    from fastapi.testclient import TestClient
    os.environ["MARKET_DATA_PROVIDER"] = "MOCK"
    monkeypatch.setenv("SPARKZ_NO_APPROVAL_LOOP", "1")
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    from app.main import app
    with TestClient(app) as c:
        d = c.get("/api/weekly-report").json()
        assert d["enabled"] and "SPARKZ weekly report" in d["text"] and d["when"] == "Sunday 18:00 UTC"
        assert c.post("/api/weekly-report/send").status_code == 409            # Telegram not set up here
    os.environ.pop("MARKET_DATA_PROVIDER", None)
