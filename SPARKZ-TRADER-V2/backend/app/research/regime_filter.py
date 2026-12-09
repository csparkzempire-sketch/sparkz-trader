"""
Does the hybrid selector's market regime improve the daily robots? Tested on their own trades before it may veto any.

  python -m app.research.regime_filter

Trades: the gold, BTC and ETH daily robots' history-study trades (reports/studies/portfolio_trades_*.json, after
costs). For each trade, the regime (app/hybrid/regime.py) is read on the last daily candle closed before the entry
(daily candles built from Dukascopy 1h, UTC days, as in the study). News is not part of this test (no historical
calendar).

Filters, fixed before looking at the results:
  with_regime   keep a trade only if the regime points the same way (STRONG/WEAK BULLISH for a BUY, BEARISH for a SELL)
  avoid_bad     drop trades taken in HIGH_VOLATILITY, RANGING or UNCERTAIN regimes
  strong_only   keep only trades with a STRONG regime in their direction

Validation: chronological split per market (first 60 % of trades in-sample, last 40 % out-of-sample) and walk-forward
windows of 3 calendar years. A filter is ADOPTED only if, pooled over the three markets, it has a higher average R AND
at least the same total R as no filter both in-sample and out-of-sample (removing trades must not cost money), and
is positive in at least as many walk-forward windows. Otherwise the regime stays advisory (shown and recorded, never
blocking). Writes reports/studies/regime_filter.json.
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

from app.assistant.context import build, resample
from app.config import REPORTS_DIR
from app.hybrid.regime import DIRECTION, classify
from app.market.history import load_history

MARKETS = ("XAUUSD", "BTCUSD", "ETHUSD")
BAD = {"HIGH_VOLATILITY", "RANGING", "UNCERTAIN"}
FILTERS = {
    "none": lambda reg, d: True,
    "with_regime": lambda reg, d: DIRECTION.get(reg) == d,
    "avoid_bad": lambda reg, d: reg not in BAD,
    "strong_only": lambda reg, d: reg == ("STRONG_BULLISH" if d == 1 else "STRONG_BEARISH"),
}


def daily_context(symbol: str):
    h = load_history(symbol, "1h", "dukascopy").sort_values("timestamp").reset_index(drop=True)
    h["timestamp"] = pd.to_datetime(h["timestamp"], utc=True)
    d = resample(h, "1d")
    d = d[d["timestamp"] + pd.Timedelta(days=1) <= h["timestamp"].iloc[-1] + pd.Timedelta(hours=1)]   # closed days
    return build(d.reset_index(drop=True), "1d")


def label_trades(symbol: str) -> pd.DataFrame:
    trades = json.load(open(REPORTS_DIR / "studies" / f"portfolio_trades_{symbol}.json"))["trades"]
    ctx = daily_context(symbol)
    close_times = (ctx.f["timestamp"] + pd.Timedelta(days=1)).dt.tz_convert(None).to_numpy()
    rows = []
    for t in trades:
        t0 = pd.Timestamp(t["entry_time"]).tz_convert(None).to_datetime64()
        i = int(np.searchsorted(close_times, t0, side="right")) - 1
        if i < 220:
            continue
        reg = classify(ctx, i)["regime"]
        rows.append({"time": t["entry_time"], "d": 1 if t["side"] == "BUY" else -1, "r": t["r"], "regime": reg,
                     "market": symbol})
    return pd.DataFrame(rows)


def stats(r: pd.Series) -> dict:
    if not len(r):
        return {"trades": 0, "total_r": 0.0, "avg_r": None}
    return {"trades": int(len(r)), "total_r": round(float(r.sum()), 1), "avg_r": round(float(r.mean()), 3)}


def run() -> dict:
    df = pd.concat([label_trades(m) for m in MARKETS], ignore_index=True)
    df["time"] = pd.to_datetime(df["time"], utc=True)
    df = df.sort_values("time").reset_index(drop=True)
    df["part"] = "in"
    for m in MARKETS:                                   # chronological 60 / 40 split inside each market
        idx = df.index[df["market"] == m]
        df.loc[idx[int(len(idx) * 0.6):], "part"] = "out"
    df["window"] = (df["time"].dt.year // 3) * 3
    out: dict = {"by_regime": {}, "filters": {}, "markets": {}}
    for reg, g in df.groupby("regime"):
        out["by_regime"][reg] = {**stats(g["r"]),
                                 "with_direction": stats(g[g.apply(lambda x: DIRECTION.get(x.regime) == x.d, axis=1)]["r"]),
                                 "against_direction": stats(g[g.apply(lambda x: DIRECTION.get(x.regime) == -x.d, axis=1)]["r"])}
    for name, keep in FILTERS.items():
        k = df[df.apply(lambda x: keep(x.regime, x.d), axis=1)]
        wins = {str(w): stats(g["r"]) for w, g in k.groupby("window")}
        out["filters"][name] = {"all": stats(k["r"]), "in_sample": stats(k[k.part == "in"]["r"]),
                                "out_of_sample": stats(k[k.part == "out"]["r"]), "windows": wins,
                                "positive_windows": sum(1 for v in wins.values() if (v["avg_r"] or 0) > 0),
                                "by_market": {m: stats(k[k.market == m]["r"]) for m in MARKETS}}
    base = out["filters"]["none"]
    verdict = {}
    for name, f in out["filters"].items():
        if name == "none":
            continue
        ok = all((f[p]["avg_r"] or -9) > (base[p]["avg_r"] or 0) and f[p]["total_r"] >= base[p]["total_r"]
                 for p in ("in_sample", "out_of_sample")) and f["positive_windows"] >= base["positive_windows"]
        verdict[name] = "ADOPTED" if ok else "NOT ADOPTED"
    out["verdict"] = verdict
    out["rule"] = ("adopted only if avg R is higher AND total R is not lower than no filter, in-sample and "
                   "out-of-sample, with at least as many positive 3-year windows")
    out["trades_labelled"] = int(len(df))
    return out


def main() -> None:
    out = run()
    p = REPORTS_DIR / "studies" / "regime_filter.json"
    p.write_text(json.dumps(out, indent=2, default=str))
    print("trades", out["trades_labelled"])
    for reg, v in sorted(out["by_regime"].items(), key=lambda kv: -kv[1]["trades"]):
        print(f"  {reg:16s} {v['trades']:4d} avg {v['avg_r']}  with-dir {v['with_direction']}  against {v['against_direction']}")
    for name, f in out["filters"].items():
        print(f"{name:12s} all {f['all']}  IS {f['in_sample']}  OOS {f['out_of_sample']}  +windows {f['positive_windows']}/{len(f['windows'])}")
    print("verdict", out["verdict"])
    print("saved", p)


if __name__ == "__main__":
    main()
