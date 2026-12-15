"""
SPARKZ QUANT - swings from numbers, without look-ahead.

  swing high at i   high[i] > every high of the `left` candles before AND >= every high of the `right` candles after;
                    it is CONFIRMED only at row i + right (when those right-hand candles have closed). Swing low mirrored.
  alternation       two confirmed highs in a row keep the higher one (the replacement happens when the later one is
                    confirmed, never earlier); lows mirrored.
  labels            HH / LH: a high above / below the previous confirmed high; HL / LL for lows.
  magnitude         from the previous swing of the other kind: absolute, percent, ATR-normalised (ATR at the swing)
  duration          candles from the previous swing; strength = magnitude in ATR / sqrt(duration)
  major / minor     major when the magnitude is >= `major_atr` (2.0) ATR, else minor
  structure         +1 when the last high is HH and the last low is HL, -1 for LH + LL, 0 otherwise
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def pivots_lr(high: np.ndarray, low: np.ndarray, left: int, right: int) -> tuple[np.ndarray, np.ndarray]:
    m = len(high)
    ph, pl = np.zeros(m, bool), np.zeros(m, bool)
    for i in range(left, m - right):
        hv, lv = high[i], low[i]
        if hv > high[i - left:i].max() and hv >= high[i + 1:i + right + 1].max():
            ph[i] = True
        if lv < low[i - left:i].min() and lv <= low[i + 1:i + right + 1].min():
            pl[i] = True
    return ph, pl


def swings(f: pd.DataFrame, left: int = 3, right: int = 3, major_atr: float = 2.0, until: int | None = None) -> list[dict]:
    """Confirmed, alternating swings known at row `until` (default: the last row), oldest first."""
    h, l, c = (f[k].to_numpy(float) for k in ("high", "low", "close"))
    a = f["atr14"].to_numpy(float) if "atr14" in f else np.full(len(f), np.nan)
    end = len(f) - 1 if until is None else until
    ph, pl = pivots_lr(h[:end + 1], l[:end + 1], left, right)
    ev = sorted([(i, "H") for i in np.flatnonzero(ph)] + [(i, "L") for i in np.flatnonzero(pl)])
    out: list[dict] = []
    for i, k in ev:
        if i + right > end:
            continue
        price = h[i] if k == "H" else l[i]
        if out and out[-1]["kind"] == k:
            if (k == "H" and price > out[-1]["price"]) or (k == "L" and price < out[-1]["price"]):
                out.pop()
            else:
                continue
        out.append({"kind": k, "index": int(i), "price": float(price), "confirmed_at": int(i + right)})
    last = {"H": None, "L": None}
    for j, s in enumerate(out):
        prev_same = last[s["kind"]]
        if prev_same is not None:
            up = s["price"] > prev_same["price"]
            s["label"] = ("HH" if up else "LH") if s["kind"] == "H" else ("HL" if up else "LL")
        else:
            s["label"] = None
        last[s["kind"]] = s
        if j:
            p = out[j - 1]
            mag = float(abs(s["price"] - p["price"]))
            atr = float(a[s["index"]]) if np.isfinite(a[s["index"]]) and a[s["index"]] > 0 else np.nan
            dur = s["index"] - p["index"]
            s.update(magnitude=round(mag, 5), magnitude_pct=round(100 * mag / p["price"], 3),
                     magnitude_atr=None if not np.isfinite(atr) else round(mag / atr, 2), duration=int(dur),
                     strength=None if not np.isfinite(atr) or dur <= 0 else round(mag / atr / np.sqrt(dur), 3),
                     major=bool(np.isfinite(atr) and mag / atr >= major_atr),
                     direction="UP" if s["price"] > p["price"] else "DOWN")
    return out


def structure_of(sw: list[dict]) -> int:
    hs = [s for s in sw if s["kind"] == "H" and s.get("label")]
    ls = [s for s in sw if s["kind"] == "L" and s.get("label")]
    if not hs or not ls:
        return 0
    if hs[-1]["label"] == "HH" and ls[-1]["label"] == "HL":
        return 1
    if hs[-1]["label"] == "LH" and ls[-1]["label"] == "LL":
        return -1
    return 0


def swing_columns(f: pd.DataFrame, left: int, right: int) -> dict[str, np.ndarray]:
    """Per-row causal swing features: structure (+1/0/-1) and distance to the last confirmed swing high / low in ATR."""
    m = len(f)
    h, l, c = (f[k].to_numpy(float) for k in ("high", "low", "close"))
    a = f["atr14"].to_numpy(float)
    ph, pl = pivots_lr(h, l, left, right)
    struct, dsh, dsl = np.zeros(m), np.full(m, np.nan), np.full(m, np.nan)
    last_h = last_l = None
    prev_h = prev_l = None
    for t in range(m):
        i = t - right
        if i >= 0:
            if ph[i]:
                prev_h, last_h = last_h, h[i]
            if pl[i]:
                prev_l, last_l = last_l, l[i]
        if last_h is not None and prev_h is not None and last_l is not None and prev_l is not None:
            struct[t] = 1 if (last_h > prev_h and last_l > prev_l) else -1 if (last_h < prev_h and last_l < prev_l) else 0
        if np.isfinite(a[t]) and a[t] > 0:
            if last_h is not None:
                dsh[t] = (c[t] - last_h) / a[t]
            if last_l is not None:
                dsl[t] = (c[t] - last_l) / a[t]
    return {"swing_struct": struct, "dist_sh_atr": dsh, "dist_sl_atr": dsl}
