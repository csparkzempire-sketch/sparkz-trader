"""
SPARKZ QUANT - market regime, deterministic and transparent (no fitted model decides the label).

Labels (several can hold; the primary one is the first that applies, in this order):
  HIGH_UNCERTAINTY       data quality not GOOD/USABLE, or volatility at the instrument's 97th percentile or above,
                         or the trend classification is CHANGING_REGIME with a structural break detected
  STRUCTURAL_TRANSITION  a change point: the mean return of the last 50 candles differs from the previous 200 by
                         |t| >= 3, or the 20-candle volatility is >= 2x / <= 0.5x the 100-candle volatility
  TRENDING               |normalised slope(50)| >= 1.5, efficiency(50) >= 0.3 and R2(50) >= 0.4
  MOMENTUM_DRIVEN        variance ratio(5) >= 1.15 and lag-1 autocorrelation >= +0.05 (returns continue)
  MEAN_REVERTING         variance ratio(5) <= 0.85 and lag-1 autocorrelation <= -0.05 (returns reverse)
  VOLATILITY_EXPANSION / VOLATILITY_CONTRACTION   from features.volatility_state
  RANGING                |normalised slope(50)| < 0.75 and efficiency(50) < 0.2
Each result carries the numbers behind it, the data quality, the timestamp and what would invalidate it.
These are descriptions of the present, not forecasts.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from app.quant.features import trend_state, volatility_state


def change_point(r: np.ndarray, short: int = 50, long: int = 200) -> dict:
    x = r[np.isfinite(r)]
    if len(x) < short + long:
        return {"detected": False, "why": "not enough returns"}
    a, b = x[-short:], x[-(short + long):-short]
    se = np.sqrt(a.var(ddof=1) / len(a) + b.var(ddof=1) / len(b))
    t = (a.mean() - b.mean()) / se if se > 0 else 0.0
    vr = a.std(ddof=1) / b.std(ddof=1) if b.std(ddof=1) > 0 else 1.0
    det = abs(t) >= 3 or vr >= 2 or vr <= 0.5
    return {"detected": bool(det), "mean_shift_t": round(float(t), 2), "vol_ratio_recent_vs_before": round(float(vr), 2)}


def classify(f: pd.DataFrame, i: int | None = None, quality: str = "GOOD") -> dict:
    i = len(f) - 1 if i is None else i
    row = f.iloc[i].to_dict()
    vol = volatility_state(row)
    tr = trend_state(row)
    cp = change_point(f["ret_1"].to_numpy(float)[:i + 1])
    tz, er, r2 = row.get("tz50"), row.get("er50"), row.get("r2_50")
    vr, ac = row.get("vr5_250"), row.get("ac1_250")
    labels, ev = [], []
    fin = lambda v: v is not None and np.isfinite(v)                      # noqa: E731
    if quality not in ("GOOD", "USABLE") or vol["level"] == "EXTREME_VOLATILITY" or (tr["state"] == "CHANGING_REGIME"
                                                                                     and cp["detected"]):
        labels.append("HIGH_UNCERTAINTY")
    if cp["detected"]:
        labels.append("STRUCTURAL_TRANSITION")
        ev.append(f"change point: mean-shift t {cp['mean_shift_t']}, volatility ratio {cp['vol_ratio_recent_vs_before']}")
    if fin(tz) and fin(er) and fin(r2) and abs(tz) >= 1.5 and er >= 0.3 and r2 >= 0.4:
        labels.append("TRENDING")
    if fin(vr) and fin(ac):
        ev.append(f"variance ratio(5) {vr:.2f}, lag-1 autocorrelation {ac:+.3f}")
        if vr >= 1.15 and ac >= 0.05:
            labels.append("MOMENTUM_DRIVEN")
        elif vr <= 0.85 and ac <= -0.05:
            labels.append("MEAN_REVERTING")
    if vol.get("dynamics"):
        labels.append(vol["dynamics"])
    if fin(tz) and fin(er) and abs(tz) < 0.75 and er < 0.2:
        labels.append("RANGING")
    if not labels:
        labels.append("UNDEFINED")
    primary = labels[0]
    inv = {"TRENDING": "normalised slope(50) falling below 1.5 or efficiency below 0.3",
           "RANGING": "a close that lifts |normalised slope(50)| above 0.75 or efficiency above 0.2",
           "MOMENTUM_DRIVEN": "variance ratio back below 1.15 or autocorrelation below +0.05",
           "MEAN_REVERTING": "variance ratio back above 0.85 or autocorrelation above -0.05",
           "HIGH_UNCERTAINTY": "volatility back below its 97th percentile and no change point",
           "STRUCTURAL_TRANSITION": "no mean or volatility shift between the last 50 and the previous 200 candles",
           "VOLATILITY_EXPANSION": "20/100-candle volatility ratio back below 1.3",
           "VOLATILITY_CONTRACTION": "20/100-candle volatility ratio back above 0.75",
           "UNDEFINED": "any of the above conditions"}
    simple = ("VOLATILE" if primary in ("VOLATILITY_EXPANSION",) or vol["level"] in ("HIGH_VOLATILITY", "EXTREME_VOLATILITY")
              else "TRENDING" if "TRENDING" in labels or "MOMENTUM_DRIVEN" in labels else
              "RANGING" if "RANGING" in labels or "MEAN_REVERTING" in labels else "UNCERTAIN")
    return {"regime": primary, "labels": labels, "display": simple, "trend": tr, "volatility": vol, "change_point": cp,
            "evidence": tr["evidence"] + ev + [vol.get("why", "")], "data_quality": quality,
            "timestamp": str(row.get("timestamp")), "invalidated_by": inv.get(primary)}
