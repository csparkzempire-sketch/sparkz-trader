"""Settings from the phone (checked, applied at once, saved, reset) and the real-money switch armed on the PC."""

import os
import threading
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.live_switch import LiveError, LiveSwitch
from app.settings_store import SettingsStore


@pytest.fixture
def client(monkeypatch, tmp_path):
    os.environ["MARKET_DATA_PROVIDER"] = "MOCK"
    monkeypatch.setenv("SPARKZ_NO_APPROVAL_LOOP", "1")
    from app.main import app
    from app.api.state import STATE
    with TestClient(app) as c:
        STATE.settings_store.path = tmp_path / "overrides.json"
        STATE.settings_store.overrides = {}
        STATE.scalper.data_dir = None
        yield c, STATE
    os.environ.pop("MARKET_DATA_PROVIDER", None)


def test_settings_are_checked_applied_at_once_saved_and_reset(client, tmp_path):
    c, S = client
    names = [g["name"] for g in c.get("/api/settings").json()["groups"]]
    assert names == ["Gold robot", "All robots", "Scalper (demo)", "Multi-market robot"]
    r = c.post("/api/settings", json={"changes": {"RISK_PERCENT": "0.3", "SCALP_MARKETS": "xauusd, eurusd",
                                                  "SCALP_PRESS_TP": 2, "APPROVAL_RISK": 15, "TOTAL_RISK_PERCENT": 4}})
    assert r.status_code == 200 and r.json()["changed"]["SCALP_MARKETS"] == "XAUUSD,EURUSD"
    assert S.runner.robot.s.risk.risk_percent == 0.3 and S.runner.robot.risk.s.risk.risk_percent == 0.3
    assert S.scalper.cfg.markets == "XAUUSD,EURUSD" and S.scalper.cfg.press_tp == 2.0
    assert S.approvals.cfg.risk == 15.0 and S.portfolio.percent == 4.0
    assert any(e["type"] == "SETTINGS_CHANGED" for e in S.runner.robot.log.tail(5))
    for bad, why in (({"RISK_PERCENT": 2}, "cannot be above"), ({"SCALP_LOT_CAP": 50}, "between"),
                     ({"SCALP_MODE": "yolo"}, "one of"), ({"EXECUTION_MODE": "MT5_LIVE"}, "cannot be changed"),
                     ({"SCALP_MARKETS": "EUR USD; DROP"}, "names separated")):
        resp = c.post("/api/settings", json={"changes": bad})
        assert resp.status_code == 400 and why in resp.json()["detail"], (bad, resp.json())
    assert S.runner.robot.s.risk.risk_percent == 0.3                     # all or nothing: unchanged
    again = SettingsStore(S, path=S.settings_store.path)                 # a restart keeps the changes
    assert again.overrides["SCALP_PRESS_TP"] == 2.0
    c.post("/api/settings/reset/SCALP_PRESS_TP")
    assert S.scalper.cfg.press_tp == 1.5 and "SCALP_PRESS_TP" not in S.settings_store.overrides


def test_live_switch_is_unavailable_in_simulation(client):
    c, _ = client
    st = c.get("/api/live").json()
    assert not st["live"] and "SIMULATION" in st["why_not"]
    r = c.post("/api/live/on", json={"password": "x", "confirm": "LIVE"})
    assert r.status_code == 400


class Book:
    def __init__(self):
        self.acc, self.mode = {"demo": False, "real_allowed": True}, "MT5_DEMO"

    def account_report(self):
        return self.acc


def live_state(armed=True):
    told = []
    ex = SimpleNamespace(mode="MT5_DEMO", book=Book())
    runner = SimpleNamespace(robot=SimpleNamespace(live=True, executor=ex, log=SimpleNamespace(add=lambda *a, **k: None)),
                             lock=threading.Lock(), s=SimpleNamespace(execution=SimpleNamespace(mode="MT5_DEMO")))
    state = SimpleNamespace(runner=runner, approval_bot=SimpleNamespace(message=told.append))
    return state, ex, told


def test_real_money_needs_the_pc_the_bridge_the_password_and_live(monkeypatch, tmp_path):
    monkeypatch.setenv("SPARKZ_DASHBOARD_PASSWORD", "correct horse battery")
    monkeypatch.setattr("app.config.DATA_DIR", tmp_path)
    state, ex, told = live_state()
    off = LiveSwitch(state, env={}, path=tmp_path / "l.json")
    assert "not armed" in off.status()["why_not"]
    with pytest.raises(LiveError, match="not armed"):
        off.turn_on("correct horse battery", "LIVE", "1.1.1.1")
    sw = LiveSwitch(state, env={"LIVE_SWITCH": "armed"}, path=tmp_path / "l.json")
    with pytest.raises(LiveError, match="type LIVE"):
        sw.turn_on("correct horse battery", "live", "1.1.1.1")
    with pytest.raises(LiveError, match="wrong password"):
        sw.turn_on("nope", "LIVE", "1.1.1.1")
    ex.book.acc["real_allowed"] = False
    with pytest.raises(LiveError, match="window 2"):
        sw.turn_on("correct horse battery", "LIVE", "1.1.1.1")
    ex.book.acc["real_allowed"] = True
    st = sw.turn_on("correct horse battery", "LIVE", "1.1.1.1")
    assert st["live"] and ex.mode == "MT5_LIVE" and ex.book.mode == "MT5_LIVE" and "REAL MONEY" in told[-1]
    st = sw.turn_off("Telegram /live_off")
    assert not st["live"] and ex.mode == "MT5_DEMO" and "demo accounts only" in told[-1]
    assert [x["live"] for x in sw.status()["log"]] == [False, True]


def test_telegram_live_off():
    from app.approvals.telegram_bot import TelegramApprovals
    bot = TelegramApprovals("tok", "42", http=SimpleNamespace(post=lambda *a, **k: None))
    assert "not available" in bot.command("live_off")
    bot.live_off = lambda: {"live": False}
    assert "OFF" in bot.command("live_off")


def test_basket_mode_and_its_settings_can_be_chosen_and_reach_the_robots_and_the_trial(client):
    c, S = client
    r = c.post("/api/settings", json={"changes": {"SCALP_MODE": "basket", "SCALP_BASKET_COUNT": 4,
                                                  "SCALP_BASKET_STOP_PCT": 3, "SCALP_SIZING": "house"}})
    assert r.status_code == 200, r.text
    assert (S.scalper.cfg.mode, S.scalper.cfg.basket_count, S.scalper.cfg.basket_stop_pct) == ("basket", 4, 3.0)
    assert all(rb.cfg.mode == "basket" for rb in S.scalper.robots.values())
    assert S.scalper.trial.scalp_cfg.mode == "basket"
    item = next(i for g in c.get("/api/settings").json()["groups"] for i in g["items"] if i["key"] == "SCALP_MODE")
    assert "basket" in item["choices"] and item["value"] == "basket" and item["changed"]
