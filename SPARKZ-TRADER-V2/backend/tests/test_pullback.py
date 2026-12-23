"""Pullback map: past pullbacks are measured from confirmed swings, the phase reads the last leg, the zone comes from
this chart's own pullback depths, and the zone test is walk-forward."""

import numpy as np
import pandas as pd

from app.assistant import pullback as P


def candles(points, per_leg=8):
    """Straight legs between `points` (prices), `per_leg` hourly candles each, small wicks."""
    path = []
    for a, b in zip(points[:-1], points[1:]):
        path += list(np.linspace(a, b, per_leg, endpoint=False))
    path.append(points[-1])
    c = np.array(path, float)
    o = np.r_[c[0], c[:-1]]
    t = pd.date_range("2025-01-06", periods=len(c), freq="1h", tz="UTC")
    return pd.DataFrame({"timestamp": t, "open": o, "high": np.maximum(o, c) + 0.05, "low": np.minimum(o, c) - 0.05,
                         "close": c})


def staircase_up(legs=40, leg=10.0, depth=0.5, start=100.0, spread=0.0):
    """Up-legs of `leg`, each followed by a pullback of `depth` of the leg (cycling depth-spread, depth, depth+spread)."""
    pts, p = [start], start
    for k in range(legs):
        p += leg
        pts.append(p)
        p -= (depth + spread * ((k % 3) - 1)) * leg
        pts.append(p)
    return pts


def test_episodes_measure_depth_and_resumption():
    df = candles(staircase_up(depth=0.5))
    eps = P.episodes(df)
    up = [e for e in eps if e["direction"] == "UP"]
    assert len(up) >= 30
    assert all(abs(e["depth"] - 0.5) < 0.05 for e in up)
    assert all(e["outcome"] == "RESUMED" for e in up[:-1])
    s = P.stats(up)
    assert s and abs(s["depth_p50"] - 0.5) < 0.05 and s["resume_pct"] > 90


def test_pullback_phase_zone_and_trigger():
    pts = staircase_up(depth=0.5, spread=0.1)[:-1]       # pullbacks of 40 / 50 / 60 %, ends on a fresh high ...
    pts += [pts[-1] - 4.0]                                # ... then a 40 % pullback
    a = P.analyse(candles(pts), 3600, 2)
    assert a["trend"] == "UP" and a["phase"] == "PULLBACK"
    assert 35 <= a["retracement_pct"] <= 45
    z = a["zone"]
    assert z["from"] > z["to"]                            # an uptrend's zone lies below the high
    leg_hi, leg_lo = a["leg"]["extreme"], a["leg"]["start"]
    assert abs(z["middle"] - (leg_hi - 0.5 * (leg_hi - leg_lo))) < 1.0
    assert a["invalidation"] == leg_lo and a["resume_trigger"] is not None
    assert a["timing"]["pullback_ends_to"] > a["leg"]["extreme_time"]


def test_impulse_and_broken_phases():
    up = staircase_up(depth=0.5)[:-1]
    assert P.analyse(candles(up), 3600, 2)["phase"] == "IMPULSE"
    broken = up + [up[-1] - 25.0]                          # far below the leg's start
    a = P.analyse(candles(broken), 3600, 2)
    assert a["phase"] == "BROKEN" or a["trend"] == "DOWN"


def test_zone_test_is_walk_forward_and_calibrated_on_random_walks():
    rng = np.random.default_rng(3)
    c = 100 + np.cumsum(rng.normal(0, 0.5, 6000))
    o = np.r_[c[0], c[:-1]]
    t = pd.date_range("2024-01-01", periods=len(c), freq="1h", tz="UTC")
    df = pd.DataFrame({"timestamp": t, "open": o, "high": np.maximum(o, c) + 0.2, "low": np.minimum(o, c) - 0.2, "close": c})
    cal = P.calibration(P.episodes(df))
    assert cal and cal["tested"] >= 50
    assert 35 <= cal["inside_pct"] <= 65                   # a middle-half zone from the past holds about half


def test_too_little_history_shows_no_zone():
    a = P.analyse(candles(staircase_up(legs=6)[:-1] + [150]), 3600, 2)
    assert a is None or "zone" not in a
