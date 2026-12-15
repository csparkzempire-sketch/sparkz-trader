"""
Pivots and lines for chart formations, without look-ahead.

  confirmed pivot     a swing high / low from app/research/structure.pivots (n candles each side), used only from
                      the candle that confirms it (pivot row + n): Context.ph_conf / pl_conf.
  significant pivots  a zig-zag over the confirmed pivots known at row i: highs and lows alternate; two pivots of the
                      same kind keep the more extreme; a reversal smaller than CP_MIN_SWING_ATR x ATR (default 1.0)
                      is ignored. ATR is the 14-candle ATR at the pivot.
  provisional pivot   the extreme of the candles AFTER the last significant pivot, once price has come back from it
                      by >= CP_MIN_SWING_ATR x ATR. It is not confirmed yet: any formation that uses it is
                      PROVISIONAL and never tradable.
  line                least squares through 2+ pivots (x = candle row, y = price); slope in price per candle.
                      "flat" when the line moves less than CP_FLAT_ATR x ATR (default 0.5) over the formation.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

import numpy as np

from app.assistant.context import Context


def _env(name: str, default: float, env=os.environ) -> float:
    try:
        return float(env.get(name, default))
    except (TypeError, ValueError):
        return default


@dataclass
class Cfg:
    min_swing_atr: float = 1.0        # smallest swing that counts
    flat_atr: float = 0.5             # a boundary moving less than this over the formation is horizontal
    tol_atr: float = 0.5              # pivots must sit within this of their fitted line; equal tops / bottoms
    break_atr: float = 0.2            # a breakout close must clear the boundary by this much
    retest_atr: float = 0.3           # a retest comes back within this of the boundary
    min_pole_atr: float = 3.0         # flag / pennant pole
    max_lookback: int = 160           # candles a formation may span
    validity: int = 4                 # candles a confirmed signal stays valid
    expiry: int = 40                  # candles after the last pivot without a breakout -> EXPIRED
    style: str = "CONSERVATIVE"       # AGGRESSIVE = breakout close; CONSERVATIVE = breakout then retest

    @classmethod
    def from_env(cls, env=os.environ) -> "Cfg":
        st = (env.get("CHART_ENTRY_STYLE") or "CONSERVATIVE").upper()
        return cls(_env("CP_MIN_SWING_ATR", 1.0, env), _env("CP_FLAT_ATR", 0.5, env), _env("CP_TOL_ATR", 0.5, env),
                   _env("CP_BREAK_ATR", 0.2, env), _env("CP_RETEST_ATR", 0.3, env), _env("CP_MIN_POLE_ATR", 3.0, env),
                   int(_env("CP_MAX_LOOKBACK", 160, env)), int(_env("CHART_VALID_CANDLES", 4, env)),
                   int(_env("CP_EXPIRY_CANDLES", 40, env)), st if st in ("AGGRESSIVE", "CONSERVATIVE") else "CONSERVATIVE")


@dataclass
class Pivot:
    kind: str           # "H" or "L"
    x: int              # candle row of the extreme
    y: float            # price
    known: int          # row from which it is known (confirmation row; provisional: the current row)
    provisional: bool = False


@dataclass
class Line:
    slope: float
    intercept: float
    x0: int
    x1: int
    resid: float = 0.0            # largest distance of a fitted pivot from the line
    touches: int = 0

    def at(self, x: float) -> float:
        return self.slope * x + self.intercept

    def to_dict(self, ts=None, digits: int = 3) -> dict:
        d = {"x0": self.x0, "x1": self.x1, "y0": round(self.at(self.x0), digits), "y1": round(self.at(self.x1), digits),
             "slope": round(self.slope, 5), "touches": self.touches}
        if ts is not None:
            d["t0"], d["t1"] = str(ts[self.x0]), str(ts[min(self.x1, len(ts) - 1)])
        return d


def fit(points: list[Pivot], extend_to: int | None = None) -> Line:
    xs = np.array([p.x for p in points], float)
    ys = np.array([p.y for p in points], float)
    if len(points) == 1 or np.ptp(xs) == 0:
        slope, icpt = 0.0, float(ys.mean())
    else:
        slope, icpt = np.polyfit(xs, ys, 1)
    resid = float(np.max(np.abs(ys - (slope * xs + icpt))))
    return Line(float(slope), float(icpt), int(xs.min()), int(extend_to if extend_to is not None else xs.max()), resid,
                len(points))


def atr_at(ctx: Context, i: int) -> float:
    a = ctx.f["atr"].iat[i]
    if not np.isfinite(a) or a <= 0:
        a = float((ctx.f["high"] - ctx.f["low"]).iloc[max(0, i - 14):i + 1].mean())
    return float(a)


def significant_pivots(ctx: Context, i: int, cfg: Cfg, lookback: int | None = None) -> list[Pivot]:
    """The zig-zag of confirmed pivots known at row i (newest last), plus a provisional last pivot if any."""
    lb = lookback or cfg.max_lookback
    lo = max(0, i - lb - ctx.n)
    hi_known = [(int(k), r) for r, k in enumerate(ctx.ph_conf[lo:i + 1], start=lo) if k >= 0]
    lo_known = [(int(k), r) for r, k in enumerate(ctx.pl_conf[lo:i + 1], start=lo) if k >= 0]
    H, L = ctx.f["high"].to_numpy(float), ctx.f["low"].to_numpy(float)
    raw = sorted([Pivot("H", k, H[k], r) for k, r in hi_known] + [Pivot("L", k, L[k], r) for k, r in lo_known],
                 key=lambda p: (p.x, p.kind))
    zz: list[Pivot] = []
    for p in raw:
        if not zz:
            zz.append(p)
            continue
        q = zz[-1]
        if p.kind == q.kind:
            if (p.kind == "H" and p.y >= q.y) or (p.kind == "L" and p.y <= q.y):
                zz[-1] = p
            continue
        if abs(p.y - q.y) >= cfg.min_swing_atr * atr_at(ctx, p.x):
            zz.append(p)
    # the developing swing after the last significant pivot
    if zz:
        q = zz[-1]
        seg = slice(q.x + 1, i + 1)
        if q.x + 1 <= i:
            if q.kind == "L":
                k = q.x + 1 + int(np.argmax(H[seg]))
                ext, kind, back = H[k], "H", H[k] - ctx.f["close"].iat[i]
            else:
                k = q.x + 1 + int(np.argmin(L[seg]))
                ext, kind, back = L[k], "L", ctx.f["close"].iat[i] - L[k]
            a = atr_at(ctx, k)
            if k < i and abs(ext - q.y) >= cfg.min_swing_atr * a and back >= cfg.min_swing_atr * a * 0.5:
                zz.append(Pivot(kind, k, float(ext), i, provisional=True))
    return [p for p in zz if p.x >= i - lb]


@dataclass
class Formation:
    name: str                       # e.g. double_top
    family: str                     # REVERSAL / CONTINUATION / BILATERAL / CHANNEL / RANGE
    bias: str                       # BULLISH / BEARISH / BILATERAL / NEUTRAL
    pivots: list[Pivot]
    upper: Line | None = None
    lower: Line | None = None
    neckline: Line | None = None
    height: float = 0.0             # measured height (price)
    pole: float = 0.0               # flag / pennant pole length (price), signed
    start: int = 0
    end: int = 0                    # last pivot row
    known: int = 0                  # row from which the formation is known
    provisional: bool = False
    quality: float = 0.0            # 0..1 geometry quality
    detail: dict = field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.name}:{self.start}:{self.end}"
