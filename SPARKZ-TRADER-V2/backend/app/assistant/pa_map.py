"""
Price action map for the Chart page: the market's structure now and where it can go next, with how often each way
happened before on this same chart.

  zigzag      the confirmed swing highs and lows (app/research/structure.py pivots, no look-ahead), labelled
              HH / HL / LH / LL against the previous swing of the same kind
  state       the trend from the last break of structure (UP / DOWN), the level whose break CONTINUES it (the last
              swing high in an uptrend: a new BOS) and the level whose break REVERSES it (the last swing low: a CHoCH)
  scenarios   A "trend continues": price breaks the continuation level, then a measured move (one range further);
              B "trend reverses": price breaks the reversal level, then toward the previous swing beyond it.
  base rate   NO PERCENTAGE PER SCENARIO. Earlier versions gave each scenario "how often it came first" on this chart;
              tested out of sample on 5 years of gold 1h (1,808 forecasts, app/research/pa_calibration.py, technical
              report section 27) those percentages were no better than the plain base rate "the trend continued
              first about 61% of the time", and their low values were wrong more often than right. So the map shows
              only that base rate (all earlier structures of this chart, both directions) and says it is not a
              trade signal: the two paths are the levels to watch, not a forecast.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from app.research.structure import pivots, structure

N = 3                 # pivot strength (candles each side)
HORIZON = 150         # candles an earlier state is followed at most
MIN_CASES = 8


def _f(v):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(v) else v


def zigzag(df: pd.DataFrame, n: int = N) -> list[dict]:
    """Confirmed swings in time order, alternating high / low (two of the same kind in a row: the more extreme)."""
    h, lo = df["high"].to_numpy(float), df["low"].to_numpy(float)
    ph, pl = pivots(h, lo, n)
    ts = pd.to_datetime(df["timestamp"], utc=True)
    pts: list[dict] = []
    for i in range(len(df) - n):                  # a pivot is confirmed n candles later
        for kind, ok, price in (("high", ph[i], h[i]), ("low", pl[i], lo[i])):
            if not ok:
                continue
            p = {"i": i, "time": int(ts.iloc[i].timestamp()), "price": float(price), "kind": kind}
            if pts and pts[-1]["kind"] == kind:
                better = price > pts[-1]["price"] if kind == "high" else price < pts[-1]["price"]
                if better:
                    pts[-1] = p
                continue
            pts.append(p)
    last = {"high": None, "low": None}
    for p in pts:
        prev = last[p["kind"]]
        if prev is None:
            p["label"] = "H" if p["kind"] == "high" else "L"
        elif p["kind"] == "high":
            p["label"] = "HH" if p["price"] > prev else "LH"
        else:
            p["label"] = "HL" if p["price"] > prev else "LL"
        last[p["kind"]] = p["price"]
    return pts


def history(st: pd.DataFrame, close: np.ndarray, trend: int) -> dict:
    """How earlier states with this trend resolved: continued first / reversed first, and how fast."""
    t, sh, sl = st["trend"].to_numpy(), st["sh"].to_numpy(float), st["sl"].to_numpy(float)
    seen, cont, rev, bars = set(), 0, 0, []
    n = len(close)
    for i in range(n - 1):
        if t[i] != trend or math.isnan(sh[i]) or math.isnan(sl[i]) or not sl[i] < close[i] < sh[i]:
            continue
        key = (round(sh[i], 6), round(sl[i], 6))
        if key in seen:
            continue
        seen.add(key)
        up, dn = sh[i], sl[i]
        for j in range(i + 1, min(n, i + 1 + HORIZON)):
            if close[j] > up:
                cont += trend == 1
                rev += trend == -1
                bars.append(j - i)
                break
            if close[j] < dn:
                cont += trend == -1
                rev += trend == 1
                bars.append(j - i)
                break
    total = cont + rev
    return {"cases": total, "continued": cont, "reversed": rev,
            "continue_pct": round(100 * cont / total, 1) if total >= MIN_CASES else None,
            "reverse_pct": round(100 * rev / total, 1) if total >= MIN_CASES else None,
            "median_candles": int(np.median(bars)) if bars else None}


def pa_map(df: pd.DataFrame, seconds_per_candle: int, digits: int = 2, show: int = 300) -> dict | None:
    if df is None or len(df) < 60:
        return None
    d = df[["timestamp", "open", "high", "low", "close"]].reset_index(drop=True)
    st = structure(d, N)
    close = d["close"].to_numpy(float)
    zz = zigzag(d)
    trend = int(st["trend"].iloc[-1])
    sh, sl = _f(st["sh"].iloc[-1]), _f(st["sl"].iloc[-1])
    last_t = int(pd.Timestamp(d["timestamp"].iloc[-1]).timestamp())
    price = float(close[-1])
    first_shown = int(pd.Timestamp(d["timestamp"].iloc[max(0, len(d) - show)]).timestamp())
    out = {"zigzag": [{k: p[k] for k in ("time", "price", "kind", "label")} for p in zz if p["time"] >= first_shown],
           "trend": {1: "UP", -1: "DOWN"}.get(trend, "UNDECIDED"), "price": round(price, digits), "scenarios": []}
    if trend == 0 or sh is None or sl is None:
        out["summary"] = "No clear structure yet: no break of a swing in either direction"
        return out
    # right after a break of structure price is beyond the broken swing: the trend's newest extreme (since the last
    # opposite swing) is then the level a continuation must break
    up = trend == 1
    hi, lo_ = d["high"].to_numpy(float), d["low"].to_numpy(float)
    opp = [p for p in zz if p["kind"] == ("low" if up else "high")]
    since = opp[-1]["i"] if opp else max(0, len(d) - 50)
    if up:
        sh = max(sh, float(hi[since:].max()))
        sl = min(sl, float(lo_[since:].min())) if price < sl else sl
    else:
        sl = min(sl, float(lo_[since:].min()))
        sh = max(sh, float(hi[since:].max())) if price > sh else sh
    if not sl <= price <= sh or sh - sl <= 0:
        out["summary"] = "The structure is being redrawn (price left the last swing range)"
        return out
    rng = sh - sl
    hist = history(st, close, trend)
    k = max(2, min(40, hist["median_candles"] or 10))
    cont_level, rev_level = (sh, sl) if up else (sl, sh)
    cont_target = cont_level + (rng if up else -rng)
    beyond = [p["price"] for p in zz if p["kind"] == ("low" if up else "high")
              and (p["price"] < sl if up else p["price"] > sh)]
    rev_target = (beyond[-1] if beyond else (sl - 0.5 * rng if up else sh + 0.5 * rng))
    at = lambda m: last_t + m * seconds_per_candle
    r = lambda v: round(float(v), digits)
    out["levels"] = {"continue": r(cont_level), "reverse": r(rev_level),
                     "continue_name": "BOS level (new higher high)" if up else "BOS level (new lower low)",
                     "reverse_name": "CHoCH level (trend flips down)" if up else "CHoCH level (trend flips up)"}
    both = [history(st, close, t_) for t_ in (1, -1)]
    cases = sum(x["cases"] for x in both)
    cont = sum(x["continued"] for x in both)
    out["history"] = {**hist, "base_rate_cases": cases,
                      "base_rate_continue_pct": round(100 * cont / cases, 1) if cases >= MIN_CASES else None}
    out["note"] = ("Not a trade signal: tested on 5 years of gold, scenario percentages were no better than this base "
                   "rate, so none is given. The paths show the levels to watch.")
    out["scenarios"] = [
        {"id": "A", "name": "Trend continues", "direction": "UP" if up else "DOWN", "pct": None,
         "level": r(cont_level), "target": r(cont_target),
         "path": [{"time": last_t, "price": r(price)}, {"time": at(k), "price": r(cont_level)},
                  {"time": at(2 * k), "price": r(cont_target)}],
         "text": f"break {r(cont_level)} ({'a higher high' if up else 'a lower low'}), then a measured move toward {r(cont_target)}"},
        {"id": "B", "name": "Trend reverses", "direction": "DOWN" if up else "UP", "pct": None,
         "level": r(rev_level), "target": r(rev_target),
         "path": [{"time": last_t, "price": r(price)}, {"time": at(k), "price": r(rev_level)},
                  {"time": at(2 * k), "price": r(rev_target)}],
         "text": f"a close {'below' if up else 'above'} {r(rev_level)} is a change of character, then toward {r(rev_target)}"},
    ]
    pos = (price - sl) / rng
    tail = [p["label"] for p in zz[-4:]]
    out["summary"] = (f"{'Uptrend' if up else 'Downtrend'} ({' → '.join(tail)}); price is {100 * pos:.0f}% up the "
                      f"range {r(sl)}–{r(sh)}")
    return out
