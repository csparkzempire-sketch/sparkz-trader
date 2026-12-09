"""
Market regime for the hybrid selector, from the existing indicators of app/assistant/context.py (EMA20/50/200,
ADX, ATR and its 100-candle mean, the swing-structure trend) on CLOSED candles, plus the news risk monitor's mode.

Labels, in priority order:
  UNCERTAIN       the data cannot be trusted (too few candles, gaps in time, missing or non-positive prices,
                  indicators not ready) - also the fallback when nothing below fits
  NEWS_RISK       the news risk monitor says RESTRICTED for this market
  HIGH_VOLATILITY ATR at least 1.8 x its own 100-candle mean
  STRONG_BULLISH  EMA20 > EMA50 > EMA200, close above EMA50, ADX >= 25 and the swing structure up
  STRONG_BEARISH  the mirror image
  WEAK_BULLISH    EMA20 > EMA50 and close above EMA50, with ADX >= 20 or the structure up, the structure not down
  WEAK_BEARISH    the mirror image
  RANGING         ADX below 20
The thresholds are the ones the assistant already uses (ADX 20 trend / range, the news page's 1.8 x ATR "HIGH"); they
were not fitted to the trade results.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from app.assistant.context import TF_MINUTES, Context

REGIMES = ["STRONG_BULLISH", "WEAK_BULLISH", "STRONG_BEARISH", "WEAK_BEARISH", "RANGING", "HIGH_VOLATILITY",
           "NEWS_RISK", "UNCERTAIN"]
DIRECTION = {"STRONG_BULLISH": 1, "WEAK_BULLISH": 1, "STRONG_BEARISH": -1, "WEAK_BEARISH": -1}
MIN_ROWS = 220
HIGH_VOL = 1.8


def data_problem(df: pd.DataFrame | None, tf: str, now: pd.Timestamp | None = None) -> str | None:
    """Why these candles cannot be trusted for a decision, or None."""
    if df is None or len(df) == 0:
        return "no candles"
    if len(df) < MIN_ROWS:
        return f"only {len(df)} closed {tf} candles (need {MIN_ROWS} for EMA200 and the history checks)"
    px = df[["open", "high", "low", "close"]].to_numpy(float)
    if not np.isfinite(px[-MIN_ROWS:]).all() or (px[-MIN_ROWS:] <= 0).any():
        return "missing or non-positive prices in the recent candles"
    if (df["high"].to_numpy(float)[-MIN_ROWS:] < df["low"].to_numpy(float)[-MIN_ROWS:]).any():
        return "a candle with its high below its low"
    ts = pd.to_datetime(df["timestamp"], utc=True)
    if not ts.is_monotonic_increasing or ts.duplicated().any():
        return "candle times out of order or duplicated"
    if now is not None:
        step = pd.Timedelta(minutes=TF_MINUTES.get(tf, 60))
        allowed = step * (4 if tf == "1d" else 3) + pd.Timedelta(days=3 if tf in ("4h", "1d") else 0)   # weekends
        if now - ts.iloc[-1] > allowed + step:
            return f"the last closed {tf} candle is from {ts.iloc[-1]:%Y-%m-%d %H:%M} UTC: the data is stale"
    return None


def classify(ctx: Context, i: int, news_mode: str = "NORMAL", problem: str | None = None) -> dict:
    """The regime at row i (closed candle) with the evidence behind it."""
    if problem:
        return {"regime": "UNCERTAIN", "direction": 0, "evidence": [f"data problem: {problem}"], "data_ok": False}
    r = ctx.f.iloc[i]
    vals = [r.ema_fast, r.ema_slow, r.ema_trend, r.adx, r.atr, r.close]
    if not all(np.isfinite(v) for v in vals):
        return {"regime": "UNCERTAIN", "direction": 0, "evidence": ["indicators not ready"], "data_ok": False}
    trend = int(ctx.st["trend"].iat[i])
    atr_ratio = float(r.atr / r.atr_mean100) if np.isfinite(r.atr_mean100) and r.atr_mean100 > 0 else float("nan")
    ev = [f"EMA20 {'>' if r.ema_fast > r.ema_slow else '<'} EMA50 {'>' if r.ema_slow > r.ema_trend else '<'} EMA200",
          f"close {'above' if r.close > r.ema_slow else 'below'} EMA50", f"ADX {r.adx:.0f}",
          "swing structure " + {1: "up", -1: "down", 0: "undecided"}[trend],
          f"ATR {atr_ratio:.2f} x its 100-candle mean" if np.isfinite(atr_ratio) else "ATR mean not ready"]
    out = {"direction": 0, "evidence": ev, "data_ok": True, "adx": round(float(r.adx), 1),
           "atr_ratio": None if not np.isfinite(atr_ratio) else round(atr_ratio, 2), "structure": trend}
    if news_mode == "RESTRICTED":
        return {**out, "regime": "NEWS_RISK"}
    if np.isfinite(atr_ratio) and atr_ratio >= HIGH_VOL:
        return {**out, "regime": "HIGH_VOLATILITY"}
    up_stack = r.ema_fast > r.ema_slow > r.ema_trend
    dn_stack = r.ema_fast < r.ema_slow < r.ema_trend
    if up_stack and r.close > r.ema_slow and r.adx >= 25 and trend == 1:
        return {**out, "regime": "STRONG_BULLISH", "direction": 1}
    if dn_stack and r.close < r.ema_slow and r.adx >= 25 and trend == -1:
        return {**out, "regime": "STRONG_BEARISH", "direction": -1}
    if r.ema_fast > r.ema_slow and r.close > r.ema_slow and (r.adx >= 20 or trend == 1) and trend != -1:
        return {**out, "regime": "WEAK_BULLISH", "direction": 1}
    if r.ema_fast < r.ema_slow and r.close < r.ema_slow and (r.adx >= 20 or trend == -1) and trend != 1:
        return {**out, "regime": "WEAK_BEARISH", "direction": -1}
    if r.adx < 20:
        return {**out, "regime": "RANGING"}
    return {**out, "regime": "UNCERTAIN"}
