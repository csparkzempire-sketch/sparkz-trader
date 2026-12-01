"""
Other short scalping ideas on gold, tested before any is built (rules fixed BEFORE the results were seen).

  python -m app.research.scalp_ideas [--spread 0.24] [--slippage 0.05]

Data: Dukascopy XAUUSD 1-minute candles (data/candles). Signals on 5-minute candles at their close; the trade
opens at the next 1-minute open; stop loss and take profit in multiples of the 5-minute ATR(14); every trade
closes after 30 minutes at most. One trade at a time, fixed 0.01 lot (no lot changes: this measures the idea).
Inside a 1-minute candle the stop is taken before the target (cautious). Costs: half the spread plus slippage on
each fill.

Ideas (each with SL 1 x ATR / TP 1.5 x ATR, and SL 1 x ATR / TP 2 x ATR):
  pullback_rsi    1h/4h trend (lot_escalation.trend) + 5m RSI(14) below 30 in an uptrend (above 70 down): buy
                  the dip in the trend
  breakout_20     trend + 5m close beyond the previous 20 candles' high (low)
  orb_london_ny   the first 15 minutes after 07:00 and 13:30 UTC set a range; the first 5m close outside it
                  in the next hour trades the break
  asia_breakout   the 00:00-06:00 UTC range; the first 5m close outside it between 06:00 and 10:00
  bb_fade_range   NO trend: 5m close outside the Bollinger band (20, 2) is faded (SL 1 x ATR, TP 1 / 1.5 x ATR)

Pass rule (fixed in advance): average R per trade > 0 with t >= 2 over the whole period AND a positive average
in both halves (Jan-May, Jun-Sep). Writes reports/studies/scalp_ideas.json. Simulation only.
"""

from __future__ import annotations

import argparse
import json
import math

import numpy as np
import pandas as pd

from app.config import REPORTS_DIR
from app.market.history import load_history
from app.research.lot_escalation import trend


def five_min(m1: pd.DataFrame) -> pd.DataFrame:
    s = m1.set_index("timestamp")
    b = s.resample("5min", label="left", closed="left").agg({"open": "first", "high": "max", "low": "min",
                                                               "close": "last"}).dropna()
    tr = pd.concat([b.high - b.low, (b.high - b.close.shift()).abs(), (b.low - b.close.shift()).abs()], axis=1).max(axis=1)
    b["atr"] = tr.ewm(alpha=1 / 14, adjust=False).mean()
    d = b.close.diff()
    up, dn = d.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean(), (-d.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    b["rsi"] = 100 - 100 / (1 + up / dn.replace(0, np.nan))
    b["hi20"], b["lo20"] = b.high.shift(1).rolling(20).max(), b.low.shift(1).rolling(20).min()
    mid, sd = b.close.rolling(20).mean(), b.close.rolling(20).std()
    b["bb_up"], b["bb_dn"] = mid + 2 * sd, mid - 2 * sd
    b["t_close"] = b.index + pd.Timedelta(minutes=5)              # when the candle is known
    return b


def range_breaks(b: pd.DataFrame, start: str, end: str, until: str) -> pd.Series:
    """+1/-1 on the first 5m close outside the [start, end) range before `until` (UTC), per day."""
    out = pd.Series(0, index=b.index)
    for day, g in b.groupby(b.index.date):
        r = g.between_time(start, end, inclusive="left")
        if len(r) == 0:
            continue
        hi, lo = r.high.max(), r.low.min()
        w = g.between_time(end, until, inclusive="left")
        for ts, row in w.iterrows():
            if row.close > hi:
                out[ts] = 1
                break
            if row.close < lo:
                out[ts] = -1
                break
    return out


def signals(b: pd.DataFrame, tr5: np.ndarray) -> dict[str, pd.Series]:
    trend5 = pd.Series(tr5, index=b.index)
    s = {}
    s["pullback_rsi"] = pd.Series(np.where((trend5 > 0) & (b.rsi < 30), 1, np.where((trend5 < 0) & (b.rsi > 70), -1, 0)), b.index)
    s["breakout_20"] = pd.Series(np.where((trend5 > 0) & (b.close > b.hi20), 1, np.where((trend5 < 0) & (b.close < b.lo20), -1, 0)), b.index)
    s["orb_london_ny"] = range_breaks(b, "07:00", "07:15", "08:15") + range_breaks(b, "13:30", "13:45", "14:45")
    s["asia_breakout"] = range_breaks(b, "00:00", "06:00", "10:00")
    s["bb_fade_range"] = pd.Series(np.where((trend5 == 0) & (b.close < b.bb_dn), 1, np.where((trend5 == 0) & (b.close > b.bb_up), -1, 0)), b.index)
    return s


def simulate(sig: pd.Series, b, t1, o, h, lo, c, sl_k, tp_k, spread, slip, max_min=30) -> list[dict]:
    trades, busy_until = [], None
    idx = pd.DatetimeIndex(t1)
    for ts in sig.index[sig.values != 0]:
        d = int(sig[ts])
        known = b.at[ts, "t_close"]
        if busy_until is not None and known < busy_until:
            continue
        i = int(idx.searchsorted(known))
        if i >= len(o) or (idx[i] - known) > pd.Timedelta(minutes=5):
            continue
        atr = b.at[ts, "atr"]
        if not atr or math.isnan(atr):
            continue
        cost = spread / 2 + slip
        entry = o[i] + d * cost
        stop, tgt = o[i] - d * sl_k * atr, o[i] + d * tp_k * atr
        end_t, exit_px, why, j = idx[i] + pd.Timedelta(minutes=max_min), None, "time", i
        while j < len(o) and idx[j] < end_t:
            adverse, favour = (lo[j], h[j]) if d == 1 else (h[j], lo[j])
            if (adverse - stop) * d <= 0:
                exit_px, why = stop, "stop"
                break
            if (favour - tgt) * d >= 0:
                exit_px, why = tgt, "target"
                break
            j += 1
        if exit_px is None:
            j = min(j, len(o)) - 1
            exit_px = c[j]
        pnl = d * ((exit_px - d * cost) - entry)              # dollars per ounce = USD at 0.01 lot
        trades.append({"t": idx[i], "d": d, "r": pnl / (sl_k * atr), "usd": pnl, "why": why})
        busy_until = idx[min(j, len(idx) - 1)] + pd.Timedelta(minutes=1)
    return trades


def summary(tr: list[dict]) -> dict:
    if not tr:
        return {"trades": 0}
    r = np.array([x["r"] for x in tr])
    usd = np.array([x["usd"] for x in tr])
    half = pd.Timestamp("2025-06-01", tz="UTC")
    a = np.array([x["r"] for x in tr if x["t"] < half])
    b = np.array([x["r"] for x in tr if x["t"] >= half])
    se = r.std(ddof=1) / math.sqrt(len(r)) if len(r) > 1 else float("nan")
    out = {"trades": len(r), "win_rate_pct": round(100 * float((r > 0).mean()), 1), "avg_r": round(float(r.mean()), 3),
           "t_stat": round(float(r.mean() / se), 2) if se and se > 0 else None,
           "net_usd_at_0.01_lot": round(float(usd.sum()), 2),
           "avg_r_jan_may": round(float(a.mean()), 3) if len(a) else None,
           "avg_r_jun_sep": round(float(b.mean()), 3) if len(b) else None,
           "exits": {k: sum(1 for x in tr if x["why"] == k) for k in ("target", "stop", "time")}}
    out["passes"] = bool(out["avg_r"] > 0 and (out["t_stat"] or 0) >= 2 and (out["avg_r_jan_may"] or 0) > 0
                         and (out["avg_r_jun_sep"] or 0) > 0)
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--spread", type=float, default=0.24)
    ap.add_argument("--slippage", type=float, default=0.05)
    ap.add_argument("--out", default="scalp_ideas")
    a = ap.parse_args(argv)
    m1 = load_history("XAUUSD", "1m", "dukascopy").sort_values("timestamp").reset_index(drop=True)
    tr1 = pd.Series(trend(m1), index=pd.DatetimeIndex(m1["timestamp"]))
    b = five_min(m1)
    tr5 = tr1.reindex(pd.DatetimeIndex(b["t_close"]), method="ffill").fillna(0).to_numpy()     # trend known at the 5m close
    t1 = m1["timestamp"].to_numpy()
    arr = (m1["open"].to_numpy(), m1["high"].to_numpy(), m1["low"].to_numpy(), m1["close"].to_numpy())
    out = {"meta": {"spread": a.spread, "slippage": a.slippage, "data": f"{m1.timestamp.iloc[0]} .. {m1.timestamp.iloc[-1]}"},
           "ideas": {}}
    for name, sig in signals(b, tr5).items():
        params = [(1.0, 1.0), (1.0, 1.5)] if name == "bb_fade_range" else [(1.0, 1.5), (1.0, 2.0)]
        for sl_k, tp_k in params:
            key = f"{name}_sl{sl_k:g}_tp{tp_k:g}"
            s = summary(simulate(sig, b, t1, *arr, sl_k, tp_k, a.spread, a.slippage))
            out["ideas"][key] = s
            print(f"{key:28s} trades {s.get('trades'):>5} win {s.get('win_rate_pct')}% avgR {s.get('avg_r')} t {s.get('t_stat')}"
                  f" net ${s.get('net_usd_at_0.01_lot')} halves {s.get('avg_r_jan_may')}/{s.get('avg_r_jun_sep')}"
                  f" {'PASS' if s.get('passes') else ''}", flush=True)
    (REPORTS_DIR / "studies" / f"{a.out}.json").write_text(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()
