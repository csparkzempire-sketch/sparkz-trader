"""Analysis desk: grades from stored evidence, per-market analysis (active and developing setups, sizing, direction
labels), drawings, and the MT5 drawing endpoint (token, exact broker symbol, line format)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from app.assistant.context import resample
from app.desk import analyse as A
from app.desk import grades as G
from app.sumi import engines as E
from app.sumi import snapshot as S
from app.sumi.contract import EngineResult

SPEC = {"contract_size": 100, "tick_size": 0.01, "tick_value": 1.0, "volume_min": 0.01, "volume_step": 0.01}


def snap(symbol="XAUUSD", equity=50000.0):
    t = pd.date_range("2025-01-06", periods=180 * 96, freq="15min", tz="UTC")
    t = t[t.weekday < 5]
    c = 2000 + np.cumsum(np.random.default_rng(1).normal(0, 0.8, len(t)))
    o = np.r_[c[0], c[:-1]]
    m15 = pd.DataFrame({"timestamp": t, "open": o, "high": np.maximum(o, c) + 0.4, "low": np.minimum(o, c) - 0.4,
                        "close": c, "volume": 100.0})
    fr = {"15m": m15, "1h": resample(m15, "1h"), "4h": resample(m15, "4h"), "1d": resample(m15, "1d")}
    now = t[-1] + pd.Timedelta(minutes=16)
    mid = float(c[-1])
    return S.build(symbol, fr, now, broker_symbol=symbol + "m", quote={"bid": mid - 0.1, "ask": mid + 0.1, "mid": mid, "age_s": 1},
                   spread=0.2, spec=SPEC, account={"demo": True, "equity": equity, "margin_free": equity, "leverage": 500},
                   news={"mode": "NORMAL"})


def VS(direction="BULLISH", signal=None):
    return EngineResult("validated_strategy", "S", "XAUUSD", "t", "v", "AVAILABLE", direction, None, "1d", "days", signal=signal)


BUY = {"side": "BUY", "strategy": "TREND_FOLLOWING", "eligibility": "PROVISIONALLY_VALIDATED", "selector_gate": None,
       "plan": {"entry": 2000.0, "stop_loss": 1980.0, "take_profit": [2040.0], "risk_reward": 2.0, "strategy_detector": "trend"}}


def test_grades_come_from_stored_evidence():
    g = G.trend_following("XAUUSD")
    assert g["grade"] == "PROVEN" and "daily trades" in g["evidence"]
    assert G.trend_following("EURUSD")["grade"] == "UNPROVEN"
    assert G.triangle("XAUUSD")["grade"] == "PROMISING" and G.triangle("BTCUSD")["grade"] == "UNPROVEN"


def test_active_daily_setup_with_sizing_and_drawings(monkeypatch):
    monkeypatch.setattr(E, "validated_strategy", lambda *a, **k: VS("BULLISH", BUY))
    monkeypatch.setattr(A, "_triangle", lambda *a, **k: {**G.triangle("XAUUSD"), "status": "NONE", "how": "none"})
    r = A.analyse(snap())
    s = next(x for x in r["setups"] if x["key"] == "TREND_FOLLOWING")
    assert s["status"] == "ACTIVE" and s["side"] == "BUY" and s["stop"] == 1980.0 and s["tp1"] == 2040.0
    assert s["tp2"] == 2060.0 and s["rr"] == 2.0 and s["sizing"]["ok"] and s["sizing"]["lots"] > 0
    names = {d["name"] for d in r["drawings"]}
    assert {"d1_entry", "d1_sl", "d1_tp1", "d1_tp2"} <= names
    assert r["status"] == "ACTIVE" and r["summary"].startswith("BUY")


def test_size_never_forced_and_minimum_equity_shown(monkeypatch):
    monkeypatch.setattr(E, "validated_strategy", lambda *a, **k: VS("BULLISH", BUY))
    monkeypatch.setattr(A, "_triangle", lambda *a, **k: {**G.triangle("XAUUSD"), "status": "NONE", "how": "none"})
    s = next(x for x in A.analyse(snap(equity=100.0))["setups"] if x["key"] == "TREND_FOLLOWING")
    assert s["sizing"]["ok"] is False and s["sizing"]["minimum_equity"] > 100 and "at least" in s["sizing"]["detail"]


def test_developing_triangle_gives_both_triggers(monkeypatch):
    from app.market.chart_patterns import decision as CD
    monkeypatch.setattr(E, "validated_strategy", lambda *a, **k: VS("NEUTRAL"))
    form = {"pattern": "symmetrical_triangle", "state": "BREAKOUT_PENDING", "up_trigger": 2010.0, "down_trigger": 1995.0,
            "height": 12.0, "pivots": [{"kind": "H", "price": 2012.0}, {"kind": "L", "price": 1994.0}],
            "lines": {"upper": {"t0": "2025-06-01T00:00:00+00:00", "y0": 2015.0, "t1": "2025-06-02T00:00:00+00:00", "y1": 2010.0},
                      "lower": {"t0": "2025-06-01T00:00:00+00:00", "y0": 1990.0, "t1": "2025-06-02T00:00:00+00:00", "y1": 1995.0}}}
    monkeypatch.setattr(CD, "analyse", lambda *a, **k: {"decision": "WAIT", "formations": [form],
                                                         "wait": {"candles_before_expiry": 12}})
    r = A.analyse(snap())
    s = next(x for x in r["setups"] if x["key"] == "CHART_TRIANGLE_1H")
    assert s["status"] == "DEVELOPING" and "above 2010" in s["buy_if"]["trigger"] and "below 1995" in s["sell_if"]["trigger"]
    assert s["buy_if"]["tp1"] == 2022.0 and s["sell_if"]["tp1"] == 1983.0 and "12" in s["expires"]
    names = {d["name"] for d in r["drawings"]}
    assert {"tri_upper", "tri_lower", "tri_buy", "tri_sell"} <= names


def test_unproven_market_gets_context_but_no_trade_ideas(monkeypatch):
    monkeypatch.setattr(E, "validated_strategy", lambda *a, **k: VS("BULLISH", BUY))
    r = A.analyse(snap("EURUSD"))
    assert r["setups"] == [] and r["direction"] and r["levels"] and "no proven or promising" in r["summary"]


def test_direction_needs_two_agreeing_views(monkeypatch):
    monkeypatch.setattr(E, "validated_strategy", lambda *a, **k: VS("BULLISH"))
    monkeypatch.setattr(A, "_triangle", lambda *a, **k: {**G.triangle("XAUUSD"), "status": "NONE", "how": "none"})
    r = A.analyse(snap())
    if sum("BULL" in str(v) for v in r["views"].values()) == 1 and not any("BEAR" in str(v) for v in r["views"].values()):
        assert r["direction"] == "LEANING BULLISH"


def test_stale_data_is_a_data_problem():
    s = snap()
    s["quality"]["1h"] = {"ok": False, "quality": "REJECTED", "problems": ["stale: 300 min"]}
    r = A.analyse(s)
    assert r["status"] == "DATA_PROBLEM" and "stale" in r["summary"]


def test_mt5_endpoint_format_token_and_symbol(monkeypatch):
    from fastapi import HTTPException

    from app.api import desk as D
    from app.desk.scanner import DESK
    monkeypatch.setenv("SPARKZ_BRIDGE_TOKEN", "secret-token-123")
    DESK.results["XAUUSD"] = {"analysed_at": pd.Timestamp.now(tz="UTC").isoformat(), "broker_symbol": "XAUUSDm",
                              "direction": "BULLISH", "summary": "BUY - Daily trend-following (PROVEN)",
                              "drawings": [{"type": "hline", "name": "d1_entry", "price": 2000.0, "color": "#5fb3f6", "label": "BUY entry 2000"},
                                           {"type": "trend", "name": "tri_upper", "t1": "2025-06-01T00:00:00+00:00", "p1": 2015.0,
                                            "t2": "2025-06-02T00:00:00+00:00", "p2": 2010.0, "color": "#e0b44c", "label": "triangle upper"}]}
    with pytest.raises(HTTPException):
        D.mt5_drawings("XAUUSDm", x_bridge_token="wrong")
    txt = D.mt5_drawings("XAUUSDm", x_bridge_token="secret-token-123")
    lines = txt.strip().split("\n")
    assert lines[0].startswith("STATUS|SPARKZ BULLISH") and lines[1] == "HLINE|d1_entry|0|2000.0|0|0|5fb3f6|solid|BUY entry 2000"
    assert lines[2].startswith("TREND|tri_upper|1748736000|2015.0|1748822400|2010.0|e0b44c")
    other = D.mt5_drawings("XAUUSD.raw", x_bridge_token="secret-token-123")
    assert "not XAUUSD.raw" in other                                            # exact broker symbol only
    DESK.results.pop("XAUUSD", None)
