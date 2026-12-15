"""Chart pattern intelligence: formations on hand-drawn price paths, breakout / retest / failure / expiry, look-ahead,
plans, the combined decision's gates and SHADOW status. Synthetic candles only."""

from __future__ import annotations

from datetime import timedelta

import numpy as np
import pandas as pd
import pytest

from app.assistant.context import build, resample
from app.market.chart_patterns import decision as D
from app.market.chart_patterns import plan as P
from app.market.chart_patterns.breakout import walk
from app.market.chart_patterns.formations import detect
from app.market.chart_patterns.geometry import Cfg, atr_at
from app.market.candlestick_intelligence.signals import Register

CFG = Cfg()


def path(wp: list[tuple], wick: float = 0.3, lead: int = 0, extra: list[tuple] | None = None, start="2025-03-03"):
    """Piecewise-linear closes through (candle, price) waypoints; optional explicit (o, h, l, c) candles after."""
    xs, ys = [w[0] for w in wp], [w[1] for w in wp]
    c = np.interp(np.arange(xs[-1] + 1), xs, ys)
    if lead:
        c = np.r_[np.full(lead, c[0]), c]
    rows, p = [], c[0]
    for v in c:
        rows.append((p, max(p, v) + wick, min(p, v) - wick, v))
        p = v
    rows += extra or []
    t = pd.date_range(start, periods=len(rows), freq="15min", tz="UTC")
    return pd.DataFrame({"timestamp": t, "open": [r[0] for r in rows], "high": [r[1] for r in rows],
                         "low": [r[2] for r in rows], "close": [r[3] for r in rows], "volume": 100.0})


def found(df, i=None) -> dict:
    ctx = build(df, "15m")
    i = len(df) - 1 if i is None else i
    return {f.name: f for f in detect(ctx, i, CFG)}


SHAPES = {
    "double_top": [(0, 100), (40, 112), (55, 106), (70, 112), (80, 108.5)],
    "double_bottom": [(0, 112), (40, 100), (55, 106), (70, 100), (80, 103.5)],
    "head_and_shoulders": [(0, 100), (30, 108), (40, 104), (55, 113), (70, 104.2), (85, 108.2), (92, 106)],
    "inverse_head_and_shoulders": [(0, 113), (30, 105), (40, 109), (55, 100), (70, 108.8), (85, 104.8), (92, 107)],
    "ascending_triangle": [(0, 95), (20, 110), (30, 102), (40, 110), (48, 105), (56, 110), (62, 107.5), (66, 109)],
    "descending_triangle": [(0, 115), (20, 100), (30, 108), (40, 100), (48, 105), (56, 100), (62, 102.5), (66, 101)],
    "symmetrical_triangle": [(0, 100), (20, 112), (30, 102), (40, 110), (48, 104), (56, 108.5), (62, 105.5), (66, 107)],
    "rising_wedge": [(0, 95), (20, 104), (30, 101), (40, 108), (48, 106), (56, 110.5), (62, 109.5), (66, 110.3)],
    "falling_wedge": [(0, 115), (20, 106), (30, 109), (40, 102), (48, 104), (56, 99.5), (62, 100.5), (66, 99.7)],
    "ascending_channel": [(0, 95), (20, 104), (30, 100), (40, 108), (50, 104), (60, 112), (70, 108), (76, 110)],
    "descending_channel": [(0, 115), (20, 106), (30, 110), (40, 102), (50, 106), (60, 98), (70, 102), (76, 100)],
    "bullish_rectangle": [(0, 90), (30, 104), (40, 100), (50, 104), (60, 100), (70, 104), (80, 100), (85, 102)],
    "bearish_rectangle": [(0, 114), (30, 100), (40, 104), (50, 100), (60, 104), (70, 100), (80, 104), (85, 102)],
    "bullish_pennant": [(0, 100), (40, 100.5), (50, 112), (56, 108), (62, 111.2), (67, 109), (72, 110.6), (75, 109.8)],
    "bearish_pennant": [(0, 112), (40, 111.5), (50, 100), (56, 104), (62, 100.8), (67, 103), (72, 101.4), (75, 102.2)],
}
FLAGS = {
    "bullish_flag": [(0, 100), (40, 100.5), (50, 112), (56, 110), (60, 111.2), (66, 109), (70, 110.2), (76, 108.2),
                     (82, 109.6), (85, 109.2)],
    "bearish_flag": [(0, 112), (40, 111.5), (50, 100), (56, 102), (60, 100.8), (66, 103), (70, 101.8), (76, 103.8),
                     (82, 102.4), (85, 102.8)],
}


@pytest.mark.parametrize("name", list(SHAPES))
def test_formation_geometry(name):
    f = found(path(SHAPES[name]))
    assert name in f, f"{name} not found: {list(f)}"
    assert f[name].upper is not None or f[name].neckline is not None


@pytest.mark.parametrize("name", list(FLAGS))
def test_flags_need_their_pole(name):
    df = path(FLAGS[name])
    assert name in found(df), list(found(df))
    # the same drifting channel without the impulse before it is not a flag
    wp = FLAGS[name]
    flat = [(0, wp[3][1])] + [(x - 40, y) for x, y in wp[3:]]
    assert name not in found(path(flat))


def test_horizontal_channel_without_prior_trend():
    wp = [(0, 102), (10, 104), (20, 100), (30, 104), (40, 100), (50, 104), (60, 100), (65, 102)]
    f = found(path(wp, lead=60))
    assert "horizontal_channel" in f and f["horizontal_channel"].bias == "NEUTRAL"


def test_symmetrical_triangle_is_bilateral_until_it_breaks():
    df = path(SHAPES["symmetrical_triangle"])
    f = found(df)["symmetrical_triangle"]
    assert f.bias == "BILATERAL"
    st = walk(build(df, "15m"), f, len(df) - 1, CFG)
    assert st["state"] in ("DEVELOPING", "BREAKOUT_PENDING") and st["direction"] is None


# ----------------------------------------------------------------------------------------------- breakouts
def _after(name, extra_wp, extra=None):
    wp = SHAPES[name] + extra_wp
    return path(wp, extra=extra)


def test_bullish_breakout_and_retest_of_ascending_triangle():
    df = _after("ascending_triangle", [(70, 111.5), (73, 110.4), (77, 112.5)])
    ctx = build(df, "15m")
    f = [x for x in detect(ctx, 66, CFG) if x.name == "ascending_triangle"][0]
    st = walk(ctx, f, len(df) - 1, CFG)
    assert st["state"] == "CONFIRMED" and st["direction"] == "UP"
    names = [e["name"] for e in st["events"]]
    assert "bullish_breakout" in names and st["retest"] is not None
    assert "retest_held_reclaimed_resistance" in names


def test_bearish_breakdown_of_double_top_and_plans():
    df = _after("double_top", [(82, 104.9), (85, 105.6), (90, 103)])
    ctx = build(df, "15m")
    f = [x for x in detect(ctx, 80, CFG) if x.name == "double_top"][0]
    st = walk(ctx, f, len(df) - 1, CFG)
    assert st["state"] == "CONFIRMED" and st["direction"] == "DOWN"
    assert "bearish_breakdown" in [e["name"] for e in st["events"]]
    a = atr_at(ctx, len(df) - 1)
    agg = P.build(f, st, ctx, 0.05, "AGGRESSIVE", a)
    con = P.build(f, st, ctx, 0.05, "CONSERVATIVE", a)
    neck = f.neckline.at(0)
    for p in (agg, con):
        assert p["side"] == "SELL" and p["stop_loss"] > max(p["entry_zone"])
        assert p["take_profit"][0] == pytest.approx(neck - f.height, abs=0.01)        # measured move
        assert p["take_profit"][1] < p["take_profit"][0] and p["risk_reward"] >= 1.5
    assert con["entry_index"] > agg["entry_index"]                                      # retest comes later


def test_failed_breakout():
    df = _after("ascending_triangle", [(69, 111.6), (73, 106.5)])
    ctx = build(df, "15m")
    f = [x for x in detect(ctx, 66, CFG) if x.name == "ascending_triangle"][0]
    st = walk(ctx, f, len(df) - 1, CFG)
    assert st["state"] == "FAILED" and any(e["name"] == "failed_breakout" for e in st["events"])


def test_pattern_invalidation_through_the_other_side():
    df = _after("ascending_triangle", [(72, 103)])
    ctx = build(df, "15m")
    f = [x for x in detect(ctx, 66, CFG) if x.name == "ascending_triangle"][0]
    st = walk(ctx, f, len(df) - 1, CFG)
    assert st["state"] == "FAILED" and st["events"][-1]["name"] == "invalidated"


def test_boundary_liquidity_sweep_is_not_a_breakout():
    up = 110.0
    extra = [(108.9, up + 0.9, 108.7, 109.3)]                                      # wick above, close back inside
    df = path(SHAPES["ascending_triangle"], extra=extra)
    ctx = build(df, "15m")
    f = [x for x in detect(ctx, 66, CFG) if x.name == "ascending_triangle"][0]
    st = walk(ctx, f, len(df) - 1, CFG)
    assert st["breakout"] is None and any(e["name"] == "boundary_sweep_up" for e in st["events"])


def test_developing_and_expiry():
    df = path(SHAPES["ascending_triangle"])
    ctx = build(df, "15m")
    f = [x for x in detect(ctx, 66, CFG) if x.name == "ascending_triangle"][0]
    assert walk(ctx, f, 66, CFG)["state"] in ("DEVELOPING", "BREAKOUT_PENDING")
    quiet = path(SHAPES["ascending_triangle"] + [(110, 108.6)], wick=0.15)
    ctx2 = build(quiet, "15m")
    st = walk(ctx2, f, len(quiet) - 1, Cfg(expiry=20))
    assert st["state"] == "EXPIRED"


def test_provisional_until_the_swing_is_confirmed():
    """A formation whose last swing is still forming is PROVISIONAL, never tradable."""
    df = path(FLAGS["bullish_flag"][:-1] + [(84, 109.0)])
    fs = [x for x in detect(build(df, "15m"), len(df) - 1, CFG)]
    prov = [x for x in fs if x.provisional]
    assert prov and walk(build(df, "15m"), prov[0], len(df) - 1, CFG)["state"] == "PROVISIONAL"


def test_no_look_ahead():
    """Formations seen at row i are identical whether or not later candles exist."""
    df = _after("double_top", [(83, 104.2), (86, 105.7), (100, 98)])
    full = build(df, "15m")
    for i in (70, 75, 80, 84, 90):
        cut = build(df.iloc[:i + 1], "15m")
        a = {(f.name, f.start, f.end) for f in detect(full, i, CFG)}
        b = {(f.name, f.start, f.end) for f in detect(cut, i, CFG)}
        assert a == b, i


# ----------------------------------------------------------------------------------------------- decision
def frames_of(df15: pd.DataFrame) -> tuple[dict, object]:
    now = (df15["timestamp"].iat[-1] + pd.Timedelta(minutes=15)).to_pydatetime()
    return {"15m": df15, "1h": resample(df15, "1h"), "4h": resample(df15, "4h")}, now


BREAKOUT_DT = _after("double_top", [(83, 104.2), (86, 105.7), (90, 103)])


def test_missing_and_stale_data_spread_and_news():
    fr, now = frames_of(path(SHAPES["double_top"])[:60])
    assert D.analyse(fr, now)["reason_code"] == "DATA_MISSING"
    fr, now = frames_of(path(SHAPES["double_top"], lead=80))
    r = D.analyse(fr, now + timedelta(hours=2))
    assert r["decision"] == "NO_TRADE" and r["reason_code"] == "DATA_STALE" and r["data_freshness"]["age_seconds"] > 3600
    r = D.analyse(fr, now, spread=5.0)
    assert r["decision"] == "NO_TRADE" and r["reason_code"] == "SPREAD_TOO_HIGH"
    assert D.analyse(fr, now, news={"mode": "RESTRICTED", "reason": "CPI"})["reason_code"] == "NEWS_RESTRICTED"
    assert D.analyse(fr, now, stopped="owner")["reason_code"] == "EMERGENCY_STOP"
    assert D.analyse(fr, now, stopped="owner")["signal"]["mode"] == "SHADOW_MODE"


def test_developing_pattern_wait_is_actionable():
    fr, now = frames_of(path(SHAPES["ascending_triangle"], lead=80))
    r = D.analyse(fr, now)
    assert r["decision"] == "WAIT" and r["reason_code"].startswith("PATTERN_")
    w = r["wait"]
    assert w["developing_pattern"] == "ascending_triangle" and w["preferred_bias"] == "BULLISH"
    assert "closing above" in w["confirmation_required"] and w["invalidation"] and w["resistance"] and w["support"]


def test_bilateral_wait_names_both_sides():
    fr, now = frames_of(path(SHAPES["symmetrical_triangle"], lead=80))
    r = D.analyse(fr, now)
    assert r["decision"] == "WAIT" and "BUY" in r["wait"]["confirmation_required"] and "SELL" in r["wait"]["confirmation_required"]


def _strong(monkeypatch):
    monkeypatch.setattr(D, "category", lambda pts: "STRONG")


def test_conservative_waits_for_retest_then_aggressive_signals(monkeypatch, tmp_path):
    _strong(monkeypatch)
    df = path(SHAPES["double_top"] + [(82, 104.9)], lead=80)
    fr, now = frames_of(df)
    monkeypatch.setattr(D, "direction_of", lambda df, tf: {"direction": "DOWN"})
    r = D.analyse(fr, now, env={"CHART_ENTRY_STYLE": "CONSERVATIVE"})
    assert r["decision"] == "WAIT" and r["reason_code"] == "AWAITING_RETEST" and r["wait"]["confirmation_required"]
    r = D.analyse(fr, now, env={"CHART_ENTRY_STYLE": "AGGRESSIVE"}, register=Register(tmp_path / "s.json"))
    assert r["decision"] == "SELL", r["explanation"]
    s = r["signal"]
    for k in ("instrument", "current_price", "chart_pattern", "pattern_state", "candlestick_confirmation",
              "market_structure", "higher_timeframe_direction", "breakout_status", "entry_zone", "entry_trigger",
              "stop_loss", "take_profit", "risk_reward", "validity", "estimated_holding", "invalidation",
              "supporting_evidence", "conflicting_evidence", "data_freshness", "strength"):
        assert k in s
    assert s["chart_pattern"] == "double_top" and s["mode"] == "SHADOW_MODE"


def test_mtf_conflict_waits(monkeypatch):
    _strong(monkeypatch)
    fr, now = frames_of(path(SHAPES["double_top"] + [(82, 104.9)], lead=80))
    monkeypatch.setattr(D, "direction_of", lambda df, tf: {"direction": "UP"})
    r = D.analyse(fr, now, env={"CHART_ENTRY_STYLE": "AGGRESSIVE"})
    assert r["decision"] == "WAIT" and r["reason_code"] == "MTF_CONFLICT"
    assert r["market_direction"] == "CONFLICTING"


def test_mtf_agreement_adds_evidence(monkeypatch):
    fr, now = frames_of(path(SHAPES["double_top"] + [(82, 104.9)], lead=80))
    monkeypatch.setattr(D, "direction_of", lambda df, tf: {"direction": "DOWN"})
    agree = D.analyse(fr, now, env={"CHART_ENTRY_STYLE": "AGGRESSIVE"})
    monkeypatch.setattr(D, "direction_of", lambda df, tf: {"direction": "UP"})
    against = D.analyse(fr, now, env={"CHART_ENTRY_STYLE": "AGGRESSIVE"})
    assert agree["evidence"]["points"] >= against["evidence"]["points"] + 3
    assert agree["market_direction"] == "BEARISH"


def test_candlestick_confirmation_counted_once(monkeypatch):
    """A breakout candle that is also a marubozu is one piece of evidence, not two."""
    base = path(SHAPES["ascending_triangle"], lead=80)
    c = float(base["close"].iat[-1])
    extra = [(c, c + 3.0, c - 0.02, c + 2.98)]                                     # strong marubozu breaking 110
    df = path(SHAPES["ascending_triangle"], lead=80, extra=extra)
    fr, now = frames_of(df)
    r = D.analyse(fr, now, env={"CHART_ENTRY_STYLE": "AGGRESSIVE"})
    ev = r["evidence"]
    assert "bullish_marubozu" in ev["candlestick_confirmation"]["breakout_candle"]
    line = [b for b in ev["breakdown"] if "breakout candle" in b]
    assert len(line) == 1 and "counted once" in line[0]


def test_risk_manager_rejection(monkeypatch):
    _strong(monkeypatch)
    from app.market.instruments import get_instrument
    fr, now = frames_of(path(SHAPES["double_top"] + [(82, 104.9)], lead=80))
    monkeypatch.setattr(D, "direction_of", lambda df, tf: {"direction": "DOWN"})
    r = D.analyse(fr, now, env={"CHART_ENTRY_STYLE": "AGGRESSIVE"}, equity=50.0, instrument=get_instrument("XAUUSD"))
    assert r["decision"] == "NO_TRADE" and r["reason_code"] == "RISK_REJECTED"


def test_signal_expiry(monkeypatch):
    _strong(monkeypatch)
    fr, now = frames_of(path(SHAPES["double_top"] + [(82, 104.9)], lead=80))
    monkeypatch.setattr(D, "direction_of", lambda df, tf: {"direction": "DOWN"})
    r = D.analyse(fr, now + timedelta(minutes=10), env={"CHART_ENTRY_STYLE": "AGGRESSIVE", "CHART_VALID_CANDLES": "0"})
    assert r["decision"] == "WAIT" and r["reason_code"] == "SIGNAL_EXPIRED"


def test_chart_pattern_strategy_is_shadow():
    from app.hybrid.eligibility import may_execute, status_of
    st = status_of("CHART_PATTERN", "XAUUSD", "1d")
    assert st["status"] == "SHADOW" and not any(may_execute(st["status"], a) for a in ("real", "demo", "simulation"))


def test_memory_has_no_look_ahead_and_records_both_styles():
    from app.market.chart_patterns import memory as mem
    df = path(SHAPES["double_top"] + [(83, 104.2), (86, 105.7), (100, 98), (130, 97)], lead=160)
    ev = mem.build_memory(df, "15m")
    dt = [e for e in ev if e["pattern"] == "double_top"]
    assert dt and set(dt[0]["styles"]) == {"AGGRESSIVE", "CONSERVATIVE"}
    first = dt[0]
    assert first["detected"] < first["styles"]["AGGRESSIVE"].get("entry_time", "9")
    early = mem.comparable(ev, "double_top", "15m", None, None, before=first["detected"], style="AGGRESSIVE")
    assert early["n"] == 0                                   # its own outcome was not known at detection time
