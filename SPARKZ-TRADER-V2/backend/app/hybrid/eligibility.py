"""
Which strategy may trade where: decided from the stored history evidence, never assumed.

Strategies the hybrid selector knows (owner's labels):
  TREND_FOLLOWING   the daily assistant robots (gold, BTC, ETH ...): the tested primary engine. Its nine detectors
                    include trend and support/resistance setups; the evidence covers every regime.
  SCALPING          the demo scalper (short trades, minutes).
  RANGE_STRATEGY    a stand-alone range / band-fade strategy (the range_trading detector on its own).
  POSITION_INCREASING  press / ladder / grid / video-style lot escalation: research only.

Validation criteria (all required for VALIDATED), computed from the trade records:
  - at least 100 trades;
  - average R after costs above 0, with a t-statistic of at least 2;
  - out-of-sample: the last 40 % of trades (chronological) average above 0;
  - walk-forward: at least 60 % of 3-year windows positive;
  - maximum drawdown at most 25R;
  - costs: spread (and slippage where modelled) included in every trade.
Swap / overnight financing is NOT in any test yet: shown as a caveat for every daily strategy.

Statuses:
  VALIDATED        may trade on demo and (once real money is unlocked by its own separate steps) real
  DEMO_ONLY        failed or not proven; may run on a DEMO account for research, never on real
  SHADOW           decisions computed and recorded, never executed
  RESEARCH_ONLY    historical simulation only (and demo research where a module already exists); blocked in
                   real MT5 execution
"""

from __future__ import annotations

import json
from functools import lru_cache

import numpy as np
import pandas as pd

from app.config import REPORTS_DIR

CRITERIA = {"min_trades": 100, "min_t": 2.0, "oos_share": 0.4, "min_positive_windows": 0.6, "max_dd_r": 25.0}
TRADE_FILES = {"XAUUSD": "portfolio_trades_XAUUSD.json", "BTCUSD": "portfolio_trades_BTCUSD.json",
               "ETHUSD": "portfolio_trades_ETHUSD.json"}
STUDY_FILES = {"EURUSD": "assistant_eurusd_1d.json", "GBPUSD": "assistant_gbpusd_1d.json",
               "USDJPY": "assistant_usdjpy_1d.json", "EURJPY": "assistant_eurjpy_1d.json",
               "GBPJPY": "assistant_gbpjpy_1d.json", "USOIL": "assistant_lightcmdusd_1d.json",
               "US500": "assistant_usa500idxusd_1d.json", "USTEC": "assistant_usatechidxusd_1d.json"}
ALIASES = {"XTIUSD": "USOIL", "WTI": "USOIL", "SPX500": "US500", "NAS100": "USTEC"}


def base_symbol(symbol: str) -> str:
    import re
    s = re.sub(r"[^A-Z0-9]", "", symbol.upper())
    s = ALIASES.get(s, s)
    for k in list(TRADE_FILES) + list(STUDY_FILES):
        if s.startswith(k):
            return k
    return s


def evaluate_trades(r: np.ndarray, times: pd.Series) -> dict:
    """The criteria above on one chronological list of trade results in R (after costs)."""
    n = len(r)
    if n == 0:
        return {"trades": 0, "passed": False, "failed": ["no trades"]}
    mean = float(r.mean())
    t = float(mean / (r.std(ddof=1) / np.sqrt(n))) if n > 2 and r.std(ddof=1) > 0 else 0.0
    cut = int(n * (1 - CRITERIA["oos_share"]))
    oos = r[cut:]
    years = pd.to_datetime(times, utc=True).dt.year.to_numpy()
    win = pd.Series(r).groupby((years // 3) * 3).mean()
    eq = np.cumsum(r)
    dd = float((np.maximum.accumulate(np.r_[0, eq])[1:] - eq).max())
    checks = {
        "trades": (n >= CRITERIA["min_trades"], f"{n} trades (need {CRITERIA['min_trades']})"),
        "expectancy": (mean > 0 and t >= CRITERIA["min_t"], f"{mean:+.3f}R per trade, t = {t:.2f} (need > 0 and t >= 2)"),
        "out_of_sample": (len(oos) > 0 and float(oos.mean()) > 0,
                          f"last 40 %: {len(oos)} trades, {float(oos.mean()) if len(oos) else 0:+.3f}R per trade"),
        "walk_forward": (float((win > 0).mean()) >= CRITERIA["min_positive_windows"],
                         f"{int((win > 0).sum())} of {len(win)} three-year windows positive (need 60 %)"),
        "drawdown": (dd <= CRITERIA["max_dd_r"], f"max drawdown {dd:.1f}R (limit {CRITERIA['max_dd_r']:g}R)"),
    }
    return {"trades": n, "avg_r": round(mean, 3), "t_stat": round(t, 2), "oos_avg_r": round(float(oos.mean()), 3) if len(oos) else None,
            "positive_windows": f"{int((win > 0).sum())}/{len(win)}", "max_drawdown_r": round(dd, 1),
            "checks": {k: {"passed": bool(v[0]), "detail": v[1]} for k, v in checks.items()},
            "passed": all(v[0] for v in checks.values()), "failed": [v[1] for v in checks.values() if not v[0]]}


@lru_cache(maxsize=32)
def daily_evidence(symbol: str) -> dict:
    """Evidence for the daily assistant robot on one market."""
    b = base_symbol(symbol)
    if b in TRADE_FILES:
        try:
            d = json.loads((REPORTS_DIR / "studies" / TRADE_FILES[b]).read_text())
            tr = pd.DataFrame(d["trades"]).sort_values("entry_time")
            ev = evaluate_trades(tr["r"].to_numpy(float), tr["entry_time"])
            first, last = str(tr["entry_time"].iloc[0])[:4], str(tr["entry_time"].iloc[-1])[:4]
            return {**ev, "source": f"reports/studies/{TRADE_FILES[b]}", "period": f"{first}-{last}",
                    "costs": "spread (+ slippage for crypto) in every trade", "caveats": ["overnight swap not included"]}
        except (OSError, ValueError, KeyError):
            return {"trades": 0, "passed": False, "failed": ["evidence file missing"], "source": TRADE_FILES[b]}
    if b in STUDY_FILES:                      # only the summary exists: trade-by-trade checks cannot be made
        try:
            d = json.loads((REPORTS_DIR / "studies" / STUDY_FILES[b]).read_text())
            o = d.get("overall", {})
            return {"trades": o.get("trades"), "avg_r": o.get("expectancy_r"), "passed": False,
                    "failed": ["only a summary study exists: no out-of-sample / walk-forward check on its trades"],
                    "source": f"reports/studies/{STUDY_FILES[b]}", "caveats": ["overnight swap not included"]}
        except (OSError, ValueError):
            pass
    return {"trades": 0, "passed": False, "failed": [f"no history test of the daily robot on {symbol}"], "source": None}


@lru_cache(maxsize=1)
def scalping_evidence() -> dict:
    """The scalper's trend-following analysis at a fixed 0.01 lot (the cleanest test of its entries)."""
    try:
        d = json.loads((REPORTS_DIR / "studies" / "scalp_trend.json").read_text())
        run = d["runs"]["analysis_fixed_0.01_$10000"]
        return {"trades": run["cycles"], "avg_r": run["avg_r"], "t_stat": run.get("t_stat"), "passed": False,
                "failed": [f"{run['cycles']} trades, {run['avg_r']:+.3f}R per trade after costs (t = {run.get('t_stat')}): "
                           "negative expectancy"],
                "source": "reports/studies/scalp_trend.json (gold 1m, 2025, spread 0.24 + slippage 0.05)",
                "also": "every other scalping test lost too (report section 26)"}
    except (OSError, ValueError, KeyError):
        return {"trades": 0, "passed": False, "failed": ["scalping evidence file missing"]}


def registry(symbol: str = "XAUUSD", timeframe: str = "1d") -> list[dict]:
    """Every strategy with its status for this market and timeframe, and why."""
    daily = daily_evidence(symbol) if timeframe == "1d" else {
        "trades": 0, "passed": False, "failed": [f"the daily robot is only tested on 1d, not {timeframe}"]}
    sc = scalping_evidence()
    return [
        {"strategy": "TREND_FOLLOWING", "engine": "daily assistant robot",
         "status": "VALIDATED" if daily.get("passed") else "SHADOW", "evidence": daily},
        {"strategy": "SCALPING", "engine": "demo scalper",
         "status": "VALIDATED" if sc.get("passed") else "DEMO_ONLY", "evidence": sc},
        {"strategy": "RANGE_STRATEGY", "engine": "stand-alone range / band fade",
         "status": "SHADOW", "evidence": {"trades": 0, "passed": False, "failed": [
             "no stand-alone validation; fading 20-candle range edges lost on gold, BTC, ETH and EURUSD at 1h/4h/1d "
             "(chart scan replay)"]}},
        {"strategy": "POSITION_INCREASING", "engine": "press / ladder / grid / video-style lot escalation",
         "status": "RESEARCH_ONLY", "evidence": {"passed": False, "failed": [
             "lost in every test and blew small accounts (report sections 20 and 26); never on a real account"]}},
    ]


def status_of(strategy: str, symbol: str, timeframe: str) -> dict:
    return next(x for x in registry(symbol, timeframe) if x["strategy"] == strategy)


def may_execute(status: str, account: str) -> bool:
    """account: 'real', 'demo' or 'simulation'."""
    if status == "VALIDATED":
        return True
    if status == "DEMO_ONLY":
        return account in ("demo", "simulation")
    if status == "RESEARCH_ONLY":
        return account == "simulation"            # demo research runs only through modules that check demo themselves
    return False                                   # SHADOW
