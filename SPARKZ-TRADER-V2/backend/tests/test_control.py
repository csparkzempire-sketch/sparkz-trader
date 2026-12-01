"""One pause switch for both robots: Telegram commands, the dashboard, saved across restarts."""

from types import SimpleNamespace

import pytest

from app.approvals.telegram_bot import TelegramApprovals
from app.control import TradingPause
from tests.test_approvals import FakeHttp


class FakeRobot:
    def __init__(self):
        self.emergency, self.halted, self.status = None, None, "WAITING"

    @property
    def stopped(self):
        return self.emergency or self.halted

    def emergency_stop(self, reason):
        self.emergency, self.status = reason, "STOPPED"

    def resume(self):
        self.emergency = self.halted = None
        self.status = "WAITING"


def test_pause_both_robots_saved_across_a_restart(tmp_path):
    r, m = FakeRobot(), SimpleNamespace(paused=False)
    c = TradingPause(lambda: r, lambda: m, path=tmp_path / "p.json")
    c.pause(by="Telegram")
    assert r.emergency.startswith("paused from Telegram") and m.paused and c.status()["robot_stopped"]
    r2, m2 = FakeRobot(), SimpleNamespace(paused=False)                         # a restart
    c2 = TradingPause(lambda: r2, lambda: m2, path=tmp_path / "p.json")
    c2.apply_saved()
    assert c2.paused and r2.emergency and m2.paused
    c2.resume(by="Telegram")
    assert not r2.stopped and not m2.paused and not c2.paused


def test_paused_multi_market_robot_neither_proposes_nor_places(setup):
    s = setup
    p = s.m.scan()[0]
    s.m.paused = True
    from app.approvals.manager import ApprovalError
    with pytest.raises(ApprovalError, match="paused"):
        s.m.approve(p["id"])
    s.m.scanned.clear()
    s.m.proposals.clear()
    assert s.m.scan() == [] and s.book.fetch() == []


def bot(chat="42"):
    http = FakeHttp()
    b = TelegramApprovals("123:abc", chat, None, http=http)
    r, m = FakeRobot(), SimpleNamespace(paused=False)
    b.control = TradingPause(lambda: r, lambda: m, path=None)
    b.status_fn = lambda: "📊 SPARKZ status"
    b.link_fn = lambda: "https://abc.trycloudflare.com"
    return b, http, r, m


def msg(text, chat=42):
    return {"message": {"chat": {"id": chat}, "text": text}}


def test_telegram_commands_only_from_your_chat():
    b, http, r, m = bot()
    assert b.handle(msg("/pause", chat=7)) == "ignored: another chat" and not r.stopped
    assert "PAUSED" in b.handle(msg("/pause")) and r.stopped and m.paused
    assert "RESUMED" in b.handle(msg("/resume")) and not r.stopped
    assert b.handle(msg("/status")) == "📊 SPARKZ status"
    assert "trycloudflare.com" in b.handle(msg("/link@SparkzBot"))
    menu = b.handle(msg("/start"))
    assert "/pause" in menu and http.calls[-1][1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "cmd:pause"
    assert b.handle(msg("hello")) is None


def test_telegram_menu_buttons():
    b, http, r, m = bot()
    cq = {"callback_query": {"id": "q", "data": "cmd:pause", "message": {"chat": {"id": 42}, "message_id": 3}}}
    assert "PAUSED" in b.handle(cq) and r.stopped
    cq["callback_query"]["message"]["chat"]["id"] = 9
    cq["callback_query"]["data"] = "cmd:resume"
    assert b.handle(cq) == "ignored: another chat" and r.stopped


def test_control_api(monkeypatch, tmp_path):
    import os
    from fastapi.testclient import TestClient
    os.environ["MARKET_DATA_PROVIDER"] = "MOCK"
    monkeypatch.setenv("SPARKZ_NO_APPROVAL_LOOP", "1")
    monkeypatch.setenv("SPARKZ_V2_DATA_DIR", str(tmp_path))
    from app.main import app
    from app.api.state import STATE
    with TestClient(app) as c:
        STATE.control.path = tmp_path / "paused.json"
        assert c.post("/api/control/pause").json()["paused"] is True
        assert STATE.runner.robot.emergency and STATE.approvals.paused
        assert "PAUSED" in STATE.status_text()
        assert c.post("/api/control/resume").json()["paused"] is False and not STATE.runner.robot.stopped
    os.environ.pop("MARKET_DATA_PROVIDER", None)


from tests.test_approvals import setup  # noqa: E402,F401  (fixture)
