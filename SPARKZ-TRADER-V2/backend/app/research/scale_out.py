"""
Split exits on the daily robots' own trades: does closing a trade in parts beat one exit?

  python -m app.research.scale_out

The trades are the gold, BTC and ETH daily robots' history-study trades (reports/studies/portfolio_trades_*.json:
entry time, side, entry, stop, target 2R, 480-hour time limit). Each one is replayed on Dukascopy 1h candles from
its entry, once with the single exit it had and once per split plan, so every plan sees the same entries:

  single        all at the target (2R) or the stop; time limit 480 h
  thirds_trail  1/3 at 1R, 1/3 at 2R, 1/3 on a trailing stop 1R behind the best price (starts after 1R)
  (a separate "break-even after 1R" rule changes nothing here: the 1R trail is already at the entry or better)
  halves        1/2 at 1R, 1/2 at 2R
  thirds_3r     1/3 at 1R, 2R and 3R

Rules (all plans): a candle that reaches the stop and a target counts the stop first; a candle that opens beyond
the stop closes at its open; a trailing stop moves only at candle closes (no look-ahead inside a candle); the
time limit closes what is left at that candle's close. Costs: the spread is paid once per lot, so splitting
does not change it; each trade keeps the cost it had in the study (its R minus its gross R). Simulation only.
Writes reports/studies/scale_out.json.
"""

from __future__ import annotations

import argparse
import json

import numpy as np
import pandas as pd

from app.config import REPORTS_DIR
from app.market.history import load_history

MARKETS = ("XAUUSD", "BTCUSD", "ETHUSD")
MAX_HOLD_H = 480
PLANS = {
    "single": {"legs": [(1.0, 2.0)], "trail": None, "be": False},
    "thirds_trail": {"legs": [(1 / 3, 1.0), (1 / 3, 2.0), (1 / 3, None)], "trail": 1.0, "be": False},
    "halves": {"legs": [(0.5, 1.0), (0.5, 2.0)], "trail": None, "be": False},
    "thirds_3r": {"legs": [(1 / 3, 1.0), (1 / 3, 2.0), (1 / 3, 3.0)], "trail": None, "be": False},
}


def replay(bars: pd.DataFrame, t0: pd.Timestamp, d: int, entry: float, stop: float, plan: dict,
           max_hold_h: int = MAX_HOLD_H) -> float:
    """R gross (before costs) of one trade managed by `plan`, on hourly bars from t0."""
    risk = abs(entry - stop)
    if risk <= 0:
        return 0.0
    ts = bars["timestamp"].dt.tz_convert(None).to_numpy()
    t0n = t0.tz_convert(None).to_datetime64()
    k0 = int(np.searchsorted(ts, t0n))
    o, h, l, c = (bars[x].to_numpy(float) for x in ("open", "high", "low", "close"))
    legs = [[w, None if m is None else entry + d * m * risk, True] for w, m in plan["legs"]]   # weight, target, open
    cur_stop, best, trailing = stop, entry, False
    total, end_t = 0.0, t0n + np.timedelta64(max_hold_h, "h")
    k = k0
    while k < len(ts) and any(x[2] for x in legs):
        if ts[k] >= end_t:
            break
        # gap through the stop
        if (o[k] - cur_stop) * d <= 0:
            for x in legs:
                if x[2]:
                    total += x[0] * (o[k] - entry) * d / risk
                    x[2] = False
            break
        hit_stop = (l[k] <= cur_stop) if d == 1 else (h[k] >= cur_stop)
        if hit_stop:                                    # stop first when a candle touches both
            for x in legs:
                if x[2]:
                    total += x[0] * (cur_stop - entry) * d / risk
                    x[2] = False
            break
        for x in legs:
            if x[2] and x[1] is not None:
                if (o[k] - x[1]) * d >= 0:              # gap through the target: the open
                    total += x[0] * (o[k] - entry) * d / risk
                    x[2] = False
                elif (h[k] >= x[1]) if d == 1 else (l[k] <= x[1]):
                    total += x[0] * (x[1] - entry) * d / risk
                    x[2] = False
        # end of candle: trailing / break-even updates use this candle's close only
        best = max(best, c[k]) if d == 1 else min(best, c[k])
        if (best - entry) * d >= risk:
            if plan["be"]:
                cur_stop = max(cur_stop, entry) if d == 1 else min(cur_stop, entry)
            if plan["trail"] is not None:
                trailing = True
        if trailing:
            ts_px = best - d * plan["trail"] * risk
            cur_stop = max(cur_stop, ts_px) if d == 1 else min(cur_stop, ts_px)
        k += 1
    if any(x[2] for x in legs):                         # time limit / end of data: close at the last close
        px = c[min(k, len(c)) - 1]
        for x in legs:
            if x[2]:
                total += x[0] * (px - entry) * d / risk
    return float(total)


def stats(r: np.ndarray) -> dict:
    eq = np.cumsum(r)
    dd = float((np.maximum.accumulate(np.r_[0, eq])[1:] - eq).max()) if len(r) else 0.0
    losing, worst = 0, 0
    for x in r:
        losing = losing + 1 if x < 0 else 0
        worst = max(worst, losing)
    return {"trades": int(len(r)), "total_r": round(float(r.sum()), 1), "avg_r": round(float(r.mean()), 3),
            "win_pct": round(100 * float((r > 0).mean()), 1), "max_drawdown_r": round(dd, 1),
            "worst_losing_streak": worst,
            "t_stat": round(float(r.mean() / (r.std(ddof=1) / np.sqrt(len(r)))), 2) if len(r) > 2 else None}


def run(markets=MARKETS) -> dict:
    out: dict = {"plans": {k: {"legs": v["legs"], "trail_r": v["trail"], "break_even": v["be"]} for k, v in PLANS.items()},
                 "markets": {}}
    pooled: dict[str, list] = {k: [] for k in PLANS}
    for m in markets:
        trades = json.load(open(REPORTS_DIR / "studies" / f"portfolio_trades_{m}.json"))["trades"]
        bars = load_history(m, "1h", "dukascopy").sort_values("timestamp").reset_index(drop=True)
        bars["timestamp"] = pd.to_datetime(bars["timestamp"], utc=True)
        res: dict[str, list] = {k: [] for k in PLANS}
        check = []
        for t in trades:
            d = 1 if t["side"] == "BUY" else -1
            t0 = pd.Timestamp(t["entry_time"])
            if t0 < bars["timestamp"].iat[0]:
                continue
            risk = abs(t["entry"] - t["stop"])
            gross_study = (t["exit"] - t["entry"]) * d / risk
            cost = gross_study - t["r"]
            single = replay(bars, t0, d, t["entry"], t["stop"], PLANS["single"])
            check.append(abs(single - gross_study) < 0.05)
            for k, p in PLANS.items():
                g = single if k == "single" else replay(bars, t0, d, t["entry"], t["stop"], p)
                res[k].append(g - cost)
        out["markets"][m] = {"replay_matches_study_pct": round(100 * float(np.mean(check)), 1) if check else None,
                             **{k: stats(np.array(v)) for k, v in res.items()}}
        for k in PLANS:
            pooled[k] += res[k]
    out["all_three"] = {k: stats(np.array(v)) for k, v in pooled.items()}
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="scale_out")
    a = ap.parse_args(argv)
    out = run()
    p = REPORTS_DIR / "studies" / f"{a.out}.json"
    p.write_text(json.dumps(out, indent=2))
    for m, r in {**out["markets"], "ALL": out["all_three"]}.items():
        print(m, "replay matches study:", r.get("replay_matches_study_pct"))
        for k in PLANS:
            print(f"   {k:13s}", r[k])
    print("saved", p)


if __name__ == "__main__":
    main()
