"""
Historical formation memory and backtest (local candles; nothing invented).

Scan: at every candle where a swing is confirmed, formations.detect(ctx, i) sees only pivots known at i. Each NEW,
non-provisional formation is recorded once, at that row (its detection time). Its outcome is then LABELLED from later
candles with the same breakout.walk the live decision uses:
  AGGRESSIVE     entry at the close of the qualifying breakout candle
  CONSERVATIVE   entry at the close of the held retest (within 10 candles of the breakout)
  plan           plan.build with only the candles up to the entry (structural stop, TP1 = measured move)
  outcome        WIN = TP1 before the stop within HORIZON candles; LOSS = stop first (a candle touching both = LOSS);
                 TIMEOUT = the close after HORIZON candles. In R from the fill; minus the assumed cost.
  not traded     no breakout (EXPIRED), invalidated / failed before entry, no retest, or R:R below the minimum.
Comparable look-ups only use cases whose outcome was known by the decision time (`resolved` <= now). Fewer than 30
cases = not reliable (shown for information only). Nothing here changes a live parameter.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import numpy as np
import pandas as pd

from app.config import DATA_DIR, REPORTS_DIR
from app.news.perf.assess import mean_ci, wilson

HORIZON = 60
MIN_N = 30
COST = {"XAUUSD": 0.24 + 2 * 0.05}


def _outcome(ctx, e: int, side: int, fill: float, stop: float, tp: float, horizon: int) -> dict:
    H, L, C = (ctx.f[x].to_numpy(float) for x in ("high", "low", "close"))
    risk = side * (fill - stop)
    res, mfe, mae, bars, end = "TIMEOUT", 0.0, 0.0, horizon, min(len(C) - 1, e + horizon)
    for k in range(e + 1, end + 1):
        fav = (H[k] - fill) if side == 1 else (fill - L[k])
        adv = (fill - L[k]) if side == 1 else (H[k] - fill)
        mfe, mae = max(mfe, fav / risk), max(mae, adv / risk)
        if (L[k] <= stop) if side == 1 else (H[k] >= stop):
            res, bars = "LOSS", k - e
            break
        if (H[k] >= tp) if side == 1 else (L[k] <= tp):
            res, bars = "WIN", k - e
            break
    else:
        bars = end - e
    gross = (side * (tp - fill) / risk) if res == "WIN" else -1.0 if res == "LOSS" else side * (C[end] - fill) / risk
    return {"result": res, "bars": int(bars), "gross_r": round(float(gross), 3), "mfe_r": round(float(mfe), 3),
            "mae_r": round(float(mae), 3), "exit_index": int(e + bars)}


def build_memory(df: pd.DataFrame, tf: str, symbol: str = "XAUUSD", cfg=None) -> list[dict]:
    from app.assistant.context import build
    from app.market.candlestick_intelligence.memory import _htf_trend
    from app.market.candlestick_intelligence.plan import TF_MIN
    from app.market.chart_patterns.breakout import walk
    from app.market.chart_patterns.decision import RETEST_WINDOW
    from app.market.chart_patterns.formations import detect, prior_trend
    from app.market.chart_patterns.geometry import Cfg, atr_at
    from app.market.chart_patterns.plan import build as build_plan
    cfg = cfg or Cfg()
    df = df.reset_index(drop=True).copy()
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
    ctx = build(df, tf)
    m = len(df)
    bm = TF_MIN[tf]
    h4 = _htf_trend(df, "4h", bm) if bm < 240 else pd.Series(0, index=df.index)
    ts = df["timestamp"]
    cost = COST.get(symbol, 0.0)
    seen, out = set(), []
    rows = np.flatnonzero((ctx.ph_conf >= 0) | (ctx.pl_conf >= 0))
    for i in rows:
        if i < 150:
            continue
        for f in detect(ctx, int(i), cfg):
            if f.provisional or f.key in seen:
                continue
            seen.add(f.key)
            a = atr_at(ctx, int(i))
            last = min(m - 1, f.end + cfg.expiry + RETEST_WINDOW + 2)
            full = walk(ctx, f, last, cfg)
            pt = prior_trend(ctx, f.start, a)
            rec = {"symbol": symbol, "pattern": f.name, "family": f.family, "bias": f.bias, "tf": tf,
                   "detected": ts.iat[int(i)].isoformat(), "start": ts.iat[f.start].isoformat(),
                   "geometry": {"height_atr": round(f.height / a, 2), "duration": f.end - f.start,
                                "pivots": len(f.pivots), "quality": f.quality},
                   "prior_trend": pt, "h4": int(h4.iat[int(i)]), "final_state": full["state"],
                   "breakout_direction": full["direction"], "cost_assumed": cost, "styles": {}}
            bo = full.get("breakout")
            resolved = ts.iat[min(m - 1, (full.get("ended_at") or last))].isoformat()
            for style in ("AGGRESSIVE", "CONSERVATIVE"):
                r = {"traded": False}
                if bo:
                    ent = bo if style == "AGGRESSIVE" else full.get("retest")
                    if ent and (style == "AGGRESSIVE" or ent["index"] - bo["index"] <= RETEST_WINDOW):
                        st_e = walk(ctx, f, ent["index"], cfg)
                        if st_e["state"] == "CONFIRMED":
                            p = build_plan(f, st_e, ctx, 0.0, style, atr_at(ctx, ent["index"]), tf, None, cfg.validity)
                            if p and not p["problems"]:
                                side = 1 if p["side"] == "BUY" else -1
                                fill = ent["close"]
                                if side * (fill - p["stop_loss"]) > 0:
                                    o = _outcome(ctx, ent["index"], side, fill, p["stop_loss"], p["take_profit"][0], HORIZON)
                                    risk = side * (fill - p["stop_loss"])
                                    r = {"traded": True, "side": p["side"], "entry_time": ts.iat[ent["index"]].isoformat(),
                                         "entry": round(fill, 3), "stop": p["stop_loss"], "target": p["take_profit"][0],
                                         "planned_rr": p["risk_reward"], **o,
                                         "net_r": round(o["gross_r"] - cost / risk, 3),
                                         "h4_agrees": int(h4.iat[ent["index"]]) * side,
                                         "resolved": ts.iat[min(m - 1, o["exit_index"])].isoformat()}
                                    r.pop("exit_index")
                            elif p:
                                r["why_not"] = ",".join(p["problems"])
                    else:
                        r["why_not"] = "no retest" if style == "CONSERVATIVE" else "no entry"
                else:
                    r["why_not"] = full["state"].lower()
                r.setdefault("resolved", resolved)
                rec["styles"][style] = r
            out.append(rec)
    return out


def path(symbol: str, tf: str) -> Path:
    return DATA_DIR / "chart_patterns" / f"memory_{symbol}_{tf}.json.gz"


def save(ev: list[dict], symbol: str, tf: str) -> Path:
    p = path(symbol, tf)
    p.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(p, "wt") as fh:
        json.dump(ev, fh)
    return p


def load(symbol: str, tf: str) -> list[dict]:
    try:
        with gzip.open(path(symbol, tf), "rt") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return []


def stats(trades: list[dict]) -> dict:
    n = len(trades)
    w = sum(t["result"] == "WIN" for t in trades)
    lo = sum(t["result"] == "LOSS" for t in trades)
    return {"n": n, "wins": w, "losses": lo, "timeouts": n - w - lo,
            "win_rate": {"value": round(w / n, 3) if n else None, "ci95": wilson(w, n)},
            "avg_favourable_r": round(float(np.mean([t["mfe_r"] for t in trades])), 3) if n else None,
            "avg_adverse_r": round(float(np.mean([t["mae_r"] for t in trades])), 3) if n else None,
            "expectancy_r": mean_ci([t["net_r"] for t in trades]), "reliable": n >= MIN_N}


def comparable(events: list[dict], pattern: str, tf: str, direction: str | None, prior_rel: int | None,
               before: str | None = None, style: str = "CONSERVATIVE") -> dict:
    """Past formations like this one whose outcome was known by `before`: same pattern, timeframe, breakout direction
    and prior trend relative to it (with / against / none)."""
    xs = []
    for e in events:
        if e["pattern"] != pattern or e["tf"] != tf:
            continue
        r = e["styles"].get(style) or {}
        if before is not None and r.get("resolved", e["detected"]) > before:
            continue
        if direction and e.get("breakout_direction") and e["breakout_direction"] != direction:
            continue
        if prior_rel is not None and e.get("breakout_direction"):
            s = 1 if e["breakout_direction"] == "UP" else -1
            if e["prior_trend"] * s != prior_rel:
                continue
        xs.append(e)
    trades = [e["styles"][style] for e in xs if (e["styles"].get(style) or {}).get("traded")]
    st = stats(trades)
    states = {}
    for e in xs:
        states[e["final_state"]] = states.get(e["final_state"], 0) + 1
    st.update(formations=len(xs), outcome_of_formations=states,
              query={"pattern": pattern, "timeframe": tf, "breakout_direction": direction,
                     "prior_trend_vs_breakout": prior_rel, "style": style})
    if st["n"] < MIN_N:
        st["limitation"] = (f"only {st['n']} comparable traded case(s) (fewer than {MIN_N}): no reliable historical "
                            "rate - shown for information only")
    st["note"] = f"mid candles; cost assumed; WIN = measured-move TP1 before the structural stop within {HORIZON} candles"
    return st


def report(symbol: str = "XAUUSD", tfs: tuple[str, ...] = ("15m", "1h")) -> dict:
    out = {"symbol": symbol, "method": __doc__.strip().split("\n\n")[1], "timeframes": {}}
    for tf in tfs:
        p = DATA_DIR / "candles" / "dukascopy" / f"{symbol}_{tf}.csv.gz"
        if not p.exists():
            continue
        df = pd.read_csv(p)
        if tf == "1h":
            df = df.iloc[-60000:]
        ev = build_memory(df, tf, symbol)
        save(ev, symbol, tf)
        cut = ev[int(len(ev) * 0.6)]["detected"] if ev else None
        pats = {}
        for name in sorted({e["pattern"] for e in ev}):
            xs = [e for e in ev if e["pattern"] == name]
            row = {"formations": len(xs), "final_states": {}}
            for e in xs:
                row["final_states"][e["final_state"]] = row["final_states"].get(e["final_state"], 0) + 1
            for style in ("AGGRESSIVE", "CONSERVATIVE"):
                tr = [e["styles"][style] for e in xs if e["styles"][style].get("traded")]
                dev = [e["styles"][style] for e in xs if e["styles"][style].get("traded") and e["detected"] < cut]
                evl = [e["styles"][style] for e in xs if e["styles"][style].get("traded") and e["detected"] >= cut]
                row[style] = {"all": stats(tr), "development": stats(dev), "evaluation": stats(evl)}
            pats[name] = row
        out["timeframes"][tf] = {"candles": len(df), "first": str(df["timestamp"].iloc[0]),
                                 "last": str(df["timestamp"].iloc[-1]), "formations": len(ev), "split_at": cut,
                                 "patterns": pats}
    dest = REPORTS_DIR / "studies" / "chart_patterns.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(out, indent=1, default=str))
    return out


if __name__ == "__main__":
    import time
    t0 = time.time()
    r = report()
    for tf, x in r["timeframes"].items():
        print(f"\n{tf}: {x['candles']} candles, {x['formations']} formations ({x['first']} .. {x['last']})")
        print(f"{'pattern':28s} {'forms':>5s} {'style':>12s} {'n':>4s} {'win%':>6s} {'E(R)':>7s}  95% CI")
        for name, row in x["patterns"].items():
            for style in ("AGGRESSIVE", "CONSERVATIVE"):
                s = row[style]["all"]
                e = s["expectancy_r"]
                wr = s["win_rate"]["value"]
                wr_s = "" if wr is None else f"{100 * wr:5.1f}"
                e_s = "" if e.get("mean") is None else f"{e['mean']:+.3f}"
                print(f"{name:28s} {row['formations']:5d} {style:>12s} {s['n']:4d} {wr_s:>6s} {e_s:>7s}  {e.get('ci95')}")
    print(f"\n{time.time() - t0:.0f} s")
