"""
Pullback map for the Chart page: is the market moving with its trend, pulling back, or has the trend broken? Where
did pullbacks on THIS chart usually stop, how long did they take, and how often did the trend resume afterwards?

Swings are app/assistant/pa_map.zigzag's confirmed swings (a pivot is known 3 candles later: no look-ahead).

Episodes (the history), uptrend; the downtrend is the mirror:
  an up-leg  swing low L -> swing high H that made a HIGHER HIGH than the swing high before it (the trend pushed on)
  pullback   H -> the next swing low P;      depth = (H - P) / (H - L)   (0.5 = half the leg given back)
  outcome    RESUMED   price traded above H again (a new high) before closing below L, within HORIZON candles
             REVERSED  P is at or below L (the pullback broke the leg's start), or a close below L came first
             STALLED   neither within HORIZON candles
  timing     candles from H to P (the pullback), and from P to the new high (the resumption)

Now:
  trend      the last break of structure (app/research/structure.py, the same reading as the price action map)
  the leg    the last confirmed swing low L and the highest high since (H); price's retracement of L -> H
  phase      IMPULSE   price at or near the leg's high (less than 15 % retraced, or a new high in the last 2 candles)
             PULLBACK  15 % or more retraced, L not broken
             BROKEN    a close below L: the uptrend failed (change of character)
  zone       the middle half (25th to 75th percentile) of past pullback depths on this chart, as prices on the
             current leg; the resume trigger is the last lower high inside the pullback (a close above it is the
             first sign the pullback is over); the invalidation is L.

Honesty: every figure has its sample size, nothing is shown below MIN_EPISODES, and the zone is tested walk-forward
(each pullback against a zone built only from pullbacks that had finished before it began): for a middle-half zone
about 50 % of lows should land inside, about 25 % above and 25 % below. The test result is shown with the map.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from app.assistant.pa_map import N, zigzag
from app.research.structure import structure

HORIZON = 150          # candles an episode is followed at most
MIN_EPISODES = 20      # fewer past pullbacks: no zone, no percentages
IMPULSE_MAX = 0.15     # retracement below this (or a fresh high) = still moving with the trend
CALIBRATION_MIN = 15   # earlier finished episodes needed before a walk-forward zone is tested


def episodes(df: pd.DataFrame, zz: list[dict] | None = None) -> list[dict]:
    """Every completed up-leg / down-leg pullback on this chart, oldest first."""
    zz = zigzag(df) if zz is None else zz
    hi, lo, cl = (df[c].to_numpy(float) for c in ("high", "low", "close"))
    n = len(df)
    out = []
    for j in range(1, len(zz) - 2):
        a, b, c = zz[j], zz[j + 1], zz[j + 2]
        prev = zz[j - 1]                                  # the extreme before the leg, same kind as b
        up = a["kind"] == "low"
        if b["kind"] == a["kind"] or c["kind"] != a["kind"] or prev["kind"] != b["kind"]:
            continue
        if (up and b["price"] <= prev["price"]) or (not up and b["price"] >= prev["price"]):
            continue                                      # the leg did not push the trend on
        leg = abs(b["price"] - a["price"])
        if leg <= 0:
            continue
        depth = abs(b["price"] - c["price"]) / leg
        ep = {"direction": "UP" if up else "DOWN", "start_i": a["i"], "extreme_i": b["i"], "pull_i": c["i"],
              "start": a["price"], "extreme": b["price"], "pull": c["price"], "depth": float(depth),
              "pullback_candles": int(c["i"] - b["i"]), "resume_candles": None}
        broke_start = (c["price"] <= a["price"]) if up else (c["price"] >= a["price"])
        if broke_start:
            ep["outcome"], ep["done_i"] = "REVERSED", int(c["i"])
        else:
            ep["outcome"], ep["done_i"] = "STALLED", int(min(n - 1, c["i"] + HORIZON))
            for t in range(c["i"] + 1, min(n, c["i"] + 1 + HORIZON)):
                if (hi[t] > b["price"]) if up else (lo[t] < b["price"]):
                    ep["outcome"], ep["done_i"], ep["resume_candles"] = "RESUMED", t, int(t - c["i"])
                    break
                if (cl[t] < a["price"]) if up else (cl[t] > a["price"]):
                    ep["outcome"], ep["done_i"] = "REVERSED", t
                    break
            if ep["outcome"] == "STALLED" and c["i"] + HORIZON >= n:
                continue                                  # still open at the end of the data: not finished
        out.append(ep)
    return out


def _pct(x, q):
    return float(np.percentile(np.asarray(x, float), q)) if len(x) else None


def stats(eps: list[dict]) -> dict | None:
    """Depth, timing and outcome of these episodes (None below MIN_EPISODES)."""
    if len(eps) < MIN_EPISODES:
        return None
    depths = [e["depth"] for e in eps if e["depth"] < 1]          # pullbacks that held the leg's start
    resumed = [e for e in eps if e["outcome"] == "RESUMED"]
    if len(depths) < MIN_EPISODES // 2:
        return None
    return {"episodes": len(eps), "held": len(depths),
            "depth_p25": round(_pct(depths, 25), 3), "depth_p50": round(_pct(depths, 50), 3),
            "depth_p75": round(_pct(depths, 75), 3),
            "pullback_candles_p25": int(_pct([e["pullback_candles"] for e in eps], 25)),
            "pullback_candles_p50": int(_pct([e["pullback_candles"] for e in eps], 50)),
            "pullback_candles_p75": int(_pct([e["pullback_candles"] for e in eps], 75)),
            "resumed": len(resumed), "reversed": sum(e["outcome"] == "REVERSED" for e in eps),
            "stalled": sum(e["outcome"] == "STALLED" for e in eps),
            "resume_pct": round(100 * len(resumed) / len(eps), 1),
            "resume_candles_p50": int(_pct([e["resume_candles"] for e in resumed], 50)) if resumed else None}


def calibration(eps: list[dict]) -> dict | None:
    """Walk-forward test of the zone: each pullback that held its leg against the middle half of the depths of the
    episodes (same direction) that had FINISHED before this pullback began."""
    inside = above = below = 0
    for k, e in enumerate(eps):
        if e["depth"] >= 1:
            continue
        past = [p["depth"] for p in eps[:k] if p["direction"] == e["direction"] and p["done_i"] < e["extreme_i"]
                and p["depth"] < 1]
        if len(past) < CALIBRATION_MIN:
            continue
        q25, q75 = _pct(past, 25), _pct(past, 75)
        if e["depth"] < q25:
            above += 1                                    # shallower than the zone: the low stayed above it
        elif e["depth"] > q75:
            below += 1
        else:
            inside += 1
    tested = inside + above + below
    if tested < MIN_EPISODES:
        return None
    return {"tested": tested, "inside_pct": round(100 * inside / tested, 1),
            "stopped_before_pct": round(100 * above / tested, 1), "went_deeper_pct": round(100 * below / tested, 1),
            "expected_inside_pct": 50.0}


def analyse(df: pd.DataFrame, seconds_per_candle: int, digits: int = 2) -> dict | None:
    """The pullback map for the latest closed candle of `df`."""
    if df is None or len(df) < 120:
        return None
    d = df[["timestamp", "open", "high", "low", "close"]].reset_index(drop=True)
    zz = zigzag(d)
    st = structure(d, N)
    trend = int(st["trend"].iloc[-1])
    hi, lo, cl = (d[c].to_numpy(float) for c in ("high", "low", "close"))
    ts = pd.to_datetime(d["timestamp"], utc=True)
    t_of = lambda i: int(ts.iloc[i].timestamp())               # noqa: E731
    last_i, last_t, price = len(d) - 1, t_of(len(d) - 1), float(cl[-1])
    r = lambda v: None if v is None else round(float(v), digits)  # noqa: E731
    eps = episodes(d, zz)
    out = {"trend": {1: "UP", -1: "DOWN"}.get(trend, "UNDECIDED"), "price": r(price), "phase": "NO_TREND"}
    if trend == 0:
        out["summary"] = "No clear trend: no break of structure either way yet, so there is no pullback to measure."
        return out
    up = trend == 1
    starts = [p for p in zz if p["kind"] == ("low" if up else "high")]
    if not starts:
        out["summary"] = "Not enough confirmed swings yet."
        return out
    L = starts[-1]
    seg = slice(L["i"], last_i + 1)
    ext_i = L["i"] + int(np.argmax(hi[seg]) if up else np.argmin(lo[seg]))
    H = float(hi[ext_i] if up else lo[ext_i])
    leg = abs(H - L["price"])
    if leg <= 0:
        out["summary"] = "The last leg is too small to measure."
        return out
    retr = (H - price) / leg if up else (price - H) / leg
    after = slice(ext_i, last_i + 1)
    extreme_back = float(lo[after].min() if up else hi[after].max())       # the deepest point of the pullback so far
    depth_so_far = abs(H - extreme_back) / leg
    broken = price < L["price"] if up else price > L["price"]
    same = [e for e in eps if e["direction"] == ("UP" if up else "DOWN")]
    s = stats(same)
    word, opp = ("bullish", "bearish") if up else ("bearish", "bullish")
    out.update({"leg": {"start": r(L["price"]), "start_time": L["time"], "extreme": r(H), "extreme_time": t_of(ext_i)},
                "retracement_pct": round(100 * retr, 1), "deepest_so_far_pct": round(100 * depth_so_far, 1),
                "candles_since_extreme": int(last_i - ext_i), "history": s, "calibration": calibration(eps)})
    at_price = lambda dep: H - dep * leg if up else H + dep * leg        # noqa: E731
    if broken:
        out["phase"] = "BROKEN"
        out["invalidation"] = r(L["price"])
        out["summary"] = (f"The {word} trend broke: price closed {'below' if up else 'above'} the last swing "
                          f"{'low' if up else 'high'} {r(L['price'])}. That is a change of character toward {opp}; "
                          "wait for a new structure before trusting a pullback.")
        return out
    fresh = ext_i >= last_i - 1
    out["phase"] = "IMPULSE" if fresh or retr < IMPULSE_MAX else "PULLBACK"
    # the first sign the pullback is over: the last confirmed lower high (higher low) inside the pullback
    inside = [p for p in zz if p["i"] > ext_i and p["kind"] == ("high" if up else "low")]
    trigger = inside[-1]["price"] if inside else (float(hi[max(ext_i, last_i - 4):].max()) if up
                                                   else float(lo[max(ext_i, last_i - 4):].min()))
    out["resume_trigger"] = None if out["phase"] == "IMPULSE" else r(trigger)
    out["invalidation"] = r(L["price"])
    out["fib"] = {k: r(at_price(v)) for k, v in (("38.2", 0.382), ("50", 0.5), ("61.8", 0.618))}
    if s is None:
        out["summary"] = (f"{word.capitalize()} trend, {'moving' if out['phase'] == 'IMPULSE' else 'pulling back'}: "
                          f"{out['retracement_pct']:.0f}% of the last leg retraced. Fewer than {MIN_EPISODES} past "
                          "pullbacks on this chart, so no zone from history: the 38.2-61.8% levels are shown for reference.")
        return out
    z_top, z_bottom = at_price(s["depth_p25"]), at_price(s["depth_p75"])
    out["zone"] = {"from": r(z_top), "to": r(z_bottom), "middle": r(at_price(s["depth_p50"])),
                   "depth_p25_pct": round(100 * s["depth_p25"], 1), "depth_p75_pct": round(100 * s["depth_p75"], 1)}
    ext_t = t_of(ext_i)
    out["timing"] = {"pullback_ends_from": ext_t + s["pullback_candles_p25"] * seconds_per_candle,
                     "pullback_ends_to": ext_t + s["pullback_candles_p75"] * seconds_per_candle,
                     "pullback_candles_p25": s["pullback_candles_p25"], "pullback_candles_p75": s["pullback_candles_p75"],
                     "resume_candles_p50": s["resume_candles_p50"], "seconds_per_candle": seconds_per_candle}
    reached = depth_so_far >= s["depth_p25"]
    beyond = depth_so_far > s["depth_p75"]
    if out["phase"] == "IMPULSE":
        out["summary"] = (f"{word.capitalize()} and moving: price is at or near the leg's {'high' if up else 'low'} "
                          f"{r(H)}. When it pulls back, past pullbacks on this chart usually stopped between "
                          f"{out['zone']['from']} and {out['zone']['to']} ({out['zone']['depth_p25_pct']:.0f}-"
                          f"{out['zone']['depth_p75_pct']:.0f}% of the leg).")
    else:
        where = ("already went deeper than the usual zone" if beyond else
                 "has reached the usual zone" if reached else "has not reached the usual zone yet")
        out["summary"] = (f"{word.capitalize()} trend, PULLBACK in progress: {out['retracement_pct']:.0f}% of the "
                          f"leg {r(L['price'])} → {r(H)} retraced; the pullback {where} "
                          f"({out['zone']['from']}–{out['zone']['to']}). A close {'above' if up else 'below'} "
                          f"{out['resume_trigger']} is the first sign it is over; a close "
                          f"{'below' if up else 'above'} {out['invalidation']} breaks the trend.")
    out["zone_status"] = "BEYOND" if beyond else "IN_ZONE" if reached else "NOT_YET"
    out["note"] = (f"From {s['episodes']} past {word} pullbacks on this chart: the trend made a new "
                   f"{'high' if up else 'low'} afterwards in {s['resume_pct']:.0f}% of them. Not a trade signal on "
                   "its own; see the zone test below.")
    return out
