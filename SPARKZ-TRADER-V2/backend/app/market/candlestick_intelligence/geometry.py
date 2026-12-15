"""
Per-candle geometry, vectorised over a whole series (numpy arrays aligned with the candles).

  body        |close - open|                      range       high - low (never 0: floored at 1e-9)
  upper       high - max(open, close)             lower       min(open, close) - low
  body_ratio  body / range                        uw_body     upper / body (inf for a zero body)
  lw_body     lower / body                        bull / bear close above / below open
  atr         ATR14 of the candles BEFORE this one (shifted: a candle never measures itself)
  rel_range   range / atr                         strength    body / atr (signed: + bull, - bear)
  run_bull / run_bear  consecutive bullish / bearish closes ending at this candle
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass
class Geo:
    o: np.ndarray
    h: np.ndarray
    l: np.ndarray
    c: np.ndarray
    body: np.ndarray
    rng: np.ndarray
    upper: np.ndarray
    lower: np.ndarray
    body_ratio: np.ndarray
    uw_body: np.ndarray
    lw_body: np.ndarray
    bull: np.ndarray
    bear: np.ndarray
    atr: np.ndarray
    rel_range: np.ndarray
    strength: np.ndarray
    run_bull: np.ndarray
    run_bear: np.ndarray

    def __len__(self) -> int:
        return len(self.c)

    def row(self, i: int) -> dict:
        return {"open": float(self.o[i]), "high": float(self.h[i]), "low": float(self.l[i]), "close": float(self.c[i]),
                "body": round(float(self.body[i]), 4), "range": round(float(self.rng[i]), 4),
                "upper_wick": round(float(self.upper[i]), 4), "lower_wick": round(float(self.lower[i]), 4),
                "body_to_range": round(float(self.body_ratio[i]), 3),
                "upper_wick_to_body": None if not np.isfinite(self.uw_body[i]) else round(float(self.uw_body[i]), 2),
                "lower_wick_to_body": None if not np.isfinite(self.lw_body[i]) else round(float(self.lw_body[i]), 2),
                "close": "BULLISH" if self.bull[i] else "BEARISH" if self.bear[i] else "FLAT",
                "relative_size": None if not np.isfinite(self.rel_range[i]) else round(float(self.rel_range[i]), 2),
                "atr_strength": None if not np.isfinite(self.strength[i]) else round(float(self.strength[i]), 2),
                "bullish_run": int(self.run_bull[i]), "bearish_run": int(self.run_bear[i])}


def _runs(flag: np.ndarray) -> np.ndarray:
    out = np.zeros(len(flag), int)
    n = 0
    for i, f in enumerate(flag):
        n = n + 1 if f else 0
        out[i] = n
    return out


def geometry(df: pd.DataFrame, atr_n: int = 14) -> Geo:
    o, h, l, c = (df[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    body = np.abs(c - o)
    rng = np.maximum(h - l, 1e-9)
    upper = h - np.maximum(o, c)
    lower = np.minimum(o, c) - l
    with np.errstate(divide="ignore", invalid="ignore"):
        uw = np.where(body > 0, upper / body, np.inf)
        lw = np.where(body > 0, lower / body, np.inf)
    prev_c = np.r_[np.nan, c[:-1]]
    tr = np.nanmax(np.vstack([h - l, np.abs(h - prev_c), np.abs(l - prev_c)]), axis=0)
    atr = pd.Series(tr).rolling(atr_n, min_periods=atr_n).mean().shift(1).to_numpy()
    with np.errstate(divide="ignore", invalid="ignore"):
        rel = rng / atr
        strength = (c - o) / atr
    bull, bear = c > o, c < o
    return Geo(o, h, l, c, body, rng, upper, lower, body / rng, uw, lw, bull, bear, atr, rel, strength,
               _runs(bull), _runs(bear))
