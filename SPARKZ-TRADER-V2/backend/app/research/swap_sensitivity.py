"""
How much overnight swap can the daily robots pay before their edge is gone? A sensitivity test, not a history.

  python -m app.research.swap_sensitivity

Why a sensitivity test: the history studies charge spread (and slippage for crypto) but NO swap, and the broker's
historical swap rates are not available (MT5 gives only today's rates; brokers change them often). So instead of
pretending to know past swaps, every trade is charged a range of assumed annual financing rates and the study
reports where the robot stops making money.

Method (fixed before looking at the results):
  - Trades: reports/studies/portfolio_trades_{XAUUSD,BTCUSD,ETHUSD}.json (daily assistant robots, after spread).
  - Nights charged: each broker rollover between entry and exit. Rollover = 21:00 UTC (00:00 on a UTC+3 summer
    server); 00:00 UTC is run as an alternative. Gold: Monday-Friday rollovers, Wednesday charged x3 (MT5's usual
    triple day, covering the weekend) = 7 charges a week. Crypto: every calendar day, weekends included.
  - Cost in R of one charged night = annual rate / 365 x entry price / |entry - stop|  (the trade's risk).
  - Rates: 0, 2, 5, 10, 15, 20, 30, 40 % a year, charged on longs only, shorts only, and both sides.
    (Charging both sides is the harsh case: in practice one side is often cheaper or even credited.)
  - Break-even rates: the annual rate at which the average R reaches 0, and at which the t-statistic (the smaller
    of the plain and the HAC t, app/hybrid/stats.py) falls below 2.
  - Holding-time buckets and weekend / triple-day exposure are shown so the cost can be judged per trade type.
  - Current broker rates, when the trading bridge has reported them (data/symbol_specs.json), are converted to the
    same annual % and placed on the same scale. They are TODAY's rates: past rates may have been higher or lower.
Writes reports/studies/swap_sensitivity.json.
"""

from __future__ import annotations

import json
from datetime import timedelta

import numpy as np
import pandas as pd

from app.config import REPORTS_DIR
from app.hybrid.stats import hac_t, plain_t

MARKETS = ("XAUUSD", "BTCUSD", "ETHUSD")
RATES = (0, 2, 5, 10, 15, 20, 30, 40)
SIDES = ("both", "long_only", "short_only")
BUCKETS = ((0, 0, "0 nights"), (1, 2, "1-2 nights"), (3, 7, "3-7 nights"), (8, 14, "8-14 nights"),
           (15, 99, "15+ nights"))


def charges(entry, exit, market: str, hour: int = 21) -> tuple[int, int, bool]:
    """(charged nights incl. the triple-day extra, triple days crossed, held over a weekend)."""
    entry, exit = pd.Timestamp(entry), pd.Timestamp(exit)
    t = entry.normalize() + timedelta(hours=hour)
    if t <= entry:
        t += timedelta(days=1)
    nights = triples = 0
    weekend = False
    while t <= exit:
        wd = t.weekday()              # Monday = 0
        if wd >= 5:
            weekend = True
        if market == "XAUUSD":
            if wd < 5:
                nights += 3 if wd == 2 else 1
                triples += wd == 2
        else:
            nights += 1
        t += timedelta(days=1)
    return nights, triples, weekend


def load(market: str) -> pd.DataFrame:
    d = json.loads((REPORTS_DIR / "studies" / f"portfolio_trades_{market}.json").read_text())
    tr = pd.DataFrame(d["trades"]).sort_values("entry_time").reset_index(drop=True)
    tr["long"] = tr["side"].str.upper().isin(["BUY", "LONG"])
    tr["risk"] = (tr["entry"] - tr["stop"]).abs()
    return tr


def summary(r: np.ndarray) -> dict:
    h = hac_t(r)
    return {"avg_r": round(float(r.mean()), 3), "total_r": round(float(r.sum()), 1), "t": round(plain_t(r), 2),
            "hac_t": h["t"], "hac_ci95": h["ci95"]}


def _t(r: np.ndarray) -> float:
    return min(hac_t(r)["t"], plain_t(r))


def break_even(r: np.ndarray, coef: np.ndarray, t_target: float = 2.0) -> dict:
    """coef = cost in R per 1 %/yr of rate. Rates in %/yr. t = the smaller of the plain and HAC t."""
    c = float(coef.sum())
    zero = round(float(r.sum()) / c, 1) if c > 0 else None
    if _t(r) < t_target:
        t2 = 0.0
    elif c <= 0:
        t2 = None
    else:
        lo, hi = 0.0, max(zero or 0.0, 1.0) * 2
        for _ in range(60):
            mid = (lo + hi) / 2
            if _t(r - mid * coef) >= t_target:
                lo = mid
            else:
                hi = mid
        t2 = round(lo, 1)
    return {"expectancy_zero_pct": zero, "t_2_pct": t2}


def study_market(market: str, hour: int = 21) -> dict:
    tr = load(market)
    ch = [charges(a, b, market, hour) for a, b in zip(tr["entry_time"], tr["exit_time"])]
    tr["nights"] = [c[0] for c in ch]
    tr["triples"] = [c[1] for c in ch]
    tr["weekend"] = [c[2] for c in ch]
    per_pct = tr["nights"] * (1 / 100 / 365) * tr["entry"] / tr["risk"]      # R per trade per 1 %/yr
    r = tr["r"].to_numpy(float)
    out = {"trades": len(tr), "original": summary(r),
           "exposure": {"avg_nights": round(float(tr["nights"].mean()), 2),
                        "avg_nights_long": round(float(tr.loc[tr["long"], "nights"].mean()), 2),
                        "avg_nights_short": round(float(tr.loc[~tr["long"], "nights"].mean()), 2),
                        "held_over_weekend_pct": round(100 * float(tr["weekend"].mean()), 1),
                        "crossed_triple_day_pct": round(100 * float((tr["triples"] > 0).mean()), 1),
                        "avg_entry_over_risk": round(float((tr["entry"] / tr["risk"]).mean()), 1),
                        "cost_r_per_trade_at_10pct": round(float(per_pct.mean() * 10), 3)},
           "grid": {}, "break_even": {}, "buckets": []}
    for side in SIDES:
        mask = np.ones(len(tr), bool) if side == "both" else (tr["long"] if side == "long_only" else ~tr["long"]).to_numpy()
        coef = (per_pct * mask).to_numpy(float)
        out["grid"][side] = {str(x): summary(r - x * coef) for x in RATES}
        out["break_even"][side] = break_even(r, coef)
    coef = per_pct.to_numpy(float)
    for lo, hi, name in BUCKETS:
        m = ((tr["nights"] >= lo) & (tr["nights"] <= hi)).to_numpy()
        if m.sum():
            out["buckets"].append({"bucket": name, "trades": int(m.sum()), "avg_r": round(float(r[m].mean()), 3),
                                   "avg_r_at_10pct": round(float((r[m] - 10 * coef[m]).mean()), 3),
                                   "avg_r_at_20pct": round(float((r[m] - 20 * coef[m]).mean()), 3),
                                   "cost_r_per_trade_per_10pct": round(float(10 * coef[m].mean()), 3)})
    return out


def run() -> dict:
    out = {"method": __doc__.split("Method")[1].split("Writes")[0].strip(), "rollover_utc_hour": 21, "markets": {},
           "alternative_rollover_00utc": {}, "broker_rates_now": {}}
    for m in MARKETS:
        out["markets"][m] = study_market(m, 21)
        alt = study_market(m, 0)
        out["alternative_rollover_00utc"][m] = {"break_even": alt["break_even"], "exposure": alt["exposure"]}
        try:
            from app.costs.swaps import broker_rates
            price = float(load(m)["entry"].iloc[-1])
            out["broker_rates_now"][m] = broker_rates(m, price)
        except Exception:                                    # no bridge report yet
            out["broker_rates_now"][m] = None
    (REPORTS_DIR / "studies" / "swap_sensitivity.json").write_text(json.dumps(out, indent=2, default=str))
    return out


if __name__ == "__main__":
    res = run()
    for m, d in res["markets"].items():
        print(m, d["original"], d["exposure"])
        for side, be in d["break_even"].items():
            print("   ", side, be, " at 10%:", d["grid"][side]["10"], " at 20%:", d["grid"][side]["20"])
        for b in d["buckets"]:
            print("   ", b)
        print("   00 UTC:", res["alternative_rollover_00utc"][m]["break_even"])
