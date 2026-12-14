"""
Price-action events at a closed candle i, each with an explicit definition (A = ATR of the candles before i).
Structure (swings, BOS, CHoCH) comes from app/research/structure.py through app/assistant/context.build, so it is
confirmed without look-ahead. Everything here reads candles 0..i only, except where marked "response", which uses
candle i itself as the response to the candle before it.

  pin_bar            one wick >= 2/3 of the range, body <= 1/3, range >= 1 A, and the wick pokes beyond the
                     previous candle's high (bearish) or low (bullish)
  rejection          a wick >= 1/2 of the range that touched a support / resistance level and closed back away
  inside_bar         high <= previous high, low >= previous low, and a smaller range
  outside_bar        high > previous high and low < previous low
  fakey              an inside bar, then a candle that breaks the inside bar on ONE side only and closes back inside the
                     mother bar: direction opposite to the false break
  sell_side_sweep    the low trades >= 0.1 A below the last confirmed swing low, the close is back above it, AND the
                     candle closes in its upper half (a real rejection) - bullish
  buy_side_sweep     mirror above the last swing high - bearish
  bos / choch        the structure event of candle i (close beyond the last swing: with / against the trend)
  fvg_bullish        candle i-2 high < candle i low (a gap left by i-1), candle i-1 a displacement (body >= 1.2 A),
                     gap >= 0.2 A; reported with its zone; only "open" while no later candle has filled it
  displacement       body >= 1.5 A and body >= 70 % of the range
  order_block        the last opposite-colour candle before a displacement that broke structure (within 3 candles):
                     its range is the candidate zone (a candidate, not a guarantee)
  breakout_retest    a close beyond the previous 20-candle high (low) within the last 10 candles, a later touch of
                     that level within 0.25 A, and candle i closing back beyond it
  failed_breakout    a close beyond the previous 20-candle high (low) within the last 5 candles, and candle i
                     closing back inside: direction opposite to the breakout
  support_rejection  low within 0.3 A of support, lower wick >= 1/2 of the range, close above the midpoint
  resistance_rejection  mirror at resistance
  compression        the last 8 candles' total range <= 2 A;  expansion: candle range >= 2 A
  momentum_run       3+ consecutive candles in one direction, each body >= 0.5 A
  exhaustion         after a run of 4+ candles or a close >= 2.5 A from EMA20, a rejection wick against the run
"""

from __future__ import annotations

import numpy as np

from app.market.candlestick_intelligence.geometry import Geo

DIR = {"pin_bar_bullish": "BULLISH", "pin_bar_bearish": "BEARISH", "rejection_bullish": "BULLISH",
       "rejection_bearish": "BEARISH", "inside_bar": "NEUTRAL", "outside_bar_bullish": "BULLISH",
       "outside_bar_bearish": "BEARISH", "fakey_bullish": "BULLISH", "fakey_bearish": "BEARISH",
       "sell_side_sweep": "BULLISH", "buy_side_sweep": "BEARISH", "bos_up": "BULLISH", "bos_down": "BEARISH",
       "choch_up": "BULLISH", "choch_down": "BEARISH", "fvg_bullish": "BULLISH", "fvg_bearish": "BEARISH",
       "displacement_up": "BULLISH", "displacement_down": "BEARISH", "order_block_bullish": "BULLISH",
       "order_block_bearish": "BEARISH", "breakout_retest_up": "BULLISH", "breakout_retest_down": "BEARISH",
       "failed_breakout_up": "BEARISH", "failed_breakout_down": "BULLISH", "support_rejection": "BULLISH",
       "resistance_rejection": "BEARISH", "compression": "NEUTRAL", "expansion_up": "BULLISH",
       "expansion_down": "BEARISH", "momentum_run_up": "BULLISH", "momentum_run_down": "BEARISH",
       "exhaustion_top": "BEARISH", "exhaustion_bottom": "BULLISH"}


def events(g: Geo, ctx, i: int, support: float | None, resistance: float | None) -> list[dict]:
    """Price-action events at closed candle i. ctx: app.assistant.context.Context of the same candles."""
    out = []
    a = g.atr[i]
    if i < 3 or not np.isfinite(a) or a <= 0:
        return out
    o, h, l, c, rng = g.o, g.h, g.l, g.c, g.rng

    def add(name, detail, zone=None):
        out.append({"name": name, "direction": DIR[name], "index": i, "detail": detail,
                    "zone": None if zone is None else [round(float(min(zone)), 3), round(float(max(zone)), 3)]})
    # pin bar
    if rng[i] >= a and g.body[i] <= rng[i] / 3:
        if g.lower[i] >= 2 / 3 * rng[i] and l[i] < l[i - 1]:
            add("pin_bar_bullish", "long lower wick below the previous low, small body")
        if g.upper[i] >= 2 / 3 * rng[i] and h[i] > h[i - 1]:
            add("pin_bar_bearish", "long upper wick above the previous high, small body")
    # rejection at a level
    if support is not None and g.lower[i] >= 0.5 * rng[i] and l[i] <= support + 0.3 * a and c[i] > support:
        add("rejection_bullish", f"lower wick rejected support {support:.2f}")
    if resistance is not None and g.upper[i] >= 0.5 * rng[i] and h[i] >= resistance - 0.3 * a and c[i] < resistance:
        add("rejection_bearish", f"upper wick rejected resistance {resistance:.2f}")
    # inside / outside / fakey
    if h[i] <= h[i - 1] and l[i] >= l[i - 1] and rng[i] < rng[i - 1]:
        add("inside_bar", "inside the previous candle", (l[i - 1], h[i - 1]))
    if h[i] > h[i - 1] and l[i] < l[i - 1]:
        add("outside_bar_bullish" if g.bull[i] else "outside_bar_bearish", "engulfs the previous candle's range")
    if h[i - 1] <= h[i - 2] and l[i - 1] >= l[i - 2] and rng[i - 1] < rng[i - 2]:   # i-1 inside i-2 (mother)
        inside_mid = (l[i - 2] < c[i] < h[i - 2])
        # a fakey breaks ONE side of the inside bar only, then closes back inside
        if h[i] > h[i - 1] and l[i] >= l[i - 1] and inside_mid and c[i] < h[i - 1]:
            add("fakey_bearish", "false break above the inside bar, closed back inside the mother bar",
                (l[i - 2], h[i - 2]))
        if l[i] < l[i - 1] and h[i] <= h[i - 1] and inside_mid and c[i] > l[i - 1]:
            add("fakey_bullish", "false break below the inside bar, closed back inside the mother bar",
                (l[i - 2], h[i - 2]))
    # liquidity sweeps against the swings known BEFORE this candle
    st = ctx.st
    sl_prev = st["sl"].iat[i - 1] if i >= 1 else np.nan
    sh_prev = st["sh"].iat[i - 1] if i >= 1 else np.nan
    mid = (h[i] + l[i]) / 2
    if np.isfinite(sl_prev) and l[i] <= sl_prev - 0.1 * a and c[i] > sl_prev and c[i] > mid:
        add("sell_side_sweep", f"took the lows below {sl_prev:.2f} and closed back above, in the upper half",
            (l[i], sl_prev))
    if np.isfinite(sh_prev) and h[i] >= sh_prev + 0.1 * a and c[i] < sh_prev and c[i] < mid:
        add("buy_side_sweep", f"took the highs above {sh_prev:.2f} and closed back below, in the lower half",
            (sh_prev, h[i]))
    ev = st["event"].iat[i]
    if ev:
        add({"BOS_UP": "bos_up", "BOS_DOWN": "bos_down", "CHOCH_UP": "choch_up", "CHOCH_DOWN": "choch_down"}[ev],
            f"close beyond the last swing ({ev.replace('_', ' ').lower()})")
    # fair value gaps (and whether still open)
    if h[i - 2] < l[i] and g.body[i - 1] >= 1.2 * a and (l[i] - h[i - 2]) >= 0.2 * a and g.bull[i - 1]:
        add("fvg_bullish", "gap between candle i-2 high and candle i low after a displacement", (h[i - 2], l[i]))
    if l[i - 2] > h[i] and g.body[i - 1] >= 1.2 * a and (l[i - 2] - h[i]) >= 0.2 * a and g.bear[i - 1]:
        add("fvg_bearish", "gap between candle i-2 low and candle i high after a displacement", (h[i], l[i - 2]))
    # displacement and order block candidate
    if g.body[i] >= 1.5 * a and g.body_ratio[i] >= 0.7:
        add("displacement_up" if g.bull[i] else "displacement_down", f"body {g.body[i] / a:.1f} x ATR")
    if ev in ("BOS_UP", "CHOCH_UP", "BOS_DOWN", "CHOCH_DOWN"):
        up = ev.endswith("UP")
        disp = any(g.body[j] >= 1.2 * a and (g.bull[j] if up else g.bear[j]) for j in range(max(0, i - 2), i + 1))
        if disp:
            for j in range(i - 1, max(0, i - 6), -1):
                if (g.bear[j] if up else g.bull[j]):
                    add("order_block_bullish" if up else "order_block_bearish",
                        f"last {'bearish' if up else 'bullish'} candle before the displacement that broke structure",
                        (l[j], h[j]))
                    break
    # breakouts
    f = ctx.f
    hi20, lo20 = f["hi20"].to_numpy(float), f["lo20"].to_numpy(float)
    for k in range(max(1, i - 10), i):
        if np.isfinite(hi20[k]) and c[k] > hi20[k]:
            lvl = hi20[k]
            touched = any(l[j] <= lvl + 0.25 * a for j in range(k + 1, i + 1))
            if touched and c[i] > lvl and l[i] <= lvl + 0.5 * a:
                add("breakout_retest_up", f"broke {lvl:.2f}, retested it and closed above", (lvl, lvl + 0.25 * a))
                break
    for k in range(max(1, i - 10), i):
        if np.isfinite(lo20[k]) and c[k] < lo20[k]:
            lvl = lo20[k]
            touched = any(h[j] >= lvl - 0.25 * a for j in range(k + 1, i + 1))
            if touched and c[i] < lvl and h[i] >= lvl - 0.5 * a:
                add("breakout_retest_down", f"broke {lvl:.2f}, retested it and closed below", (lvl - 0.25 * a, lvl))
                break
    for k in range(max(1, i - 5), i):
        if np.isfinite(hi20[k]) and c[k] > hi20[k] and c[i] < hi20[k]:
            add("failed_breakout_up", f"broke above {hi20[k]:.2f}, now closed back below")
            break
    for k in range(max(1, i - 5), i):
        if np.isfinite(lo20[k]) and c[k] < lo20[k] and c[i] > lo20[k]:
            add("failed_breakout_down", f"broke below {lo20[k]:.2f}, now closed back above")
            break
    # support / resistance rejection
    if support is not None and l[i] <= support + 0.3 * a and g.lower[i] >= 0.5 * rng[i] and c[i] > mid:
        add("support_rejection", f"rejected support {support:.2f}")
    if resistance is not None and h[i] >= resistance - 0.3 * a and g.upper[i] >= 0.5 * rng[i] and c[i] < mid:
        add("resistance_rejection", f"rejected resistance {resistance:.2f}")
    # compression / expansion
    if i >= 8 and (h[i - 8:i].max() - l[i - 8:i].min()) <= 2.0 * a:
        add("compression", "the last 8 candles moved within 2 x ATR", (l[i - 8:i].min(), h[i - 8:i].max()))
    if rng[i] >= 2.0 * a:
        add("expansion_up" if g.bull[i] else "expansion_down", f"range {rng[i] / a:.1f} x ATR")
    # momentum runs and exhaustion
    strong_b = [g.bull[j] and g.body[j] >= 0.5 * a for j in range(i - 2, i + 1)]
    strong_s = [g.bear[j] and g.body[j] >= 0.5 * a for j in range(i - 2, i + 1)]
    if all(strong_b):
        add("momentum_run_up", "3 consecutive strong bullish candles")
    if all(strong_s):
        add("momentum_run_down", "3 consecutive strong bearish candles")
    ema20 = f["ema_fast"].to_numpy(float) if "ema_fast" in f else None
    stretched_up = ema20 is not None and np.isfinite(ema20[i]) and (c[i - 1] - ema20[i - 1]) >= 2.5 * a
    stretched_dn = ema20 is not None and np.isfinite(ema20[i]) and (ema20[i - 1] - c[i - 1]) >= 2.5 * a
    if (g.run_bull[i - 1] >= 4 or stretched_up) and g.upper[i] >= 0.5 * rng[i] and rng[i] >= 0.8 * a:
        add("exhaustion_top", "a rejection wick after an extended rise")
    if (g.run_bear[i - 1] >= 4 or stretched_dn) and g.lower[i] >= 0.5 * rng[i] and rng[i] >= 0.8 * a:
        add("exhaustion_bottom", "a rejection wick after an extended fall")
    return out


def open_fvgs(g: Geo, start: int, end: int) -> list[dict]:
    """Fair value gaps formed in [start, end] that no later candle up to `end` has filled."""
    out = []
    for i in range(max(2, start), end + 1):
        a = g.atr[i]
        if not np.isfinite(a):
            continue
        if g.h[i - 2] < g.l[i] and g.body[i - 1] >= 1.2 * a and g.l[i] - g.h[i - 2] >= 0.2 * a:
            lo, hi = g.h[i - 2], g.l[i]
            if end == i or g.l[i + 1:end + 1].min() > lo:
                out.append({"direction": "BULLISH", "zone": [round(lo, 3), round(hi, 3)], "index": i})
        if g.l[i - 2] > g.h[i] and g.body[i - 1] >= 1.2 * a and g.l[i - 2] - g.h[i] >= 0.2 * a:
            lo, hi = g.h[i], g.l[i - 2]
            if end == i or g.h[i + 1:end + 1].max() < hi:
                out.append({"direction": "BEARISH", "zone": [round(lo, 3), round(hi, 3)], "index": i})
    return out
