"""
Have the markets changed since January 2025? Every daily strategy's record before and since a cut date.

  python -m app.research.since_2025                  (cut 2025-01-20, the US presidential inauguration)
  python -m app.research.since_2025 --cut 2025-07-01

Nothing is re-optimised: these are the trades the strategies already took in their history studies, after costs.
  * Daily trend-following (the PROVEN strategy) on gold, BTC and ETH: every trade
    (reports/studies/portfolio_trades_<market>.json), split at the exact cut date, by direction and half-year.
  * The daily assistant on 11 markets (forex, yen crosses, gold, oil, US indices, crypto): its per-quarter record
    (reports/studies/assistant_*_1d.json), split at the quarter of the cut date.
Statistics: average R with a 95 % bootstrap range (trades resampled; quarters resampled for the 11-market table),
and for single trades a permutation p-value for "the average R changed". With about two years since the cut, the
ranges are wide: a difference is called real only when the range excludes zero or the p-value is below 0.05.

Verdict per market, from the period since the cut:
  HOLDING_UP   average R above zero
  WEAKER       average R at or below zero but its 95 % range still includes zero (could be bad luck)
  BROKEN       the whole 95 % range below zero
Writes reports/studies/since_2025.json. Caveat printed with it: the strategies were chosen on history that includes
these years, so this is a period split, not a true future test (the demo forward test is: docs/FORWARD_TEST.md).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from app.config import REPORTS_DIR

TREND_MARKETS = ("XAUUSD", "BTCUSD", "ETHUSD")
ASSISTANT_FILES = {
    "XAUUSD": "assistant_dukascopy_1d.json", "EURUSD": "assistant_eurusd_1d.json",
    "GBPUSD": "assistant_gbpusd_1d.json", "USDJPY": "assistant_usdjpy_1d.json", "EURJPY": "assistant_eurjpy_1d.json",
    "GBPJPY": "assistant_gbpjpy_1d.json", "USOIL": "assistant_lightcmdusd_1d.json",
    "US500": "assistant_usa500idxusd_1d.json", "US100": "assistant_usatechidxusd_1d.json",
    "BTCUSD": "assistant_btcusd_1d.json", "ETHUSD": "assistant_ethusd_1d.json",
}
CUT = "2025-01-20"
DRAWS = 5000


def bootstrap_mean(x, rng, draws: int = DRAWS, weights=None) -> list[float] | None:
    """95 % range of the (weighted) mean by resampling the items."""
    x = np.asarray(x, float)
    if len(x) < 3:
        return None
    w = np.ones(len(x)) if weights is None else np.asarray(weights, float)
    idx = rng.integers(0, len(x), (draws, len(x)))
    ww = w[idx]
    means = (x[idx] * ww).sum(1) / np.where(ww.sum(1) == 0, np.nan, ww.sum(1))
    lo, hi = np.nanpercentile(means, [2.5, 97.5])
    return [round(float(lo), 3), round(float(hi), 3)]


def permutation_p(a, b, rng, draws: int = DRAWS) -> float | None:
    """Two-sided p-value that the average R differs between the two periods."""
    a, b = np.asarray(a, float), np.asarray(b, float)
    if len(a) < 3 or len(b) < 3:
        return None
    observed = abs(a.mean() - b.mean())
    pool = np.concatenate([a, b])
    hits = 0
    for _ in range(draws):
        rng.shuffle(pool)
        if abs(pool[: len(a)].mean() - pool[len(a):].mean()) >= observed - 1e-12:
            hits += 1
    return round(hits / draws, 3)


def summarise(r, rng) -> dict:
    r = np.asarray(r, float)
    if not len(r):
        return {"trades": 0}
    gains, losses = r[r > 0].sum(), -r[r < 0].sum()
    eq = np.cumsum(r)
    streak = best = 0
    for v in r:
        streak = streak + 1 if v < 0 else 0
        best = max(best, streak)
    return {"trades": int(len(r)), "win_rate_pct": round(100 * float((r > 0).mean()), 1),
            "avg_r": round(float(r.mean()), 3), "avg_r_ci95": bootstrap_mean(r, rng), "total_r": round(float(r.sum()), 1),
            "profit_factor": round(float(gains / losses), 2) if losses else None,
            "max_drawdown_r": round(float((eq - np.maximum.accumulate(np.maximum(eq, 0))).min()), 1),
            "max_losing_streak": int(best)}


def verdict(since: dict) -> str:
    if not since.get("trades"):
        return "NO_TRADES"
    ci = since.get("avg_r_ci95")
    if since["avg_r"] > 0:
        return "HOLDING_UP"
    if ci and ci[1] < 0:
        return "BROKEN"
    return "WEAKER"


def half_year(ts: str) -> str:
    return f"{ts[:4]}H{1 if ts[5:7] < '07' else 2}"


def trend_split(trades: list[dict], cut: str, rng) -> dict:
    trades = sorted(trades, key=lambda t: t["entry_time"])
    before = [t for t in trades if t["entry_time"][:10] < cut]
    since = [t for t in trades if t["entry_time"][:10] >= cut]
    out = {"first_trade": trades[0]["entry_time"][:10] if trades else None,
           "last_trade": trades[-1]["entry_time"][:10] if trades else None,
           "before": summarise([t["r"] for t in before], rng), "since": summarise([t["r"] for t in since], rng),
           "p_value_changed": permutation_p([t["r"] for t in before], [t["r"] for t in since], rng),
           "by_direction": {}, "since_by_half_year": {}}
    for side in ("BUY", "SELL"):
        out["by_direction"][side] = {
            "before": summarise([t["r"] for t in before if t["side"] == side], rng),
            "since": summarise([t["r"] for t in since if t["side"] == side], rng)}
    halves: dict[str, list[float]] = {}
    for t in since:
        halves.setdefault(half_year(t["entry_time"]), []).append(t["r"])
    out["since_by_half_year"] = {k: {"trades": len(v), "avg_r": round(float(np.mean(v)), 3),
                                     "total_r": round(float(np.sum(v)), 1)} for k, v in sorted(halves.items())}
    out["verdict"] = verdict(out["since"])
    return out


def quarter_of(cut: str) -> str:
    return f"{cut[:4]}Q{(int(cut[5:7]) - 1) // 3 + 1}"


def quarterly_split(by_quarter: dict, cut: str, rng) -> dict:
    cq = quarter_of(cut)

    def agg(qs):
        n = sum(q["trades"] for q in qs)
        if not n:
            return {"trades": 0}
        er = [q["expectancy_r"] for q in qs]
        w = [q["trades"] for q in qs]
        return {"trades": int(n), "avg_r": round(float(np.average(er, weights=w)), 3),
                "win_rate_pct": round(float(np.average([q["win_rate_pct"] for q in qs], weights=w)), 1),
                "avg_r_ci95": bootstrap_mean(er, rng, weights=w), "quarters": len(qs)}
    before = [v for k, v in by_quarter.items() if k < cq and v.get("trades")]
    since = [v for k, v in by_quarter.items() if k >= cq and v.get("trades")]
    out = {"split_quarter": cq, "before": agg(before), "since": agg(since)}
    out["verdict"] = verdict(out["since"])
    return out


def run(cut: str = CUT, reports: Path = REPORTS_DIR, seed: int = 2025) -> dict:
    rng = np.random.default_rng(seed)
    studies = reports / "studies"
    res = {"cut": cut, "seed": seed,
           "caveat": ("The strategies were chosen on history that includes these years: this compares two periods of "
                      "the same backtest, it is not a true future test. The demo forward test is (docs/FORWARD_TEST.md)."),
           "trend_following": {}, "assistant": {}}
    for m in TREND_MARKETS:
        f = studies / f"portfolio_trades_{m}.json"
        if f.exists():
            res["trend_following"][m] = trend_split(json.loads(f.read_text())["trades"], cut, rng)
    for m, name in ASSISTANT_FILES.items():
        f = studies / name
        if f.exists():
            d = json.loads(f.read_text())
            res["assistant"][m] = quarterly_split(d["by_quarter"], cut, rng) | {
                "last_data": str(d["meta"].get("last_decision", ""))[:10]}
    return res


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--cut", default=CUT, help="first day of the recent period (YYYY-MM-DD)")
    a = ap.parse_args()
    res = run(a.cut)
    out = REPORTS_DIR / "studies" / ("since_2025.json" if a.cut == CUT else f"since_{a.cut}.json")
    out.write_text(json.dumps(res, indent=1))
    print(f"Before vs since {a.cut} (average R per trade after costs; 95 % range in brackets)\n")
    for m, v in res["trend_following"].items():
        b, s = v["before"], v["since"]
        print(f"  trend-following {m}: before {b['trades']} trades {b['avg_r']:+.3f}R | since {s['trades']} trades "
              f"{s['avg_r']:+.3f}R {s['avg_r_ci95']} p={v['p_value_changed']} -> {v['verdict']}")
    for m, v in res["assistant"].items():
        b, s = v["before"], v["since"]
        print(f"  assistant {m:7s}: before {b.get('trades', 0)} {b.get('avg_r', 0):+.3f}R | since "
              f"{s.get('trades', 0)} {s.get('avg_r', 0):+.3f}R {s.get('avg_r_ci95')} -> {v['verdict']}")
    print(f"\n{res['caveat']}\nWritten: {out}")


if __name__ == "__main__":
    main()
