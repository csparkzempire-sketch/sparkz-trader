"""
The user's scalping robot with a rising lot size, simulated on real 1-minute gold candles before it trades.

  python -m app.research.scalp_ladder [--spread 0.24] [--slippage 0.05] [--leverage 2000]

One CYCLE (a scalp that lasts minutes, never more than `max_minutes`):
  1. analysis: the trend of the last CLOSED 4h and 1h candles (lot_escalation.trend: 4h EMA20 vs EMA50 and the
     1h close vs its EMA50); flat and checked every 5 minutes; no trend = wait;
  2. first trade of `lot` in the trend's direction, with a stop loss `sl` dollars away and a take profit `tp`
     dollars away (from the first entry);
  3. ADDS INSIDE THE TRADE: each time price moves `step` more dollars in favour, a new trade of DOUBLE the
     previous one's lots (lot, 2x, 4x ...; at most `max_adds`); after each add the stop loss moves up to the
     previous entry (it trails);
  4. everything closes together at the take profit, at the (trailed) stop loss, or after `max_minutes`.
  LOT AFTER THE CYCLE: a winning cycle DOUBLES the next cycle's first lot (`win_double`, up to `lot_cap`);
  a losing one sends it back to 0.01.

Account: XAUUSD 100 oz per lot; buys at the ask, sells at the bid (mid +/- half the spread) plus slippage on
every fill; margin = lots x 100 x price / leverage; a trade the margin cannot carry is not opened; the broker
STOP-OUT closes everything when equity reaches 0 ("blown"). Inside a 1-minute candle the ADVERSE extreme is
taken first (stop before target), the cautious order.

Two tests per robot and starting balance: one run over all the data, and a fresh account every 7 days for 30
days (how often it is blown within a month; median, best and worst month). Writes
reports/studies/scalp_ladder.json. Simulation only: no order is placed.
"""

from __future__ import annotations

import argparse
import json
import time
from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd

from app.config import REPORTS_DIR
from app.market.history import load_history
from app.research.lot_escalation import Account, trend


@dataclass
class Ladder:
    name: str
    sl: float = 3.0
    tp: float = 6.0
    step: float = 2.0
    max_adds: int = 3
    add_double: bool = True
    win_double: bool = True
    lot_cap: float | None = None        # largest first lot after wins (None: only the margin limits it)
    max_minutes: int = 30


def variants(sl, tp, step) -> list[Ladder]:
    k = dict(sl=sl, tp=tp, step=step)
    tag = f"_sl{sl:g}_tp{tp:g}"
    return [Ladder("control_fixed_0.01_no_adds" + tag, max_adds=0, win_double=False, **k),
            Ladder("adds_double_only" + tag, win_double=False, **k),
            Ladder("win_double_only" + tag, max_adds=0, **k),
            Ladder("YOUR_ROBOT_both_uncapped" + tag, **k),
            Ladder("both_capped_0.08" + tag, lot_cap=0.08, **k)]


def run(v: Ladder, t, o, h, lo, c, tr, start_balance, spread, slip, leverage, i0=0, i1=None) -> dict:
    i1 = len(c) if i1 is None else i1
    acc = Account(start_balance, spread, slip, leverage)
    lot = 0.01
    cycles, minutes, best_streak, streak = [], [], 0, 0
    peak, max_dd = start_balance, 0.0
    st: dict = {}
    ts = t

    def end(price, i):
        nonlocal lot, st, streak, best_streak
        pnl = acc.close_all(price)
        cycles.append(pnl)
        minutes.append((ts[i] - st["t0"]).total_seconds() / 60)
        if pnl > 0:
            streak += 1
            best_streak = max(best_streak, streak)
            if v.win_double:
                lot = round(lot * 2, 2)
                if v.lot_cap is not None:
                    lot = min(lot, v.lot_cap)
        else:
            streak, lot = 0, 0.01
        st = {}

    for i in range(i0, i1):
        if not acc.pos and ts[i].minute % 5 == 0 and tr[i] != 0:
            first = lot
            while first > 0.01 and not acc.can_open(first, o[i]):
                first = max(0.01, round(first / 2, 2))
            if acc.balance <= 0 or not acc.can_open(first, o[i]):
                acc.blown_at = str(ts[i])
                break
            d = int(tr[i])
            acc.open(d, first, o[i])
            st = {"d": d, "first": o[i], "lots": first, "adds": 0, "stop": o[i] - d * v.sl, "prev": o[i],
                  "tp": o[i] + d * v.tp, "t0": ts[i]}
        if not acc.pos:
            continue
        d = st["d"]
        adverse, favour = (lo[i], h[i]) if d == 1 else (h[i], lo[i])
        if acc.stopped_out(adverse):
            acc.close_all(adverse)
            cycles.append(-1.0)
            acc.blown_at = str(ts[i])
            break
        if (adverse - st["stop"]) * d <= 0:
            end(st["stop"], i)
            continue
        while st["adds"] < v.max_adds:
            lvl = st["first"] + d * v.step * (st["adds"] + 1)
            if (favour - lvl) * d < 0 or (st["tp"] - lvl) * d <= 0:
                break
            nxt = round(st["lots"] * (2 if v.add_double else 1), 2)
            st["adds"] += 1
            if acc.can_open(nxt, lvl):
                acc.open(d, nxt, lvl)
                st["lots"] = nxt
                st["stop"], st["prev"] = st["prev"], lvl
        if (favour - st["tp"]) * d >= 0:
            end(st["tp"], i)
            continue
        if (ts[i] - st["t0"]).total_seconds() >= v.max_minutes * 60:
            end(c[i], i)
            continue
        eq = acc.balance + acc.open_pnl(c[i])
        peak = max(peak, eq)
        if peak > 0:
            max_dd = max(max_dd, (peak - eq) / peak)
    else:
        if acc.pos:
            end(c[i1 - 1], i1 - 1)
    cy = np.asarray(cycles)
    return {"start": str(ts[i0]), "end": str(ts[min(i1, len(ts)) - 1]), "start_balance": start_balance,
            "final_balance": round(acc.balance, 2), "blown": acc.blown_at is not None, "blown_at": acc.blown_at,
            "return_pct": round(100 * (acc.balance / start_balance - 1), 1), "cycles": int(len(cy)),
            "cycle_win_pct": round(100 * float((cy > 0).mean()), 1) if len(cy) else None,
            "avg_win_usd": round(float(cy[cy > 0].mean()), 2) if (cy > 0).any() else None,
            "avg_loss_usd": round(float(cy[cy <= 0].mean()), 2) if (cy <= 0).any() else None,
            "worst_cycle_usd": round(float(cy.min()), 2) if len(cy) else None,
            "median_minutes": round(float(np.median(minutes)), 1) if minutes else None,
            "longest_win_streak": best_streak, "max_lots_open": round(acc.max_lots, 2),
            "max_drawdown_pct": round(100 * max_dd, 1)}


def rolling(v, arrays, t, start_balance, spread, slip, leverage, days=30, every=7) -> dict:
    idx = pd.DatetimeIndex(t)
    starts = pd.date_range(idx[0].normalize() + pd.Timedelta(days=1), idx[-1] - pd.Timedelta(days=days), freq=f"{every}D")
    runs = []
    for s in starts:
        i0, i1 = int(idx.searchsorted(s)), int(idx.searchsorted(s + pd.Timedelta(days=days)))
        runs.append(run(v, t, *arrays, start_balance, spread, slip, leverage, i0, i1))
    r = np.array([x["return_pct"] for x in runs])
    return {"runs": len(runs), "blown_within_30_days_pct": round(100 * sum(x["blown"] for x in runs) / len(runs), 1),
            "median_30d_return_pct": round(float(np.median(r)), 1), "best_30d_return_pct": round(float(r.max()), 1),
            "worst_30d_return_pct": round(float(r.min()), 1), "profitable_months_pct": round(100 * float((r > 0).mean()), 1)}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--spread", type=float, default=0.24)
    ap.add_argument("--slippage", type=float, default=0.05)
    ap.add_argument("--leverage", type=float, default=2000.0)
    ap.add_argument("--balances", default="100,1000,10000")
    ap.add_argument("--out", default="scalp_ladder")
    a = ap.parse_args(argv)
    t0 = time.time()
    m1 = load_history("XAUUSD", "1m", "dukascopy").sort_values("timestamp").reset_index(drop=True)
    tr = trend(m1)
    t = list(pd.DatetimeIndex(m1["timestamp"]))
    arrays = (m1["open"].to_numpy(), m1["high"].to_numpy(), m1["low"].to_numpy(), m1["close"].to_numpy(), tr)
    out = {"meta": {"spread": a.spread, "slippage": a.slippage, "leverage": a.leverage, "data": f"{t[0]} .. {t[-1]}",
                    "candles": len(t)}, "variants": {}}
    for v in variants(3.0, 6.0, 2.0) + variants(5.0, 10.0, 3.0):
        res = {"settings": asdict(v)}
        for b in [float(x) for x in a.balances.split(",")]:
            f = run(v, t, *arrays, b, a.spread, a.slippage, a.leverage)
            rl = rolling(v, arrays, t, b, a.spread, a.slippage, a.leverage)
            res[f"${b:g}"] = {"full": f, "rolling_30d": rl}
            print(f"{v.name:38s} ${b:>6g}: {f['final_balance']:>12} ({'BLOWN ' + f['blown_at'][:10] if f['blown'] else 'alive'})"
                  f" cyc {f['cycles']} win {f['cycle_win_pct']}% min {f['median_minutes']} maxlots {f['max_lots_open']}"
                  f" | 30d blown {rl['blown_within_30_days_pct']}% med {rl['median_30d_return_pct']}% "
                  f"best {rl['best_30d_return_pct']}% worst {rl['worst_30d_return_pct']}%", flush=True)
        out["variants"][v.name] = res
    (REPORTS_DIR / "studies").mkdir(parents=True, exist_ok=True)
    (REPORTS_DIR / "studies" / f"{a.out}.json").write_text(json.dumps(out, indent=1, default=str))
    print(f"done ({time.time() - t0:.0f}s)")


if __name__ == "__main__":
    main()
