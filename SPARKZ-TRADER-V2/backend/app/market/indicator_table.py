"""
The indicators behind a decision, as numbers and in plain words: EMA 20 / 50 / 200, RSI 14, MACD (12, 26, 9),
ATR 14, Bollinger Bands (20, 2), and support / resistance (the last confirmed swing low / high,
app/research/structure.py). Computed on CLOSED candles only. Shown with every decision of the gold robot (phone
app, dashboard); the decision itself is the tested assistant's, these numbers explain the market around it.
"""

from __future__ import annotations

import math

import pandas as pd

from app.market.indicators import atr, ema, rsi
from app.research.structure import structure


def _f(v) -> float | None:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(v) else v


def table(df: pd.DataFrame) -> dict | None:
    if df is None or len(df) < 60:
        return None
    d = df[["timestamp", "open", "high", "low", "close"]].reset_index(drop=True)
    c = d["close"].astype(float)
    e20, e50, e200 = ema(c, 20), ema(c, 50), ema(c, 200)
    macd = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean()
    sig = macd.ewm(span=9, adjust=False).mean()
    mid, sd = c.rolling(20).mean(), c.rolling(20).std()
    st = structure(d, 3)
    out = {"time": str(d["timestamp"].iloc[-1]), "price": _f(c.iloc[-1]), "ema20": _f(e20.iloc[-1]),
           "ema50": _f(e50.iloc[-1]), "ema200": _f(e200.iloc[-1]), "rsi": _f(rsi(c, 14).iloc[-1]),
           "macd": _f(macd.iloc[-1]), "macd_signal": _f(sig.iloc[-1]), "macd_hist": _f(macd.iloc[-1] - sig.iloc[-1]),
           "atr": _f(atr(d, 14).iloc[-1]), "bb_upper": _f(mid.iloc[-1] + 2 * sd.iloc[-1]), "bb_mid": _f(mid.iloc[-1]),
           "bb_lower": _f(mid.iloc[-1] - 2 * sd.iloc[-1]), "support": _f(st["sl"].iloc[-1]),
           "resistance": _f(st["sh"].iloc[-1]), "structure": {1: "up", -1: "down"}.get(int(st["trend"].iloc[-1]), "undecided")}
    out["read"] = reading(out)
    return out


def reading(t: dict) -> list[str]:
    p, r = t["price"], []
    if t["ema200"] is not None:
        r.append(f"Price {'above' if p > t['ema200'] else 'below'} the EMA200: long-term {'up' if p > t['ema200'] else 'down'}trend")
    if t["ema20"] is not None and t["ema50"] is not None:
        r.append(f"EMA20 {'above' if t['ema20'] > t['ema50'] else 'below'} EMA50: short-term trend "
                 f"{'up' if t['ema20'] > t['ema50'] else 'down'}")
    if t["rsi"] is not None:
        x = t["rsi"]
        r.append(f"RSI {x:.0f}: " + ("overbought" if x >= 70 else "oversold" if x <= 30 else
                                     "bullish momentum" if x >= 55 else "bearish momentum" if x <= 45 else "neutral"))
    if t["macd"] is not None and t["macd_signal"] is not None:
        r.append(f"MACD {'above' if t['macd'] > t['macd_signal'] else 'below'} its signal line: momentum "
                 f"{'rising' if t['macd'] > t['macd_signal'] else 'falling'}")
    if t["bb_upper"] is not None:
        pos = "above the upper band (stretched)" if p > t["bb_upper"] else "below the lower band (stretched)" \
            if p < t["bb_lower"] else "inside the Bollinger Bands"
        r.append(f"Price {pos}")
    if t["support"] is not None or t["resistance"] is not None:
        r.append(f"Structure {t['structure']}: support {t['support']:.2f}" if t["support"] is not None else
                 f"Structure {t['structure']}")
        if t["resistance"] is not None:
            r[-1] += f", resistance {t['resistance']:.2f}"
    return r
