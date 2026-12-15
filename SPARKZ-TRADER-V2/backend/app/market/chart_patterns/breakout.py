"""
What price did with a formation AFTER its last pivot, candle by candle up to row `until` (closed candles only).

  trigger levels   up = upper boundary (or the neckline for bullish reversals), down = lower boundary (or the
                   neckline for bearish reversals), each read at the candle being tested (sloping lines move).
  breakout         a CLOSE beyond the trigger by >= CP_BREAK_ATR x A, a body >= 0.4 A and >= 50 % of the candle,
                   closing in the outer half of its range. Directional formations are confirmed only in their bias
                   direction; a qualifying close through the OTHER side first = FAILED (invalidated).
                   Bilateral formations (symmetrical triangle, horizontal channel, channels) take either side.
  boundary sweep   a wick through a trigger with the close back inside (liquidity taken, no breakout).
  retest           after the breakout, a candle trading back to within CP_RETEST_ATR x A of the broken level and
                   closing on the breakout side: the old resistance holds as support (reclaimed) / old support holds
                   as resistance (lost support).
  failed breakout  after the breakout, a close back inside by >= CP_BREAK_ATR x A (a false breakdown when the break
                   was downward).
  expired          no breakout within CP_EXPIRY_CANDLES after the last pivot, price past a triangle's apex, or the
                   boundaries squeezed to less than 0.3 A apart (no room left for a meaningful breakout).
States: PROVISIONAL (uses an unconfirmed pivot), DEVELOPING, BREAKOUT_PENDING (close within 0.3 A of a trigger),
CONFIRMED, FAILED, EXPIRED.
Tick volume (MT5) is reported as a ratio to its 20-candle median - evidence only, never treated as exchange volume.
"""

from __future__ import annotations

import numpy as np

from app.assistant.context import Context
from app.market.chart_patterns.geometry import Cfg, Formation, atr_at

DIRECTIONAL = {"BULLISH": 1, "BEARISH": -1}


def triggers(f: Formation, x: int) -> tuple[float | None, float | None]:
    """(up trigger, down trigger) at candle x. Converging boundaries are read no further than their apex, where
    they meet (beyond it the lines would cross and mean nothing)."""
    if f.neckline is not None:
        n = f.neckline.at(x)
        if f.bias == "BEARISH":
            top = max(p.y for p in f.pivots if p.kind == "H")
            return top, n
        bot = min(p.y for p in f.pivots if p.kind == "L")
        return n, bot
    apex = f.detail.get("apex_row")
    if apex is not None and x > apex:
        x = apex
    return (f.upper.at(x) if f.upper else None), (f.lower.at(x) if f.lower else None)


def _breaks(ctx: Context, k: int, level: float, d: int, cfg: Cfg) -> dict | None:
    o, h, l, c = (float(ctx.f[x].iat[k]) for x in ("open", "high", "low", "close"))
    a = atr_at(ctx, k)
    rng = max(h - l, 1e-9)
    body = abs(c - o)
    beyond = d * (c - level)
    if beyond < cfg.break_atr * a:
        return None
    if body < 0.4 * a or body < 0.5 * rng or d * (c - o) <= 0:
        return None
    if (d == 1 and c < l + 0.5 * rng) or (d == -1 and c > h - 0.5 * rng):
        return None
    out = {"index": k, "level": round(level, 3), "close": round(c, 3), "distance_atr": round(beyond / a, 2),
           "body_atr": round(body / a, 2), "displacement": body >= 1.0 * a}
    rsi = ctx.f["rsi"].iat[k] if "rsi" in ctx.f else np.nan
    if np.isfinite(rsi):
        out["rsi"] = round(float(rsi), 1)
        out["momentum_agrees"] = bool((d == 1 and rsi > 50) or (d == -1 and rsi < 50))
    if "volume" in ctx.f:
        v = ctx.f["volume"].to_numpy(float)
        med = np.median(v[max(0, k - 20):k]) if k > 0 else 0
        if med > 0 and np.isfinite(v[k]):
            out["tick_volume_ratio"] = round(float(v[k] / med), 2)
    return out


def walk(ctx: Context, f: Formation, until: int, cfg: Cfg) -> dict:
    """The formation's state at row `until`, using candles f.end + 1 .. until only."""
    C, H, L = (ctx.f[x].to_numpy(float) for x in ("close", "high", "low"))
    want = DIRECTIONAL.get(f.bias)
    bilateral = f.bias in ("BILATERAL", "NEUTRAL") or f.family in ("CHANNEL", "RANGE")
    ev: list[dict] = []
    bo = rt = fail = None
    d = 0
    apex = f.detail.get("apex_row")
    for k in range(f.end + 1, until + 1):
        a = atr_at(ctx, k)
        up, dn = triggers(f, k)
        if bo is None:
            hit = None
            for side, lvl in ((1, up), (-1, dn)):
                if lvl is None:
                    continue
                b = _breaks(ctx, k, lvl, side, cfg)
                if b:
                    hit = (side, b)
                    break
                wick = H[k] > lvl + 0.1 * a if side == 1 else L[k] < lvl - 0.1 * a
                if wick and side * (C[k] - lvl) < 0:
                    ev.append({"index": k, "name": "boundary_sweep_up" if side == 1 else "boundary_sweep_down",
                               "detail": f"wick through {lvl:.2f}, close back inside"})
            if hit:
                side, b = hit
                if not bilateral and want and side != want:
                    fail = k
                    ev.append({"index": k, "name": "invalidated", "detail": f"closed through the other side ({b['level']})"})
                    break
                bo, d = b, side
                ev.append({"index": k, "name": ("bullish_breakout" if side == 1 else "bearish_breakdown"),
                           "detail": f"close {b['close']} beyond {b['level']} by {b['distance_atr']} ATR"})
                continue
            squeezed = up is not None and dn is not None and f.neckline is None and (up - dn) <= 0.3 * a
            if k - f.end > cfg.expiry or (apex is not None and k > apex + 3) or squeezed:
                return _state(f, "EXPIRED", 0, None, None, None, ev, k, ctx, until, cfg)
        else:
            lvl = up if d == 1 else dn
            if d * (C[k] - lvl) <= -cfg.break_atr * a:
                fail = k
                ev.append({"index": k, "name": "failed_breakout" if d == 1 else "false_breakdown",
                           "detail": f"closed back inside {lvl:.2f}"})
                break
            if rt is None:
                touch = (L[k] - lvl <= cfg.retest_atr * a) if d == 1 else (lvl - H[k] <= cfg.retest_atr * a)
                if touch and d * (C[k] - lvl) > 0 and k > bo["index"]:
                    rt = {"index": k, "level": round(lvl, 3), "close": round(float(C[k]), 3)}
                    ev.append({"index": k, "name": "retest_held_reclaimed_resistance" if d == 1 else "retest_held_lost_support",
                               "detail": f"came back to {lvl:.2f} and held"})
    if fail is not None:
        return _state(f, "FAILED", d, bo, rt, fail, ev, fail, ctx, until, cfg)
    if bo is not None:
        return _state(f, "CONFIRMED", d, bo, rt, None, ev, None, ctx, until, cfg)
    if f.provisional:
        return _state(f, "PROVISIONAL", 0, None, None, None, ev, None, ctx, until, cfg)
    up, dn = triggers(f, until)
    a = atr_at(ctx, until)
    near = [s for s, lv in ((1, up), (-1, dn)) if lv is not None and abs(C[until] - lv) <= 0.3 * a
            and (bilateral or s == want)]
    return _state(f, "BREAKOUT_PENDING" if near else "DEVELOPING", near[0] if near else 0, None, None, None, ev, None,
                  ctx, until, cfg)


def _state(f, state, d, bo, rt, fail, ev, at, ctx, until, cfg) -> dict:
    up, dn = triggers(f, until)
    return {"state": state, "direction": {1: "UP", -1: "DOWN", 0: None}[d], "breakout": bo, "retest": rt,
            "failed_at": fail, "events": ev[-8:], "up_trigger": None if up is None else round(up, 3),
            "down_trigger": None if dn is None else round(dn, 3), "ended_at": at,
            "candles_since_last_pivot": until - f.end}
