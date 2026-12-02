"""Login: hashed password, signed expiring tokens, lockout after wrong passwords, Telegram alerts, rate limit."""

import pytest
from fastapi.testclient import TestClient

from app.auth import Auth, hash_password, looks_like_token, verify_password


class Clock:
    t = 1_000_000.0

    def __call__(self):
        return self.t


def auth(tmp_path, **env):
    told, clock = [], Clock()
    a = Auth(env={"SPARKZ_DASHBOARD_PASSWORD": "correct horse battery", **env}, data_dir=tmp_path, clock=clock,
             notify=told.append)
    return a, told, clock


def test_hash_and_verify():
    h = hash_password("correct horse battery")
    assert h.startswith("pbkdf2_sha256$") and verify_password("correct horse battery", h)
    assert not verify_password("wrong", h) and not verify_password("x", "garbage")


def test_tokens_expire_and_sign_out_everywhere(tmp_path):
    a, _, clock = auth(tmp_path)
    tok = a.token()
    assert looks_like_token(tok) and a.token_ok(tok) and a.request_ok(tok, None, "1.2.3.4")
    assert not a.token_ok(tok[:-2] + "xx") and not a.token_ok("nonsense")
    b = Auth(env={"SPARKZ_DASHBOARD_PASSWORD": "correct horse battery"}, data_dir=tmp_path, clock=clock)
    assert b.token_ok(tok)                                     # the key is saved: a restart keeps sessions
    a.sign_out_everywhere()
    assert not a.token_ok(tok)
    tok2 = a.token()
    clock.t += 8 * 86400
    assert not a.token_ok(tok2)                                # 7 days


def test_lockout_per_address_and_for_everyone(tmp_path):
    a, told, clock = auth(tmp_path)
    for i in range(4):
        assert a.check_password("nope", "9.9.9.9") == (False, "wrong password")
    assert "wrong password was entered" in told[0] and len(told) == 1
    ok, why = a.check_password("nope", "9.9.9.9")
    assert not ok and "locked for 15 minutes" in told[-1]
    assert "locked" in a.check_password("correct horse battery", "9.9.9.9")[1]     # even the right one, for now
    assert a.check_password("correct horse battery", "8.8.8.8")[0]                # another address is fine
    clock.t += 16 * 60
    assert a.check_password("correct horse battery", "9.9.9.9")[0]
    for i in range(25):
        a.check_password("nope", f"10.0.0.{i}")
    assert "ALL logins locked" in told[-1] and "locked" in a.check_password("correct horse battery", "8.8.8.8")[1]


def test_expired_token_is_not_a_wrong_password_and_legacy_key_is_cached(tmp_path):
    a, told, clock = auth(tmp_path)
    tok = a.token()
    clock.t += 8 * 86400
    for _ in range(10):
        assert not a.request_ok(None, tok, "7.7.7.7")
    assert not told and a.blocked("7.7.7.7") is None
    assert a.request_ok(None, "correct horse battery", "7.7.7.7") and a.legacy_ok


def test_rate_limit(tmp_path):
    a, _, _ = auth(tmp_path)
    assert all(a.rate_ok("5.5.5.5") for _ in range(600)) and not a.rate_ok("5.5.5.5")


def test_api_login_flow(monkeypatch, tmp_path):
    import app.main as m
    monkeypatch.setenv("SPARKZ_DASHBOARD_PASSWORD_HASH", hash_password("correct horse battery"))
    monkeypatch.delenv("SPARKZ_DASHBOARD_PASSWORD", raising=False)
    monkeypatch.setattr("app.config.DATA_DIR", tmp_path)
    c = TestClient(m.app)
    assert c.get("/api/auth/status").json() == {"login_required": True}
    assert c.get("/api/execution/alerts").status_code == 401
    assert c.post("/api/auth/login", json={"password": "nope"}).status_code == 401
    tok = c.post("/api/auth/login", json={"password": "correct horse battery"}).json()["token"]
    h = {"Authorization": f"Bearer {tok}"}
    assert c.get("/api/execution/alerts", headers=h).status_code != 401          # past the login
    assert c.get("/api/execution/alerts", headers={"X-Dashboard-Key": "correct horse battery"}).status_code != 401
    assert c.post("/api/auth/logout-all", headers=h).json()["signed_out"]
    assert c.get("/api/execution/alerts", headers=h).status_code == 401
    assert c.get("/api/bridge/status").status_code == 200
