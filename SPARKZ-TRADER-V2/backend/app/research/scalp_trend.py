"""
The scalper's new analysis (app/scalper/signals.py: follow the 1h + 15m trend, wait in consolidation, enter on a
pullback to support / resistance with a confirmation candle, structure stop, 2R target, close when the 15m
structure turns against the trade) on real 1-minute gold, Jan-Sep 2025, compared with the old rule.

  python -m app.research.scalp_trend [--spread 0.24] [--slippage 0.05]

Same account model as scalp_ladder.py (spread, slippage, margin at 1:2000, stop-out; stop before target inside a
1-minute candle). Exits: stop, target, 15m structure against the trade, or 30 minutes. 30 minutes' pause after a
losing cycle. Two lot rules: fixed 0.01 with no adds (measures the analysis itself) and the requested ladder
(doubling adds every 2 $ with the stop moved up, first lot doubled after a win up to 1.28, 0.01 after a loss).
Also measured: how often the OLD rule (4h EMA20/50 + 1h close vs EMA50, every 5 minutes) traded AGAINST the 15m
structure. Writes reports/studies/scalp_trend.json. Simulation only.
"""

from __future__ import annotations

import argparse
import json
import math

import numpy as np
import pandas as pd

from app.config import REPORTS_DIR
from app.market.history import load_history
from app.research.lot_escalation import Account, trend as old_trend
from app.scalper.signals import SignalCfg, decide, features


def ohlc(m1: pd.DataFrame, rule: str) -> pd.DataFrame:
    s = m1.set_index("timestamp")
    b = s.resample(rule, label="left", closed="left").agg({"open": "first", "high": "max", "low": "min",
                                                            "close": "last"}).dropna().reset_index()
    return b


def prepare(m1: pd.DataFrame):
    f5, f15, f1h = features(ohlc(m1, "5min"), "5m"), features(ohlc(m1, "15min"), "15m"), features(ohlc(m1, "1h"), "1h")
    # the last CLOSED 15m and 1h rows known when each 5m candle closes
    k5 = f5[["known"]].copy()
    r15 = pd.merge_asof(k5, f15.add_prefix("m_").rename(columns={"m_known": "known"}), on="known", direction="backward")
    r1h = pd.merge_asof(k5, f1h.add_prefix("h_").rename(columns={"h_known": "known"}), on="known", direction="backward")
    return f5, f15, r15, r1h


def signals(f5, r15, r1h, cfg: SignalCfg) -> list[dict]:
    out = []
    rows15 = r15.rename(columns=lambda c: c[2:] if c.startswith("m_") else c).to_dict("records")
    rows1h = r1h.rename(columns=lambda c: c[2:] if c.startswith("h_") else c).to_dict("records")
    for i in range(cfg.lookback + 1, len(f5)):
        a, b = rows15[i], rows1h[i]
        if pd.isna(a.get("e50")) or pd.isna(b.get("e50")):
            continue
        res = decide(f5.iloc[i - cfg.lookback:i + 1], a, b, cfg)
        if res["side"]:
            out.append({"known": f5.at[i, "known"], **res})
    return out


def simulate(sig, t, o, h, lo, c, st15, start_balance, spread, slip, ladder: bool, lot_cap=1.28, step=2.0,
             max_adds=3, max_min=30, cooldown=30, leverage=2000.0) -> dict:
    idx = pd.DatetimeIndex(t)
    acc = Account(start_balance, spread, slip, leverage)
    lot, cycles, trades_r, sides = 0.01, [], [], {1: 0, -1: 0}
    free_at = idx[0]
    blown = None
    for s in sig:
        if s["known"] < free_at:
            continue
        i = int(idx.searchsorted(s["known"]))
        if i >= len(o) or idx[i] - s["known"] > pd.Timedelta(minutes=5):
            continue
        d = s["side"]
        first = lot if ladder else 0.01
        while first > 0.01 and not acc.can_open(first, o[i]):
            first = max(0.01, round(first / 2, 2))
        if acc.balance <= 0 or not acc.can_open(first, o[i]):
            blown = str(idx[i])
            break
        risk = abs(s["tp"] - s["stop"]) / 3                                # tp - stop = 3 x risk at rr 2
        stop, tp = o[i] - d * risk, o[i] + d * 2 * risk
        acc.open(d, first, o[i])
        sides[d] += 1
        start_bal, adds, prev, last_lots = acc.balance, 0, o[i], first
        end_t, j, exit_px, why = idx[i] + pd.Timedelta(minutes=max_min), i, None, "time"
        while j < len(o) and idx[j] < end_t:
            adverse, favour = (lo[j], h[j]) if d == 1 else (h[j], lo[j])
            if acc.stopped_out(adverse):
                acc.close_all(adverse)
                blown = str(idx[j])
                break
            if (adverse - stop) * d <= 0:
                exit_px, why = stop, "stop"
                break
            while ladder and adds < max_adds:
                lvl = o[i] + d * step * (adds + 1)
                if (favour - lvl) * d < 0 or (tp - lvl) * d <= 0:
                    break
                nxt = round(last_lots * 2, 2)
                adds += 1
                if acc.can_open(nxt, lvl):
                    acc.open(d, nxt, lvl)
                    last_lots = nxt
                    stop, prev = prev, lvl
            if (favour - tp) * d >= 0:
                exit_px, why = tp, "target"
                break
            if st15[j] == -d:
                exit_px, why = c[j], "trend changed"
                break
            j += 1
        if blown:
            cycles.append(-start_bal)
            break
        if exit_px is None:
            j = min(j, len(o) - 1)
            exit_px = c[j]
        pnl = acc.close_all(exit_px)
        cycles.append(pnl)
        trades_r.append(pnl / (risk * 100 * first) if not ladder else 0.0)
        if ladder:
            lot = round(min(lot * 2, lot_cap), 2) if pnl > 0 else 0.01
        free_at = idx[min(j, len(idx) - 1)] + pd.Timedelta(minutes=cooldown if pnl <= 0 else 1)
    cy = np.asarray(cycles)
    out = {"start_balance": start_balance, "final_balance": round(float(acc.balance), 2), "blown_at": blown,
           "cycles": int(len(cy)), "buys": sides[1], "sells": sides[-1],
           "win_pct": round(100 * float((cy > 0).mean()), 1) if len(cy) else None,
           "net_usd": round(float(cy.sum()), 2) if len(cy) else 0.0}
    if not ladder and trades_r:
        r = np.asarray(trades_r)
        out.update(avg_r=round(float(r.mean()), 3), t_stat=round(float(r.mean() / (r.std(ddof=1) / math.sqrt(len(r)))), 2))
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--spread", type=float, default=0.24)
    ap.add_argument("--slippage", type=float, default=0.05)
    ap.add_argument("--out", default="scalp_trend")
    a = ap.parse_args(argv)
    m1 = load_history("XAUUSD", "1m", "dukascopy").sort_values("timestamp").reset_index(drop=True)
    cfg = SignalCfg()
    f5, f15, r15, r1h = prepare(m1)
    sig = signals(f5, r15, r1h, cfg)
    t = m1["timestamp"].to_numpy()
    st15 = pd.merge_asof(pd.DataFrame({"known": pd.DatetimeIndex(m1["timestamp"])}), f15[["known", "st_trend"]],
                         on="known", direction="backward")["st_trend"].fillna(0).to_numpy()
    arr = (m1["open"].to_numpy(), m1["high"].to_numpy(), m1["low"].to_numpy(), m1["close"].to_numpy())
    # the old rule: how often it traded against the 15m structure
    ot = old_trend(m1)
    slots = (pd.DatetimeIndex(m1["timestamp"]).minute % 5 == 0) & (ot != 0)
    old_against = float(np.mean(st15[slots] == -ot[slots])) if slots.any() else None
    out = {"meta": {"spread": a.spread, "slippage": a.slippage, "data": f"{m1.timestamp.iloc[0]} .. {m1.timestamp.iloc[-1]}",
                    "signals": len(sig), "old_rule_against_15m_structure_pct": round(100 * old_against, 1)}, "runs": {}}
    print(f"signals {len(sig)}; old rule against the 15m structure {100 * old_against:.1f}% of its entry checks", flush=True)
    for name, ladder in (("analysis_fixed_0.01", False), ("requested_ladder", True)):
        for b in (1000.0, 10000.0):
            r = simulate(sig, t, *arr, st15, b, a.spread, a.slippage, ladder)
            out["runs"][f"{name}_${b:g}"] = r
            print(f"{name:22s} ${b:>6g}: {r}", flush=True)
    (REPORTS_DIR / "studies" / f"{a.out}.json").write_text(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()
