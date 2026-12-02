"""
"Pressing" scalper, as the user described it, tested on real 1-minute gold (Jan-Sep 2025) before it trades.

  python -m app.research.scalp_press [--spread 0.24] [--slippage 0.05]

A RUN (never longer than 30 minutes):
  start   the trend analysis of app/scalper/signals.py says UP or DOWN (1h EMAs and 15m market structure agree,
          15m ADX above 20: no consolidation) and a 5m pullback to support / resistance is confirmed;
  trade   0.01 lot in the trend's direction with a take profit `tp` dollars away (a small profit, "$1 or $2") and a
          stop loss `sl` dollars away (MT5 needs one: never without);
  press   at the take profit the trade is closed and the next one opens AT ONCE at DOUBLE the lots (0.02, 0.04 ...,
          up to `cap`), same direction, same distances;
  end     the run stops (everything closed) when: a trade hits its stop loss; the 1-minute market structure turns
          against the trend (change of character, CHoCH); the 15m trend is no longer UP/DOWN or turns into
          consolidation; or 30 minutes have passed. The next run starts again at 0.01 lot, after a 30-minute pause
          if the run lost money.

1-minute candles, the adverse side first inside a candle (stop before target; the stop fills at its price, or at
the candle's open after a gap); a new trade opens at the price where
the previous one closed plus the spread and slippage (no waiting: the most favourable assumption for this style).
Costs: half the spread + slippage on every fill. Seconds data is not stored here, so the seconds view cannot be
tested; the 1-minute structure is the fastest view in the test. Writes reports/studies/scalp_press.json.
"""

from __future__ import annotations

import argparse
import json
import math

import numpy as np
import pandas as pd

from app.config import REPORTS_DIR
from app.market.history import load_history
from app.research.lot_escalation import Account
from app.research.scalp_trend import prepare, signals
from app.research.structure import structure
from app.scalper.signals import SignalCfg


def run(sig, t, o, h, lo, c, st1, tr15, start, spread, slip, tp, sl, double=True, cap=1.28, max_min=30,
        cooldown=30, leverage=2000.0, i0=0, i1=None) -> dict:
    idx = pd.DatetimeIndex(t)
    i1 = len(o) if i1 is None else i1
    acc = Account(start, spread, slip, leverage)
    free_at, blown = idx[i0], None
    runs, trades = [], []
    peak, max_dd = start, 0.0
    for s in sig:
        if s["known"] < free_at or s["known"] < idx[i0]:
            continue
        i = int(idx.searchsorted(s["known"]))
        if i >= i1 or idx[i] - s["known"] > pd.Timedelta(minutes=5):
            continue
        d, lot, bal0 = s["side"], 0.01, acc.balance
        end_t = idx[i] + pd.Timedelta(minutes=max_min)
        price, j, n, why = o[i], i, 0, "time"
        while True:
            if acc.balance <= 0 or not acc.can_open(0.01, price):
                blown = str(idx[j])
                break
            size = lot
            while size > 0.01 and not acc.can_open(size, price):
                size = max(0.01, round(size / 2, 2))
            acc.open(d, size, price)
            stop, tgt = price - d * sl, price + d * tp
            hit = None
            while j < i1 and idx[j] < end_t:
                adverse, favour = (lo[j], h[j]) if d == 1 else (h[j], lo[j])
                if (adverse - stop) * d <= 0:                 # MT5 closes at the stop first (or at the open
                    hit = "stop"                              # if the candle opened beyond it: a gap)
                    stop = o[j] if (o[j] - stop) * d < 0 else stop
                    break
                if acc.stopped_out(adverse):
                    acc.close_all(adverse)
                    blown = str(idx[j])
                    break
                if (favour - tgt) * d >= 0:
                    hit = "target"
                    break
                if st1[j] == -d:
                    hit = "choch"
                    break
                if tr15[j] != d:
                    hit = "trend"
                    break
                j += 1
            if blown:
                break
            if hit is None:                                   # 30 minutes (or the data) ran out
                jj = min(j, i1 - 1)
                pnl = acc.close_all(c[jj])
                trades.append(pnl)
                why = "time"
                break
            if hit == "target":
                pnl = acc.close_all(tgt)
                trades.append(pnl)
                n += 1
                lot = round(min(lot * 2, cap), 2) if double else 0.01
                price = tgt                                   # the next trade opens at once
                continue
            px_exit = stop if hit == "stop" else c[j]
            pnl = acc.close_all(px_exit)
            trades.append(pnl)
            why = hit
            break
        if blown:
            runs.append(acc.balance - bal0)
            break
        runs.append(acc.balance - bal0)
        eq = acc.balance
        peak = max(peak, eq)
        max_dd = max(max_dd, (peak - eq) / peak if peak > 0 else 0)
        free_at = idx[min(j, len(idx) - 1)] + pd.Timedelta(minutes=cooldown if runs[-1] <= 0 else 1)
    r, tr = np.asarray(runs), np.asarray(trades)
    return {"start_balance": start, "final_balance": round(float(acc.balance), 2), "blown_at": blown,
            "runs": int(len(r)), "runs_won_pct": round(100 * float((r > 0).mean()), 1) if len(r) else None,
            "trades": int(len(tr)), "trades_won_pct": round(100 * float((tr > 0).mean()), 1) if len(tr) else None,
            "avg_run_usd": round(float(r.mean()), 2) if len(r) else None,
            "worst_run_usd": round(float(r.min()), 2) if len(r) else None,
            "best_run_usd": round(float(r.max()), 2) if len(r) else None,
            "max_drawdown_pct": round(100 * max_dd, 1)}


def rolling(sig, arrays, t, st1, tr15, start, spread, slip, tp, sl, double, days=30, every=7) -> dict:
    idx = pd.DatetimeIndex(t)
    out = []
    for s0 in pd.date_range(idx[0].normalize() + pd.Timedelta(days=1), idx[-1] - pd.Timedelta(days=days), freq=f"{every}D"):
        i0, i1 = int(idx.searchsorted(s0)), int(idx.searchsorted(s0 + pd.Timedelta(days=days)))
        out.append(run(sig, t, *arrays, st1, tr15, start, spread, slip, tp, sl, double, i0=i0, i1=i1))
    ret = np.array([100 * (x["final_balance"] / start - 1) for x in out])
    return {"months": len(out), "blown_pct": round(100 * sum(x["blown_at"] is not None for x in out) / len(out), 1),
            "median_return_pct": round(float(np.median(ret)), 1), "best_return_pct": round(float(ret.max()), 1),
            "worst_return_pct": round(float(ret.min()), 1), "profitable_months_pct": round(100 * float((ret > 0).mean()), 1)}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--spread", type=float, default=0.24)
    ap.add_argument("--slippage", type=float, default=0.05)
    ap.add_argument("--out", default="scalp_press")
    a = ap.parse_args(argv)
    m1 = load_history("XAUUSD", "1m", "dukascopy").sort_values("timestamp").reset_index(drop=True)
    f5, f15, r15, r1h = prepare(m1)
    sig = signals(f5, r15, r1h, SignalCfg())
    t = m1["timestamp"].to_numpy()
    known = pd.DataFrame({"known": pd.DatetimeIndex(m1["timestamp"])})
    # 15m trend state per minute (UP / DOWN only when 1h + 15m agree and no consolidation), from closed candles
    from app.scalper.signals import trend as trend_of
    rows15 = r15.rename(columns=lambda x: x[2:] if x.startswith("m_") else x)
    rows1h = r1h.rename(columns=lambda x: x[2:] if x.startswith("h_") else x)
    tr5 = np.array([trend_of(a_, b_)[0] if not (pd.isna(a_.get("e50")) or pd.isna(b_.get("e50"))) else 0
                    for a_, b_ in zip(rows15.to_dict("records"), rows1h.to_dict("records"))])
    tr15 = pd.merge_asof(known, pd.DataFrame({"known": f5["known"], "d": tr5}), on="known")["d"].fillna(0).to_numpy()
    st = structure(m1, 3)                                  # 1m structure, known at each 1m close
    st1 = np.concatenate([[0], st["trend"].to_numpy()[:-1]])   # usable from the next minute
    arrays = (m1["open"].to_numpy(), m1["high"].to_numpy(), m1["low"].to_numpy(), m1["close"].to_numpy())
    out = {"meta": {"spread": a.spread, "slippage": a.slippage, "data": f"{m1.timestamp.iloc[0]} .. {m1.timestamp.iloc[-1]}",
                    "run_starts": len(sig)}, "variants": {}}
    for tp, sl in ((1.0, 3.0), (1.5, 3.0), (2.0, 3.0), (2.0, 4.0), (1.0, 1.5)):
        for double in (False, True):
            name = f"tp{tp:g}_sl{sl:g}_{'doubling' if double else 'fixed_0.01'}"
            res = {}
            for b in (1000.0, 10000.0):
                full = run(sig, t, *arrays, st1, tr15, b, a.spread, a.slippage, tp, sl, double)
                roll = rolling(sig, arrays, t, st1, tr15, b, a.spread, a.slippage, tp, sl, double)
                res[f"${b:g}"] = {"full": full, "rolling_30d": roll}
                print(f"{name:28s} ${b:>6g}: {full['final_balance']:>10} {('BLOWN ' + full['blown_at'][:10]) if full['blown_at'] else 'alive':17s}"
                      f" runs {full['runs']} won {full['runs_won_pct']}% trades {full['trades']} won {full['trades_won_pct']}%"
                      f" | 30d blown {roll['blown_pct']}% median {roll['median_return_pct']}% best {roll['best_return_pct']}%"
                      f" worst {roll['worst_return_pct']}%", flush=True)
            out["variants"][name] = res
    (REPORTS_DIR / "studies" / f"{a.out}.json").write_text(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()
