"""
Chart formations at row i, from the significant pivots known at i (geometry.significant_pivots). A = ATR14.

Reversal
  double_top / double_bottom   two highs (lows) within CP_TOL_ATR x A of each other, >= 6 candles apart, with a low
                               (high) between them = the horizontal neckline; height (extreme - neckline) >= 2 A;
                               price rose (fell) into the first top (bottom) from below (above) the neckline.
  head_and_shoulders           three highs, the middle (head) >= 0.5 A above both shoulders, shoulders within
  inverse_head_and_shoulders   max(CP_TOL_ATR x A, 35 % of the head height) of each other, the two lows between them
                               = the neckline (may slope), head-to-neckline >= 2 A, time symmetry: left / right
                               half durations within a ratio of 0.4 - 2.5; a prior up (down) move.
Boundary formations (4 - 6 alternating pivots, >= 2 highs and >= 2 lows, fitted lines; every pivot within
CP_TOL_ATR x A of its line; every close between the first and last pivot inside the lines +- that tolerance)
  flat / rising / falling      a line is flat when it drifts less than max(CP_FLAT_ATR x A, 15 % of the width)
                               over the formation;  converging = end width <= 75 % of start width;
                               parallel = end width between 75 % and 133 % of start width; diverging -> ignored.
  ascending_triangle           flat upper, rising lower, converging                        bias BULLISH
  descending_triangle          falling upper, flat lower, converging                       bias BEARISH
  symmetrical_triangle         falling upper, rising lower, converging                     BILATERAL
  rising_wedge                 both rising, converging (higher highs and higher lows)      bias BEARISH
  falling_wedge                both falling, converging (lower highs and lower lows)       bias BULLISH
  ascending / descending channel  both rising / falling, parallel                          bias with the slope
  horizontal_channel           both flat, parallel, no prior trend (= neutral rectangle / trading range)
  bullish / bearish_rectangle  both flat, parallel, after a prior up / down trend (>= max(2 A, 1.5 x the range
                               height) over the 30 candles before it)
Continuation with a pole (a move of >= CP_MIN_POLE_ATR x A within the 25 candles before the formation, the
formation no taller than 60 % of the pole and no longer than 40 candles)
  bullish_flag / bearish_flag  parallel boundaries sloping against (or flat to) the pole
  bullish_pennant / bearish_pennant  converging boundaries (a small symmetrical triangle) after the pole
A flag-shaped channel WITHOUT a pole stays a channel; it is never called a flag.
Geometry alone is never a signal: app/market/chart_patterns/breakout.py decides DEVELOPING / CONFIRMED / FAILED.
"""

from __future__ import annotations

import numpy as np

from app.assistant.context import Context
from app.market.chart_patterns.geometry import Cfg, Formation, Line, Pivot, atr_at, fit, significant_pivots

FAMILY = {
    "double_top": ("REVERSAL", "BEARISH"), "double_bottom": ("REVERSAL", "BULLISH"),
    "head_and_shoulders": ("REVERSAL", "BEARISH"), "inverse_head_and_shoulders": ("REVERSAL", "BULLISH"),
    "rising_wedge": ("REVERSAL", "BEARISH"), "falling_wedge": ("REVERSAL", "BULLISH"),
    "ascending_triangle": ("BILATERAL", "BULLISH"), "descending_triangle": ("BILATERAL", "BEARISH"),
    "symmetrical_triangle": ("BILATERAL", "BILATERAL"),
    "bullish_flag": ("CONTINUATION", "BULLISH"), "bearish_flag": ("CONTINUATION", "BEARISH"),
    "bullish_pennant": ("CONTINUATION", "BULLISH"), "bearish_pennant": ("CONTINUATION", "BEARISH"),
    "bullish_rectangle": ("CONTINUATION", "BULLISH"), "bearish_rectangle": ("CONTINUATION", "BEARISH"),
    "ascending_channel": ("CHANNEL", "BULLISH"), "descending_channel": ("CHANNEL", "BEARISH"),
    "horizontal_channel": ("RANGE", "NEUTRAL"),
}


def prior_trend(ctx: Context, s: int, a: float, n: int = 30, min_move: float = 0.0) -> int:
    """+1 / -1 when price moved >= max(2 A, min_move) into candle s over the n candles before it, else 0."""
    if s < 2:
        return 0
    c = ctx.f["close"].to_numpy(float)
    j = max(0, s - n)
    mv = c[s] - c[j]
    need = max(2 * a, min_move)
    return 1 if mv >= need else -1 if mv <= -need else 0


def _mk(name: str, pivots: list[Pivot], i: int, **kw) -> Formation:
    fam, bias = FAMILY[name]
    return Formation(name, fam, bias, pivots, start=pivots[0].x, end=pivots[-1].x,
                     known=max(p.known for p in pivots), provisional=any(p.provisional for p in pivots), **kw)


# ----------------------------------------------------------------------------------------------- reversal
def _double(ctx: Context, P: list[Pivot], i: int, cfg: Cfg) -> list[Formation]:
    out = []
    H, L = ctx.f["high"].to_numpy(float), ctx.f["low"].to_numpy(float)
    for kind, name in (("H", "double_top"), ("L", "double_bottom")):
        idx = [k for k, p in enumerate(P) if p.kind == kind]
        if len(idx) < 2:
            continue
        k2 = idx[-1]
        k1 = idx[-2]
        if k2 - k1 != 2:
            continue
        p1, mid, p2 = P[k1], P[k1 + 1], P[k2]
        a = atr_at(ctx, p2.x)
        up = kind == "H"
        h = (max(p1.y, p2.y) - mid.y) if up else (mid.y - min(p1.y, p2.y))
        if abs(p1.y - p2.y) > cfg.tol_atr * a or p2.x - p1.x < 6 or h < 2 * a:
            continue
        lo = max(0, p1.x - 40)
        came = (L[lo:p1.x].min() < mid.y) if up else (H[lo:p1.x].max() > mid.y)
        if not came:
            continue
        neck = Line(0.0, mid.y, p1.x, i, 0.0, 1)
        q = 1.0 - abs(p1.y - p2.y) / (cfg.tol_atr * a + 1e-9) * 0.5
        out.append(_mk(name, [p1, mid, p2], i, neckline=neck, height=h, quality=round(max(0.0, min(1.0, q)), 2),
                       detail={"tops" if up else "bottoms": [round(p1.y, 3), round(p2.y, 3)],
                               "neckline": round(mid.y, 3), "difference_atr": round(abs(p1.y - p2.y) / a, 2)}))
    return out


def _hs(ctx: Context, P: list[Pivot], i: int, cfg: Cfg) -> list[Formation]:
    out = []
    H, L = ctx.f["high"].to_numpy(float), ctx.f["low"].to_numpy(float)
    for kind, name in (("H", "head_and_shoulders"), ("L", "inverse_head_and_shoulders")):
        idx = [k for k, p in enumerate(P) if p.kind == kind]
        if len(idx) < 3 or idx[-1] - idx[-3] != 4:
            continue
        ls, hd, rs = P[idx[-3]], P[idx[-2]], P[idx[-1]]
        n1, n2 = P[idx[-3] + 1], P[idx[-2] + 1]
        a = atr_at(ctx, rs.x)
        s = 1 if kind == "H" else -1
        neck = fit([n1, n2], extend_to=i)
        hh = s * (hd.y - neck.at(hd.x))
        if hh < 2 * a:
            continue
        if s == 1 and not (hd.y - max(ls.y, rs.y) >= 0.5 * a):
            continue
        if s == -1 and not (min(ls.y, rs.y) - hd.y >= 0.5 * a):
            continue
        if abs(ls.y - rs.y) > max(cfg.tol_atr * a, 0.35 * hh):
            continue
        if abs(n1.y - n2.y) > 0.5 * hh:
            continue
        left, right = hd.x - ls.x, rs.x - hd.x
        ratio = left / max(right, 1)
        if not 0.4 <= ratio <= 2.5:
            continue
        lo = max(0, ls.x - 40)
        came = (L[lo:ls.x].min() < min(n1.y, n2.y)) if s == 1 else (H[lo:ls.x].max() > max(n1.y, n2.y))
        if not came:
            continue
        sym = 1.0 - min(1.0, abs(np.log(ratio)) / np.log(2.5))
        sh = 1.0 - abs(ls.y - rs.y) / max(cfg.tol_atr * a, 0.35 * hh)
        out.append(_mk(name, [ls, n1, hd, n2, rs], i, neckline=neck, height=hh,
                       quality=round(0.5 * sym + 0.5 * sh, 2),
                       detail={"left_shoulder": round(ls.y, 3), "head": round(hd.y, 3), "right_shoulder": round(rs.y, 3),
                               "neckline_now": round(neck.at(i), 3), "time_symmetry": round(ratio, 2),
                               "head_above_shoulders_atr": round(s * (hd.y - (max if s == 1 else min)(ls.y, rs.y)) / a, 2)}))
    return out


# ----------------------------------------------------------------------------------------------- boundaries
def _pole(ctx: Context, seq: list[Pivot], a: float) -> float:
    """The impulse into the formation: from the low (high) of the 25 candles before it to the formation's first
    high (low). Signed: + up pole, - down pole; the larger of the two."""
    H, L = ctx.f["high"].to_numpy(float), ctx.f["low"].to_numpy(float)
    s0 = seq[0].x
    lo = max(0, s0 - 25)
    if s0 - lo < 3:
        return 0.0
    first_h = [p for p in seq[:2] if p.kind == "H"]
    first_l = [p for p in seq[:2] if p.kind == "L"]
    top_x = max([(H[k], k) for k in range(lo, s0 + 1)] + [(p.y, p.x) for p in first_h])
    bot_x = min([(L[k], k) for k in range(lo, s0 + 1)] + [(p.y, p.x) for p in first_l])
    up = top_x[0] - float(L[lo:top_x[1] + 1].min()) if top_x[1] > lo else 0.0
    dn = bot_x[0] - float(H[lo:bot_x[1] + 1].max()) if bot_x[1] > lo else 0.0
    return up if up >= -dn else dn


def _boundaries(ctx: Context, P: list[Pivot], i: int, cfg: Cfg) -> list[Formation]:
    C = ctx.f["close"].to_numpy(float)
    for n in (6, 5, 4):
        if len(P) < n:
            continue
        seq = P[-n:]
        hs = [p for p in seq if p.kind == "H"]
        ls = [p for p in seq if p.kind == "L"]
        if len(hs) < 2 or len(ls) < 2:
            continue
        s0, s1 = seq[0].x, seq[-1].x
        span = s1 - s0
        if span < 10:
            continue
        a = atr_at(ctx, s1)
        up, lo = fit(hs, extend_to=i), fit(ls, extend_to=i)
        up.x0 = lo.x0 = s0
        tol = cfg.tol_atr * a
        if up.resid > tol or lo.resid > tol:
            continue
        w0, w1 = up.at(s0) - lo.at(s0), up.at(s1) - lo.at(s1)
        if w0 <= 0 or w1 <= 0:
            continue
        inside = C[s0:s1 + 1]
        xs = np.arange(s0, s1 + 1)
        if np.any(inside > up.at(xs) + tol) or np.any(inside < lo.at(xs) - tol):
            continue
        r = w1 / w0
        conv, par = r <= 0.75, 0.75 < r < 1.33
        if not (conv or par):
            continue
        flat = max(cfg.flat_atr * a, 0.15 * w0)
        du, dl = up.slope * span, lo.slope * span
        fu, fl = abs(du) <= flat, abs(dl) <= flat
        pole = _pole(ctx, seq, a)
        has_pole = abs(pole) >= cfg.min_pole_atr * a and w0 <= 0.6 * abs(pole) and span <= 40
        pt = prior_trend(ctx, s0, a)
        name = None
        if has_pole and conv and not (fu and fl) and du <= flat and dl >= -flat:
            name = "bullish_pennant" if pole > 0 else "bearish_pennant"
        elif has_pole and par and pole > 0 and du <= flat and dl <= flat:
            name = "bullish_flag"
        elif has_pole and par and pole < 0 and du >= -flat and dl >= -flat:
            name = "bearish_flag"
        elif fu and fl and par:
            ptr = prior_trend(ctx, s0, a, min_move=1.5 * w0)          # a trend bigger than the range itself
            name = "bullish_rectangle" if ptr == 1 else "bearish_rectangle" if ptr == -1 else "horizontal_channel"
        elif conv and fu and dl > flat:
            name = "ascending_triangle"
        elif conv and fl and du < -flat:
            name = "descending_triangle"
        elif conv and du < -flat and dl > flat:
            name = "symmetrical_triangle"
        elif conv and du > flat and dl > flat and lo.slope > up.slope:
            name = "rising_wedge"
        elif conv and du < -flat and dl < -flat and up.slope < lo.slope:
            name = "falling_wedge"
        elif par and du > flat and dl > flat:
            name = "ascending_channel"
        elif par and du < -flat and dl < -flat:
            name = "descending_channel"
        if name is None:
            continue
        up.touches, lo.touches = len(hs), len(ls)
        q = 0.4 * min(1.0, (len(seq) - 3) / 3) + 0.6 * (1 - max(up.resid, lo.resid) / (tol + 1e-9))
        height = abs(pole) if name.endswith(("_flag", "_pennant")) else w0
        apex = None
        if conv and up.slope != lo.slope:
            apex = (lo.intercept - up.intercept) / (up.slope - lo.slope)
        det = {"upper_now": round(up.at(i), 3), "lower_now": round(lo.at(i), 3), "width_start": round(w0, 3),
               "width_end": round(w1, 3), "slope_upper_atr_per_10": round(up.slope * 10 / a, 3),
               "slope_lower_atr_per_10": round(lo.slope * 10 / a, 3), "touches_upper": len(hs), "touches_lower": len(ls),
               "duration_candles": span, "prior_trend": {1: "UP", -1: "DOWN", 0: "NONE"}[pt],
               "contraction": round(1 - r, 2)}
        if apex is not None:
            det["apex_row"] = int(round(apex))
        if has_pole:
            det["pole"] = round(pole, 3)
        if name in ("ascending_channel", "descending_channel"):
            det["role"] = ("CONTINUATION" if (pt == 1 and name.startswith("asc")) or (pt == -1 and name.startswith("desc"))
                           else "POSSIBLE_REVERSAL" if pt else "UNDETERMINED")
        if name.endswith("rectangle") or name == "horizontal_channel":
            det["range_height"] = round(w0, 3)
            if w0 <= 1.5 * a:
                det["tight_consolidation"] = True
        f = _mk(name, seq, i, upper=up, lower=lo, height=height, pole=pole if has_pole else 0.0,
                quality=round(max(0.0, min(1.0, q)), 2), detail=det)
        if name in ("ascending_channel", "descending_channel") and det["role"] == "POSSIBLE_REVERSAL":
            f.bias = "BEARISH" if name.startswith("asc") else "BULLISH"
        return [f]
    return []


def detect(ctx: Context, i: int, cfg: Cfg | None = None) -> list[Formation]:
    """Every formation visible at row i (pivots known at i only)."""
    cfg = cfg or Cfg.from_env()
    P = significant_pivots(ctx, i, cfg)
    if len(P) < 3:
        return []
    hs, bd, db = _hs(ctx, P, i, cfg), _boundaries(ctx, P, i, cfg), _double(ctx, P, i, cfg)
    # one reading per set of pivots: head and shoulders > boundary formation > double top / bottom
    # (equal highs inside an ascending triangle are the triangle's resistance, not a separate double top)
    last = {f.end for f in hs}
    bd = [f for f in bd if f.end not in last]
    covered = {p.x for f in hs + bd for p in f.pivots}
    db = [f for f in db if not all(p.x in covered for p in f.pivots)]
    return hs + bd + db
