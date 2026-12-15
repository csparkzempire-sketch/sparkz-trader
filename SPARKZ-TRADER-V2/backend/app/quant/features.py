"""
SPARKZ QUANT - numerical features. Every column at row t uses candles 0..t only (rolling windows end at t; nothing is
centred; a test truncates the series and checks the past rows do not change). r = log return close-to-close.

Volatility
  atr14            Wilder ATR (app/market/indicators.atr, reused)
  rv20, rv60, rv100  standard deviation of r over 20 / 60 / 100 candles (per candle)
  std20            rolling standard deviation of the close price (price units)
  ewma_vol         sqrt of the exponentially weighted mean of r^2, lambda 0.94 (RiskMetrics)
  hv_annual        rv20 x sqrt(candles per year), candles per year measured from the data itself
  parkinson20      sqrt(mean(ln(H/L)^2) / (4 ln 2))                         range-based
  gk20             sqrt(mean(0.5 ln(H/L)^2 - (2 ln 2 - 1) ln(C/O)^2))       Garman-Klass
  rs20             sqrt(mean(ln(H/C) ln(H/O) + ln(L/C) ln(L/O)))           Rogers-Satchell (drift-robust)
  vol_pct          trailing percentile of rv20 within the same instrument's own last 2,000 candles
  vol_ratio        rv20 / rv100: >= 1.3 expansion, <= 0.75 contraction
Trend (n = 20, 50, 100)
  slope_n          least-squares slope of ln(close) over n candles (per candle)
  r2_n             fit quality of that line (0..1)
  tz_n             slope x n / (rv20 x sqrt(n)): the move along the line in units of its own noise
  er_n             Kaufman efficiency |c_t - c_t-n| / sum |dc| (1 = straight line, 0 = noise)
  roc_n            c_t / c_t-n - 1;  ret_1 / ret_5 / ret_20 / ret_60 log returns
  persist20        share of up candles in 20, minus 0.5
  ma_fast_atr      (close - EMA20) / ATR;  ma_stack_atr (EMA20 - EMA50) / ATR;  ma_slow_atr (EMA50 - EMA200) / ATR
  dev_reg50        (close - the regression line's value now) / the residual standard deviation
Statistics
  z20, z100        (close - rolling mean) / rolling standard deviation
  mom_t20          t-statistic of the mean of r over 20 candles
  skew250, kurt250 skewness and excess kurtosis of r over 250 candles
  ac1_250          lag-1 autocorrelation of r over 250 candles
  vr5_250          variance ratio Var(5-candle returns) / (5 Var(r)) over 250 candles (<1 mean-reverting, >1 trending)
  pct250           percentile of the close within its last 250 candles
  dd250            close / max(close over 250) - 1 (current drawdown)
  semi_ratio60     downside / upside semi-deviation of r over 60 candles
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from app.market.indicators import atr as _atr, ema, trailing_percentile

FEATURES = ["rv20", "vol_pct", "vol_ratio", "parkinson20", "rs20", "tz20", "tz50", "tz100", "r2_50", "er20", "er50",
            "ret_1", "ret_5", "ret_20", "ret_60", "persist20", "ma_fast_atr", "ma_stack_atr", "ma_slow_atr", "dev_reg50",
            "z20", "z100", "mom_t20", "skew250", "kurt250", "ac1_250", "vr5_250", "pct250", "dd250", "semi_ratio60",
            "swing_struct", "dist_sh_atr", "dist_sl_atr", "hour_sin", "hour_cos"]


def _roll_slope(y: np.ndarray, n: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Rolling OLS of y on 0..n-1 ending at each row: (slope, r2, residual std of the window, last-point residual)."""
    m = len(y)
    out_s, out_r2, out_dev = (np.full(m, np.nan) for _ in range(3))
    if m < n:
        return out_s, out_r2, out_dev
    x = np.arange(n, dtype=float)
    xc = x - x.mean()
    sxx = (xc ** 2).sum()
    w = np.lib.stride_tricks.sliding_window_view(y, n)
    ok = np.isfinite(w).all(axis=1)
    ym = w.mean(axis=1)
    slope = (w * xc).sum(axis=1) / sxx
    fit = ym[:, None] + slope[:, None] * xc
    res = w - fit
    sst = ((w - ym[:, None]) ** 2).sum(axis=1)
    ssr = (res ** 2).sum(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        r2 = np.where(sst > 0, 1 - ssr / sst, 0.0)
        rstd = np.sqrt(ssr / max(1, n - 2))
        dev = np.where(rstd > 0, res[:, -1] / rstd, 0.0)
    out_s[n - 1:] = np.where(ok, slope, np.nan)
    out_r2[n - 1:] = np.where(ok, r2, np.nan)
    out_dev[n - 1:] = np.where(ok, dev, np.nan)
    return out_s, out_r2, out_dev


def candles_per_year(ts: pd.Series) -> float:
    t = pd.to_datetime(ts, utc=True)
    span = (t.iloc[-1] - t.iloc[0]).total_seconds() / (365.25 * 86400)
    return len(t) / span if span > 0.05 else float("nan")


def compute(df: pd.DataFrame, swing_left: int = 3, swing_right: int = 3) -> pd.DataFrame:
    """All quant features for a candle frame (sorted, validated). Returns a new frame aligned to df."""
    from app.quant.swings import swing_columns
    f = df[["timestamp", "open", "high", "low", "close"]].copy().reset_index(drop=True)
    f["timestamp"] = pd.to_datetime(f["timestamp"], utc=True)
    if "volume" in df:
        f["tick_volume"] = df["volume"].to_numpy()
    o, h, l, c = (f[k].astype(float) for k in ("open", "high", "low", "close"))
    r = np.log(c).diff()
    f["ret_1"] = r
    f["atr14"] = _atr(f, 14)
    for n in (20, 60, 100):
        f[f"rv{n}"] = r.rolling(n, min_periods=n).std()
    f["std20"] = c.rolling(20).std()
    f["ewma_vol"] = np.sqrt((r ** 2).ewm(alpha=0.06, adjust=False, min_periods=20).mean())
    f["hv_annual"] = f["rv20"] * np.sqrt(candles_per_year(f["timestamp"]))
    hl = np.log(h / l)
    co = np.log(c / o)
    f["parkinson20"] = np.sqrt((hl ** 2).rolling(20).mean() / (4 * np.log(2)))
    f["gk20"] = np.sqrt((0.5 * hl ** 2 - (2 * np.log(2) - 1) * co ** 2).rolling(20).mean().clip(lower=0))
    f["rs20"] = np.sqrt((np.log(h / c) * np.log(h / o) + np.log(l / c) * np.log(l / o)).rolling(20).mean().clip(lower=0))
    f["vol_pct"] = trailing_percentile(f["rv20"], 2000, 250)
    f["vol_ratio"] = f["rv20"] / f["rv100"]
    lc = np.log(c.to_numpy())
    for n in (20, 50, 100):
        s, r2, dev = _roll_slope(lc, n)
        f[f"slope_{n}"], f[f"r2_{n}"] = s, r2
        f[f"tz{n}"] = s * n / (f["rv20"] * np.sqrt(n))
        if n == 50:
            f["dev_reg50"] = dev
        f[f"er{n}"] = (c - c.shift(n)).abs() / c.diff().abs().rolling(n).sum()
        f[f"roc_{n}"] = c / c.shift(n) - 1
    for n in (5, 20, 60):
        f[f"ret_{n}"] = np.log(c / c.shift(n))
    f["persist20"] = (r > 0).astype(float).rolling(20).mean() - 0.5
    e20, e50, e200 = ema(c, 20), ema(c, 50), ema(c, 200)
    f["ema20"], f["ema50"], f["ema200"] = e20, e50, e200
    a = f["atr14"]
    f["ma_fast_atr"] = (c - e20) / a
    f["ma_stack_atr"] = (e20 - e50) / a
    f["ma_slow_atr"] = (e50 - e200) / a
    for n in (20, 100):
        m, sd = c.rolling(n).mean(), c.rolling(n).std()
        f[f"z{n}"] = (c - m) / sd
        f[f"mdev{n}"] = (c - m) / a
    f["mom_t20"] = r.rolling(20).mean() / (r.rolling(20).std() / np.sqrt(20))
    f["skew250"] = r.rolling(250).skew()
    f["kurt250"] = r.rolling(250).kurt()
    f["ac1_250"] = r.rolling(250).corr(r.shift(1))
    r5 = np.log(c / c.shift(5))
    f["vr5_250"] = r5.rolling(250).var() / (5 * r.rolling(250).var())
    f["pct250"] = c.rolling(250).rank(pct=True)
    f["dd250"] = c / c.rolling(250).max() - 1
    dn = r.clip(upper=0)
    up = r.clip(lower=0)
    f["semi_ratio60"] = np.sqrt((dn ** 2).rolling(60).mean()) / np.sqrt((up ** 2).rolling(60).mean())
    hr = f["timestamp"].dt.hour + f["timestamp"].dt.minute / 60
    f["hour_sin"], f["hour_cos"] = np.sin(2 * np.pi * hr / 24), np.cos(2 * np.pi * hr / 24)
    sw = swing_columns(f, swing_left, swing_right)
    for k, v in sw.items():
        f[k] = v
    return f.replace([np.inf, -np.inf], np.nan)


def volatility_state(row) -> dict:
    """Instrument-specific: the level comes from the instrument's own percentile, not from a price threshold."""
    p, ratio = row.get("vol_pct"), row.get("vol_ratio")
    if p is None or not np.isfinite(p):
        return {"level": "UNKNOWN", "dynamics": None, "why": "not enough history for a percentile (250+ candles)"}
    level = ("EXTREME_VOLATILITY" if p >= 0.97 else "HIGH_VOLATILITY" if p >= 0.80 else
             "LOW_VOLATILITY" if p <= 0.20 else "NORMAL_VOLATILITY")
    dyn = None
    if ratio is not None and np.isfinite(ratio):
        dyn = "VOLATILITY_EXPANSION" if ratio >= 1.3 else "VOLATILITY_CONTRACTION" if ratio <= 0.75 else None
    return {"level": level, "dynamics": dyn, "percentile": round(float(p), 3),
            "ratio_20_100": None if ratio is None or not np.isfinite(ratio) else round(float(ratio), 2),
            "why": f"20-candle realised volatility at the {p:.0%} percentile of this instrument's last 2,000 candles"}


def trend_state(row) -> dict:
    """STRONGLY / WEAKLY BULLISH / BEARISH, NEUTRAL, RANGING, CHANGING_REGIME from the numbers; never a forecast."""
    tz20, tz50, tz100 = (row.get(k) for k in ("tz20", "tz50", "tz100"))
    r2, er = row.get("r2_50"), row.get("er50")
    if any(v is None or not np.isfinite(v) for v in (tz20, tz50, tz100, r2, er)):
        return {"state": "UNKNOWN", "evidence": ["not enough candles for the 100-candle regression"]}
    ev = [f"normalised slope 20 / 50 / 100: {tz20:+.2f} / {tz50:+.2f} / {tz100:+.2f}",
          f"regression fit R2(50) {r2:.2f}, efficiency(50) {er:.2f}"]
    if np.sign(tz20) != np.sign(tz100) and abs(tz20) >= 1.0 and abs(tz100) >= 1.0:
        return {"state": "CHANGING_REGIME", "evidence": ev + ["short and long slopes point opposite ways, both large"]}
    s = 1 if tz50 > 0 else -1
    word = "BULLISH" if s == 1 else "BEARISH"
    if abs(tz50) >= 2.0 and r2 >= 0.5 and er >= 0.3 and np.sign(tz20) == s:
        return {"state": f"STRONGLY_{word}", "evidence": ev}
    if abs(tz50) >= 0.75 and np.sign(tz100) != -s:
        return {"state": f"WEAKLY_{word}", "evidence": ev}
    if abs(tz50) < 0.75 and er < 0.2:
        return {"state": "RANGING", "evidence": ev + ["small slope and a low efficiency ratio"]}
    return {"state": "NEUTRAL", "evidence": ev}
