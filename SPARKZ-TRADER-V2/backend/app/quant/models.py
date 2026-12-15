"""
SPARKZ QUANT - forecasting models, calibration metrics, volatility models, HMM, analogues and the model registry.

Outcome definition (fixed before any model is fitted): over the next h candles of timeframe tf,
  UP        close[t+h] - close[t] >  cost      (cost = the instrument's spread + 2 x slippage, price units)
  DOWN      close[t+h] - close[t] < -cost
  SIDEWAYS  otherwise
Probabilities are two separate binary models P(UP), P(DOWN); P(SIDEWAYS) = 1 - both (clipped at 0).

A probability is shown on the dashboard ONLY when its model is in the registry with status VALIDATED and the owner
has approved it (`approved: true`, set by hand). VALIDATED requires, on chronological out-of-sample folds
(purged: a training row's outcome window must end before the test fold starts, plus an embargo of h candles):
  - pooled Brier skill score vs the training base rate > 0 with a fold-bootstrap 95 % interval above 0,
  - a positive skill score in at least 70 % of the folds,
  - reliability: every probability decile with >= 200 cases within 0.05 of the observed frequency.
Otherwise the dashboard says PROBABILITY NOT YET VALIDATED.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

import numpy as np
import pandas as pd

from app.config import REPORTS_DIR

REGISTRY = REPORTS_DIR / "quant" / "model_registry.json"
MODEL_FEATURES = ["rv20", "vol_pct", "vol_ratio", "rs20", "tz20", "tz50", "tz100", "r2_50", "er20", "er50", "ret_1",
                  "ret_5", "ret_20", "ret_60", "persist20", "ma_fast_atr", "ma_stack_atr", "ma_slow_atr", "dev_reg50",
                  "z20", "z100", "mom_t20", "skew250", "kurt250", "ac1_250", "vr5_250", "pct250", "dd250",
                  "semi_ratio60", "swing_struct", "dist_sh_atr", "dist_sl_atr", "hour_sin", "hour_cos"]
GROUPS = {"volatility": ["rv20", "vol_pct", "vol_ratio", "rs20"],
          "trend": ["tz20", "tz50", "tz100", "r2_50", "er20", "er50", "ma_fast_atr", "ma_stack_atr", "ma_slow_atr",
                    "dev_reg50", "persist20"],
          "returns": ["ret_1", "ret_5", "ret_20", "ret_60", "mom_t20"],
          "statistics": ["z20", "z100", "skew250", "kurt250", "ac1_250", "vr5_250", "pct250", "dd250", "semi_ratio60"],
          "swings": ["swing_struct", "dist_sh_atr", "dist_sl_atr"], "time": ["hour_sin", "hour_cos"]}


def labels(f: pd.DataFrame, h: int, cost: float) -> pd.DataFrame:
    c = f["close"].to_numpy(float)
    H, L = f["high"].to_numpy(float), f["low"].to_numpy(float)
    a = f["atr14"].to_numpy(float)
    m = len(c)
    fwd = np.full(m, np.nan)
    fwd[:m - h] = c[h:] - c[:m - h]
    win = np.lib.stride_tricks.sliding_window_view
    mfe_up, mae_up = np.full(m, np.nan), np.full(m, np.nan)
    if m > h:
        hh = win(H[1:], h).max(axis=1)[:m - h]
        ll = win(L[1:], h).min(axis=1)[:m - h]
        mfe_up[:m - h] = (hh - c[:m - h]) / a[:m - h]
        mae_up[:m - h] = (c[:m - h] - ll) / a[:m - h]
    r = np.full(m, np.nan)
    r[:m - h] = np.log(c[h:] / c[:m - h])
    rv = np.full(m, np.nan)
    lr = np.r_[np.nan, np.diff(np.log(c))]
    if m > h:
        rv[:m - h] = np.sqrt(np.nanmean(win(lr[1:] ** 2, h), axis=1))[:m - h]
    return pd.DataFrame({"fwd": fwd, "up": (fwd > cost).astype(float), "dn": (fwd < -cost).astype(float),
                         "fwd_ret": r, "fwd_rv": rv, "mfe_up_atr": mfe_up, "mae_up_atr": mae_up,
                         "valid": np.isfinite(fwd)})


# ----------------------------------------------------------------------------------------------- metrics
def brier(p, y):
    return float(np.mean((p - y) ** 2))


def logloss(p, y):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


def reliability(p, y, bins: int = 10) -> list[dict]:
    q = np.quantile(p, np.linspace(0, 1, bins + 1))
    q[0], q[-1] = -np.inf, np.inf
    idx = np.clip(np.searchsorted(q, p, side="right") - 1, 0, bins - 1)
    out = []
    for b in range(bins):
        m = idx == b
        if m.sum():
            out.append({"n": int(m.sum()), "mean_predicted": round(float(p[m].mean()), 4),
                        "observed": round(float(y[m].mean()), 4)})
    return out


def auc(p, y) -> float | None:
    from sklearn.metrics import roc_auc_score
    if len(np.unique(y)) < 2:
        return None
    return float(roc_auc_score(y, p))


def evaluate_probs(folds: list[dict]) -> dict:
    """folds: [{'p': model probs, 'base': base-rate probs, 'y': outcomes}]. Pooled + per-fold metrics and verdict."""
    P = np.concatenate([f["p"] for f in folds])
    B = np.concatenate([f["base"] for f in folds])
    Y = np.concatenate([f["y"] for f in folds])
    per = []
    for f in folds:
        bs, bb = brier(f["p"], f["y"]), brier(f["base"], f["y"])
        per.append({"n": len(f["y"]), "label": f.get("label"), "brier": round(bs, 5), "brier_base": round(bb, 5),
                    "bss": round(1 - bs / bb, 4) if bb > 0 else None})
    bss = 1 - brier(P, Y) / brier(B, Y)
    rng = np.random.default_rng(7)
    boots = []
    for _ in range(400):
        pick = rng.integers(0, len(folds), len(folds))
        p = np.concatenate([folds[k]["p"] for k in pick])
        b = np.concatenate([folds[k]["base"] for k in pick])
        y = np.concatenate([folds[k]["y"] for k in pick])
        bb = brier(b, y)
        boots.append(1 - brier(p, y) / bb if bb > 0 else 0)
    ci = [round(float(np.quantile(boots, 0.025)), 4), round(float(np.quantile(boots, 0.975)), 4)]
    rel = reliability(P, Y)
    gaps = [abs(r["mean_predicted"] - r["observed"]) for r in rel if r["n"] >= 200]
    share_pos = np.mean([1 if (x["bss"] or 0) > 0 else 0 for x in per]) if per else 0
    checks = {"bss_positive_ci": ci[0] > 0, "folds_positive_70pct": share_pos >= 0.7,
              "reliability_within_0.05": bool(gaps) and max(gaps) <= 0.05}
    return {"n": int(len(Y)), "base_rate": round(float(Y.mean()), 4), "brier": round(brier(P, Y), 5),
            "brier_base": round(brier(B, Y), 5), "bss": round(float(bss), 4), "bss_ci95": ci,
            "log_loss": round(logloss(P, Y), 5), "log_loss_base": round(logloss(B, Y), 5), "auc": auc(P, Y),
            "folds_positive_share": round(float(share_pos), 2), "reliability": rel,
            "max_reliability_gap": round(max(gaps), 4) if gaps else None, "per_fold": per, "checks": checks,
            "status": "VALIDATED" if all(checks.values()) else "NOT_VALIDATED"}


# ----------------------------------------------------------------------------------------------- volatility models
def garch_fit(r: np.ndarray) -> dict:
    """GARCH(1,1) by maximum likelihood (normal), r demeaned. Variance recursion via a linear filter."""
    from scipy.optimize import minimize
    from scipy.signal import lfilter
    x = r[np.isfinite(r)]
    x = x - x.mean()
    v0 = x.var()

    def var_path(p):
        w, a, b = p
        s = lfilter([a], [1, -b], np.r_[v0, x[:-1] ** 2]) + w / (1 - b)
        return np.maximum(s, 1e-12)

    def nll(p):
        w, a, b = p
        if w <= 0 or a < 0 or b < 0 or a + b >= 0.999:
            return 1e12
        s = var_path(p)
        return 0.5 * np.sum(np.log(s) + x ** 2 / s)
    best = minimize(nll, [v0 * 0.05, 0.05, 0.9], method="Nelder-Mead", options={"maxiter": 600, "xatol": 1e-8})
    w, a, b = best.x
    return {"omega": float(w), "alpha": float(a), "beta": float(b), "ok": bool(best.success or best.fun < 1e11)}


def garch_forecast(r: np.ndarray, p: dict, h: int) -> np.ndarray:
    """One-step conditional variance at every row (uses returns up to that row), then the mean variance over the next
    h steps from the GARCH recursion. Returns per-candle volatility forecasts."""
    from scipy.signal import lfilter
    x = np.nan_to_num(r - np.nanmean(r))
    w, a, b = p["omega"], p["alpha"], p["beta"]
    s1 = lfilter([a], [1, -b], x ** 2) + w / (1 - b)                     # variance for t+1 given r up to t
    lr = w / (1 - a - b) if a + b < 1 else s1
    k = np.arange(h)
    pers = (a + b) ** k
    mean_var = lr + (s1[:, None] - lr) * pers[None, :]
    return np.sqrt(np.maximum(mean_var.mean(axis=1), 1e-14))


def qlike(forecast_var, realized_var) -> float:
    f = np.maximum(forecast_var, 1e-14)
    rv = np.maximum(realized_var, 1e-14)
    return float(np.mean(rv / f - np.log(rv / f) - 1))


# ----------------------------------------------------------------------------------------------- HMM (research)
def hmm_fit(x: np.ndarray, k: int = 2, iters: int = 40) -> dict:
    """Gaussian HMM on returns by Baum-Welch (scaled). Research only."""
    x = x[np.isfinite(x)]
    n = len(x)
    qs = np.quantile(np.abs(x), np.linspace(0.3, 0.9, k))
    mu = np.zeros(k)
    sd = np.maximum(qs, 1e-6)
    A = np.full((k, k), 0.05 / (k - 1))
    np.fill_diagonal(A, 0.95)
    pi = np.full(k, 1 / k)
    for _ in range(iters):
        B = np.exp(-0.5 * ((x[:, None] - mu) / sd) ** 2) / (sd * np.sqrt(2 * np.pi)) + 1e-300
        al = np.zeros((n, k))
        c = np.zeros(n)
        al[0] = pi * B[0]
        c[0] = al[0].sum()
        al[0] /= c[0]
        for t in range(1, n):
            al[t] = (al[t - 1] @ A) * B[t]
            c[t] = al[t].sum()
            al[t] /= c[t]
        be = np.ones((n, k))
        for t in range(n - 2, -1, -1):
            be[t] = (A @ (B[t + 1] * be[t + 1])) / c[t + 1]
        g = al * be
        g /= g.sum(axis=1, keepdims=True)
        xi = (al[:-1, :, None] * A[None] * (B[1:] * be[1:])[:, None, :]) / c[1:, None, None]
        A = xi.sum(axis=0) / g[:-1].sum(axis=0)[:, None]
        A /= A.sum(axis=1, keepdims=True)
        pi = g[0]
        w = g.sum(axis=0)
        mu = (g * x[:, None]).sum(axis=0) / w
        sd = np.sqrt((g * (x[:, None] - mu) ** 2).sum(axis=0) / w)
        sd = np.maximum(sd, 1e-7)
    order = np.argsort(sd)
    return {"A": A[order][:, order].tolist(), "mu": mu[order].tolist(), "sd": sd[order].tolist(), "pi": pi[order].tolist()}


def hmm_filter(x: np.ndarray, p: dict) -> np.ndarray:
    """Causal (forward-only) probability of the highest-volatility state at every row."""
    A, mu, sd = np.array(p["A"]), np.array(p["mu"]), np.array(p["sd"])
    k = len(mu)
    out = np.full(len(x), np.nan)
    a = np.array(p["pi"])
    for t, v in enumerate(x):
        if not np.isfinite(v):
            out[t] = a[-1]
            continue
        b = np.exp(-0.5 * ((v - mu) / sd) ** 2) / sd + 1e-300
        a = (a @ A) * b
        a /= a.sum()
        out[t] = a[-1]
    return out


# ----------------------------------------------------------------------------------------------- registry
@dataclass
class LinearModel:
    """A fitted logistic model stored as plain numbers (version-controlled JSON, no pickles)."""
    features: list
    mean: list
    scale: list
    coef: list
    intercept: float

    def predict(self, X: np.ndarray) -> np.ndarray:
        z = (np.nan_to_num(X) - np.array(self.mean)) / np.array(self.scale)
        z = np.clip(np.nan_to_num(z), -8, 8)
        return 1 / (1 + np.exp(-(z @ np.array(self.coef) + self.intercept)))


def fit_logistic(X: np.ndarray, y: np.ndarray, features: list, C: float = 0.05) -> LinearModel:
    from sklearn.linear_model import LogisticRegression
    mean = np.nanmean(X, axis=0)
    scale = np.nanstd(X, axis=0)
    scale[scale == 0] = 1
    Z = np.clip(np.nan_to_num((np.nan_to_num(X, nan=0) - mean) / scale), -8, 8)
    m = LogisticRegression(C=C, max_iter=400)
    m.fit(Z, y)
    return LinearModel(list(features), mean.tolist(), scale.tolist(), m.coef_[0].tolist(), float(m.intercept_[0]))


def version_of(d: dict) -> str:
    return hashlib.sha256(json.dumps(d, sort_keys=True, default=str).encode()).hexdigest()[:12]


def load_registry() -> dict:
    try:
        return json.loads(REGISTRY.read_text())
    except (OSError, ValueError):
        return {"models": {}}


def live_model(symbol: str, tf: str, h: int, target: str) -> tuple[LinearModel | None, dict]:
    """The production model for this symbol / timeframe / horizon / target ('up' or 'dn') and its status."""
    reg = load_registry()
    key = f"{symbol}:{tf}:h{h}:{target}"
    e = reg.get("models", {}).get(key)
    if not e:
        return None, {"status": "NO_MODEL", "key": key}
    st = {"status": e["validation"]["status"], "approved": bool(e.get("approved")), "version": e["version"], "key": key,
          "horizon": f"{h} x {tf}", "trained_until": e.get("trained_until"), "bss": e["validation"].get("bss"),
          "bss_ci95": e["validation"].get("bss_ci95")}
    return LinearModel(**e["model"]), st
