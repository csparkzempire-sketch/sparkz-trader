"""API: dashboard, controls, research jobs, WebSocket. Mock data, temporary database."""

import time

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    import os
    d = tmp_path_factory.mktemp("api")
    os.environ["SPARKZ_V2_DB_URL"] = f"sqlite:///{d / 'api.db'}"
    os.environ["MARKET_DATA_PROVIDER"] = "MOCK"
    os.environ["NEWS_CENTRE"] = "off"                     # no background fetching from the internet in tests
    from app.main import app
    with TestClient(app) as c:
        for _ in range(50):
            if c.get("/api/dashboard").json()["market"]:
                break
            time.sleep(0.2)
        yield c
    os.environ.pop("SPARKZ_V2_DB_URL")
    os.environ.pop("MARKET_DATA_PROVIDER")
    os.environ.pop("NEWS_CENTRE")


def test_dashboard_has_every_panel(client):
    d = client.get("/api/dashboard").json()
    for k in ("market", "analysis", "basket", "account", "status", "health", "events", "equity_curve", "candles"):
        assert k in d
    assert d["account"]["label"] == "PAPER ACCOUNT"
    assert d["live_trading_enabled"] is False
    assert d["status"] in ("ANALYZING", "WAITING", "ENTRY", "ADDING_POSITION", "MANAGING_BASKET", "TARGET_REACHED",
                           "CLOSING", "COOLDOWN", "STOPPED")


def test_read_endpoints(client):
    for url in ("/api/market", "/api/market/candles", "/api/strategy", "/api/baskets/current", "/api/baskets/history",
                "/api/account", "/api/system/health", "/api/system/config", "/api/system/events",
                "/api/backtest/reports"):
        assert client.get(url).status_code == 200, url
    h = client.get("/api/system/health").json()
    assert h["executor"]["live_trading_enabled"] is False and "cpu_percent" in h["process"]


def test_emergency_stop_and_resume(client):
    r = client.post("/api/system/emergency-stop", json={"reason": "test"}).json()
    assert r["status"] == "STOPPED"
    assert client.get("/api/dashboard").json()["emergency_stop"] == "test"
    assert any(e["type"] == "EMERGENCY_STOP" for e in client.get("/api/system/events").json())
    assert client.post("/api/system/resume").json()["status"] != "STOPPED"
    assert client.post("/api/system/resume").status_code == 409


def test_restart_validates_settings(client):
    assert client.post("/api/system/restart", json={"overrides": {"live_trading_enabled": True}}).status_code == 422
    assert client.post("/api/system/restart", json={"overrides": {"sizing": {"mode": "MULTIPLIER"}}}).status_code == 422


def test_backtest_job(client):
    jid = client.post("/api/backtest/run", json={"data": "synthetic:normal", "bars": 1200}).json()["job"]
    for _ in range(100):
        j = client.get(f"/api/backtest/jobs/{jid}").json()
        if j["status"] != "running":
            break
        time.sleep(0.2)
    assert j["status"] == "done", j.get("error")
    assert j["result"]["simulated"] is True and "metrics" in j["result"]


def test_lab_requires_space_and_caps_it(client):
    assert client.post("/api/backtest/lab", json={"data": "synthetic"}).status_code == 422


def test_websocket_pushes_state(client):
    with client.websocket_connect("/ws/live") as ws:
        msg = ws.receive_json()
    assert msg["account"]["label"] == "PAPER ACCOUNT"


def test_assistant_endpoint(client):
    d = client.get("/api/assistant").json()
    assert set(d) >= {"report", "error", "gate_entries", "drives_entries", "age_seconds"}
    if d["report"]:
        assert d["report"]["action"] in ("BUY", "SELL", "WAIT") and "strategy_fit_pct" in d["report"]


def test_dashboard_password_protects_the_api_but_not_the_bridge(monkeypatch):
    from fastapi.testclient import TestClient

    import app.main as m
    monkeypatch.setenv("SPARKZ_DASHBOARD_PASSWORD", "open-sesame")
    c = TestClient(m.app)
    assert c.get("/api/execution/alerts").status_code == 401
    assert c.get("/api/execution/alerts", headers={"X-Dashboard-Key": "wrong"}).status_code == 401
    assert c.get("/api/bridge/status").status_code == 200              # the bridge has its own token
    monkeypatch.delenv("SPARKZ_DASHBOARD_PASSWORD")
    assert m.dashboard_key_ok(None)                                    # on your own PC: no password


def test_chart_endpoint_robot_market_and_watched_market(client):
    from app.assistant.context import resample
    from app.market.providers.mock_provider import generate_candles
    from app.market.watch import WATCH
    s = client.get("/api/chart/symbols").json()
    assert s["robot_symbol"] == s["symbols"][0] and "1d" in s["timeframes"]
    d = client.get(f"/api/chart?symbol={s['robot_symbol']}&tf=15m&bars=120").json()
    if not d.get("error"):
        for k in ("candles", "structure", "swings", "sweeps", "signals", "levels", "zones", "trendlines", "analysis"):
            assert k in d, k
        times = [c["time"] for c in d["candles"]]
        assert times == sorted(times) and len(times) <= 121
    assert client.get("/api/chart?symbol=EURUSD&tf=1h").status_code == 404
    m5 = generate_candles("EURUSD", "5m", 12 * 24 * 120, "normal", seed=2)
    bars = {tf: [{"time": r.timestamp.isoformat(), "open": r.open, "high": r.high, "low": r.low, "close": r.close}
                 for r in (m5 if tf == "5m" else resample(m5, tf)).tail(800).itertuples()] for tf in ("5m", "1h", "4h", "1d")}
    for rows in bars.values():
        rows[-1]["forming"] = True
    WATCH.push("EURUSDm", {"time": bars["5m"][-1]["time"], "bid": 1.1, "ask": 1.10012}, bars, 5)
    try:
        assert "EURUSD" in client.get("/api/chart/symbols").json()["symbols"]
        d = client.get("/api/chart?symbol=EURUSD&tf=1h&bars=200").json()
        assert not d.get("error") and d["digits"] == 5 and d["candles"][-1]["time"] == \
            int(__import__("pandas").Timestamp(bars["1h"][-1]["time"]).timestamp())          # the forming candle is drawn
        assert d["spread"] == pytest.approx(0.00012) and d["analysis"].get("action") in ("BUY", "SELL", "WAIT")
        for sig in d["signals"]:
            assert sig["action"] in ("BUY", "SELL") and (sig["entry"] - sig["stop"]) * (1 if sig["action"] == "BUY" else -1) > 0
        assert client.get("/api/chart?symbol=EURUSD&tf=2h").status_code == 422
        sc = client.get("/api/chart/scan?symbol=EURUSD&tf=1h").json()               # the Scan button
        assert sc["state"] in ("BULLISH", "BEARISH", "CONSOLIDATING") and sc["symbol"] == "EURUSD"
        assert sc["plan"]["action"] in ("BUY", "SELL", "WAIT") and "track_record" in sc and "draw" in sc
        assert client.get("/api/chart/scan?symbol=EURUSD&tf=2h").status_code == 422
    finally:
        WATCH.reset()


def test_trades_endpoint(client):
    d = client.get("/api/trades").json()
    assert d["mode"] == "SIMULATION" and d["current_mode"] == "SIMULATION"
    for k in ("starting_balance", "summary", "trades", "now", "r_unit_usd"):
        assert k in d
    running = 0.0
    for t in reversed(d["trades"]):
        running += t["pnl"]
        assert abs(t["running_total"] - running) < 0.05
    assert client.get("/api/trades?mode=MT5_LIVE").json()["now"] is None
    assert client.get("/api/trades?mode=REAL").status_code == 422
    c = client.get("/api/chart?symbol=XAUUSD&tf=15m").json()
    assert "robot_trades" in c and "alerts" in c


def test_dashboard_page_is_never_cached(client):
    from app.main import DIST
    if not (DIST / "index.html").exists():
        pytest.skip("dashboard not built")
    r = client.get("/")
    assert r.status_code == 200 and "no-store" in r.headers.get("cache-control", "")
    old = client.get("/approvals", follow_redirects=False)          # an old bookmark: sent to the dashboard page
    assert old.status_code == 307 and old.headers["location"] == "/#approvals"


def test_positions_endpoint_and_direction_setting(client):
    d = client.get("/api/positions").json()
    assert d["positions"] == [] and d["guard"]["direction"] in ("auto", "buy_only", "sell_only")
    assert client.post("/api/positions/123/close").status_code == 409            # nothing open: nothing to close
    r = client.post("/api/settings", json={"changes": {"TRADE_DIRECTION": "sell_only"}})
    assert r.status_code == 200 and client.get("/api/positions").json()["guard"]["direction"] == "sell_only"
    client.post("/api/settings/reset/TRADE_DIRECTION")
    assert client.get("/api/positions").json()["guard"]["direction"] == "auto"


def test_news_centre_endpoints(client):
    from datetime import datetime, timedelta, timezone
    from app.api.state import STATE
    from app.news.providers import CalEvent
    c = STATE.news_centre
    now = datetime.now(timezone.utc)
    c.store_events([CalEvent(title="CPI m/m", currency="USD", country="USD", time=now + timedelta(hours=2),
                             impact="High", forecast="0.3%", previous="0.2%", source="test"),
                    CalEvent(title="Retail Sales m/m", currency="USD", country="USD", time=now - timedelta(hours=1),
                             impact="Medium", forecast="0.4%", previous="0.1%", actual="0.9%", source="test")])
    c._mark(c.calendar.name, True, items=2)
    o = client.get("/api/news/overview").json()
    assert o["next_major"]["title"] == "CPI m/m" and o["timezone"] == "Africa/Lagos" and not o["calendar"]["stale"]
    assert o["risk"][0]["mode"] == "CAUTION" and o["ai"]["available"] in (True, False)
    cal = client.get("/api/news/calendar?when=this_week&impact=High&currency=USD").json()
    assert [e["title"] for e in cal["events"]] == ["CPI m/m"] or now.weekday() == 6
    rec = client.get("/api/news/calendar?when=recent").json()["events"]
    r = next(e for e in rec if e["title"] == "Retail Sales m/m")
    assert r["comparison"]["vs_forecast"] == "above" and r["status"] == "released"
    assert client.get("/api/news/calendar?when=someday").status_code == 422
    assert client.get("/api/news/calendar?tz=Mars/Base").status_code == 422
    d = client.get(f"/api/news/events/{r['id']}").json()
    assert d["notes"]["name"] == "US Retail Sales" and d["analysis"] is None
    g = client.get("/api/news/gold").json()
    assert any(i["family"] == "cpi" and i["next"] for i in g["items"]) and g["disclaimer"]
    assert "headlines" in client.get("/api/news/feed").json()
    assert client.post("/api/news/prefs/display", json={"timezone": "Europe/London"}).json()["display"]["timezone"] == "Europe/London"
    assert client.post("/api/news/prefs/display", json={"timezone": "Nope/Nope"}).status_code == 422
    client.post("/api/news/prefs/display", json={"timezone": "Africa/Lagos"})
    risk = client.get("/api/news/risk?symbols=XAUUSD,EURGBP").json()
    assert [m["mode"] for m in risk["markets"]] == ["CAUTION", "NORMAL"]
    src = client.get("/api/news/sources").json()
    assert {s["kind"] for s in src["sources"]} >= {"calendar", "actuals", "news", "ai"}
    assert client.get("/api/news/alerts").json()["unread"] >= 0


def test_hybrid_selector_endpoints(client):
    st = client.get("/api/hybrid/status?symbol=XAUUSD&tf=1d").json()
    s = {x["strategy"]: x["status"] for x in st["strategies"]}
    assert s == {"TREND_FOLLOWING": "PROVISIONALLY_VALIDATED", "SCALPING": "DEMO_ONLY", "RANGE_STRATEGY": "SHADOW",
                 "CANDLESTICK": "SHADOW", "CHART_PATTERN": "SHADOW", "QUANT": "SHADOW",
                 "POSITION_INCREASING": "RESEARCH_ONLY"}
    assert not any(x["live_eligible"] for x in st["strategies"])
    assert st["regime_filter_test"]["verdict"]["with_regime"] == "NOT ADOPTED"
    assert client.get("/api/hybrid/status?symbol=EURUSD&tf=1d").json()["strategies"][0]["status"] == "SHADOW"
    d = client.get("/api/hybrid/decide?symbol=XAUUSD&tf=1h").json()        # the robot's mock feed
    assert d["selected"] == "NO_TRADE" and d["regime"] in ("STRONG_BULLISH", "WEAK_BULLISH", "STRONG_BEARISH",
                                                           "WEAK_BEARISH", "RANGING", "HIGH_VOLATILITY", "UNCERTAIN")
    assert client.get("/api/hybrid/decisions?limit=5").json()["decisions"][0]["source"].startswith("dashboard")


def test_candlestick_intelligence_endpoints(client, tmp_path, monkeypatch):
    from app.api import candles
    from app.market.candlestick_intelligence.signals import Register
    monkeypatch.setattr(candles, "REGISTER", Register(tmp_path / "signals.json"))
    r = client.get("/api/candles/intelligence?symbol=XAUUSD")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["status"] == "SHADOW_MODE" and d["decision"] in ("BUY", "SELL", "WAIT", "NO_TRADE")
    assert d["explanation"] and d["signal"]["mode"] == "SHADOW_MODE"
    assert d["governance"]["risk_manager"].startswith("unchanged")
    cat = client.get("/api/candles/patterns").json()
    assert len(cat["patterns"]) >= 44 and len(cat["price_action"]) >= 20
    assert client.get("/api/candles/signals").status_code == 200


def test_chart_pattern_intelligence_endpoints(client, tmp_path, monkeypatch):
    from app.api import chart_patterns
    from app.market.candlestick_intelligence.signals import Register
    monkeypatch.setattr(chart_patterns, "REGISTER", Register(tmp_path / "cp_signals.json"))
    r = client.get("/api/chart-patterns/intelligence?symbol=XAUUSD")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["status"] == "SHADOW_MODE" and d["decision"] in ("BUY", "SELL", "WAIT", "NO_TRADE") and d["explanation"]
    assert d["signal"]["mode"] == "SHADOW_MODE" and "data_freshness" in d["signal"]
    cat = client.get("/api/chart-patterns/catalogue").json()
    assert len(cat["patterns"]) == 18 and "BREAKOUT_PENDING" in cat["states"]


def test_quant_endpoints(client, tmp_path, monkeypatch):
    from app.quant import store
    monkeypatch.setattr(store, "PATH", tmp_path / "obs.jsonl")
    r = client.get("/api/quant/intelligence?symbol=XAUUSD")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["status"] == "SHADOW_MODE" and d["decision"] in ("BUY", "SELL", "WAIT", "NO_TRADE") and d["explanation"]
    assert d["chart_required"] is False and d["governance"]["live"] == "locked"
    c = client.get("/api/quant/consolidated?symbol=XAUUSD").json()
    assert c["final"] in ("BUY", "SELL", "WAIT", "NO_TRADE") and len(c["engines"]) == 5
    assert client.get("/api/quant/models").status_code == 200


def test_sumi_endpoints(client, tmp_path, monkeypatch):
    from app.api import sumi
    from app.sumi.memory import Memory
    monkeypatch.setattr(sumi, "MEMORY", Memory(tmp_path))
    r = client.get("/api/sumi/assessment?symbol=XAUUSD")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["decision"] in ("BUY", "SELL", "WAIT", "NO_TRADE") and d["explanation"]
    assert d["governance"]["orchestrator"] == "never places orders" and d["governance"]["live"] == "locked"
    assert len(d["engines"]) == 9 and set(d["groups"]) == {"A", "B", "C", "D", "E", "F"}
    h = client.get("/api/sumi/decisions").json()
    if h["decisions"]:
        rep = client.get(f"/api/sumi/replay/{h['decisions'][0]['id']}").json()
        assert rep["found"]
    assert "sumi_decisions" in client.get("/api/sumi/catalogue").json()


def test_forward_test_endpoints(client):
    d = client.get("/api/forward").json()
    assert d["enabled"] is False and "FORWARD_TEST=on" in d["how_to_turn_on"]
    assert {r["strategy"] for r in d["strategies"]} >= {"TREND_FOLLOWING", "QUANT"}
    h = client.get("/api/forward/historical").json()
    assert h["strategies"] and h["strategies"][0]["expectancy_r"] >= h["strategies"][-1]["expectancy_r"]
