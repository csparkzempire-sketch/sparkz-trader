"""
The recommended setup as ONE account: the daily gold robot + the daily BTC and ETH robots, with the live risk rules.

  python -m app.research.portfolio_daily [--risk 0.5] [--max-risk 1] [--total 3]

Trades: every trade of the three daily history studies (app/assistant/study.py, Dukascopy 1h candles; gold
2008-2026 at a 0.24 spread, BTC / ETH 2018-2026 at 0.03 % spread + 0.01 % slippage), saved in
reports/studies/portfolio_trades_<market>.json, with their result in R after costs.

One account, in time order (entries and exits interleaved):
  - each trade risks `risk` % of the equity at its entry, in whole steps of the smallest lot (0.01 lot: gold 1 USD per
    1 USD move, BTC / ETH 0.01 USD per 1 USD move): if even 0.01 lot would lose more than `max-risk` % at the stop,
    the trade is SKIPPED (the live risk manager does the same);
  - the open trades together may risk at most `total` % (the total risk limit): otherwise skipped;
  - gold: after 2 losing trades in a row, no new gold trade for 24 hours;
  - the result of a trade is its R x the money it risked, booked at its exit.
Reported per starting balance: final balance, yearly return, the worst fall from a peak (max drawdown, on closed
trades), the worst month, the share of profitable months, the longest losing run, trades taken and skipped.
History, not a promise: live results are usually worse (fills, swaps, a changing market). Writes
reports/studies/portfolio_daily.json.
"""

from __future__ import annotations

import argparse
import json

import numpy as np
import pandas as pd

from app.config import REPORTS_DIR

MARKETS = {"XAUUSD": 1.0, "BTCUSD": 0.01, "ETHUSD": 0.01}     # USD per 1 USD move at 0.01 lot


def load_trades() -> pd.DataFrame:
    rows = []
    for m in MARKETS:
        f = REPORTS_DIR / "studies" / f"portfolio_trades_{m}.json"
        for t in json.loads(f.read_text())["trades"]:
            rows.append({"market": m, "entry_time": pd.Timestamp(t["entry_time"]), "exit_time": pd.Timestamp(t["exit_time"]),
                         "stop_dist": abs(float(t["entry"]) - float(t["stop"])), "r": float(t["r"])})
    return pd.DataFrame(rows).sort_values("entry_time").reset_index(drop=True)


def simulate(tr: pd.DataFrame, start: float, risk: float, max_risk: float, total: float, gold_pause: bool = True) -> dict:
    ev = [(row.entry_time, 1, i) for i, row in tr.iterrows()] + [(row.exit_time, 0, i) for i, row in tr.iterrows()]
    ev.sort(key=lambda e: (e[0], e[1]))                 # exits before entries at the same time
    eq, open_risk, money = start, {}, {}
    curve, skipped, taken = [(tr.entry_time.min(), start)], {"min_lot_too_big": 0, "total_risk": 0, "gold_pause": 0}, 0
    gold_streak, gold_pause_until, results = 0, None, []
    for t, kind, i in ev:
        row = tr.loc[i]
        if kind == 1:
            if row.market == "XAUUSD" and gold_pause_until is not None and t < gold_pause_until:
                skipped["gold_pause"] += 1
                continue
            unit = row.stop_dist * MARKETS[row.market]          # money lost at the stop with 0.01 lot
            if unit <= 0:
                continue
            steps = int(eq * risk / 100 / unit)
            r_money = max(1, steps) * unit
            if r_money > eq * max_risk / 100:
                skipped["min_lot_too_big"] += 1
                continue
            if sum(open_risk.values()) + r_money > eq * total / 100:
                skipped["total_risk"] += 1
                continue
            open_risk[i], money[i] = r_money, r_money
            taken += 1
        elif i in open_risk:
            pnl = row.r * money[i]
            eq += pnl
            del open_risk[i]
            results.append(pnl)
            curve.append((t, eq))
            if row.market == "XAUUSD":
                gold_streak = gold_streak + 1 if pnl <= 0 else 0
                if gold_streak >= 2 and gold_pause:
                    gold_pause_until = t + pd.Timedelta(hours=24)
    c = pd.DataFrame(curve, columns=["time", "equity"]).set_index("time")["equity"]
    peak = c.cummax()
    dd = float(((peak - c) / peak).max()) if len(c) else 0.0
    monthly = c.resample("ME").last().ffill()
    mret = monthly.pct_change().dropna()
    years = (c.index[-1] - c.index[0]).days / 365.25
    yearly = c.resample("YE").last().ffill()
    yret = yearly.pct_change()
    yret.iloc[0] = yearly.iloc[0] / start - 1
    streak = run = 0
    for p in results:
        run = run + 1 if p <= 0 else 0
        streak = max(streak, run)
    return {"start_balance": start, "final_balance": round(float(eq), 2),
            "yearly_return_pct": round(100 * ((eq / start) ** (1 / years) - 1), 1) if years > 0 and eq > 0 else None,
            "max_drawdown_pct": round(100 * dd, 1), "worst_month_pct": round(100 * float(mret.min()), 1) if len(mret) else None,
            "profitable_months_pct": round(100 * float((mret > 0).mean()), 1) if len(mret) else None,
            "longest_losing_run": streak, "trades_taken": taken, "skipped": skipped,
            "by_year_pct": {str(k.year): round(100 * float(v), 1) for k, v in yret.items()}}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--risk", type=float, default=0.5)
    ap.add_argument("--max-risk", type=float, default=1.0)
    ap.add_argument("--total", type=float, default=3.0)
    ap.add_argument("--no-gold-pause", action="store_true", help="without the 24 h pause after 2 gold losses")
    ap.add_argument("--out", default="portfolio_daily")
    a = ap.parse_args(argv)
    tr = load_trades()
    out = {"settings": vars(a), "trades": {m: int((tr.market == m).sum()) for m in MARKETS}, "runs": {}}
    for start in (1_000, 5_000, 10_000, 50_000):
        for label, sub in (("all three (2018-2026)", tr[tr.entry_time >= pd.Timestamp("2018-05-01", tz="UTC")]),
                           ("gold alone (2008-2026)", tr[tr.market == "XAUUSD"])):
            res = simulate(sub.reset_index(drop=True), start, a.risk, a.max_risk, a.total, not a.no_gold_pause)
            out["runs"][f"{label} ${start:,}"] = res
            print(f"{label:24s} ${start:>7,}: {res['final_balance']:>12,.2f}  yearly {res['yearly_return_pct']}%  "
                  f"maxDD {res['max_drawdown_pct']}%  worst month {res['worst_month_pct']}%  "
                  f"months+ {res['profitable_months_pct']}%  losing run {res['longest_losing_run']}  "
                  f"taken {res['trades_taken']} skipped {res['skipped']}", flush=True)
    (REPORTS_DIR / "studies" / f"{a.out}.json").write_text(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()
