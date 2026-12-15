"""
SPARKZ QUANT - input data quality. Every calculation runs on candles that pass these checks; a failed check is a
NO_TRADE (data problem), never a silently "repaired" series.

Checks on the analysis window (default the last 500 candles):
  order          timestamps strictly increasing (unsorted input is reported, not re-sorted silently)
  duplicates     the same timestamp twice
  OHLC           high >= max(open, close), low <= min(open, close), high >= low, all prices > 0
  finite         no NaN / inf in open, high, low, close
  missing        gaps longer than one candle that are NOT a market closure: weekends (Friday 20:00 UTC -
                 Monday 00:00 UTC) and the daily break (gaps starting 20:00-23:59 UTC, up to 3 hours) are closures
                 for non-24/7 instruments; crypto trades 24/7 so every gap counts. Fatal above 2 % of the window.
  stale          the last closed candle ended more than 2 candles + 60 s before `now`
  symbol         the feed's broker symbol must equal the requested symbol exactly (XAUUSD is not XAUUSDm)
  spec           a broker specification, when given, must have positive contract size, tick size, tick value,
                 minimum lot and lot step
"""

from __future__ import annotations

import numpy as np
import pandas as pd

TF_MIN = {"1m": 1, "5m": 5, "15m": 15, "30m": 30, "1h": 60, "4h": 240, "1d": 1440}
CRYPTO = ("BTC", "ETH", "LTC", "XRP", "SOL")


def is_24_7(symbol: str) -> bool:
    return any(symbol.upper().startswith(c) for c in CRYPTO)


def _closure(t0: pd.Timestamp, t1: pd.Timestamp) -> bool:
    """A gap from t0 (last candle's open) to t1 explained by a market closure (weekend or the daily break)."""
    g = t1 - t0
    if t0.weekday() >= 4 and t1.weekday() in (6, 0) and g <= pd.Timedelta(days=3, hours=12):
        return True                                            # Friday evening -> Sunday / Monday
    if t0.weekday() in (5, 6) and g <= pd.Timedelta(days=2):
        return True
    return 20 <= t0.hour <= 23 and g <= pd.Timedelta(hours=3, minutes=10)


def validate(df: pd.DataFrame | None, tf: str, *, now=None, symbol: str | None = None, feed_symbol: str | None = None,
             spec: dict | None = None, window: int = 500, max_missing_share: float = 0.02, min_rows: int = 120) -> dict:
    out = {"ok": False, "timeframe": tf, "problems": [], "warnings": [], "rows": 0}
    p = out["problems"]
    if symbol and feed_symbol and symbol.upper() != feed_symbol.upper():
        p.append(f"symbol mismatch: requested {symbol}, the feed is {feed_symbol}")
    if spec is not None:
        for k in ("contract_size", "tick_size", "tick_value", "volume_min", "volume_step"):
            v = spec.get(k)
            if v is None:
                out["warnings"].append(f"broker spec has no {k}")
            elif not (isinstance(v, (int, float)) and np.isfinite(v) and v > 0):
                p.append(f"broker spec {k} = {v!r} is not a positive number")
    if df is None or not len(df):
        p.append("no candles")
        return out
    need = {"timestamp", "open", "high", "low", "close"}
    if not need <= set(df.columns):
        p.append(f"missing columns: {sorted(need - set(df.columns))}")
        return out
    d = df.tail(window)
    out["rows"] = len(df)
    ts = pd.to_datetime(d["timestamp"], utc=True)
    o, h, l, c = (d[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    nonfin = int((~np.isfinite(np.c_[o, h, l, c])).any(axis=1).sum())
    dt = ts.diff().iloc[1:]
    unsorted = int((dt <= pd.Timedelta(0)).sum() - ts.duplicated().sum())
    dups = int(ts.duplicated().sum())
    with np.errstate(invalid="ignore"):
        bad = int(((h < np.maximum(o, c)) | (l > np.minimum(o, c)) | (h < l) | (np.c_[o, h, l, c] <= 0).any(axis=1)).sum())
    step = pd.Timedelta(minutes=TF_MIN[tf])
    missing = 0
    gaps = []
    crypto = is_24_7(symbol or "")
    tsl = list(ts)
    for a, b in zip(tsl[:-1], tsl[1:]):
        g = b - a
        if g > step * 1.5:
            if not crypto and _closure(a, b):
                continue
            k = int(round(g / step)) - 1
            missing += k
            gaps.append((str(a), str(b), k))
    out.update(duplicates=dups, unsorted=max(0, unsorted), invalid_ohlc=bad, non_finite=nonfin, missing_candles=missing,
               gaps=gaps[-5:], first=str(tsl[0]), last=str(tsl[-1]))
    if len(df) < min_rows:
        p.append(f"only {len(df)} candles (need {min_rows})")
    if dups:
        p.append(f"{dups} duplicate timestamp(s)")
    if out["unsorted"]:
        p.append(f"{out['unsorted']} timestamp(s) out of order")
    if bad:
        p.append(f"{bad} candle(s) with impossible OHLC")
    if nonfin:
        p.append(f"{nonfin} candle(s) with non-finite prices")
    share = missing / max(1, len(d) + missing)
    out["missing_share"] = round(share, 4)
    if share > max_missing_share:
        p.append(f"{missing} missing candles ({share:.1%} of the window, limit {max_missing_share:.0%})")
    elif missing:
        out["warnings"].append(f"{missing} missing candle(s) ({share:.2%})")
    if now is not None:
        end = tsl[-1] + step
        age = (pd.Timestamp(now) - end).total_seconds()
        out["age_seconds"] = round(age)
        if age > 2 * step.total_seconds() + 60:
            p.append(f"stale: the last closed candle ended {age / 60:.0f} min ago")
        if age < -step.total_seconds():
            p.append("the last candle is in the future (clock or timestamp problem)")
    out["ok"] = not p
    out["quality"] = "GOOD" if out["ok"] and not out["warnings"] else "USABLE" if out["ok"] else "REJECTED"
    return out


def exact_spec(symbol: str) -> dict | None:
    """The broker specification for EXACTLY this symbol (no XAUUSD -> XAUUSDm guessing)."""
    from app.costs.swaps import SPECS
    return SPECS.all().get(symbol.upper())
