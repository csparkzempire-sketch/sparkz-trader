"""
Historical pattern memory: every past occurrence of a directional pattern with the context it appeared in, and
what happened AFTERWARDS - used to answer "how did comparable setups behave?", never to make a past decision.

Context recorded at the pattern candle (from candles closed by then): location (AT_SUPPORT / AT_RESISTANCE /
MID_RANGE), trend of the setup timeframe, higher-timeframe agreement (H1 and H4 trend from resampled candles that
had CLOSED by the pattern's close), regime direction, volatility.

Outcome (later candles, labelling only): entry at the pattern close; one unit of risk R = 1 ATR; over the next
HORIZON candles, WIN when price reaches +1.5 R before -1 R, LOSS when -1 R comes first (a candle touching both
counts as a LOSS: conservative), otherwise TIMEOUT with the move at the end. Excursions (MFE / MAE) in ATR.
Net result in R after an ASSUMED cost (spread + slippage, default gold 0.24 + 2 x 0.05 USD) - these are mid
candles, so the cost is an assumption stated with every result.

"Comparable" = same pattern, same timeframe, same location bucket, same higher-timeframe agreement. Statistics
carry their sample size; below MIN_N comparable cases nothing is called reliable.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import numpy as np
import pandas as pd

from app.assistant.context import build, resample
from app.config import DATA_DIR, REPORTS_DIR
from app.market.candlestick_intelligence.context import levels_at
from app.market.candlestick_intelligence.geometry import geometry
from app.market.candlestick_intelligence.patterns import INFO, detect
from app.news.perf.assess import mean_ci, wilson

HORIZON = 16
WIN_R, LOSS_R = 1.5, 1.0
MIN_N = 30
COST = {"XAUUSD": 0.24 + 2 * 0.05}
TF_MIN = {"5m": 5, "15m": 15, "1h": 60, "4h": 240}


def _htf_trend(df: pd.DataFrame, tf: str, base_minutes: int) -> pd.Series:
    """Trend (+1 / -1 / 0) of a higher timeframe at each base candle's CLOSE, from closed HTF candles only."""
    h = resample(df, tf)
    if len(h) < 60:
        return pd.Series(0, index=df.index)
    ef = h["close"].ewm(span=20, adjust=False).mean()
    es = h["close"].ewm(span=50, adjust=False).mean()
    tr = np.where((ef > es) & (h["close"] > es), 1, np.where((ef < es) & (h["close"] < es), -1, 0))
    closes = pd.DataFrame({"t": pd.to_datetime(h["timestamp"], utc=True) + pd.Timedelta(minutes=TF_MIN[tf]), "trend": tr})
    base = pd.DataFrame({"t": pd.to_datetime(df["timestamp"], utc=True) + pd.Timedelta(minutes=base_minutes)})
    m = pd.merge_asof(base.sort_values("t"), closes.sort_values("t"), on="t", direction="backward")
    return m["trend"].fillna(0).astype(int).set_axis(df.index)


def build_memory(df: pd.DataFrame, tf: str, symbol: str = "XAUUSD", horizon: int = HORIZON) -> list[dict]:
    df = df.reset_index(drop=True)
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
    ctx = build(df, tf)
    g = geometry(ctx.f)
    found = detect(g)
    bm = TF_MIN[tf]
    h1 = _htf_trend(df, "1h", bm) if bm < 60 else pd.Series(0, index=df.index)
    h4 = _htf_trend(df, "4h", bm) if bm < 240 else pd.Series(0, index=df.index)
    ef, es = ctx.f["ema_fast"].to_numpy(float), ctx.f["ema_slow"].to_numpy(float)
    c, hi, lo, atr = g.c, g.h, g.l, g.atr
    mean = ctx.f["atr_mean100"].to_numpy(float)
    cost = COST.get(symbol, 0.0)
    out = []
    for name, arr in found.items():
        cat, d, kind, conf = INFO[name]
        if d == "NEUTRAL":
            continue
        s = 1 if d == "BULLISH" else -1
        for i in np.flatnonzero(arr):
            if i + horizon >= len(c) or not np.isfinite(atr[i]) or atr[i] <= 0:
                continue
            a = atr[i]
            sup, res = levels_at(ctx, i)
            loc = "MID_RANGE"
            if sup and lo[i] <= sup[0] + 0.5 * a:
                loc = "AT_SUPPORT"
            if res and hi[i] >= res[0] - 0.5 * a:
                loc = "AT_RESISTANCE" if loc == "MID_RANGE" else "BOTH"
            aligned = (loc == "AT_SUPPORT" and s == 1) or (loc == "AT_RESISTANCE" and s == -1)
            against = (loc == "AT_SUPPORT" and s == -1) or (loc == "AT_RESISTANCE" and s == 1)
            trend = 1 if ef[i] > es[i] and c[i] > es[i] else -1 if ef[i] < es[i] and c[i] < es[i] else 0
            htf = [int(h1.iat[i]), int(h4.iat[i])]
            agree = sum(x == s for x in htf if x != 0)
            oppose = sum(x == -s for x in htf if x != 0)
            htf_lab = "AGREE" if agree and not oppose else "OPPOSE" if oppose and not agree else "MIXED"
            # outcome from LATER candles (labelling only)
            e, win, loss = c[i], c[i] + s * WIN_R * a, c[i] - s * LOSS_R * a
            res_lab, mfe, mae, bars = "TIMEOUT", 0.0, 0.0, horizon
            for k in range(i + 1, i + horizon + 1):
                fav = (hi[k] - e) if s == 1 else (e - lo[k])
                adv = (e - lo[k]) if s == 1 else (hi[k] - e)
                mfe, mae = max(mfe, fav / a), max(mae, adv / a)
                hit_loss = (lo[k] <= loss) if s == 1 else (hi[k] >= loss)
                hit_win = (hi[k] >= win) if s == 1 else (lo[k] <= win)
                if hit_loss:
                    res_lab, bars = "LOSS", k - i
                    break
                if hit_win:
                    res_lab, bars = "WIN", k - i
                    break
            gross = WIN_R if res_lab == "WIN" else -LOSS_R if res_lab == "LOSS" else s * (c[i + horizon] - e) / a
            vr = atr[i] / mean[i] if np.isfinite(mean[i]) and mean[i] > 0 else np.nan
            out.append({"pattern": name, "kind": kind, "direction": d, "tf": tf, "symbol": symbol,
                        "time": df["timestamp"].iat[i].isoformat(),
                        "resolved": (df["timestamp"].iat[i + bars] + pd.Timedelta(minutes=bm)).isoformat(), "entry": round(float(e), 3),
                        "atr": round(float(a), 4), "location": loc, "location_aligned": bool(aligned),
                        "location_against": bool(against), "trend": trend, "trend_agrees": trend == s,
                        "h1": htf[0], "h4": htf[1], "htf": htf_lab,
                        "volatility": None if not np.isfinite(vr) else ("LOW" if vr < 0.8 else "NORMAL" if vr < 1.5 else "HIGH"),
                        "outcome": res_lab, "bars": int(bars), "mfe_atr": round(mfe, 3), "mae_atr": round(mae, 3),
                        "net_r": round(float(gross - cost / a), 3), "cost_assumed": cost})
    out.sort(key=lambda x: x["time"])
    return out


def path(symbol: str, tf: str) -> Path:
    return DATA_DIR / "candlestick" / f"memory_{symbol}_{tf}.json.gz"


def save(events: list[dict], symbol: str, tf: str) -> Path:
    p = path(symbol, tf)
    p.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(p, "wt") as f:
        json.dump(events, f)
    return p


def load(symbol: str, tf: str) -> list[dict]:
    try:
        with gzip.open(path(symbol, tf), "rt") as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def stats(xs: list[dict]) -> dict:
    n = len(xs)
    w = sum(x["outcome"] == "WIN" for x in xs)
    lo = sum(x["outcome"] == "LOSS" for x in xs)
    return {"n": n, "wins": w, "losses": lo, "timeouts": n - w - lo,
            "win_rate": {"value": round(w / n, 3) if n else None, "ci95": wilson(w, n)},
            "avg_favourable_atr": round(float(np.mean([x["mfe_atr"] for x in xs])), 3) if n else None,
            "avg_adverse_atr": round(float(np.mean([x["mae_atr"] for x in xs])), 3) if n else None,
            "expectancy_r": mean_ci([x["net_r"] for x in xs]),
            "reliable": n >= MIN_N}


def comparable(events: list[dict], pattern: str, tf: str, location: str, htf: str, before: str | None = None) -> dict:
    """Comparable past cases; `before` (ISO time) keeps only cases whose OUTCOME was known by then (no look-ahead)."""
    xs = [x for x in events if x["pattern"] == pattern and x["tf"] == tf and x["location"] == location
          and x["htf"] == htf and (before is None or x.get("resolved", x["time"]) <= before)]
    st = stats(xs)
    st["query"] = {"pattern": pattern, "timeframe": tf, "location": location, "higher_timeframes": htf}
    if st["n"] < MIN_N:
        st["limitation"] = (f"only {st['n']} comparable case(s) (fewer than {MIN_N}): no reliable historical "
                            "rate - shown for information only")
    st["note"] = "mid candles; cost assumed; outcome = +1.5 ATR before -1 ATR within 16 candles"
    return st


def report(symbol: str = "XAUUSD", tfs: tuple[str, ...] = ("15m", "1h")) -> dict:
    """Backtest of every directional pattern on the local history, all cases and in-context cases, with a
    chronological 60 / 40 split. Writes reports/studies/candlestick_patterns.json."""
    out = {"symbol": symbol, "method": __doc__.strip().split("\n\n")[1:4], "timeframes": {}}
    for tf in tfs:
        p = DATA_DIR / "candles" / "dukascopy" / f"{symbol}_{tf}.csv.gz"
        if not p.exists():
            continue
        df = pd.read_csv(p)
        if tf == "1h":
            df = df.iloc[-60000:]                       # about 10 years of hourly candles
        ev = build_memory(df, tf, symbol)
        save(ev, symbol, tf)
        cut = ev[int(len(ev) * 0.6)]["time"] if ev else None
        rows = {}
        for name in sorted({x["pattern"] for x in ev}):
            xs = [x for x in ev if x["pattern"] == name]
            ctx = [x for x in xs if x["location_aligned"] and x["htf"] == "AGREE"]
            rows[name] = {"all": stats(xs), "in_context": stats(ctx),
                          "development": stats([x for x in xs if x["time"] < cut]),
                          "evaluation": stats([x for x in xs if x["time"] >= cut])}
        out["timeframes"][tf] = {"candles": len(df), "first": str(df["timestamp"].iloc[0]),
                                 "last": str(df["timestamp"].iloc[-1]), "occurrences": len(ev),
                                 "split_at": cut, "patterns": rows}
    (REPORTS_DIR / "studies" / "candlestick_patterns.json").write_text(json.dumps(out, indent=1, default=str))
    return out


if __name__ == "__main__":
    r = report()
    for tf, d in r["timeframes"].items():
        print(tf, d["candles"], "candles", d["occurrences"], "occurrences")
        for name, s in sorted(d["patterns"].items(), key=lambda x: -x[1]["all"]["n"]):
            a, cx, ev = s["all"], s["in_context"], s["evaluation"]
            print(f"  {name:30s} all n={a['n']:5d} E={a['expectancy_r']['mean']} ci={a['expectancy_r']['ci95']} | "
                  f"context n={cx['n']:4d} E={cx['expectancy_r']['mean']} | eval n={ev['n']:4d} E={ev['expectancy_r']['mean']}")
