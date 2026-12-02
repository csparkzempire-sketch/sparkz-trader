"""
The scalper's analysis: follow the trend, wait in consolidation, enter at support / resistance after a pullback.
One code path for the live robot (frames from the MT5 bridge) and the history test (app/research/scalp_trend.py).

  TREND (both must agree, else WAIT):
    1h   EMA20 above EMA50 and the close above EMA20 (up); mirror = down
    15m  market structure up (the last break of a swing was upward: BOS / CHoCH up, app/research/structure.py)
         and EMA20 above EMA50; mirror = down
  CONSOLIDATION -> WAIT: 15m ADX(14) below `adx_min` (20): no directional move, price ranging
  ENTRY (price action at a level), on a closed 5m candle:
    uptrend:   in the last 3 closed 5m candles price PULLED BACK to support: the 15m EMA20 zone (within 0.25 x 15m
               ATR) without closing below the last 15m swing low (structure intact); then the last 5m candle
               CONFIRMS: a bullish candle closing above the previous 5m candle's high -> BUY
    downtrend: the mirror (rally to resistance, bearish confirmation) -> SELL
  STOP LOSS beyond the pullback's extreme (+ 0.1 x 15m ATR); refused if it would be wider than `max_sl` $ and
  widened to at least `min_sl` $. TAKE PROFIT at `rr` x the stop distance.
  While a trade is open, a 15m change of structure AGAINST it (CHoCH) means the trend changed: close.

Every row used is a CLOSED candle known at decision time (`known` = candle open + its length).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from app.market.indicators import adx, atr, ema
from app.research.structure import structure

TF_MIN = {"5m": 5, "15m": 15, "1h": 60}


@dataclass
class SignalCfg:
    adx_min: float = 20.0
    min_sl: float = 1.5
    max_sl: float = 8.0
    rr: float = 2.0
    zone_atr: float = 0.25
    lookback: int = 3


def features(df: pd.DataFrame, tf: str) -> pd.DataFrame:
    """Indicators per CLOSED candle of `tf` (timestamp = candle open; `known` = when it closed)."""
    d = df[["timestamp", "open", "high", "low", "close"]].reset_index(drop=True).copy()
    d["timestamp"] = pd.to_datetime(d["timestamp"], utc=True)
    d["known"] = d["timestamp"] + pd.Timedelta(minutes=TF_MIN[tf])
    d["e20"], d["e50"] = ema(d["close"], 20), ema(d["close"], 50)
    d["atr"] = atr(d, 14)
    if tf != "5m":
        d["adx"] = adx(d, 14)[0]
        st = structure(d, 3)
        d["st_trend"], d["st_sl"], d["st_sh"], d["st_event"] = st["trend"].to_numpy(), st["sl"].to_numpy(), \
            st["sh"].to_numpy(), st["event"].to_numpy()
    return d


def trend(r15, r1h, cfg: SignalCfg | None = None) -> tuple[int, str]:
    """+1 / -1 / 0 and the reason, from the last closed 15m and 1h rows."""
    cfg = cfg or SignalCfg()
    if r15 is None or r1h is None or any(pd.isna(x) for x in (r1h["e50"], r15["e50"], r15["adx"])):
        return 0, "not enough history yet"
    up1 = r1h["e20"] > r1h["e50"] and r1h["close"] > r1h["e20"]
    dn1 = r1h["e20"] < r1h["e50"] and r1h["close"] < r1h["e20"]
    up15 = r15["st_trend"] == 1 and r15["e20"] > r15["e50"]
    dn15 = r15["st_trend"] == -1 and r15["e20"] < r15["e50"]
    h = "up" if up1 else "down" if dn1 else "mixed"
    m = "up" if up15 else "down" if dn15 else "mixed"
    if up1 and up15:
        d = 1
    elif dn1 and dn15:
        d = -1
    else:
        return 0, f"no clear trend (1h {h}, 15m {m}): waiting"
    if r15["adx"] < cfg.adx_min:
        return 0, f"trend {'up' if d == 1 else 'down'} but consolidating (15m ADX {r15['adx']:.0f} < {cfg.adx_min:g}): waiting"
    return d, f"trend {'UP' if d == 1 else 'DOWN'} (1h and 15m agree, 15m ADX {r15['adx']:.0f})"


def decide(m5: pd.DataFrame, r15, r1h, cfg: SignalCfg | None = None) -> dict:
    """m5: the last closed 5m candles (at least lookback + 1 rows). Returns side (+1 / -1 / 0), reason, stop, tp."""
    cfg = cfg or SignalCfg()
    d, why = trend(r15, r1h, cfg)
    out = {"side": 0, "trend": d, "reason": why, "stop": None, "tp": None}
    if d == 0 or len(m5) < cfg.lookback + 1:
        return out
    a = float(r15["atr"])
    last, prev, w = m5.iloc[-1], m5.iloc[-2], m5.iloc[-cfg.lookback:]
    if d == 1:
        touched = float(w["low"].min()) <= float(r15["e20"]) + cfg.zone_atr * a
        intact = pd.isna(r15["st_sl"]) or float(w["close"].min()) > float(r15["st_sl"])
        confirm = last["close"] > last["open"] and last["close"] > prev["high"]
        extreme = float(w["low"].min()) - 0.1 * a
    else:
        touched = float(w["high"].max()) >= float(r15["e20"]) - cfg.zone_atr * a
        intact = pd.isna(r15["st_sh"]) or float(w["close"].max()) < float(r15["st_sh"])
        confirm = last["close"] < last["open"] and last["close"] < prev["low"]
        extreme = float(w["high"].max()) + 0.1 * a
    word = "support" if d == 1 else "resistance"
    if not touched:
        out["reason"] = why + f"; waiting for a pullback to {word} (15m EMA20 {float(r15['e20']):.2f})"
        return out
    if not intact:
        out["reason"] = why + "; the pullback broke the last 15m swing: structure not intact, waiting"
        return out
    if not confirm:
        out["reason"] = why + f"; at {word}, waiting for a {'bullish' if d == 1 else 'bearish'} confirmation candle"
        return out
    entry = float(last["close"])
    risk = max(cfg.min_sl, (entry - extreme) * d)
    if risk > cfg.max_sl:
        out["reason"] = why + f"; stop would be {risk:.1f} $ away (limit {cfg.max_sl:g}): skipped"
        return out
    out.update(side=d, stop=round(entry - d * risk, 3), tp=round(entry + d * cfg.rr * risk, 3),
               reason=why + f"; pullback to {word} confirmed: {'BUY' if d == 1 else 'SELL'}")
    return out


def against(r15, side: int) -> bool:
    """A 15m change of structure against an open trade: the trend changed."""
    return r15 is not None and int(r15["st_trend"]) == -side
