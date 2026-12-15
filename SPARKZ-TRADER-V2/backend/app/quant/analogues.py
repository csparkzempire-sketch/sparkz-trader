"""
SPARKZ QUANT - historical analogues: past moments whose numbers looked like now.

Database (built offline by app.quant.research from local candles): for every past candle, 14 standardised features
(normalised slopes 20 / 50, efficiency, volatility percentile and ratio, z-scores 20 / 100, momentum t, range
percentile, swing structure, distance to the last swing high / low, variance ratio, autocorrelation), its regime
and what happened over the next h candles (move after costs, best and worst excursion in ATR).

Query: only rows whose outcome window ENDED before now (no leakage), the same regime, the k = 50 nearest by Euclidean
distance in standard-deviation units. Shown with the criteria, counts, outcome distribution and excursions.
Similar is not the same: the out-of-sample test of "use the analogues' up-share as a probability" is in the study
(it is NOT_VALIDATED), so the analogues are context, never a probability.
"""

from __future__ import annotations

import numpy as np

from app.config import DATA_DIR

_cache: dict = {}


def load(symbol: str, tf: str):
    key = (symbol, tf)
    if key not in _cache:
        p = DATA_DIR / "quant" / f"analogues_{symbol}_{tf}.npz"
        try:
            z = np.load(p, allow_pickle=False)
            _cache[key] = {k: z[k] for k in z.files}
        except (OSError, ValueError):
            _cache[key] = None
    return _cache[key]


def query(db: dict | None, row: dict, regime: str, now_epoch: int, k: int = 50) -> dict:
    if db is None:
        return {"available": False, "detail": "no analogue database for this market / timeframe "
                                              "(run python -m app.quant.research)"}
    feats = [str(x) for x in db["features"]]
    x = np.array([row.get(f, np.nan) for f in feats], float)
    if not np.isfinite(x).all():
        return {"available": False, "detail": "the current features are not all available yet"}
    known = db["end"] <= now_epoch
    same = known & (db["regime"] == regime)
    pool = same if same.sum() >= 3 * k else known
    X = db["X"][pool]
    mu, sd = X.mean(axis=0), X.std(axis=0) + 1e-12
    d = np.sqrt((((X - mu) / sd - (x - mu) / sd) ** 2).sum(axis=1))
    nb = np.argsort(d)[:k]
    up, dn = db["up"][pool][nb], db["dn"][pool][nb]
    fw = db["fwd_atr"][pool][nb]
    h = int(db["horizon"])
    return {"available": True, "n": int(len(nb)), "pool": int(pool.sum()),
            "criteria": {"features": feats, "regime": regime if pool is same else "any (too few in this regime)",
                         "distance": "Euclidean in standard deviations", "max_distance": round(float(d[nb].max()), 2),
                         "only_outcomes_known_before_now": True},
            "horizon_candles": h, "cost_assumed": float(db["cost"]),
            "outcomes": {"up_after_costs": int(up.sum()), "down_after_costs": int(dn.sum()),
                         "sideways": int(len(nb) - up.sum() - dn.sum())},
            "median_move_atr": round(float(np.median(fw)), 2),
            "avg_favourable_long_atr": round(float(np.nanmean(db["mfe_atr"][pool][nb])), 2),
            "avg_adverse_long_atr": round(float(np.nanmean(db["mae_atr"][pool][nb])), 2),
            "limitations": ["similarity does not mean the future repeats",
                            "the analogue up-share failed its out-of-sample probability test (see the study)",
                            "local Dukascopy mid candles; MT5 broker prices differ slightly"]}
