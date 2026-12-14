"""
Where a candle sits: trend, regime, support / resistance, location, volatility, momentum, and the direction of
the higher timeframes - all from candles closed at that time (no look-ahead).

  trend       UP when EMA20 > EMA50 and the close is above EMA50 (DOWN mirrored); otherwise the structure trend
              (last BOS / CHoCH direction); else SIDEWAYS
  regime      app/hybrid/regime.classify (STRONG/WEAK BULLISH/BEARISH, RANGING, HIGH_VOLATILITY, UNCERTAIN)
  levels      confirmed swing lows / highs of the last 150 candles plus the previous 20-candle low / high;
              support = the nearest level at or below the close, resistance = the nearest at or above
  location    AT_SUPPORT / AT_RESISTANCE when the candle's low / high is within 0.5 ATR of that level, else MID_RANGE
  volatility  ATR / its 100-candle average: LOW < 0.8 <= NORMAL < 1.5 <= HIGH
  momentum    RSI14 > 55 UP, < 45 DOWN, else NEUTRAL
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from app.assistant.context import Context, build
from app.hybrid.regime import classify


def trend_at(ctx: Context, i: int) -> str:
    r = ctx.f.iloc[i]
    ef, es, c = r.get("ema_fast"), r.get("ema_slow"), r["close"]
    if np.isfinite(ef) and np.isfinite(es):
        if ef > es and c > es:
            return "UP"
        if ef < es and c < es:
            return "DOWN"
    t = int(ctx.st["trend"].iat[i])
    return "UP" if t == 1 else "DOWN" if t == -1 else "SIDEWAYS"


def levels_at(ctx: Context, i: int) -> tuple[list[float], list[float]]:
    """(supports below or at the close, nearest first; resistances above or at the close, nearest first)."""
    c = float(ctx.f["close"].iat[i])
    lows = [p for _, p in ctx.swing_lows(i, 150)]
    highs = [p for _, p in ctx.swing_highs(i, 150)]
    lo20, hi20 = ctx.f["lo20"].iat[i], ctx.f["hi20"].iat[i]
    if np.isfinite(lo20):
        lows.append(float(lo20))
    if np.isfinite(hi20):
        highs.append(float(hi20))
    sup = sorted({round(x, 3) for x in lows + highs if x <= c}, reverse=True)
    res = sorted({round(x, 3) for x in highs + lows if x >= c})
    return sup, res


def context_at(ctx: Context, g, i: int, news_mode: str = "NORMAL") -> dict:
    r = ctx.f.iloc[i]
    a = float(g.atr[i]) if np.isfinite(g.atr[i]) else float(r.get("atr", np.nan))
    sup, res = levels_at(ctx, i)
    s1, r1 = (sup[0] if sup else None), (res[0] if res else None)
    loc = "MID_RANGE"
    if s1 is not None and np.isfinite(a) and g.l[i] <= s1 + 0.5 * a:
        loc = "AT_SUPPORT"
    if r1 is not None and np.isfinite(a) and g.h[i] >= r1 - 0.5 * a:
        loc = "AT_RESISTANCE" if loc == "MID_RANGE" else "AT_SUPPORT_AND_RESISTANCE"
    mean = r.get("atr_mean100")
    vr = float(r["atr"] / mean) if mean and np.isfinite(mean) and mean > 0 else None
    vol = None if vr is None else ("LOW" if vr < 0.8 else "NORMAL" if vr < 1.5 else "HIGH")
    rsi = float(r["rsi"]) if "rsi" in r and np.isfinite(r["rsi"]) else None
    try:
        reg = classify(ctx, i, news_mode)
    except Exception:
        reg = {"regime": "UNCERTAIN", "evidence": ["regime not computable"]}
    return {"trend": trend_at(ctx, i), "regime": reg.get("regime"), "regime_evidence": reg.get("evidence", [])[:3],
            "support": s1, "resistance": r1, "supports": sup[:4], "resistances": res[:4], "location": loc,
            "atr": round(a, 4) if np.isfinite(a) else None, "volatility": vol,
            "volatility_ratio": None if vr is None else round(vr, 2),
            "momentum": None if rsi is None else ("UP" if rsi > 55 else "DOWN" if rsi < 45 else "NEUTRAL"),
            "rsi": None if rsi is None else round(rsi, 1), "structure_trend": int(ctx.st["trend"].iat[i]),
            "structure_event": (str(ctx.st["event"].iat[i]) if ctx.st["event"].iat[i] else None) if "event" in ctx.st else None}


def closed_frame(df: pd.DataFrame | None, minutes: int, now) -> pd.DataFrame | None:
    """Only the candles that had closed by `now`."""
    if df is None or not len(df):
        return None
    ts = pd.to_datetime(df["timestamp"], utc=True)
    out = df[(ts + pd.Timedelta(minutes=minutes)) <= pd.Timestamp(now)].reset_index(drop=True)
    return out if len(out) else None


def direction_of(df: pd.DataFrame | None, tf: str) -> dict:
    """A timeframe's direction from its closed candles (its last candle)."""
    if df is None or len(df) < 60:
        return {"direction": "UNKNOWN", "why": "fewer than 60 closed candles"}
    ctx = build(df.reset_index(drop=True), tf)
    i = len(ctx.f) - 1
    t = trend_at(ctx, i)
    return {"direction": t, "close": float(ctx.f["close"].iat[i]), "candle": str(ctx.f["timestamp"].iat[i]),
            "structure_trend": int(ctx.st["trend"].iat[i])}
