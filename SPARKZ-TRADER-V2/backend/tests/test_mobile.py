"""The phone app's server side: START / PAUSE / RESUME / STOP / EMERGENCY STOP, the summary, history analytics."""

import os

import pytest
from fastapi.testclient import TestClient

from app.api.mobile import _positions, analytics


@pytest.fixture
def client(monkeypatch, tmp_path):
    os.environ["MARKET_DATA_PROVIDER"] = "MOCK"
    monkeypatch.setenv("SPARKZ_NO_APPROVAL_LOOP", "1")
    from app.main import app
    from app.api.state import STATE
    with TestClient(app) as c:
        STATE.control.path = tmp_path / "paused.json"
        STATE.scalper.path = tmp_path / "scalper.json"
        STATE.approvals.path = None
        yield c, STATE
        STATE.control.resume()
    os.environ.pop("MARKET_DATA_PROVIDER", None)


def test_bot_commands_change_one_state_for_every_robot(client):
    c, S = client
    assert c.get("/api/bot/status").json()["state"] == "RUNNING"
    assert c.post("/api/bot/pause").json()["state"] == "PAUSED" and S.approvals.paused and S.scalper.paused
    assert c.post("/api/bot/resume").json()["state"] == "RUNNING" and not S.scalper.paused
    S.scalper.start()
    r = c.post("/api/bot/stop").json()
    assert r["state"] == "STOPPED" and not S.scalper.running and S.runner.robot.emergency
    assert [x["id"] for x in r["robots"]] == ["gold", "multi", "scalper"]
    assert c.post("/api/bot/start").json()["state"] == "RUNNING" and not S.runner.robot.stopped


def test_emergency_stop_cancels_waiting_orders_and_can_close_sparkz_trades(client):
    c, S = client
    from app.execution.mt5_executor import ORDERS
    ORDERS.enabled = True
    ORDERS.add({"id": 3_000_000_900, "owner": "scalper", "kind": "SCALP_OPEN"})
    r = c.post("/api/bot/emergency-stop").json()
    assert r["state"] == "EMERGENCY STOP" and r["emergency"]["cancelled_orders"] == 1 and r["emergency"]["closing"] == []
    closed = []
    S.approvals.proposals[7] = {"id": 7, "status": "OPEN", "symbol": "EURUSD", "side": "BUY", "ticket": 5}
    S.approvals.close = lambda pid, via="": closed.append((pid, via))
    r = c.post("/api/bot/emergency-stop?close_positions=true").json()
    assert closed == [(7, "EMERGENCY STOP")] and "#7 EURUSD" in r["emergency"]["closing"]
    S.approvals.proposals.pop(7)
    assert c.post("/api/bot/start").json()["state"] == "RUNNING"


def test_summary_on_the_paper_account_is_labelled_as_such(client):
    c, _ = client
    s = c.get("/api/mobile/summary").json()
    assert s["ready"] and s["account"]["source"] == "PAPER" and s["account"]["type"] == "SIMULATION"
    assert s["bot"]["state"] == "RUNNING" and s["symbol"] == "XAUUSD" and isinstance(s["activity"], list)
    h = c.get("/api/mobile/history").json()
    assert "analytics" in h and isinstance(h["trades"], list)


def test_positions_from_every_robot_are_labelled():
    acc = {"positions": [{"ticket": 1, "side": "BUY", "volume": 0.01, "price_open": 2650, "sl": 2600, "tp": 2700, "profit": 3}],
           "approved_positions": [{"ticket": 2, "symbol": "EURUSDm", "side": "SELL", "volume": 0.1, "profit": -1}],
           "scalp_positions": [{"ticket": 3, "symbol": "XAUUSDm", "side": "BUY", "volume": 0.02, "profit": 2}]}
    p = _positions(acc, "XAUUSD", 2655.0, 2655.3)
    assert [x["robot"] for x in p] == ["Gold robot", "Multi-market", "Scalper"]
    assert p[0]["symbol"] == "XAUUSD" and p[0]["price_current"] == 2655.0


def test_analytics_from_closed_trades():
    rows = [{"robot": "Scalper", "profit": v, "closed_at": f"2026-12-0{i + 1}T10:00:00"} for i, v in enumerate([10, -5, 20, -10])]
    a = analytics(rows, 1000.0)
    assert (a["trades"], a["wins"], a["win_rate_pct"], a["net_profit"]) == (4, 2, 50.0, 15.0)
    assert a["profit_factor"] == 2.0 and a["avg_win"] == 15.0 and a["avg_loss"] == -7.5
    assert a["max_drawdown"] == 10.0 and a["equity_curve"][-1]["equity"] == 1015.0
    assert a["by_robot"]["Scalper"] == {"trades": 4, "net": 15.0, "wins": 2}
    assert analytics([], None)["win_rate_pct"] is None


@pytest.mark.skipif(not (os.path.exists(os.path.join(os.path.dirname(__file__), "..", "..", "frontend", "dist", "mobile.html"))),
                    reason="the frontend is not built here")
def test_the_phone_app_is_served_at_app(client):
    c, _ = client
    r = c.get("/app")
    assert r.status_code == 200 and "app-manifest.json" in r.text and "no-store" in r.headers["cache-control"]
    assert c.get("/sw.js").headers["content-type"].startswith("application/javascript")
    assert c.get("/app-manifest.json").json()["start_url"] == "/app"
