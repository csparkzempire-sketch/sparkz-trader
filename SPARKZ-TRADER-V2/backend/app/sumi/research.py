"""
SUMI - research (python -m app.sumi.research). Reads local candles and stored results only; writes
reports/sumi/comparison.json. Never changes a live setting.

Part 1 - comparison on XAUUSD, Sep 2016 - Oct 2026, the same costs (spread + 2 x slippage):
  A  existing validated strategy: the daily assistant robot's stored trades (reports/studies/portfolio_trades_XAUUSD
     .json, net of its costs), restricted to the same period
  B  quantitative engine alone (out-of-sample model, and the deterministic trend rule)      - 1h simulator
  C  candlestick + chart-pattern engines                                                     - 1h simulator
  D  economic-news engine: the recorded news-performance events (too few to trade-test: reported as such)
  E  the unified system: final BUY / SELL only from the eligible strategy (so its trades are A's trades, minus safety /
     risk refusals), plus two ablations that the unified layer could have used but does NOT adopt unless they help:
       E_consensus_filter   A's trades kept only when no more evidence groups oppose than support at entry
       E_shadow_composite   1h trades when at least two of groups A / B / C agree and none opposes (a combination
                            of weak engines - tested to make sure it is not promoted on hope)
Part 2 - shadow replay: the full orchestrator run on historical snapshots (Jan - Sep 2025, twice a day), decisions
recorded and the shadow signals' outcomes measured from the following candles.
"""

from __future__ import annotations

import json
import time

import numpy as np
import pandas as pd

from app.config import DATA_DIR, REPORTS_DIR
from app.news.perf.assess import mean_ci

OUT = REPORTS_DIR / "sumi"


def stats(r: list[float], years: float, stop_exits: int | None = None, cost_r: list[float] | None = None) -> dict:
    if not r:
        return {"trades": 0}
    x = np.array(r, float)
    eq = np.cumsum(x)
    dd = float(np.max(np.maximum.accumulate(np.r_[0, eq]) - np.r_[0, eq]))
    w, l_ = x[x > 0].sum(), -x[x < 0].sum()
    per_year = len(x) / years if years > 0 else None
    sharpe = float(x.mean() / x.std(ddof=1) * np.sqrt(per_year)) if len(x) > 2 and x.std(ddof=1) > 0 and per_year else None
    out = {"trades": len(x), "per_year": round(per_year, 1) if per_year else None, "win_rate": round(float((x > 0).mean()), 3),
           "expectancy_r": mean_ci(x.tolist()), "profit_factor": round(float(w / l_), 3) if l_ > 0 else None,
           "total_r": round(float(x.sum()), 1), "max_drawdown_r": round(dd, 1),
           "sharpe_annualised_from_trades": round(sharpe, 2) if sharpe is not None else None}
    if stop_exits is not None:
        out["false_signal_share"] = round(stop_exits / len(x), 3)
    if cost_r is not None:
        out["directional_accuracy"] = round(float(np.mean(x + np.array(cost_r) > 0)), 3)
        out["cost_r_total"] = round(float(np.sum(cost_r)), 1)
    return out


def part1() -> dict:
    from app.quant import research as QR
    from app.quant.features import compute
    t0 = time.time()
    df = QR.load("XAUUSD", "1h")
    f = compute(df)
    fs = QR.forecast_study("XAUUSD", "1h", 8, f, "year", "2012-01-01", heavy=False)
    base, sets, start, end, years = QR.comparison(f, fs["extra"]["oos"], return_sets=True)
    cost = QR.cost_of("XAUUSD")
    reg = QR.regime_vec(f)
    t_start, t_end = f["timestamp"].iat[start], f["timestamp"].iat[-1]
    res = {"period": [str(t_start), str(t_end)], "years": round(years, 2), "cost_per_trade_price": cost,
           "execution": base["execution"]}

    def sim(name, sigs):
        tr = QR.simulate(f, sigs, cost, start, end)
        s = stats([t["r"] for t in tr], years, sum(t["exit"] == "STOP" for t in tr), [t["cost_r"] for t in tr])
        s["by_regime"] = QR.summary(tr, years).get("by_regime") if tr else {}
        res[name] = s
        return tr
    # A: the validated daily strategy's stored trades
    A = json.loads((REPORTS_DIR / "studies" / "portfolio_trades_XAUUSD.json").read_text())["trades"]
    A = [t for t in A if t_start <= pd.Timestamp(t["entry_time"]) <= t_end]
    pos = pd.Series(np.arange(len(f)), index=f["timestamp"])
    ia = [int(pos.index.searchsorted(pd.Timestamp(t["entry_time"]))) for t in A]
    a_r = [t["r"] for t in A]
    res["A_validated_daily_strategy"] = {**stats(a_r, years, sum(t["exit_reason"].startswith("STOP") for t in A)),
                                         "source": "stored trades of the daily robot (its own cost model)",
                                         "by_regime": _by(a_r, [reg[min(k, len(reg) - 1)] for k in ia])}
    sim("B_quant_model", sets["B_quant_model"])
    sim("B_quant_rule", sets["B_quant_rule"])
    sim("C_candles_and_chart_patterns", sets["C_candles_and_chart_patterns"])
    # D: news engine
    recs = []
    try:
        recs = [json.loads(x) for x in (REPORTS_DIR / "news_perf" / "records.jsonl").read_text().splitlines() if x.strip()]
    except OSError:
        pass
    res["D_economic_news"] = {"events_recorded": len(recs), "trades": 0,
                              "verdict": f"{len(recs)} recorded event(s): far below the 30 needed for a performance "
                                         "test - not comparable yet"}
    # groups at each 1h candle (for E)
    tz50, tz20, er, r2 = (f[k].to_numpy(float) for k in ("tz50", "tz20", "er50", "r2_50"))
    g_c = np.where((np.abs(tz50) >= 0.75), np.sign(tz50), 0)
    from app.assistant.context import build
    st = build(df[["timestamp", "open", "high", "low", "close"]], "1h").st["trend"].to_numpy()
    g_b = st.astype(float)
    g_a = np.zeros(len(f))
    for s in sets["C_candles_and_chart_patterns"]:
        if s["src"].startswith("candle:"):
            g_a[s["i"]:s["i"] + 8] = s["d"]                              # a candle signal stays a view for 8 hours
    for s in sets["C_candles_and_chart_patterns"]:
        if s["src"].startswith("chart:"):
            g_b[s["i"]] = s["d"]
    keep, drop = [], []
    for t, k in zip(A, ia):
        k = min(k, len(f) - 1) - 1
        d = 1 if t["side"] == "BUY" else -1
        votes = [g[k] for g in (g_a, g_b, g_c)]
        sup, opp = sum(v == d for v in votes), sum(v == -d for v in votes)
        (keep if opp <= sup else drop).append(t["r"])
    res["E_unified_final_decisions"] = {**res["A_validated_daily_strategy"],
                                        "note": "the unified layer passes the eligible strategy's signals through "
                                                "(evidence is shown, not a veto), so its trades are A's trades; safety "
                                                "and risk refusals are live-only checks with no historical record"}
    res["E_ablation_consensus_filter"] = {**stats(keep, years), "removed_trades": len(drop),
                                          "removed_trades_expectancy": mean_ci(drop),
                                          "adopted": False}
    comp = []
    for i in range(start, end - 1):
        v = [g_a[i], g_b[i], g_c[i]]
        for d in (1, -1):
            if sum(x == d for x in v) >= 2 and not any(x == -d for x in v):
                s_, t_ = QR._stops(f, i, d)
                comp.append({"i": i, "d": d, "stop": s_, "target": t_, "hold": 24, "src": "composite"})
    sim("E_ablation_shadow_composite_2_of_3_groups", comp)
    e_c = res["E_ablation_consensus_filter"].get("expectancy_r", {}).get("mean")
    a_m = res["A_validated_daily_strategy"]["expectancy_r"]["mean"]
    res["E_ablation_consensus_filter"]["adopted"] = False
    res["E_ablation_consensus_filter"]["verdict"] = (
        f"filtered expectancy {e_c} vs {a_m} unfiltered on the same period - not adopted: a filter fitted and judged on "
        "the same history is not out-of-sample evidence; it needs forward (shadow) confirmation first")
    res["seconds"] = round(time.time() - t0)
    return res


def _by(r, regimes) -> dict:
    out = {}
    for g in sorted(set(regimes)):
        x = [a for a, b in zip(r, regimes) if b == g]
        out[g] = {"n": len(x), **{k: v for k, v in mean_ci(x).items() if k != "n"}}
    return out


def part2(step_hours: int = 12, limit: int | None = None) -> dict:
    """Shadow replay: the real orchestrator on historical snapshots; nothing is traded."""
    from app.assistant.context import resample
    from app.sumi import snapshot as S
    from app.sumi.orchestrator import assess
    m1 = pd.read_csv(DATA_DIR / "candles/dukascopy/XAUUSD_1m.csv.gz")
    m1["timestamp"] = pd.to_datetime(m1["timestamp"], utc=True)
    h1 = pd.read_csv(DATA_DIR / "candles/dukascopy/XAUUSD_1h.csv.gz")
    h1["timestamp"] = pd.to_datetime(h1["timestamp"], utc=True)
    m15all = resample(m1, "15m")
    times = pd.date_range("2025-02-03 08:00", "2025-09-05 14:00", freq=f"{step_hours}h", tz="UTC")
    times = [t for t in times if t.weekday() < 5]
    if limit:
        times = times[:limit]
    recs, t0 = [], time.time()
    for now in times:
        a1 = m1[m1.timestamp < now]
        fr = {"1m": a1.tail(700), "5m": resample(a1.tail(4000), "5m"), "15m": m15all[m15all.timestamp < now].tail(800),
              "1h": h1[h1.timestamp < now].tail(1700), "4h": resample(h1[h1.timestamp < now].tail(4000), "4h"),
              "1d": resample(h1[h1.timestamp < now].tail(15000), "1d")}
        if not len(fr["1m"]):
            continue
        mid = float(fr["1m"]["close"].iat[-1])
        snap = S.build("XAUUSD", fr, now, quote={"bid": mid - 0.12, "ask": mid + 0.12, "mid": mid, "age_s": 1.0},
                       spread=0.24, news={"mode": "NORMAL", "reason": "historical replay: calendar not replayed"})
        a = assess(snap)
        recs.append({"time": str(now), "decision": a["decision"], "reason": a["reason_code"],
                     "lean": a["evidence"]["lean"], "groups": {g: v["direction"] for g, v in a["groups"].items()},
                     "shadow": a.get("shadow_signals") or [], "plan": a.get("plan"), "condition": a["condition"]["primary"]})
    # outcomes of shadow signals and final signals from the following 15m candles
    hi, lo, ts = m15all["high"].to_numpy(), m15all["low"].to_numpy(), m15all["timestamp"]
    outcomes = {}
    for r in recs:
        k = int(ts.searchsorted(pd.Timestamp(r["time"])))
        for s in r["shadow"]:
            pl = s.get("plan") or {}
            stop, tps = pl.get("stop_loss"), pl.get("take_profit") or []
            if stop is None or not tps or k >= len(hi):
                continue
            d = 1 if s["side"] == "BUY" else -1
            res = "OPEN"
            for j in range(k, min(len(hi), k + 32)):
                if (lo[j] <= stop) if d == 1 else (hi[j] >= stop):
                    res = "STOP"
                    break
                if (hi[j] >= tps[0]) if d == 1 else (lo[j] <= tps[0]):
                    res = "TARGET"
                    break
            outcomes.setdefault(s["engine"], []).append(res)
    dec = {}
    for r in recs:
        dec[r["decision"]] = dec.get(r["decision"], 0) + 1
    reasons = {}
    for r in recs:
        reasons[r["reason"]] = reasons.get(r["reason"], 0) + 1
    return {"runs": len(recs), "seconds": round(time.time() - t0), "decisions": dec, "reasons": reasons,
            "shadow_outcomes_8h": {k: {x: v.count(x) for x in ("TARGET", "STOP", "OPEN")} for k, v in outcomes.items()},
            "news_note": "the economic calendar was not replayed (no historical calendar store): news windows not applied",
            "records": recs[-40:]}


if __name__ == "__main__":
    import sys
    OUT.mkdir(parents=True, exist_ok=True)
    out = {"generated": pd.Timestamp.now(tz="UTC").isoformat(), "doc": __doc__.strip()}
    out["comparison"] = part1()
    print("part 1 done", out["comparison"]["seconds"], "s")
    out["shadow_replay"] = part2(limit=int(sys.argv[1]) if len(sys.argv) > 1 else None)
    print("part 2 done", out["shadow_replay"]["seconds"], "s")
    (OUT / "comparison.json").write_text(json.dumps(out, indent=1, default=str))
