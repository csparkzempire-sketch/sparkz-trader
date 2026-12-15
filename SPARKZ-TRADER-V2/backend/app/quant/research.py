"""
SPARKZ QUANT - offline research (python -m app.quant.research). Reads only local candles; writes
reports/quant/study.json, reports/quant/model_registry.json (models with their validation; approved=false) and
data/quant/analogues_<symbol>_<tf>.npz. It never changes a live setting.

1. Forecasts   for each (timeframe, horizon): chronological walk-forward folds (years for 1h, months for 1m/5m/15m),
               purged (training outcomes end before the fold) + embargo h. Models: base rate (climatology), logistic
               regression (L2), gradient boosting (1h / 15m only), ridge regression for the expected return,
               gradient-boosting quantiles (10 % / 90 %) for the prediction interval, k-nearest analogues.
2. Volatility  next-h realised volatility forecast: rv20, EWMA, Parkinson, Garman-Klass, Rogers-Satchell, GARCH(1,1)
               (fitted per fold on training returns only); scored by QLIKE out of sample.
3. HMM         a 2-state Gaussian HMM on returns (fitted on training data, forward-filtered): does adding its
               state probability improve the logistic model's out-of-sample log loss? (ablation)
4. Ablation    the logistic model without each feature group; feature correlation families (|rho| >= 0.7).
5. Comparison  on XAUUSD 1h, Sep 2016 - Oct 2026, one simulator for everyone: entry at the next candle's open,
               stop / target checked candle by candle (a candle touching both = stop), time exit, one position at a
               time, cost = spread + 2 x slippage per trade.
               A existing technical detectors (app/assistant/detectors)   B quantitative engine (model / rule)
               C candlestick + chart-pattern engines                       D C (and A) filtered by the quant model
               plus benchmarks (random direction with the same timing and exits; always long).
"""

from __future__ import annotations

import argparse
import gzip
import json
import time

import numpy as np
import pandas as pd

from app.config import DATA_DIR, REPORTS_DIR
from app.market.instruments import INSTRUMENTS
from app.news.perf.assess import mean_ci
from app.quant import models as M
from app.quant.features import compute

OUT = REPORTS_DIR / "quant"


def cost_of(symbol: str) -> float:
    i = INSTRUMENTS.get(symbol)
    return (i.spread + 2 * i.slippage) if i else 0.0


def load(symbol: str, tf: str) -> pd.DataFrame | None:
    from app.assistant.context import resample
    src = {"1m": "1m", "5m": "1m", "15m": "15m", "30m": "15m", "1h": "1h", "4h": "1h", "1d": "1h"}[tf]
    p = DATA_DIR / "candles" / "dukascopy" / f"{symbol}_{src}.csv.gz"
    if not p.exists():
        return None
    df = pd.read_csv(p)
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
    if tf != src:
        df = resample(df, tf)
    return df.reset_index(drop=True)


def folds(ts: pd.Series, kind: str, first_test: str) -> list[tuple[int, int, str]]:
    t = pd.to_datetime(ts, utc=True)
    per = t.dt.tz_localize(None).dt.to_period("Y" if kind == "year" else "M")
    out = []
    for p in sorted(per.unique()):
        if p.start_time.tz_localize("UTC") < pd.Timestamp(first_test, tz="UTC"):
            continue
        idx = np.flatnonzero((per == p).to_numpy())
        if len(idx) > 50:
            out.append((int(idx[0]), int(idx[-1]) + 1, str(p)))
    return out


def regime_vec(f: pd.DataFrame) -> np.ndarray:
    tz, er, r2, vp = (f[k].to_numpy(float) for k in ("tz50", "er50", "r2_50", "vol_pct"))
    out = np.full(len(f), "UNCERTAIN", dtype=object)
    with np.errstate(invalid="ignore"):
        out[(np.abs(tz) < 0.75) & (er < 0.2)] = "RANGING"
        out[(np.abs(tz) >= 1.5) & (er >= 0.3) & (r2 >= 0.4)] = "TRENDING"
        out[vp >= 0.8] = "VOLATILE"
    return out


# ----------------------------------------------------------------------------------------------- forecasts
def forecast_study(symbol: str, tf: str, h: int, f: pd.DataFrame, fold_kind: str, first_test: str,
                   heavy: bool = True, stride: int = 1) -> dict:
    cost = cost_of(symbol)
    lab = M.labels(f, h, cost)
    X = f[M.MODEL_FEATURES].to_numpy(float)
    ok_feat = np.isfinite(X).all(axis=1)
    usable = ok_feat & lab["valid"].to_numpy()
    fl = folds(f["timestamp"], fold_kind, first_test)
    res = {"symbol": symbol, "timeframe": tf, "horizon": h, "cost": cost,
           "outcome": f"UP = close {h} candles later above entry by > {cost:g}; DOWN = below by > {cost:g}",
           "folds": [x[2] for x in fl]}
    store = {t: {"logistic": [], "hgb": [], "knn": []} for t in ("up", "dn")}
    oos = {"index": [], "p_up": [], "p_dn": []}
    ridge_r2, q_cov, extra = [], [], {}
    idx_all = np.arange(len(f))
    for (a, b, name) in fl:
        tr = usable & (idx_all + h < a - h)                     # purge + embargo
        te = usable & (idx_all >= a) & (idx_all < b)
        te_idx = np.flatnonzero(te)[::stride]
        if tr.sum() < 2000 or len(te_idx) < 50:
            continue
        Xtr, Xte = X[tr], X[te_idx]
        for t in ("up", "dn"):
            ytr, yte = lab[t].to_numpy()[tr], lab[t].to_numpy()[te_idx]
            base = np.full(len(yte), ytr.mean())
            lm = M.fit_logistic(Xtr, ytr, M.MODEL_FEATURES)
            p = lm.predict(Xte)
            store[t]["logistic"].append({"p": p, "base": base, "y": yte, "label": name})
            if heavy:
                from sklearn.ensemble import HistGradientBoostingClassifier
                g = HistGradientBoostingClassifier(max_iter=150, learning_rate=0.05, max_leaf_nodes=15,
                                                   l2_regularization=1.0, random_state=0)
                g.fit(Xtr, ytr)
                store[t]["hgb"].append({"p": g.predict_proba(Xte)[:, 1], "base": base, "y": yte, "label": name})
            if t == "up":
                oos["index"] += te_idx.tolist()
                oos["p_up"] += p.tolist()
            else:
                oos["p_dn"] += p.tolist()
        # expected return (ridge) and interval (quantile boosting)
        from sklearn.linear_model import Ridge
        mu, sd = np.nanmean(Xtr, axis=0), np.nanstd(Xtr, axis=0) + 1e-12
        rr = Ridge(alpha=10.0).fit((Xtr - mu) / sd, lab["fwd_ret"].to_numpy()[tr])
        pr = rr.predict((Xte - mu) / sd)
        yt = lab["fwd_ret"].to_numpy()[te_idx]
        ridge_r2.append(1 - np.sum((yt - pr) ** 2) / np.sum((yt - lab["fwd_ret"].to_numpy()[tr].mean()) ** 2))
        if heavy:
            from sklearn.ensemble import HistGradientBoostingRegressor
            lo = HistGradientBoostingRegressor(loss="quantile", quantile=0.1, max_iter=100, random_state=0).fit(Xtr, lab["fwd_ret"].to_numpy()[tr])
            hi = HistGradientBoostingRegressor(loss="quantile", quantile=0.9, max_iter=100, random_state=0).fit(Xtr, lab["fwd_ret"].to_numpy()[tr])
            pl, ph = lo.predict(Xte), hi.predict(Xte)
            q_cov.append(float(np.mean((yt >= pl) & (yt <= ph))))
    for t in ("up", "dn"):
        res[t] = {k: M.evaluate_probs(v) for k, v in store[t].items() if v}
        for k in res[t]:
            res[t][k].pop("per_fold", None) if k != "logistic" else None
    res["expected_return_ridge_oos_r2"] = {"mean": round(float(np.mean(ridge_r2)), 5) if ridge_r2 else None,
                                           "per_fold": [round(float(x), 5) for x in ridge_r2]}
    if q_cov:
        res["interval_10_90_coverage"] = {"mean": round(float(np.mean(q_cov)), 3), "target": 0.80}
    # precision / recall of a directional call: P(up) - P(down) >= 0.10
    if oos["index"]:
        ii = np.array(oos["index"])
        pu, pd_ = np.array(oos["p_up"]), np.array(oos["p_dn"])
        yu, yd = lab["up"].to_numpy()[ii], lab["dn"].to_numpy()[ii]
        cu, cd = pu - pd_ >= 0.10, pd_ - pu >= 0.10
        res["directional_call"] = {"rule": "P(up) - P(down) >= 0.10 (or the mirror)",
                                   "calls_share": round(float((cu | cd).mean()), 4),
                                   "precision_up": round(float(yu[cu].mean()), 4) if cu.any() else None,
                                   "recall_up": round(float(cu[yu == 1].mean()), 4) if (yu == 1).any() else None,
                                   "precision_down": round(float(yd[cd].mean()), 4) if cd.any() else None,
                                   "recall_down": round(float(cd[yd == 1].mean()), 4) if (yd == 1).any() else None,
                                   "accuracy_of_calls": round(float(np.r_[yu[cu], yd[cd]].mean()), 4) if (cu | cd).any() else None}
        extra["oos"] = {"index": ii, "p_up": pu, "p_dn": pd_}
    # production candidate: fit on everything whose outcome is known
    fin = usable
    prod = {}
    for t in ("up", "dn"):
        lm = M.fit_logistic(X[fin], lab[t].to_numpy()[fin], M.MODEL_FEATURES)
        v = res[t].get("logistic", {})
        entry = {"model": lm.__dict__, "validation": {k: v.get(k) for k in ("status", "bss", "bss_ci95", "brier",
                                                                             "brier_base", "log_loss", "auc",
                                                                             "max_reliability_gap", "folds_positive_share",
                                                                             "checks", "n")},
                 "outcome": res["outcome"], "horizon": h, "timeframe": tf, "symbol": symbol,
                 "trained_until": str(f["timestamp"].iat[int(np.flatnonzero(fin)[-1])]), "approved": False,
                 "approval_note": "set approved=true by hand only after review; never automatic"}
        entry["version"] = M.version_of({"m": entry["model"], "o": entry["outcome"], "t": entry["trained_until"]})
        prod[f"{symbol}:{tf}:h{h}:{t}"] = entry
    return {"result": res, "registry": prod, "extra": extra, "labels": lab}


def vol_study(f: pd.DataFrame, h: int, fl: list, lab: pd.DataFrame) -> dict:
    r = f["ret_1"].to_numpy(float)
    rv_next = lab["fwd_rv"].to_numpy(float) ** 2
    cands = {"rv20": f["rv20"] ** 2, "ewma": f["ewma_vol"] ** 2, "parkinson": f["parkinson20"] ** 2,
             "garman_klass": f["gk20"] ** 2, "rogers_satchell": f["rs20"] ** 2}
    scores = {k: [] for k in list(cands) + ["garch11"]}
    params = []
    for (a, b, name) in fl:
        te = np.arange(a, b)
        te = te[np.isfinite(rv_next[te])]
        if len(te) < 50 or a < 5000:
            continue
        for k, v in cands.items():
            vv = v.to_numpy(float)[te]
            m = np.isfinite(vv)
            scores[k].append(M.qlike(vv[m], rv_next[te][m]))
        p = M.garch_fit(r[max(1, a - 20000):a - h])
        params.append(p)
        g = M.garch_forecast(r[:b], p, h)[te] ** 2
        scores["garch11"].append(M.qlike(g, rv_next[te]))
    tab = {k: {"qlike_mean": round(float(np.mean(v)), 4), "folds": len(v)} for k, v in scores.items() if v}
    best = min(tab, key=lambda k: tab[k]["qlike_mean"]) if tab else None
    wins = {}
    if "garch11" in scores and scores["garch11"]:
        g = np.array(scores["garch11"])
        for k in cands:
            wins[k] = round(float(np.mean(g < np.array(scores[k]))), 2)
    return {"metric": "QLIKE of next-h realised variance (lower is better), out of sample", "models": tab, "best": best,
            "garch_beats_share_of_folds": wins, "garch_params_last": params[-1] if params else None}


def hmm_ablation(f: pd.DataFrame, lab: pd.DataFrame, fl: list, h: int) -> dict:
    X = f[M.MODEL_FEATURES].to_numpy(float)
    r = f["ret_1"].to_numpy(float)
    usable = np.isfinite(X).all(axis=1) & lab["valid"].to_numpy()
    idx = np.arange(len(f))
    base_ll, hmm_ll, kept = [], [], 0
    for (a, b, name) in fl[-5:]:
        tr = usable & (idx + h < a - h)
        te = usable & (idx >= a) & (idx < b)
        if tr.sum() < 2000:
            continue
        p = M.hmm_fit(r[max(1, a - 15000):a - h], 2, 25)
        st = M.hmm_filter(np.nan_to_num(r[:b]), p)
        st = np.r_[st, np.full(len(f) - len(st), np.nan)]
        Xh = np.c_[X, st]
        y = lab["up"].to_numpy()
        m0 = M.fit_logistic(X[tr], y[tr], M.MODEL_FEATURES)
        m1 = M.fit_logistic(Xh[tr], y[tr], M.MODEL_FEATURES + ["hmm_highvol"])
        base_ll.append(M.logloss(m0.predict(X[te]), y[te]))
        hmm_ll.append(M.logloss(m1.predict(Xh[te]), y[te]))
        kept += 1
    imp = [b - h_ for b, h_ in zip(base_ll, hmm_ll)]
    return {"folds": kept, "log_loss_without": [round(x, 5) for x in base_ll], "log_loss_with_hmm": [round(x, 5) for x in hmm_ll],
            "improvement_mean": round(float(np.mean(imp)), 6) if imp else None,
            "verdict": ("HMM adds information out of sample" if imp and np.mean(imp) > 0 and min(imp) > 0
                        else "HMM does not reliably improve out-of-sample log loss: not used")}


def group_ablation(f: pd.DataFrame, lab: pd.DataFrame, fl: list, h: int) -> dict:
    X = f[M.MODEL_FEATURES].to_numpy(float)
    usable = np.isfinite(X).all(axis=1) & lab["valid"].to_numpy()
    idx = np.arange(len(f))
    y = lab["up"].to_numpy()
    out = {}
    for drop in ["(none)"] + list(M.GROUPS):
        keep = [k for k in M.MODEL_FEATURES if drop == "(none)" or k not in M.GROUPS[drop]]
        cols = [M.MODEL_FEATURES.index(k) for k in keep]
        fs = []
        for (a, b, name) in fl:
            tr = usable & (idx + h < a - h)
            te = usable & (idx >= a) & (idx < b)
            if tr.sum() < 2000:
                continue
            m = M.fit_logistic(X[tr][:, cols], y[tr], keep)
            fs.append({"p": m.predict(X[te][:, cols]), "base": np.full(te.sum(), y[tr].mean()), "y": y[te]})
        e = M.evaluate_probs(fs)
        out[drop] = {"bss": e["bss"], "bss_ci95": e["bss_ci95"]}
    return out


def families(f: pd.DataFrame, thr: float = 0.7) -> list[list[str]]:
    X = f[M.MODEL_FEATURES].dropna()
    rho = X.rank().corr().abs().to_numpy()
    left = list(range(len(M.MODEL_FEATURES)))
    out = []
    while left:
        i = left.pop(0)
        grp = [i] + [j for j in left if rho[i, j] >= thr]
        left = [j for j in left if j not in grp]
        out.append([M.MODEL_FEATURES[k] for k in grp])
    return out


# ----------------------------------------------------------------------------------------------- analogues
ANALOGUE_FEATURES = ["tz20", "tz50", "er50", "vol_pct", "vol_ratio", "z20", "z100", "mom_t20", "pct250",
                     "swing_struct", "dist_sh_atr", "dist_sl_atr", "vr5_250", "ac1_250"]


def analogue_db(symbol: str, tf: str, f: pd.DataFrame, lab: pd.DataFrame, h: int) -> dict:
    X = f[ANALOGUE_FEATURES].to_numpy(float)
    ok = np.isfinite(X).all(axis=1) & lab["valid"].to_numpy()
    a = f["atr14"].to_numpy(float)
    ts = f["timestamp"]
    end = ts.shift(-h)
    db = {"X": X[ok], "fwd_atr": (lab["fwd"].to_numpy() / a)[ok], "up": lab["up"].to_numpy()[ok],
          "dn": lab["dn"].to_numpy()[ok], "mfe_atr": lab["mfe_up_atr"].to_numpy()[ok],
          "mae_atr": lab["mae_up_atr"].to_numpy()[ok], "regime": regime_vec(f)[ok].astype(str),
          "time": ts[ok].astype("int64").to_numpy() // 10 ** 9, "end": end[ok].astype("int64").to_numpy() // 10 ** 9}
    p = DATA_DIR / "quant" / f"analogues_{symbol}_{tf}.npz"
    p.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(p, **db, features=np.array(ANALOGUE_FEATURES), horizon=h, cost=cost_of(symbol))
    return {"rows": int(ok.sum()), "path": str(p.relative_to(DATA_DIR.parent))}


def analogue_eval(f: pd.DataFrame, lab: pd.DataFrame, fl: list, h: int, k: int = 50, stride: int = 5) -> dict:
    from sklearn.neighbors import NearestNeighbors
    X = f[ANALOGUE_FEATURES].to_numpy(float)
    ok = np.isfinite(X).all(axis=1) & lab["valid"].to_numpy()
    idx = np.arange(len(f))
    y = lab["up"].to_numpy()
    fs = []
    for (a, b, name) in fl:
        tr = ok & (idx + h < a - h)
        te = np.flatnonzero(ok & (idx >= a) & (idx < b))[::stride]
        if tr.sum() < 2000 or len(te) < 30:
            continue
        mu, sd = X[tr].mean(axis=0), X[tr].std(axis=0) + 1e-12
        nn = NearestNeighbors(n_neighbors=k).fit((X[tr] - mu) / sd)
        _, nb = nn.kneighbors((X[te] - mu) / sd)
        ytr = y[tr]
        fs.append({"p": ytr[nb].mean(axis=1), "base": np.full(len(te), ytr.mean()), "y": y[te], "label": name})
    e = M.evaluate_probs(fs) if fs else {}
    e.pop("per_fold", None)
    return e


# ----------------------------------------------------------------------------------------------- comparison
def simulate(f: pd.DataFrame, sigs: list[dict], cost: float, start: int, end: int) -> list[dict]:
    O, H, L, C = (f[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    reg = regime_vec(f)
    trades, busy = [], -1
    for s in sorted(sigs, key=lambda x: x["i"]):
        i = s["i"]
        if i < start or i >= end - 1 or i <= busy:
            continue
        d, sd, td = s["d"], s["stop"], s["target"]
        if not (sd > 0 and td > 0):
            continue
        e = i + 1
        fill = O[e]
        stop, tgt = fill - d * sd, fill + d * td
        last = min(len(C) - 1, e + s.get("hold", 24))
        ex, why = C[last], "TIME"
        for k in range(e, last + 1):
            if (L[k] <= stop) if d == 1 else (H[k] >= stop):
                ex, why = stop, "STOP"
                busy = k
                break
            if (H[k] >= tgt) if d == 1 else (L[k] <= tgt):
                ex, why = tgt, "TARGET"
                busy = k
                break
        else:
            busy = last
        trades.append({"i": i, "time": str(f["timestamp"].iat[i]), "d": d, "r": d * (ex - fill) / sd - cost / sd,
                       "cost_r": cost / sd, "exit": why, "regime": reg[i], "src": s.get("src", ""),
                       "year": int(f["timestamp"].iat[i].year)})
    return trades


def summary(trades: list[dict], years: float) -> dict:
    if not trades:
        return {"trades": 0}
    r = np.array([t["r"] for t in trades])
    eq = np.cumsum(r)
    dd = float(np.max(np.maximum.accumulate(np.r_[0, eq]) - np.r_[0, eq]))
    wins, losses = r[r > 0].sum(), -r[r < 0].sum()
    by_reg = {}
    for g in sorted({t["regime"] for t in trades}):
        x = [t["r"] for t in trades if t["regime"] == g]
        by_reg[g] = {"n": len(x), **{k: v for k, v in mean_ci(x).items() if k != "n"}}
    by_year = {}
    for y in sorted({t["year"] for t in trades}):
        x = [t["r"] for t in trades if t["year"] == y]
        by_year[y] = round(float(np.sum(x)), 2)
    return {"trades": len(r), "per_year": round(len(r) / years, 1), "win_rate": round(float((r > 0).mean()), 3),
            "expectancy_r": mean_ci(r.tolist()), "profit_factor": round(float(wins / losses), 3) if losses > 0 else None,
            "total_r": round(float(r.sum()), 1), "max_drawdown_r": round(dd, 1),
            "turnover_sides": 2 * len(r), "cost_r_total": round(float(sum(t["cost_r"] for t in trades)), 1),
            "by_regime": by_reg, "sum_r_by_year": by_year,
            "positive_years_share": round(float(np.mean([v > 0 for v in by_year.values()])), 2)}


def _stops(f: pd.DataFrame, i: int, d: int) -> tuple[float, float]:
    a = f["atr14"].iat[i]
    dist = -f["dist_sl_atr"].iat[i] if d == 1 else f["dist_sh_atr"].iat[i]
    s = np.clip((abs(dist) + 0.25) if np.isfinite(dist) else 1.5, 1.0, 3.0) * a
    return float(s), float(1.5 * s)


def comparison(f1h: pd.DataFrame, oos: dict, start_ts: str = "2016-09-08", return_sets: bool = False):
    from app.assistant.context import build
    from app.assistant.detectors import STRATEGIES
    cost = cost_of("XAUUSD")
    start = int(np.searchsorted(f1h["timestamp"].to_numpy(), np.datetime64(pd.Timestamp(start_ts).tz_localize(None)), side="left")) \
        if f1h["timestamp"].dt.tz is None else int((f1h["timestamp"] < pd.Timestamp(start_ts, tz="UTC")).sum())
    end = len(f1h)
    years = (f1h["timestamp"].iat[-1] - f1h["timestamp"].iat[start]).days / 365.25
    t0 = time.time()
    # A: existing technical detectors on the same candles
    ctx = build(f1h[["timestamp", "open", "high", "low", "close"]].copy(), "1h")
    A = []
    for i in range(max(start, 250), end - 1):
        for st in STRATEGIES:
            if st.name == "scalping_momentum":
                continue
            try:
                s = st.detect(ctx, i, cost)
            except Exception:
                s = None
            if s is not None:
                A.append({"i": i, "d": s.direction, "stop": abs(s.entry - s.stop), "target": abs(s.target - s.entry),
                          "hold": 48, "src": st.name})
                break
    tA = time.time() - t0
    # C: chart patterns (aggressive) + in-context candlestick patterns, from their own engines' memories
    C = []
    pos = {str(t): k for k, t in enumerate(f1h["timestamp"])}
    try:
        with gzip.open(DATA_DIR / "chart_patterns" / "memory_XAUUSD_1h.json.gz", "rt") as fh:
            for e in json.load(fh):
                r = e["styles"].get("AGGRESSIVE") or {}
                if r.get("traded"):
                    k = pos.get(str(pd.Timestamp(r["entry_time"])))
                    if k is not None:
                        C.append({"i": k, "d": 1 if r["side"] == "BUY" else -1, "stop": abs(r["entry"] - r["stop"]),
                                  "target": abs(r["target"] - r["entry"]), "hold": 60, "src": "chart:" + e["pattern"]})
    except OSError:
        pass
    try:
        with gzip.open(DATA_DIR / "candlestick" / "memory_XAUUSD_1h.json.gz", "rt") as fh:
            for e in json.load(fh):
                if e["location_aligned"] and e["htf"] == "AGREE":
                    k = pos.get(str(pd.Timestamp(e["time"])))
                    if k is not None:
                        C.append({"i": k, "d": 1 if e["direction"] == "BULLISH" else -1, "stop": e["atr"],
                                  "target": 1.5 * e["atr"], "hold": 16, "src": "candle:" + e["pattern"]})
    except OSError:
        pass
    # B: quant model (out-of-sample probabilities only) and the deterministic rule
    pu = np.full(len(f1h), np.nan)
    pdn = np.full(len(f1h), np.nan)
    pu[oos["index"]] = oos["p_up"]
    pdn[oos["index"]] = oos["p_dn"]
    Bm, Br = [], []
    tz50, r2, er, vp = (f1h[k].to_numpy(float) for k in ("tz50", "r2_50", "er50", "vol_pct"))
    tz20 = f1h["tz20"].to_numpy(float)
    for i in range(start, end - 1):
        if np.isfinite(pu[i]):
            d = 1 if pu[i] - pdn[i] >= 0.10 else -1 if pdn[i] - pu[i] >= 0.10 else 0
            if d:
                s, t = _stops(f1h, i, d)
                Bm.append({"i": i, "d": d, "stop": s, "target": t, "hold": 24, "src": "quant_model"})
        if np.isfinite(tz50[i]) and abs(tz50[i]) >= 2 and r2[i] >= 0.5 and er[i] >= 0.3 and np.sign(tz20[i]) == np.sign(tz50[i]) \
                and vp[i] < 0.97:
            d = 1 if tz50[i] > 0 else -1
            s, t = _stops(f1h, i, d)
            Br.append({"i": i, "d": d, "stop": s, "target": t, "hold": 24, "src": "quant_rule"})

    def agree(sig):
        i = sig["i"]
        if not np.isfinite(pu[i]):
            return False
        return (pu[i] - pdn[i]) * sig["d"] > 0

    def agree_rule(sig):
        i = sig["i"]
        return np.isfinite(tz50[i]) and np.sign(tz50[i]) == sig["d"] and abs(tz50[i]) >= 0.75
    D = [s for s in C if agree(s)]
    D_rule = [s for s in C if agree_rule(s)]
    AD = [s for s in A if agree(s)]
    rng = np.random.default_rng(11)
    rand = [{**s, "d": int(rng.choice([-1, 1]))} for s in C]
    longs = [{**s, "d": 1} for s in C]
    sets = {"A_technical_detectors": A, "B_quant_model": Bm, "B_quant_rule": Br, "C_candles_and_chart_patterns": C,
            "D_C_filtered_by_quant_model": D, "D_ablation_C_filtered_by_trend_rule": D_rule,
            "D_A_filtered_by_quant_model": AD, "benchmark_random_direction_on_C_timing": rand,
            "benchmark_always_long_on_C_timing": longs}
    out = {"period": [str(f1h["timestamp"].iat[start]), str(f1h["timestamp"].iat[-1])], "years": round(years, 2),
           "cost_per_trade": cost, "execution": "next-candle open fill; stop first when a candle touches both; "
           "one position at a time; time exit", "signals": {k: len(v) for k, v in sets.items()},
           "seconds_detectors": round(tA)}
    for k, v in sets.items():
        out[k] = summary(simulate(f1h, v, cost, start, end), years)
    # how often the engines point the same way at the same candle (overlap of evidence)
    cd = {s["i"]: s["d"] for s in C}
    both = [(cd[i], 1 if pu[i] > pdn[i] else -1) for i in cd if np.isfinite(pu[i])]
    if both:
        a_, b_ = np.array(both).T
        out["engine_agreement"] = {"pairs": len(both), "same_direction_share": round(float((a_ == b_).mean()), 3),
                                   "correlation": round(float(np.corrcoef(a_, b_)[0, 1]), 3)}
    if return_sets:
        return out, sets, start, end, years
    return out


def run(quick: bool = False) -> dict:
    OUT.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    study = {"generated": pd.Timestamp.now(tz="UTC").isoformat(), "doc": __doc__.strip().split("\n\n")[0], "forecasts": []}
    registry = {"note": "approved=false for every model: the owner approves by hand after review", "models": {}}
    plan = [("XAUUSD", "1h", 8, "year", "2012-01-01", True, 1), ("XAUUSD", "1h", 24, "year", "2012-01-01", False, 1),
            ("XAUUSD", "15m", 3, "month", "2025-04-01", True, 1), ("XAUUSD", "5m", 5, "month", "2025-04-01", False, 1),
            ("XAUUSD", "1m", 5, "month", "2025-04-01", False, 3), ("XAUUSD", "1m", 15, "month", "2025-04-01", False, 3),
            ("XAUUSD", "1m", 30, "month", "2025-04-01", False, 3),
            ("EURUSD", "1h", 8, "year", "2012-01-01", False, 1), ("GBPUSD", "1h", 8, "year", "2012-01-01", False, 1),
            ("USDJPY", "1h", 8, "year", "2012-01-01", False, 1), ("BTCUSD", "1h", 8, "year", "2020-01-01", False, 1)]
    if quick:
        plan = plan[:1]
    frames = {}
    keep = None
    for sym, tf, h, kind, first, heavy, stride in plan:
        key = (sym, tf)
        if key not in frames:
            df = load(sym, tf)
            if df is None:
                continue
            frames[key] = compute(df)
        f = frames[key]
        r = forecast_study(sym, tf, h, f, kind, first, heavy=heavy, stride=stride)
        study["forecasts"].append(r["result"])
        registry["models"].update(r["registry"])
        print(f"{sym} {tf} h{h}: up {r['result']['up']['logistic']['status']} bss {r['result']['up']['logistic']['bss']} "
              f"| dn {r['result']['dn']['logistic']['status']} bss {r['result']['dn']['logistic']['bss']}  ({time.time() - t0:.0f}s)")
        if (sym, tf, h) == ("XAUUSD", "1h", 8):
            keep = r
            fl = folds(f["timestamp"], "year", first)
            study["volatility_models"] = vol_study(f, h, fl, r["labels"])
            study["hmm"] = hmm_ablation(f, r["labels"], fl, h)
            study["feature_group_ablation"] = group_ablation(f, r["labels"], fl, h)
            study["feature_families"] = families(f)
            study["analogues"] = {"db": analogue_db(sym, tf, f, r["labels"], h),
                                  "oos_probability_up": analogue_eval(f, r["labels"], fl, h)}
            print(f"  vol/hmm/ablation/analogues done ({time.time() - t0:.0f}s)")
        if (sym, tf, h) == ("XAUUSD", "15m", 3):
            study.setdefault("analogue_dbs", {})["XAUUSD_15m"] = analogue_db(sym, tf, f, r["labels"], h)
    if keep is not None:
        study["comparison_XAUUSD_1h"] = comparison(frames[("XAUUSD", "1h")], keep["extra"]["oos"])
        print(f"  comparison done ({time.time() - t0:.0f}s)")
    study["seconds"] = round(time.time() - t0)
    (OUT / "study.json").write_text(json.dumps(study, indent=1, default=str))
    M.REGISTRY.parent.mkdir(parents=True, exist_ok=True)
    M.REGISTRY.write_text(json.dumps(registry, indent=1, default=str))
    return study


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true")
    a = ap.parse_args()
    run(a.quick)
