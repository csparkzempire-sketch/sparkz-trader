"""
Statistics used to judge a strategy's trade record. Kept in one place so the eligibility rules, the swap study
and the documentation all mean the same thing.

  hac_t           mean / Newey-West (HAC) standard error, Bartlett kernel, lags = floor(4 (n/100)^(2/9)).
                  Trades are taken in entry order; daily robots hold for days, so neighbouring trades overlap and
                  their results can be correlated. HAC widens the error bar for that; the plain t-stat does not.
  monthly_t       the same question asked of calendar-month sums of R (overlapping trades fall in the same month),
                  a second, independent way of handling clustering.
  block_bootstrap moving-block bootstrap of the trade sequence (block = ceil(n^(1/3)), 5000 resamples, fixed seed):
                  a 95 % confidence interval for the mean R that keeps short runs of correlated trades together.
  critical_t      one-sided Bonferroni critical value for `tests` configurations: z(1 - alpha / tests). Many daily
                  assistant variants were tested on the same history; the best of many looks better than it is.
  Bonferroni is conservative (the variants are correlated, so the true family size is smaller); it is used
  because it cannot understate the problem.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
from scipy.stats import norm

ALPHA = 0.05
BOOT_RESAMPLES = 5000
SEED = 20261209


def plain_t(r: np.ndarray) -> float:
    n = len(r)
    sd = r.std(ddof=1) if n > 2 else 0.0
    return float(r.mean() / (sd / math.sqrt(n))) if sd > 0 else 0.0


def hac_se(r: np.ndarray, lags: int | None = None) -> tuple[float, int]:
    n = len(r)
    if lags is None:
        lags = int(math.floor(4 * (n / 100.0) ** (2 / 9)))
    e = r - r.mean()
    s = float(e @ e) / n
    for k in range(1, min(lags, n - 1) + 1):
        w = 1 - k / (lags + 1)
        s += 2 * w * float(e[k:] @ e[:-k]) / n
    return math.sqrt(max(s, 0.0) / n), lags


def hac_t(r: np.ndarray) -> dict:
    if len(r) < 3:
        return {"t": 0.0, "se": None, "lags": 0, "ci95": None}
    se, lags = hac_se(r)
    m = float(r.mean())
    return {"t": round(m / se, 2) if se > 0 else 0.0, "se": round(se, 4), "lags": lags,
            "ci95": [round(m - 1.96 * se, 3), round(m + 1.96 * se, 3)]}


def monthly_t(r: np.ndarray, times) -> dict:
    s = pd.Series(r, index=pd.to_datetime(pd.Series(times), utc=True).dt.tz_convert(None).dt.to_period("M").to_numpy())
    m = s.groupby(level=0).sum().to_numpy(float)
    return {"months": len(m), "t": round(plain_t(m), 2) if len(m) > 2 else 0.0}


def block_bootstrap(r: np.ndarray, resamples: int = BOOT_RESAMPLES, seed: int = SEED) -> dict:
    n = len(r)
    if n < 10:
        return {"ci95": None, "block": None}
    b = int(math.ceil(n ** (1 / 3)))
    rng = np.random.default_rng(seed)
    k = int(math.ceil(n / b))
    starts = rng.integers(0, n - b + 1, size=(resamples, k))
    idx = (starts[:, :, None] + np.arange(b)[None, None, :]).reshape(resamples, -1)[:, :n]
    means = r[idx].mean(axis=1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    return {"ci95": [round(float(lo), 3), round(float(hi), 3)], "block": b, "resamples": resamples, "seed": seed}


def critical_t(tests: int, alpha: float = ALPHA) -> float:
    return round(float(norm.ppf(1 - alpha / max(1, tests))), 2)
