"""
SPARKZ QUANT - observation store and the offline review.

record()   every assessment once per closed setup candle: timestamp, instrument, regime, volatility, slopes, swing
           structure, momentum, statistics, model versions, horizon, validated probabilities (if any), decision and
           entry reference. Append-only JSON lines in data/quant/observations.jsonl.
review()   python -m app.quant.store review: fills in what happened afterwards (move after the horizon, best / worst
           excursion in ATR, outcome after costs) from candles that are now available, and lists weaknesses
           (e.g. BUY/SELL outcomes by regime and strength). It PROPOSES; it never changes a live setting.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

import numpy as np
import pandas as pd

from app.config import DATA_DIR

PATH = DATA_DIR / "quant" / "observations.jsonl"
_lock = threading.Lock()
_seen: set = set()


def record(a: dict, path: Path | None = None) -> bool:
    p = path or PATH
    last = ((a.get("data_quality") or {}).get("last"))
    key = (a.get("instrument"), a.get("timeframe"), last)
    if last is None or key in _seen:
        return False
    _seen.add(key)
    obs = {"timestamp": a.get("analysis_time"), "candle": last, "instrument": a.get("instrument"),
           "timeframe": a.get("timeframe"), "horizon": a.get("horizon"), "decision": a.get("decision"),
           "reason_code": a.get("reason_code"), "price": a.get("price"),
           "regime": (a.get("regime") or {}).get("labels"), "volatility": (a.get("volatility") or {}).get("level"),
           "trend": {k: (a.get("trend") or {}).get(k) for k in ("state", "tz20", "tz50", "tz100", "r2_50", "er50")},
           "swing_structure": (a.get("swings") or {}).get("structure"),
           "statistics": a.get("statistics"), "score": (a.get("evidence") or {}).get("score"),
           "strength": a.get("strength"), "model_version": a.get("model_version"),
           "probability": a.get("probability"), "entry_reference": (a.get("plan") or {}).get("entry_reference"),
           "stop": (a.get("plan") or {}).get("stop_loss"), "targets": (a.get("plan") or {}).get("take_profit"),
           "outcome": None}
    with _lock:
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            with p.open("a") as fh:
                fh.write(json.dumps(obs, default=str) + "\n")
        except OSError:
            return False
    return True


def read(path: Path | None = None) -> list[dict]:
    p = path or PATH
    try:
        return [json.loads(x) for x in p.read_text().splitlines() if x.strip()]
    except (OSError, ValueError):
        return []


def label(obs: list[dict], candles: pd.DataFrame, cost: float) -> list[dict]:
    """Outcome of each observation from candles AFTER its candle (labelling only)."""
    from app.quant.features import compute
    f = compute(candles)
    ts = f["timestamp"].astype(str).to_list()
    pos = {t: k for k, t in enumerate(ts)}
    out = []
    for o in obs:
        k = pos.get(str(pd.Timestamp(o["candle"])))
        h = int(str(o.get("horizon", "8 x")).split(" x")[0] or 8)
        if k is None or k + h >= len(f):
            out.append(o)
            continue
        c0, a = float(f["close"].iat[k]), float(f["atr14"].iat[k])
        mv = float(f["close"].iat[k + h]) - c0
        hi = float(f["high"].iloc[k + 1:k + h + 1].max()) - c0
        lo = c0 - float(f["low"].iloc[k + 1:k + h + 1].min())
        o = {**o, "outcome": {"move": round(mv, 5), "move_atr": round(mv / a, 2), "mfe_long_atr": round(hi / a, 2),
                              "mae_long_atr": round(lo / a, 2),
                              "result": "UP" if mv > cost else "DOWN" if mv < -cost else "SIDEWAYS"}}
        out.append(o)
    return out


def review(obs: list[dict]) -> dict:
    done = [o for o in obs if o.get("outcome")]
    sig = [o for o in done if o["decision"] in ("BUY", "SELL")]
    rows = {}
    for o in sig:
        s = 1 if o["decision"] == "BUY" else -1
        key = f"{o['decision']} | {','.join(o.get('regime') or [])} | {o.get('strength')}"
        rows.setdefault(key, []).append(s * o["outcome"]["move_atr"])
    weak = {k: {"n": len(v), "mean_move_atr": round(float(np.mean(v)), 3)} for k, v in rows.items()}
    proposals = [f"{k}: average {v['mean_move_atr']:+.2f} ATR over {v['n']} signals - consider requiring more evidence "
                 "in this regime (proposal only)" for k, v in weak.items() if v["n"] >= 20 and v["mean_move_atr"] < 0]
    return {"observations": len(obs), "labelled": len(done), "signals": len(sig), "by_decision_regime_strength": weak,
            "proposals": proposals, "note": "proposals are for the owner to review; nothing is changed automatically"}


if __name__ == "__main__":
    import sys
    from app.quant.research import cost_of, load
    if len(sys.argv) > 1 and sys.argv[1] == "review":
        obs = read()
        by = {}
        for o in obs:
            by.setdefault((o["instrument"], o["timeframe"]), []).append(o)
        res = {}
        for (sym, tf), xs in by.items():
            df = load(sym, tf)
            res[f"{sym} {tf}"] = review(label(xs, df, cost_of(sym)) if df is not None else xs)
        print(json.dumps(res, indent=1))
