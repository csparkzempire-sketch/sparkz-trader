"""PR #73 validation review: swap costs from MT5, the swap sensitivity study, the stricter statistics, provenance,
PROVISIONALLY_VALIDATED vs VALIDATED, and the execution-safety rules around them."""

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

import app.costs.swaps as sw
from app.hybrid import eligibility as elig
from app.hybrid import provenance, stats
from app.research import swap_sensitivity as ss
from tests.test_approvals import setup  # noqa: F401  (fixture)

SPEC = importlib.util.spec_from_file_location("mt5_trader_v", Path(__file__).resolve().parents[2] / "bridge" / "mt5_trader.py")
mt = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mt)


# ---------------------------------------------------------------- statistics
def test_hac_bootstrap_and_multiplicity():
    rng = np.random.default_rng(3)
    e = rng.normal(0, 1, 600)
    ar = np.empty(600)
    ar[0] = e[0]
    for i in range(1, 600):
        ar[i] = 0.6 * ar[i - 1] + e[i]                    # positively correlated results
    r = ar * 0.3 + 0.05
    assert stats.hac_t(r)["t"] < stats.plain_t(r)          # HAC widens the error bar for correlated trades
    b1, b2 = stats.block_bootstrap(r), stats.block_bootstrap(r)
    assert b1 == b2 and b1["block"] == 9                   # fixed seed: reproducible; block = ceil(600^(1/3))
    assert stats.critical_t(1) == pytest.approx(1.64, abs=0.01) and stats.critical_t(33) == pytest.approx(2.96, abs=0.01)
    t = pd.Series(pd.date_range("2010-01-01", periods=600, freq="7D"))
    ev = elig.evaluate_trades(r, t)
    assert ev["conservative_t"] == min(ev["t_stat"], ev["hac_t"], ev["monthly_t"])


def test_a_positive_average_alone_is_not_enough():
    t = pd.Series(pd.date_range("2010-01-01", periods=200, freq="10D"))
    noisy = np.random.default_rng(5).normal(0, 3, 200)
    noisy += 0.05 - noisy.mean()                            # exactly +0.05R average, huge spread
    ev = elig.evaluate_trades(noisy, t)
    assert ev["avg_r"] > 0 and not ev["passed"] and not ev["checks"]["expectancy"]["passed"]
    assert not ev["checks"]["bootstrap"]["passed"]


# ---------------------------------------------------------------- provenance
def test_code_hash_is_the_same_on_every_python_version():
    """A fixed snippet's fingerprint, the same on Python 3.11, 3.12 and 3.13 (it used to differ: ast.dump's text
    changed in 3.13, so unchanged strategy code looked changed on a newer Python)."""
    snippet = 'def f(x, y=2):\n    """doc"""\n    return [i * y for i in range(x) if i > 1]  # c\n'
    assert provenance.code_hash(snippet) == "0382f73ea88a85ae27d155d80acdada842d11480fd68a0e79be31989013c75e7"
    assert provenance.code_hash(snippet.replace("i > 1", "i > 2")) != provenance.code_hash(snippet)


def test_fingerprint_ignores_comments_but_not_logic():
    a = "def f(x):\n    '''doc'''\n    return x + 1  # note\n"
    b = "def f(x):\n    '''other doc'''\n    # a comment\n    return x + 1\n"
    c = "def f(x):\n    return x + 2\n"
    assert provenance.code_hash(a) == provenance.code_hash(b) != provenance.code_hash(c)
    assert provenance.preset_hash("a: 1\nb: 2\n") == provenance.preset_hash("b: 2   # x\na: 1\n")


def test_the_study_still_matches_the_running_strategy_code():
    chk = provenance.check()
    assert chk["matches"], ("strategy code, preset or evidence changed since the study: re-run the study, then "
                            "python -m app.hybrid.provenance --record --commit <sha>. " + chk["detail"])
    assert chk["evidence_commit"] == "694394e"


# ---------------------------------------------------------------- swap arithmetic and the study
def test_annual_cost_conversion_by_swap_mode():
    pts = {"swap_long": -50.0, "swap_short": 10.0, "swap_mode": 1, "point": 0.01, "contract_size": 100}
    assert sw.annual_cost_pct(pts, "long", 2000.0) == pytest.approx(50 * 0.01 / 2000 * 365 * 100, rel=1e-3)
    assert sw.annual_cost_pct(pts, "short", 2000.0) == 0.0                 # a credit is never counted as income
    money = {"swap_long": -20.0, "swap_short": -5.0, "swap_mode": 2, "contract_size": 1.0}
    assert sw.annual_cost_pct(money, "long", 50_000.0) == pytest.approx(20 / 50_000 * 365 * 100, rel=1e-3)
    assert sw.annual_cost_pct({"swap_long": -7.3, "swap_mode": 5}, "long", 1.0) == pytest.approx(7.3 * 365 / 360, rel=1e-3)
    assert sw.annual_cost_pct({"swap_long": -1, "swap_mode": 7}, "long", 1.0) is None
    assert sw.annual_cost_pct({"swap_long": -1, "swap_mode": 0}, "long", 1.0) == 0.0


def test_nights_gold_triple_wednesday_crypto_every_day():
    # Monday 10:00 -> next Monday 10:00 UTC: gold Mon, Tue, Wed(x3), Thu, Fri rollovers = 7; crypto 7 nights
    n, triples, weekend = ss.charges("2026-11-30 10:00+00:00", "2026-12-07 10:00+00:00", "XAUUSD")
    assert (n, triples, weekend) == (7, 1, True)
    assert ss.charges("2026-11-30 10:00+00:00", "2026-12-07 10:00+00:00", "BTCUSD")[0] == 7
    assert ss.charges("2026-12-01 10:00+00:00", "2026-12-01 20:00+00:00", "XAUUSD")[0] == 0     # closed same day
    assert ss.charges("2026-12-02 10:00+00:00", "2026-12-02 22:00+00:00", "XAUUSD")[0] == 3     # one Wednesday


def test_break_even_rate_is_where_the_average_reaches_zero():
    r = np.array([1.0, -0.5, 0.8, -0.2] * 30)
    coef = np.full(len(r), 0.01)
    be = ss.break_even(r, coef)
    assert be["expectancy_zero_pct"] == pytest.approx(r.mean() / 0.01, abs=0.1)
    assert 0 <= be["t_2_pct"] <= be["expectancy_zero_pct"]


def test_swap_study_reports_original_and_adjusted_results():
    d = ss.study_market("XAUUSD")
    assert d["original"]["avg_r"] == pytest.approx(0.13, abs=0.001)
    g = d["grid"]["both"]
    assert g["0"]["avg_r"] == d["original"]["avg_r"] and g["40"]["avg_r"] < g["10"]["avg_r"] < g["0"]["avg_r"]
    assert d["grid"]["long_only"]["20"]["avg_r"] > g["20"]["avg_r"]       # charging one side costs less
    assert sum(b["trades"] for b in d["buckets"]) == d["trades"]


# ---------------------------------------------------------------- promotion to VALIDATED
def _specs(tmp_path, long_pts, short_pts):
    store = sw.SpecStore(tmp_path / "specs.json")
    store.record([{"symbol": "ETHUSDm", "swap_long": long_pts, "swap_short": short_pts, "swap_mode": 1,
                   "point": 0.01, "contract_size": 1.0, "swap_rollover3days": 3}], demo=True, server="demo")
    return store


def test_promotion_needs_every_check(tmp_path, monkeypatch):
    # cheap swaps (about 0.5 %/yr on longs, shorts credited) and an independent check recorded for this exact
    # fingerprint: ETH (which also clears the multiple-testing bar) becomes VALIDATED
    monkeypatch.setattr(sw, "SPECS", _specs(tmp_path, -5.0, 1.0))
    ver = tmp_path / "verification.json"
    ver.write_text('{"ETHUSD": {"fingerprint": "%s", "verified_by": "auditor", "date": "2026-12-09"}}'
                   % provenance.check()["current"])
    monkeypatch.setattr(elig, "VERIFICATION_PATH", ver)
    eth = elig.status_of("TREND_FOLLOWING", "ETHUSD", "1d")
    assert eth["status"] == "VALIDATED" and eth["live_eligible"], eth["promotion"]["blockers"]
    # the record was for another code version -> provisional again
    ver.write_text('{"ETHUSD": {"fingerprint": "old", "verified_by": "auditor"}}')
    assert elig.status_of("TREND_FOLLOWING", "ETHUSD", "1d")["status"] == "PROVISIONALLY_VALIDATED"
    # expensive swaps fail the swap check
    monkeypatch.setattr(sw, "SPECS", _specs(tmp_path, -4000.0, -4000.0))
    chk = elig.swap_check("ETHUSD")
    assert not chk["passed"] and chk["avg_r_with_2x_swap"] < chk["avg_r_with_swap"] < 0.267
    # gold fails the multiple-testing bar whatever its swaps: never VALIDATED on this evidence
    assert not elig.status_of("TREND_FOLLOWING", "XAUUSD", "1d")["evidence"]["multiple_testing"]["passed"]


# ---------------------------------------------------------------- the bridge reports the broker's swap specs
class SpecMT5:
    ACCOUNT_TRADE_MODE_DEMO = 0

    def symbol_info(self, s):
        if s == "NOPE":
            return None
        return SimpleNamespace(swap_long=-61.5, swap_short=22.1, swap_mode=1, swap_rollover3days=3,
                               trade_contract_size=100.0, point=0.001, digits=3, trade_tick_value=0.1,
                               trade_tick_size=0.001, currency_profit="USD", currency_margin="USD", spread=160,
                               trade_calc_mode=0)


def test_bridge_reports_swap_specs_and_the_server_keeps_them(tmp_path, monkeypatch):
    t = mt.Trader(SpecMT5(), "XAUUSDm", "http://x", "t", post=None, get=None, log=lambda s: None)
    t.spec_symbols = ["XAUUSDm", "BTCUSDm", "NOPE", "XAUUSDm"]
    specs = t.symbol_specs()
    assert [s["symbol"] for s in specs] == ["XAUUSDm", "BTCUSDm"]
    x = specs[0]
    assert (x["swap_long"], x["swap_short"], x["swap_mode_name"], x["swap_rollover3days_name"]) == (-61.5, 22.1, "POINTS", "Wednesday")
    store = sw.SpecStore(tmp_path / "s.json")
    store.record(specs, demo=True, server="Exness-MT5Trial")
    again = sw.SpecStore(tmp_path / "s.json")                          # survives a restart
    assert again.get("XAUUSD")["swap_long"] == -61.5 and again.get("XAUUSD")["account_demo"] is True
    monkeypatch.setattr(sw, "SPECS", again)
    r = sw.broker_rates("XAUUSD", 4000.0)
    assert r["long_pct"] == pytest.approx(61.5 * 0.001 / 4000 * 365 * 100, rel=1e-3) and r["short_pct"] == 0.0


def test_swaps_endpoint():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api import costs
    api = FastAPI()
    api.include_router(costs.router)
    d = TestClient(api).get("/api/costs/swaps").json()
    assert "MT5 keeps no swap history" in d["note"] and set(d["swap_check"]) == {"XAUUSD", "BTCUSD", "ETHUSD"}
    assert d["sensitivity"]["XAUUSD"]["break_even"]["both"]["expectancy_zero_pct"] > 0


# ---------------------------------------------------------------- execution safety
def test_paused_or_emergency_stopped_multi_market_robot_neither_proposes_nor_approves(setup):  # noqa: F811
    m = setup.m
    p = m.scan()[0]
    m.paused = True
    assert m.scan() == []
    with pytest.raises(Exception, match="paused"):
        m.approve(p["id"])
