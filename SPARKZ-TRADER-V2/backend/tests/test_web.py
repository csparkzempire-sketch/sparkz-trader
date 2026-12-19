"""Website plumbing (app/web.py and the page routes in app/main.py): https behind a public proxy, security and cache
headers, compression, robots.txt / sitemap.xml, the public pages, a real 404 page, and the login spam trap."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import web
from app.auth import hash_password


@pytest.fixture
def client(monkeypatch, tmp_path):
    import app.main as m
    monkeypatch.delenv("SPARKZ_DASHBOARD_PASSWORD_HASH", raising=False)
    monkeypatch.delenv("SPARKZ_DASHBOARD_PASSWORD", raising=False)
    monkeypatch.delenv("FORCE_HTTPS", raising=False)
    monkeypatch.setattr("app.config.DATA_DIR", tmp_path)
    return TestClient(m.app)


@pytest.mark.parametrize("host,local", [("127.0.0.1:8010", True), ("localhost", True), ("192.168.1.20:8010", True),
                                        ("10.0.0.5", True), ("[::1]:8010", True), ("pc.local", True),
                                        ("abc.trycloudflare.com", False), ("sparkz.example.com", False), ("8.8.8.8", False)])
def test_local_hosts(host, local):
    assert web.is_local_host(host) is local


def test_plain_http_through_a_public_proxy_goes_to_https(client):
    r = client.get("/privacy?x=1", headers={"host": "abc.trycloudflare.com", "x-forwarded-proto": "http"},
                   follow_redirects=False)
    assert r.status_code == 308 and r.headers["location"] == "https://abc.trycloudflare.com/privacy?x=1"


def test_local_http_is_never_redirected_and_has_no_hsts(client):
    r = client.get("/api/auth/status", headers={"host": "127.0.0.1:8010", "x-forwarded-proto": "http"})
    assert r.status_code == 200 and "strict-transport-security" not in r.headers
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY"


def test_https_through_a_proxy_gets_hsts(client):
    r = client.get("/api/auth/status", headers={"host": "abc.trycloudflare.com", "x-forwarded-proto": "https"})
    assert r.headers["strict-transport-security"].startswith("max-age=31536000")


def test_force_https_off(client, monkeypatch):
    monkeypatch.setenv("FORCE_HTTPS", "off")
    r = client.get("/api/auth/status", headers={"host": "abc.trycloudflare.com", "x-forwarded-proto": "http"},
                   follow_redirects=False)
    assert r.status_code == 200


def test_robots_and_sitemap_use_the_visitors_address(client):
    h = {"host": "abc.trycloudflare.com", "x-forwarded-proto": "https"}
    robots = client.get("/robots.txt", headers=h).text
    assert "Disallow: /\n" in robots and "Allow: /privacy" in robots
    assert "Sitemap: https://abc.trycloudflare.com/sitemap.xml" in robots
    sm = client.get("/sitemap.xml", headers=h)
    assert sm.headers["content-type"].startswith("application/xml")
    assert "<loc>https://abc.trycloudflare.com/privacy</loc>" in sm.text and "/terms</loc>" in sm.text
    assert "/app" not in sm.text


def test_large_answers_are_compressed(client):
    r = client.get("/sitemap.xml", headers={"accept-encoding": "gzip"})
    assert r.status_code == 200          # small: sent as is
    big = client.get("/openapi.json", headers={"accept-encoding": "gzip"})
    assert big.headers.get("content-encoding") == "gzip"


def test_vercel_analytics_is_a_no_op_here(client):
    r = client.get("/_vercel/insights/script.js")
    assert r.status_code == 200 and r.text == "" and "javascript" in r.headers["content-type"]


def _dist_ok():
    import app.main as m
    return m.DIST.exists() and (m.DIST / "404.html").is_file() and (m.DIST / "privacy.html").is_file()


@pytest.mark.skipif(not _dist_ok(), reason="dashboard not built with the public pages (npm run build)")
def test_pages_and_real_404(client):
    assert client.get("/").status_code == 200
    p = client.get("/privacy")
    assert p.status_code == 200 and "Privacy policy" in p.text
    assert client.get("/terms/").status_code == 200
    nf = client.get("/no-such-page")
    assert nf.status_code == 404 and "Page not found" in nf.text
    assert client.get("/api/no-such-endpoint").status_code == 404
    assert client.get("/app").status_code == 200


def test_login_spam_trap_and_empty_password(monkeypatch, client):
    monkeypatch.setenv("SPARKZ_DASHBOARD_PASSWORD_HASH", hash_password("correct horse battery"))
    assert client.post("/api/auth/login", json={"password": "correct horse battery", "website": "http://spam"}).status_code == 400
    assert client.post("/api/auth/login", json={"password": "   "}).status_code == 422
    assert client.post("/api/auth/login", json={"password": "correct horse battery", "website": ""}).json()["token"]


def test_old_page_bookmarks_match_the_dashboard_menu():
    """The server's list of dashboard pages (old /name bookmarks redirect to /#name) is the menu in App.tsx."""
    import re
    from pathlib import Path
    import app.main as m
    app_tsx = Path(__file__).resolve().parents[2] / "frontend" / "src" / "App.tsx"
    nav = app_tsx.read_text().split("const NAV", 1)[1].split("];", 1)[0]
    ids = set(re.findall(r'\["([a-z-]+)",\s*"', nav))
    if not m.DIST.exists():
        pytest.skip("dashboard not built")
    assert ids and ids == m.DASHBOARD_PAGES


def test_ping_is_open_to_the_front_door_even_with_a_password(monkeypatch, client):
    monkeypatch.setenv("SPARKZ_DASHBOARD_PASSWORD_HASH", hash_password("correct horse battery"))
    r = client.get("/api/ping", headers={"origin": "https://sparkz-trader.vercel.app"})
    assert r.status_code == 200 and r.json()["ok"] is True and r.json()["version"]
    assert r.headers["access-control-allow-origin"] == "*"
    assert client.get("/api/execution/alerts").status_code == 401          # everything else still needs the login
