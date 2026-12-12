"""The read-only MT5 specification collector (bridge/collect_mt5_specs.py) and POST /api/costs/swaps/report:
no trading, no Trader import, several symbols, failures reported, token required, stored apart from the account."""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.costs.swaps as sw
from app.api import costs
from app.execution.mt5_executor import ORDERS

BRIDGE = Path(__file__).resolve().parents[2] / "bridge"
SPEC = importlib.util.spec_from_file_location("collect_mt5_specs", BRIDGE / "collect_mt5_specs.py")
cs = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(cs)
TOKEN = "test-token-123"
ORDER_FUNCS = ("order_send", "order_check", "positions_get", "orders_get", "order_calc_margin", "order_calc_profit",
               "history_deals_get", "history_orders_get", "login")


class FakeMT5:
    """MT5 with a few symbols; every trading function records the call (and must never be called)."""
    ACCOUNT_TRADE_MODE_DEMO, ACCOUNT_TRADE_MODE_REAL = 0, 2

    def __init__(self, demo=True, names=("XAUUSDm", "BTCUSDm", "ETHUSDm", "XAUEURm")):
        self.names, self.demo, self.calls, self.trading = set(names), demo, [], []
        for f in ORDER_FUNCS:
            setattr(self, f, lambda *a, _f=f, **k: self.trading.append(_f))

    def initialize(self, *a, **k):
        self.calls.append(("initialize", a, k))
        return True

    def shutdown(self):
        self.calls.append(("shutdown",))

    def last_error(self):
        return (1, "ok")

    def account_info(self):
        return SimpleNamespace(login=51234567, password="never", name="Owner Name", trade_mode=0 if self.demo else 2,
                               server="Exness-MT5Trial9", company="Exness Technologies Ltd", balance=10_000.0)

    def symbol_select(self, s, on):
        return s in self.names

    def symbols_get(self, group="*"):
        key = group.strip("*")
        return [SimpleNamespace(name=n) for n in sorted(self.names) if key in n]

    def symbol_info(self, s):
        gold = s.startswith("XAU")
        return SimpleNamespace(swap_long=-61.5 if gold else -18.0, swap_short=22.1 if gold else -18.0, swap_mode=1 if gold else 2,
                               swap_rollover3days=3 if gold else 5, trade_contract_size=100.0 if gold else 1.0,
                               point=0.001 if gold else 0.01, digits=3 if gold else 2, trade_tick_value=0.1,
                               trade_tick_size=0.001, currency_profit="USD", currency_margin="USD", spread=160,
                               trade_calc_mode=0, bid=4000.0 if gold else 90_000.0, ask=4000.2 if gold else 90_010.0,
                               name=s, visible=True)


def run(argv, mt5=None, post=None, env=None):
    lines = []
    sent = []
    env = {"SPARKZ_BRIDGE_TOKEN": TOKEN, "BRIDGE_TRADE": "false", "EXECUTION_MODE": "SIMULATION", **(env or {})}
    post = post or (lambda url, token, body: sent.append((url, token, body)) or {"stored": [s["symbol"] for s in body["specs"]]})
    code = cs.main(argv, environ=env, mt5_module=mt5 or FakeMT5(), post=post, out=lines.append)
    return code, lines, sent


# ---------------------------------------------------------------- the collector
def test_collects_several_symbols_without_trade_and_without_any_order_function():
    mt5 = FakeMT5()
    code, lines, sent = run(["--symbols", "XAUUSDm,BTCUSDm,ETHUSDm", "--server", "http://s:8000"], mt5)
    assert code == 0 and not mt5.trading                              # nothing trading-related was called
    url, token, body = sent[0]
    assert url == "http://s:8000/api/costs/swaps/report" and token == TOKEN
    assert [s["symbol"] for s in body["specs"]] == ["XAUUSDm", "BTCUSDm", "ETHUSDm"] and body["failed"] == []
    g = body["specs"][0]
    assert (g["swap_long"], g["swap_short"], g["swap_mode_name"], g["swap_rollover3days_name"]) == (-61.5, 22.1, "POINTS", "Wednesday")
    assert (g["contract_size"], g["point"], g["digits"], g["tick_value"], g["tick_size"], g["spread_points"]) == (100.0, 0.001, 3, 0.1, 0.001, 160)
    assert g["currency_profit"] == "USD" and g["trade_calc_mode"] == 0 and g["bid"] == 4000.0
    assert body["account_demo"] is True and body["server"] == "Exness-MT5Trial9"
    text = json.dumps(body) + " ".join(lines)
    assert "51234567" not in text and "never" not in text and "Owner Name" not in text and TOKEN not in text
    assert ("shutdown",) in mt5.calls


def test_unknown_symbols_are_reported_never_substituted():
    code, lines, sent = run(["--symbols", "XAUUSD,BTCUSDm,NOPE"])
    body = sent[0][2]
    assert [s["symbol"] for s in body["specs"]] == ["BTCUSDm"]
    failed = {f["symbol"]: f["reason"] for f in body["failed"]}
    assert set(failed) == {"XAUUSD", "NOPE"} and "similar: XAUUSDm" in failed["XAUUSD"]
    assert code == 1 and any(line.startswith("  FAIL  NOPE") for line in lines)


def test_nothing_collected_sends_nothing():
    code, lines, sent = run(["--symbols", "AAA,BBB"])
    assert code == 1 and sent == [] and "nothing collected" in lines[-1]


def test_read_only_proxy_refuses_every_trading_function():
    ro = cs.ReadOnlyMT5(FakeMT5())
    for f in ORDER_FUNCS:
        with pytest.raises(PermissionError):
            getattr(ro, f)
    with pytest.raises(PermissionError):
        ro.order_send = print
    assert ro.symbol_info("XAUUSDm").swap_long == -61.5


def test_dry_run_needs_no_token_and_sends_nothing(tmp_path):
    out = tmp_path / "r.json"
    code, lines, sent = run(["--symbols", "ETHUSDm", "--dry-run", "--out", str(out)], env={"SPARKZ_BRIDGE_TOKEN": ""})
    assert code == 0 and sent == [] and json.loads(out.read_text())["specs"][0]["symbol"] == "ETHUSDm"


def test_server_down_is_reported_without_the_token():
    def down(url, token, body):
        raise RuntimeError("connection refused")
    code, lines, _ = run(["--symbols", "XAUUSDm"], post=down)
    assert code == 4 and "Is START_SPARKZ.bat running" in lines[-1] and TOKEN not in " ".join(lines)


def test_collector_never_imports_the_trader_or_trading_code():
    import ast
    src = (BRIDGE / "collect_mt5_specs.py").read_text()
    tree = ast.parse(src)
    imported = {a.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
    modules = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert "Trader" not in imported and "mt5_trader" not in imported | modules
    names = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)} | {
        n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    assert not names & {"order_send", "order_check", "positions_get", "Trader"}
    assert "environ[" not in src.replace('environ.get("SPARKZ_BRIDGE_TOKEN"', "")    # never writes a setting
    code = ("import sys; sys.argv=['x']; sys.path.insert(0, %r); import collect_mt5_specs, mt5_bridge; "
            "assert 'mt5_trader' not in sys.modules, sorted(sys.modules); print('clean')") % str(BRIDGE)
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=BRIDGE)
    assert r.stdout.strip() == "clean", r.stderr


# ---------------------------------------------------------------- the server side
@pytest.fixture()
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("SPARKZ_BRIDGE_TOKEN", TOKEN)
    store = sw.SpecStore(tmp_path / "specs.json")
    monkeypatch.setattr(sw, "SPECS", store)
    monkeypatch.setattr(costs, "SPECS", store)
    a = FastAPI()
    a.include_router(costs.router)
    return SimpleNamespace(c=TestClient(a), store=store)


def report_body(**over):
    mt5 = cs.ReadOnlyMT5(FakeMT5())
    body = cs.build_report(mt5, ["XAUUSDm", "BTCUSDm", "ETHUSDm", "NOPE"])
    body.update(over)
    return body


def test_report_needs_the_bridge_token(api):
    body = report_body()
    assert api.c.post("/api/costs/swaps/report", json=body).status_code == 401
    assert api.c.post("/api/costs/swaps/report", json=body, headers={"X-Bridge-Token": "wrong"}).status_code == 401
    assert api.store.all() == {}


def test_report_is_stored_apart_from_the_account_and_shown_by_get(api):
    before = ORDERS.account_report()
    r = api.c.post("/api/costs/swaps/report", json=report_body(), headers={"X-Bridge-Token": TOKEN}).json()
    assert r["stored"] == ["XAUUSDm", "BTCUSDm", "ETHUSDm"] and r["failed_on_mt5"][0]["symbol"] == "NOPE"
    assert ORDERS.account_report() == before                        # the trading account state is untouched
    saved = json.loads((api.store.path).read_text())
    assert saved["XAUUSDM"]["source"] == "mt5_collector" and saved["XAUUSDM"]["account_demo"] is True
    g = api.c.get("/api/costs/swaps").json()
    cur = g["current_broker"]["symbols"]["XAUUSDM"]
    assert cur["swap_mode"] == "POINTS" and cur["triple_swap_day"] == "Wednesday" and cur["account"] == "demo"
    assert cur["long_cost_pct_per_year"] == pytest.approx(61.5 * 0.001 / 4000.1 * 365 * 100, rel=1e-3)
    assert cur["short_cost_pct_per_year"] == 0.0 and cur["updated_at"]
    assert "NO swap" in g["historical_assumptions"]["what"] and g["historical_assumptions"]["sensitivity"]["XAUUSD"]
    # the swap check now uses these rates (gold: about 0.56 %/yr on longs, shorts credited -> 0)
    chk = g["swap_check"]["XAUUSD"]
    assert chk["broker"]["source"] == "mt5_collector" and chk["broker"]["long_pct"] == pytest.approx(0.561, abs=0.01)


@pytest.mark.parametrize("bad", [
    {"symbol": "XAU USD; drop"},
    {"swap_mode": 9},
    {"swap_rollover3days": 7},
    {"contract_size": 0},
    {"point": -0.01},
    {"swap_long": "abc"},
    {"currency_profit": "US$"},
])
def test_report_validation(api, bad):
    body = report_body()
    body["specs"][0].update(bad)
    r = api.c.post("/api/costs/swaps/report", json=body, headers={"X-Bridge-Token": TOKEN})
    assert r.status_code == 422 and api.store.all() == {}


def test_report_refuses_missing_and_non_finite_values(api):
    body = report_body()
    del body["specs"][0]["swap_short"]
    assert api.c.post("/api/costs/swaps/report", json=body, headers={"X-Bridge-Token": TOKEN}).status_code == 422
    raw = json.dumps(report_body()).replace("-61.5", "NaN", 1)          # NaN is legal in Python's JSON reader
    r = api.c.post("/api/costs/swaps/report", content=raw,
                   headers={"X-Bridge-Token": TOKEN, "Content-Type": "application/json"})
    assert r.status_code == 422
    assert api.c.post("/api/costs/swaps/report", json={**report_body(), "specs": []},
                      headers={"X-Bridge-Token": TOKEN}).status_code == 422
    assert api.store.all() == {}


def test_report_never_keeps_credentials(api):
    body = report_body(login=51234567, password="secret", investor_password="x")
    body["specs"][0]["password"] = "secret"
    api.c.post("/api/costs/swaps/report", json=body, headers={"X-Bridge-Token": TOKEN})
    text = api.store.path.read_text()
    assert "secret" not in text and "51234567" not in text


# ---------------------------------------------------------------- the REAL application (app.main), not a test router
def test_the_running_application_serves_the_report_route(monkeypatch, tmp_path):
    """Integration: the route is registered in app.main (OpenAPI lists POST), works with the dashboard password
    switched ON (the collector has no dashboard login, only the bridge token), stores in SPECS, leaves ORDERS alone
    and is returned by GET /api/costs/swaps."""
    import app.main as m
    from app.auth import hash_password
    monkeypatch.setenv("SPARKZ_BRIDGE_TOKEN", TOKEN)
    monkeypatch.setenv("SPARKZ_DASHBOARD_PASSWORD_HASH", hash_password("owner pass 123"))
    monkeypatch.delenv("SPARKZ_DASHBOARD_PASSWORD", raising=False)
    monkeypatch.setattr("app.config.DATA_DIR", tmp_path)
    store = sw.SpecStore(tmp_path / "specs.json")
    monkeypatch.setattr(sw, "SPECS", store)
    monkeypatch.setattr(costs, "SPECS", store)
    c = TestClient(m.app)

    # registered in the application itself
    def flat(routes, prefix=""):                         # FastAPI 0.165 nests included routers
        for r in routes:
            inner = getattr(r, "original_router", None)
            if inner is not None:
                yield from flat(inner.routes, prefix + getattr(inner, "prefix", ""))
            elif getattr(r, "methods", None):
                for meth in r.methods:
                    path = r.path if r.path.startswith(prefix) else prefix + r.path
                    yield path, meth, getattr(r, "endpoint", None)
    routes = {(p, meth): ep for p, meth, ep in flat(m.app.routes)}
    assert routes[("/api/costs/swaps/report", "POST")] is costs.report        # this exact handler, in app.main
    assert routes[("/api/costs/swaps", "GET")] is costs.swaps
    api = c.get("/openapi.json").json()
    assert "post" in api["paths"]["/api/costs/swaps/report"] and "get" in api["paths"]["/api/costs/swaps"]
    schema = api["paths"]["/api/costs/swaps/report"]["post"]["requestBody"]["content"]["application/json"]["schema"]
    assert {"specs", "failed", "account_demo", "server"} <= set(schema["properties"])

    # token: the bridge token, not the dashboard login
    body = report_body()
    assert c.post("/api/costs/swaps/report", json=body).json()["detail"] == "invalid bridge token"
    assert c.post("/api/costs/swaps/report", json=body, headers={"X-Bridge-Token": "x"}).status_code == 401
    assert c.get("/api/costs/swaps").status_code == 401                  # reading stays behind the dashboard login
    assert c.put("/api/costs/swaps/report", json=body, headers={"X-Bridge-Token": TOKEN}).status_code in (401, 405)

    # bad data, NaN, infinity, missing fields
    hdr = {"X-Bridge-Token": TOKEN}
    for raw in (json.dumps(body).replace("-61.5", "NaN", 1), json.dumps(body).replace("-61.5", "Infinity", 1),
                json.dumps(body).replace("-61.5", "-Infinity", 1), "{not json"):
        assert c.post("/api/costs/swaps/report", content=raw, headers={**hdr, "Content-Type": "application/json"}).status_code == 422
    missing = json.loads(json.dumps(body))
    del missing["specs"][1]["swap_mode"]
    assert c.post("/api/costs/swaps/report", json=missing, headers=hdr).status_code == 422
    assert store.all() == {}

    # a valid report: stored, account state untouched
    before = ORDERS.account_report()
    r = c.post("/api/costs/swaps/report", json=body, headers=hdr)
    assert r.status_code == 200 and r.json()["stored"] == ["XAUUSDm", "BTCUSDm", "ETHUSDm"]
    assert ORDERS.account_report() == before
    assert set(store.all()) == {"XAUUSDM", "BTCUSDM", "ETHUSDM"}

    # the GET endpoint returns them (with the dashboard login)
    tok = c.post("/api/auth/login", json={"password": "owner pass 123"}).json()["token"]
    g = c.get("/api/costs/swaps", headers={"Authorization": f"Bearer {tok}"}).json()
    cur = g["current_broker"]["symbols"]
    assert set(cur) == {"XAUUSDM", "BTCUSDM", "ETHUSDM"} and cur["XAUUSDM"]["source"] == "mt5_collector"
    assert cur["XAUUSDM"]["long_cost_pct_per_year"] > 0 and g["swap_check"]["XAUUSD"]["broker"]["source"] == "mt5_collector"


def test_the_collector_reaches_the_real_application_over_its_own_http_client(monkeypatch, tmp_path):
    """The collector's own post function, pointed at app.main through the test client's transport."""
    import app.main as m
    monkeypatch.setenv("SPARKZ_BRIDGE_TOKEN", TOKEN)
    monkeypatch.delenv("SPARKZ_DASHBOARD_PASSWORD", raising=False)
    monkeypatch.delenv("SPARKZ_DASHBOARD_PASSWORD_HASH", raising=False)
    store = sw.SpecStore(tmp_path / "specs.json")
    monkeypatch.setattr(sw, "SPECS", store)
    monkeypatch.setattr(costs, "SPECS", store)
    c = TestClient(m.app)

    def post(url, token, payload):                    # same contract as mt5_bridge.http_post
        r = c.post(url.replace("http://sparkz", ""), json=payload, headers={"X-Bridge-Token": token})
        if r.status_code >= 400:
            raise RuntimeError(f"server answered HTTP {r.status_code}: {r.text[:300]}")
        return r.json()
    code, lines, _ = run(["--symbols", "XAUUSDm,ETHUSDm", "--server", "http://sparkz"], post=post)
    assert code == 0 and "Server stored: XAUUSDm, ETHUSDm" in lines[-1] and set(store.all()) == {"XAUUSDM", "ETHUSDM"}
    code, lines, _ = run(["--symbols", "XAUUSDm"], post=post, env={"SPARKZ_BRIDGE_TOKEN": "wrong"})
    assert code == 4 and "HTTP 401" in lines[-1]


@pytest.mark.parametrize("argv", [
    ["--symbols", "XAUUSDm,BTCUSDm,ETHUSDm"],              # one word (what Python gets from %* on Windows)
    ["--symbols", "XAUUSDm", "BTCUSDm", "ETHUSDm"],        # separate words (cmd's own comma splitting)
    ["--symbols", "XAUUSDm,", "BTCUSDm", "ETHUSDm"],       # mixed
    ["--symbols", "XAUUSDm;BTCUSDm,ETHUSDm"],
])
def test_every_symbol_is_collected_however_windows_splits_the_list(argv):
    code, lines, sent = run(argv)
    assert code == 0 and [s["symbol"] for s in sent[0][2]["specs"]] == ["XAUUSDm", "BTCUSDm", "ETHUSDm"]


def test_the_batch_file_passes_all_symbols():
    bat = (BRIDGE.parent / "COLLECT_MT5_SPECS.bat").read_text()
    assert "--symbols %*" in bat and "--symbols %1" not in bat
