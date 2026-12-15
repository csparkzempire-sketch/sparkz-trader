"""
Candlestick patterns, each a boolean array over the series (True at the candle that COMPLETES the pattern).

Definitions use the candle's own range (shape) and the ATR of the candles before it (size), so they work on any
instrument and timeframe. Gold trades almost continuously, so no pattern requires a literal price gap except the
Abandoned Baby, whose definition is a gap (it is reported only when a real gap exists).

`prior_down` / `prior_up`: the close 5 candles earlier is at least 1 ATR higher / lower (a decline / rise into the
candle). The same shape is named differently by its location (Hammer after a decline, Hanging Man after a rise).
A pattern is only a CANDIDATE: its meaning is decided later with its context and, where marked, a confirmation
candle (app/market/candlestick_intelligence/decision.py).

Single:  hammer, hanging_man, inverted_hammer, shooting_star, doji, dragonfly_doji, gravestone_doji,
         long_legged_doji, four_price_doji, spinning_top, bullish_marubozu, bearish_marubozu, high_wave,
         long_lower_wick_rejection, long_upper_wick_rejection
Double:  bullish/bearish engulfing, bullish/bearish harami, harami_cross, piercing_line, dark_cloud_cover,
         tweezer_bottom/top, bullish/bearish kicker, bullish/bearish counterattack, matching_low/high
Triple:  morning/evening star, morning/evening doji star, three white soldiers, three black crows,
         three inside up/down, three outside up/down, abandoned baby bullish/bearish, tri-star bullish/bearish
Continuation: rising/falling three methods, bullish/bearish mat hold, bullish/bearish advance block,
         inside_bar_continuation, compression_breakout_up/down
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from app.market.candlestick_intelligence.geometry import Geo

# name: (category, direction, kind, needs confirmation)
#   direction BULLISH / BEARISH / NEUTRAL (indecision), kind REVERSAL / CONTINUATION / INDECISION
INFO = {
    "hammer": ("single", "BULLISH", "REVERSAL", True), "hanging_man": ("single", "BEARISH", "REVERSAL", True),
    "inverted_hammer": ("single", "BULLISH", "REVERSAL", True), "shooting_star": ("single", "BEARISH", "REVERSAL", True),
    "doji": ("single", "NEUTRAL", "INDECISION", True), "dragonfly_doji": ("single", "BULLISH", "REVERSAL", True),
    "gravestone_doji": ("single", "BEARISH", "REVERSAL", True), "long_legged_doji": ("single", "NEUTRAL", "INDECISION", True),
    "four_price_doji": ("single", "NEUTRAL", "INDECISION", True), "spinning_top": ("single", "NEUTRAL", "INDECISION", True),
    "bullish_marubozu": ("single", "BULLISH", "CONTINUATION", False),
    "bearish_marubozu": ("single", "BEARISH", "CONTINUATION", False),
    "high_wave": ("single", "NEUTRAL", "INDECISION", True),
    "long_lower_wick_rejection": ("single", "BULLISH", "REVERSAL", True),
    "long_upper_wick_rejection": ("single", "BEARISH", "REVERSAL", True),
    "bullish_engulfing": ("double", "BULLISH", "REVERSAL", False), "bearish_engulfing": ("double", "BEARISH", "REVERSAL", False),
    "bullish_harami": ("double", "BULLISH", "REVERSAL", True), "bearish_harami": ("double", "BEARISH", "REVERSAL", True),
    "harami_cross_bullish": ("double", "BULLISH", "REVERSAL", True), "harami_cross_bearish": ("double", "BEARISH", "REVERSAL", True),
    "piercing_line": ("double", "BULLISH", "REVERSAL", True), "dark_cloud_cover": ("double", "BEARISH", "REVERSAL", True),
    "tweezer_bottom": ("double", "BULLISH", "REVERSAL", True), "tweezer_top": ("double", "BEARISH", "REVERSAL", True),
    "bullish_kicker": ("double", "BULLISH", "REVERSAL", False), "bearish_kicker": ("double", "BEARISH", "REVERSAL", False),
    "bullish_counterattack": ("double", "BULLISH", "REVERSAL", True),
    "bearish_counterattack": ("double", "BEARISH", "REVERSAL", True),
    "matching_low": ("double", "BULLISH", "REVERSAL", True), "matching_high": ("double", "BEARISH", "REVERSAL", True),
    "morning_star": ("triple", "BULLISH", "REVERSAL", False), "evening_star": ("triple", "BEARISH", "REVERSAL", False),
    "morning_doji_star": ("triple", "BULLISH", "REVERSAL", False), "evening_doji_star": ("triple", "BEARISH", "REVERSAL", False),
    "three_white_soldiers": ("triple", "BULLISH", "CONTINUATION", False),
    "three_black_crows": ("triple", "BEARISH", "CONTINUATION", False),
    "three_inside_up": ("triple", "BULLISH", "REVERSAL", False), "three_inside_down": ("triple", "BEARISH", "REVERSAL", False),
    "three_outside_up": ("triple", "BULLISH", "REVERSAL", False), "three_outside_down": ("triple", "BEARISH", "REVERSAL", False),
    "abandoned_baby_bullish": ("triple", "BULLISH", "REVERSAL", False),
    "abandoned_baby_bearish": ("triple", "BEARISH", "REVERSAL", False),
    "tri_star_bullish": ("triple", "BULLISH", "REVERSAL", True), "tri_star_bearish": ("triple", "BEARISH", "REVERSAL", True),
    "rising_three_methods": ("continuation", "BULLISH", "CONTINUATION", False),
    "falling_three_methods": ("continuation", "BEARISH", "CONTINUATION", False),
    "bullish_mat_hold": ("continuation", "BULLISH", "CONTINUATION", False),
    "bearish_mat_hold": ("continuation", "BEARISH", "CONTINUATION", False),
    "bullish_advance_block": ("continuation", "BEARISH", "REVERSAL", True),     # exhausting rise: a warning
    "bearish_advance_block": ("continuation", "BULLISH", "REVERSAL", True),     # exhausting fall: a warning
    "inside_bar_continuation_up": ("continuation", "BULLISH", "CONTINUATION", False),
    "inside_bar_continuation_down": ("continuation", "BEARISH", "CONTINUATION", False),
    "compression_breakout_up": ("continuation", "BULLISH", "CONTINUATION", False),
    "compression_breakout_down": ("continuation", "BEARISH", "CONTINUATION", False),
}

DOJI_BODY = 0.10          # body <= 10 % of range
SMALL = 0.30              # small body <= 30 % of range


@dataclass
class Hit:
    name: str
    index: int
    category: str
    direction: str
    kind: str
    needs_confirmation: bool
    candles: int
    geometry: float           # 0..1: how cleanly the shape matches


def _sh(a: np.ndarray, k: int, fill=np.nan) -> np.ndarray:
    """a shifted k candles back (value of the candle k bars earlier at each index)."""
    if k == 0:
        return a
    out = np.full(len(a), fill, dtype=float if a.dtype != bool else object)
    out[k:] = a[:-k]
    return out.astype(a.dtype) if a.dtype == bool else out


def _b(a: np.ndarray, k: int) -> np.ndarray:
    out = np.zeros(len(a), bool)
    if k < len(a):
        out[k:] = a[:-k] if k else a
    return out


def detect(g: Geo) -> dict[str, np.ndarray]:
    """Every pattern -> boolean array. NaN ATR (the first candles) never matches."""
    o, h, l, c, body, rng, up, lo, atr = g.o, g.h, g.l, g.c, g.body, g.rng, g.upper, g.lower, g.atr
    ok = np.isfinite(atr)
    A = np.where(ok, atr, np.inf)
    c5 = _sh(c, 5)
    with np.errstate(invalid="ignore"):
        prior_down = (c5 - c) >= A          # declined into this candle
        prior_up = (c - c5) >= A
        # prior trend for multi-candle patterns, measured before their first candle
        p = {}
        bull, bear = g.bull, g.bear
        tiny = rng < 0.05 * A
        doji = (body <= DOJI_BODY * rng) & (rng >= 0.3 * A)
        hammer_shape = (lo >= 2 * body) & (up <= np.maximum(0.3 * body, 0.1 * rng)) & (body >= 0.05 * rng) & \
                       ((np.minimum(o, c) - l) >= 0.6 * rng) & (rng >= 0.6 * A)
        inv_shape = (up >= 2 * body) & (lo <= np.maximum(0.3 * body, 0.1 * rng)) & (body >= 0.05 * rng) & \
                    ((h - np.maximum(o, c)) >= 0.6 * rng) & (rng >= 0.6 * A)
        p["hammer"] = hammer_shape & _b(prior_down, 1)
        p["hanging_man"] = hammer_shape & _b(prior_up, 1)
        p["inverted_hammer"] = inv_shape & _b(prior_down, 1)
        p["shooting_star"] = inv_shape & _b(prior_up, 1)
        p["four_price_doji"] = tiny & ok
        p["dragonfly_doji"] = doji & (up <= 0.1 * rng) & (lo >= 0.6 * rng)
        p["gravestone_doji"] = doji & (lo <= 0.1 * rng) & (up >= 0.6 * rng)
        p["long_legged_doji"] = doji & (up >= 0.3 * rng) & (lo >= 0.3 * rng) & (rng >= 1.0 * A)
        p["doji"] = doji & ~p["dragonfly_doji"] & ~p["gravestone_doji"] & ~p["long_legged_doji"]
        spin = (body > DOJI_BODY * rng) & (body <= SMALL * rng) & (up >= 0.25 * rng) & (lo >= 0.25 * rng)
        p["high_wave"] = (body <= SMALL * rng) & (up >= 0.35 * rng) & (lo >= 0.35 * rng) & (rng >= 1.3 * A) & ~doji
        p["spinning_top"] = spin & ~p["high_wave"] & (rng >= 0.3 * A)
        maru = (body >= 0.9 * rng) & (rng >= 0.8 * A)
        p["bullish_marubozu"] = maru & bull
        p["bearish_marubozu"] = maru & bear
        p["long_lower_wick_rejection"] = (lo >= 0.6 * rng) & (rng >= 1.0 * A) & ~hammer_shape & ~doji
        p["long_upper_wick_rejection"] = (up >= 0.6 * rng) & (rng >= 1.0 * A) & ~inv_shape & ~doji

        # ---- two candles: previous (1) and current (0)
        o1, c1, h1, l1, b1 = _sh(o, 1), _sh(c, 1), _sh(h, 1), _sh(l, 1), _sh(body, 1)
        bull1, bear1 = _b(bull, 1), _b(bear, 1)
        tol = 0.05 * A
        pd2 = _b(prior_down, 1)                        # decline into the first candle
        pu2 = _b(prior_up, 1)
        p["bullish_engulfing"] = bear1 & bull & (b1 >= 0.2 * A) & (body >= 0.5 * A) & (body > b1) & \
            (o <= c1 + tol) & (c >= o1)
        p["bearish_engulfing"] = bull1 & bear & (b1 >= 0.2 * A) & (body >= 0.5 * A) & (body > b1) & \
            (o >= c1 - tol) & (c <= o1)
        inside_body = (np.maximum(o, c) <= np.maximum(o1, c1)) & (np.minimum(o, c) >= np.minimum(o1, c1))
        p["bullish_harami"] = bear1 & (b1 >= 0.6 * A) & bull & inside_body & (body <= 0.6 * b1) & ~doji
        p["bearish_harami"] = bull1 & (b1 >= 0.6 * A) & bear & inside_body & (body <= 0.6 * b1) & ~doji
        dj = body <= DOJI_BODY * rng
        p["harami_cross_bullish"] = bear1 & (b1 >= 0.6 * A) & dj & inside_body
        p["harami_cross_bearish"] = bull1 & (b1 >= 0.6 * A) & dj & inside_body
        mid1 = (o1 + c1) / 2
        p["piercing_line"] = bear1 & (b1 >= 0.6 * A) & bull & (o <= c1 + tol) & (c > mid1) & (c < o1)
        p["dark_cloud_cover"] = bull1 & (b1 >= 0.6 * A) & bear & (o >= c1 - tol) & (c < mid1) & (c > o1)
        p["tweezer_bottom"] = bear1 & bull & (np.abs(l - l1) <= 0.1 * A) & pd2
        p["tweezer_top"] = bull1 & bear & (np.abs(h - h1) <= 0.1 * A) & pu2
        p["bullish_kicker"] = bear1 & (b1 >= 0.5 * A) & bull & (o >= o1 - tol) & (body >= 0.7 * A)
        p["bearish_kicker"] = bull1 & (b1 >= 0.5 * A) & bear & (o <= o1 + tol) & (body >= 0.7 * A)
        p["bullish_counterattack"] = bear1 & (b1 >= 0.8 * A) & bull & (body >= 0.8 * A) & (np.abs(c - c1) <= 0.1 * A) & pd2
        p["bearish_counterattack"] = bull1 & (b1 >= 0.8 * A) & bear & (body >= 0.8 * A) & (np.abs(c - c1) <= 0.1 * A) & pu2
        p["matching_low"] = bear1 & bear & (np.abs(c - c1) <= 0.05 * A) & (b1 >= 0.3 * A) & pd2
        p["matching_high"] = bull1 & bull & (np.abs(c - c1) <= 0.05 * A) & (b1 >= 0.3 * A) & pu2

        # ---- three candles: a (2 back), b (1 back), current c
        o2, c2, h2, l2, b2 = _sh(o, 2), _sh(c, 2), _sh(h, 2), _sh(l, 2), _sh(body, 2)
        bull2, bear2 = _b(bull, 2), _b(bear, 2)
        mid2 = (o2 + c2) / 2
        dj1 = _b(dj, 1)
        small1 = b1 <= 0.3 * b2
        star_low = np.maximum(o1, c1) <= mid2              # the star's body sits in the lower half or below
        star_high = np.minimum(o1, c1) >= mid2
        pd3, pu3 = _b(prior_down, 2), _b(prior_up, 2)
        p["morning_star"] = bear2 & (b2 >= 0.8 * A) & small1 & ~dj1 & star_low & bull & (c > mid2) & (body >= 0.5 * A)
        p["evening_star"] = bull2 & (b2 >= 0.8 * A) & small1 & ~dj1 & star_high & bear & (c < mid2) & (body >= 0.5 * A)
        p["morning_doji_star"] = bear2 & (b2 >= 0.8 * A) & dj1 & star_low & bull & (c > mid2) & (body >= 0.5 * A)
        p["evening_doji_star"] = bull2 & (b2 >= 0.8 * A) & dj1 & star_high & bear & (c < mid2) & (body >= 0.5 * A)
        p["abandoned_baby_bullish"] = p["morning_doji_star"] & (h1 < l2) & (h1 < l)       # real gaps both sides
        p["abandoned_baby_bearish"] = p["evening_doji_star"] & (l1 > h2) & (l1 > h)
        soldier = bull & (body >= 0.5 * A) & (up <= 0.3 * body)
        crow = bear & (body >= 0.5 * A) & (lo <= 0.3 * body)
        p["three_white_soldiers"] = soldier & _b(soldier, 1) & _b(soldier, 2) & (c > c1) & (c1 > c2) & \
            (o >= o1) & (o <= c1) & (o1 >= o2) & (o1 <= c2)
        p["three_black_crows"] = crow & _b(crow, 1) & _b(crow, 2) & (c < c1) & (c1 < c2) & \
            (o <= o1) & (o >= c1) & (o1 <= o2) & (o1 >= c2)
        p["three_inside_up"] = _b(p["bullish_harami"], 1) & bull & (c > o2)
        p["three_inside_down"] = _b(p["bearish_harami"], 1) & bear & (c < o2)
        p["three_outside_up"] = _b(p["bullish_engulfing"], 1) & bull & (c > c1)
        p["three_outside_down"] = _b(p["bearish_engulfing"], 1) & bear & (c < c1)
        dj2 = _b(dj, 2)
        p["tri_star_bullish"] = dj & dj1 & dj2 & (l1 < l2) & (l1 < l) & pd3
        p["tri_star_bearish"] = dj & dj1 & dj2 & (h1 > h2) & (h1 > h) & pu3

        # ---- continuation (variable length: 2-4 small candles inside a long first candle)
        n = len(c)
        for name in ("rising_three_methods", "falling_three_methods", "bullish_mat_hold", "bearish_mat_hold"):
            p[name] = np.zeros(n, bool)
        for k in (2, 3, 4):                            # number of small middle candles
            first = k + 1                              # candles back to the long first candle
            fo, fc, fh, fl, fb = _sh(o, first), _sh(c, first), _sh(h, first), _sh(l, first), _sh(body, first)
            fbull, fbear = _b(bull, first), _b(bear, first)
            fa = _sh(atr, first)
            mids = [(_sh(h, j), _sh(l, j), _sh(body, j), _sh(c, j)) for j in range(1, first)]
            small = np.ones(n, bool)
            within = np.ones(n, bool)
            hold_up = np.ones(n, bool)
            hold_dn = np.ones(n, bool)
            mid_hi = np.full(n, -np.inf)
            mid_lo = np.full(n, np.inf)
            for mh, ml, mb, mc in mids:
                small &= mb <= 0.5 * fb
                within &= (mh <= fh) & (ml >= fl)
                hold_up &= ml >= (fo + fc) / 2
                hold_dn &= mh <= (fo + fc) / 2
                mid_hi = np.maximum(mid_hi, mh)
                mid_lo = np.minimum(mid_lo, ml)
            longfirst = fb >= 1.0 * fa
            p["rising_three_methods"] |= fbull & longfirst & small & within & bull & (c > fc) & (body >= 0.5 * A)
            p["falling_three_methods"] |= fbear & longfirst & small & within & bear & (c < fc) & (body >= 0.5 * A)
            p["bullish_mat_hold"] |= fbull & longfirst & small & ~within & hold_up & bull & (c > mid_hi)
            p["bearish_mat_hold"] |= fbear & longfirst & small & ~within & hold_dn & bear & (c < mid_lo)
        shrink = (body < b1) & (b1 < b2)
        p["bullish_advance_block"] = bull & bull1 & bull2 & (c > c1) & (c1 > c2) & shrink & (up > _sh(up, 1)) & \
            (up >= 0.5 * body) & pu3
        p["bearish_advance_block"] = bear & bear1 & bear2 & (c < c1) & (c1 < c2) & shrink & (lo > _sh(lo, 1)) & \
            (lo >= 0.5 * body) & pd3
        inside1 = (h1 <= h2) & (l1 >= l2)               # previous candle inside the one before
        p["inside_bar_continuation_up"] = inside1 & bull2 & (b2 >= 0.6 * A) & (c > h2)
        p["inside_bar_continuation_down"] = inside1 & bear2 & (b2 >= 0.6 * A) & (c < l2)
        hi6 = np.full(n, np.nan)
        lo6 = np.full(n, np.nan)
        for i in range(7, n):
            hi6[i], lo6[i] = h[i - 6:i].max(), l[i - 6:i].min()
        comp = (hi6 - lo6) <= 1.2 * A
        p["compression_breakout_up"] = comp & (c > hi6) & bull & (body >= 0.6 * A)
        p["compression_breakout_down"] = comp & (c < lo6) & bear & (body >= 0.6 * A)
    return {k: np.nan_to_num(v.astype(float), nan=0.0).astype(bool) & ok for k, v in p.items()}


SPAN = {"single": 1, "double": 2, "triple": 3, "continuation": 3}


def hits_at(found: dict[str, np.ndarray], g: Geo, i: int) -> list[Hit]:
    """Patterns completed at candle i, with a geometry quality 0..1."""
    out = []
    for name, arr in found.items():
        if i < len(arr) and arr[i]:
            cat, d, kind, conf = INFO[name]
            out.append(Hit(name, i, cat, d, kind, conf, SPAN[cat], round(quality(name, g, i), 2)))
    return out


def quality(name: str, g: Geo, i: int) -> float:
    """How cleanly the candle(s) fit: wick dominance for rejection shapes, body dominance for momentum shapes,
    size relative to ATR for multi-candle patterns. Bounded 0..1."""
    r, a = g.rng[i], g.atr[i] if np.isfinite(g.atr[i]) and g.atr[i] > 0 else g.rng[i]
    if name in ("hammer", "hanging_man", "dragonfly_doji", "long_lower_wick_rejection"):
        return min(1.0, g.lower[i] / r)
    if name in ("inverted_hammer", "shooting_star", "gravestone_doji", "long_upper_wick_rejection"):
        return min(1.0, g.upper[i] / r)
    if "doji" in name or name in ("spinning_top", "high_wave"):
        return min(1.0, 1 - g.body_ratio[i])
    if "marubozu" in name:
        return min(1.0, g.body_ratio[i])
    return float(min(1.0, g.body[i] / (1.2 * a)))
