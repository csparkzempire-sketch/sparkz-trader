"""
Which strategy may trade where: decided from the stored history evidence, never assumed.

Strategies the hybrid selector knows (owner's labels):
  TREND_FOLLOWING   the daily assistant robots (gold, BTC, ETH ...): the tested primary engine. Its nine detectors
                    include trend and support/resistance setups; the evidence covers every regime.
  SCALPING          the demo scalper (short trades, minutes).
  RANGE_STRATEGY    a stand-alone range / band-fade strategy (the range_trading detector on its own).
  POSITION_INCREASING  press / ladder / grid / video-style lot escalation: research only.

Validation (app/hybrid/stats.py has the formulas; docs/STRATEGY_AUDIT.md the full write-up):
  Core statistics, all required for PROVISIONALLY_VALIDATED, on the chronological trade list after spread
  (and slippage where modelled):
  - at least 100 trades;
  - average R above 0 with a t-statistic of at least 2, where the t used is the SMALLEST of three: the plain
    t, the HAC (Newey-West) t (trades overlap in time and may be serially correlated) and the t of calendar-month
    sums (clustered trades counted together). The most pessimistic reading decides;
  - a moving-block bootstrap 95 % interval for the average R entirely above 0;
  - out-of-sample: the last 40 % of trades (chronological, never refitted) average above 0;
  - rolling 3-calendar-year windows: at least 60 % positive (a stability check - the strategy's settings were
    fixed beforehand and are not re-optimised per window, so this is NOT walk-forward optimisation);
  - maximum drawdown at most 25R.
  A positive average alone is never enough.

  VALIDATED (the only status that is ever live-eligible) additionally needs ALL of:
  - multiple testing: that conservative t at least the Bonferroni critical value for every daily-assistant configuration
    tested on this history (MULTIPLE_TESTS);
  - provenance: the strategy code, preset and evidence files still match the recorded study fingerprint
    (app/hybrid/provenance.py);
  - swap: the broker's current swap rates (reported by the MT5 bridge) are known for the market, and charging
    2 x those rates keeps the average R above 0 while 1 x keeps the HAC t at 2 or more (the history charges no
    swap and past swap rates are unavailable; app/research/swap_sensitivity.py);
  - independent verification: reports/studies/verification.json records that costs and statistics were checked
    by someone other than the code, for this market and this exact fingerprint.
  Until then the strategy is PROVISIONALLY_VALIDATED: demo and research only, never live.

Statuses:
  VALIDATED                live-eligible (real money still needs its own separate unlock steps, which stay locked)
  PROVISIONALLY_VALIDATED  core statistics pass; promotion checks outstanding. Demo and simulation only.
  DEMO_ONLY                failed or not proven; may run on a DEMO account for research, never on real
  SHADOW                   decisions computed and recorded, never executed
  RESEARCH_ONLY            historical simulation only (and demo research where a module already exists); blocked in
                           real MT5 execution
"""

from __future__ import annotations

import json
from functools import lru_cache

import numpy as np
import pandas as pd

from app.config import REPORTS_DIR
from app.hybrid import stats

CRITERIA = {"min_trades": 100, "min_t": 2.0, "oos_share": 0.4, "min_positive_windows": 0.6, "max_dd_r": 25.0,
            "t_statistic": "smallest of plain, HAC (Newey-West) and monthly-sum t", "bootstrap": "moving block, 95 % interval above 0",
            "swap_margin": 2.0}
LIVE_STATUSES = {"VALIDATED"}
VERIFICATION_FILE = "verification.json"
VERIFICATION_PATH = REPORTS_DIR / "studies" / VERIFICATION_FILE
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


def multiple_tests() -> int:
    """Daily-assistant configurations tried on the same history: every assistant_* study (markets, timeframes,
    top-N, break-even and cost variants) plus the 3 regime filters, the scale-out test and the 2 portfolio rule
    variants. Bonferroni over all of them is deliberately harsh."""
    return len(list((REPORTS_DIR / "studies").glob("assistant_*.json"))) + 6


def evaluate_trades(r: np.ndarray, times: pd.Series) -> dict:
    """The core criteria above on one chronological list of trade results in R (after costs)."""
    n = len(r)
    if n == 0:
        return {"trades": 0, "passed": False, "failed": ["no trades"]}
    mean = float(r.mean())
    t = stats.plain_t(r)
    hac = stats.hac_t(r)
    boot = stats.block_bootstrap(r)
    monthly = stats.monthly_t(r, times)
    tc = round(min(t, hac["t"], monthly["t"]), 2)
    cut = int(n * (1 - CRITERIA["oos_share"]))
    oos = r[cut:]
    years = pd.to_datetime(times, utc=True).dt.year.to_numpy()
    win = pd.Series(r).groupby((years // 3) * 3).mean()
    eq = np.cumsum(r)
    dd = float((np.maximum.accumulate(np.r_[0, eq])[1:] - eq).max())
    lo = (boot["ci95"] or [0, 0])[0]
    checks = {
        "trades": (n >= CRITERIA["min_trades"], f"{n} trades (need {CRITERIA['min_trades']})"),
        "expectancy": (mean > 0 and tc >= CRITERIA["min_t"],
                       f"{mean:+.3f}R per trade, conservative t = {tc:.2f} (smallest of plain {t:.2f}, HAC {hac['t']:.2f}, "
                       f"monthly {monthly['t']:.2f}; need > 0 and t >= 2)"),
        "bootstrap": (boot["ci95"] is not None and lo > 0,
                      f"block-bootstrap 95 % interval {boot['ci95']} (need the lower end above 0)"),
        "out_of_sample": (len(oos) > 0 and float(oos.mean()) > 0,
                          f"last 40 %: {len(oos)} trades, {float(oos.mean()) if len(oos) else 0:+.3f}R per trade"),
        "time_windows": (float((win > 0).mean()) >= CRITERIA["min_positive_windows"],
                         f"{int((win > 0).sum())} of {len(win)} three-year windows positive (need 60 %)"),
        "drawdown": (dd <= CRITERIA["max_dd_r"], f"max drawdown {dd:.1f}R (limit {CRITERIA['max_dd_r']:g}R)"),
    }
    tests = multiple_tests()
    crit = stats.critical_t(tests)
    return {"trades": n, "avg_r": round(mean, 3), "t_stat": round(t, 2), "hac_t": hac["t"], "hac_ci95": hac["ci95"],
            "hac_lags": hac["lags"], "conservative_t": tc, "bootstrap_ci95": boot["ci95"], "monthly_t": monthly["t"], "months": monthly["months"],
            "oos_avg_r": round(float(oos.mean()), 3) if len(oos) else None,
            "positive_windows": f"{int((win > 0).sum())}/{len(win)}", "max_drawdown_r": round(dd, 1),
            "checks": {k: {"passed": bool(v[0]), "detail": v[1]} for k, v in checks.items()},
            "passed": all(v[0] for v in checks.values()), "failed": [v[1] for v in checks.values() if not v[0]],
            "multiple_testing": {"tests": tests, "critical_t": crit, "passed": tc >= crit,
                                 "detail": f"conservative t {tc:.2f} vs Bonferroni critical {crit:.2f} for {tests} "
                                           "configurations tested"}}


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
                    "costs": "spread (+ slippage for crypto) in every trade; no commission (the broker charges none "
                             "on these accounts' spreads); NO overnight swap",
                    "caveats": ["overnight swap not in the history test (see the swap check and "
                                "reports/studies/swap_sensitivity.json)"]}
        except (OSError, ValueError, KeyError):
            return {"trades": 0, "passed": False, "failed": ["evidence file missing"], "source": TRADE_FILES[b]}
    if b in STUDY_FILES:                      # only the summary exists: trade-by-trade checks cannot be made
        try:
            d = json.loads((REPORTS_DIR / "studies" / STUDY_FILES[b]).read_text())
            o = d.get("overall", {})
            return {"trades": o.get("trades"), "avg_r": o.get("expectancy_r"), "passed": False,
                    "failed": ["only a summary study exists: no out-of-sample / walk-forward check on its trades"],
                    "source": f"reports/studies/{STUDY_FILES[b]}", "caveats": ["overnight swap not in the history test"]}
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


@lru_cache(maxsize=8)
def _swap_inputs(symbol: str):
    from app.research.swap_sensitivity import charges, load
    b = base_symbol(symbol)
    tr = load(b)
    nights = np.array([charges(x, y, b)[0] for x, y in zip(tr["entry_time"], tr["exit_time"])], float)
    coef = nights / 100 / 365 * (tr["entry"] / tr["risk"]).to_numpy(float)     # R per trade per 1 %/yr
    return tr["r"].to_numpy(float), coef, tr["long"].to_numpy(bool), float(tr["entry"].iloc[-1])


def swap_check(symbol: str) -> dict:
    """The study re-scored with the broker's CURRENT swap rates (none in the history, none historically known)."""
    from app.costs.swaps import broker_rates
    b = base_symbol(symbol)
    if b not in TRADE_FILES:
        return {"passed": False, "detail": "no trade list to re-score"}
    try:
        r, coef, long, price = _swap_inputs(b)
    except (OSError, ValueError, KeyError):
        return {"passed": False, "detail": "evidence file missing"}
    rates = broker_rates(b, price)
    if rates is None:
        return {"passed": False, "detail": "no broker swap rates received yet (connect the MT5 trading bridge; it "
                                           "reports symbol_info swaps for the traded and watched symbols)"}
    if rates["long_pct"] is None or rates["short_pct"] is None:
        return {"passed": False, "detail": f"broker swap mode {rates['mode']} could not be converted", "broker": rates}
    cost = np.where(long, rates["long_pct"], rates["short_pct"]) * coef
    once, twice = r - cost, r - 2 * cost
    h1 = {"t": round(min(stats.hac_t(once)["t"], stats.plain_t(once)), 2)}
    ok = float(twice.mean()) > 0 and h1["t"] >= CRITERIA["min_t"]
    return {"passed": bool(ok), "broker": rates,
            "avg_r_with_swap": round(float(once.mean()), 3), "t_with_swap": h1["t"],
            "avg_r_with_2x_swap": round(float(twice.mean()), 3),
            "detail": (f"current broker swaps (long {rates['long_pct']}%/yr, short {rates['short_pct']}%/yr): "
                       f"{float(once.mean()):+.3f}R per trade, t {h1['t']:.2f}; at 2x: {float(twice.mean()):+.3f}R "
                       "(need 2x above 0 and 1x t >= 2, smaller of plain and HAC)")}


def verification(symbol: str, fingerprint: str | None) -> dict:
    try:
        rec = json.loads(VERIFICATION_PATH.read_text()).get(base_symbol(symbol))
    except (OSError, ValueError, AttributeError):
        rec = None
    if not rec:
        return {"passed": False, "detail": "no independent check of costs and statistics recorded "
                                           f"(reports/studies/{VERIFICATION_FILE})"}
    if fingerprint is None or rec.get("fingerprint") != fingerprint:
        return {"passed": False, "detail": "the recorded independent check was for a different code/evidence version"}
    return {"passed": True, "detail": f"checked by {rec.get('verified_by', '?')} on {rec.get('date', '?')}"}


def promotion(symbol: str, evidence: dict) -> dict:
    """What still stands between PROVISIONALLY_VALIDATED and VALIDATED (empty blockers = promoted)."""
    from app.hybrid.provenance import check
    prov = check()
    mt = evidence.get("multiple_testing") or {"passed": False, "detail": "not computed"}
    sw = swap_check(symbol)
    ver = verification(symbol, prov.get("current") if prov.get("matches") else None)
    items = {"multiple_testing": mt, "provenance": {"passed": prov["matches"], "detail": prov["detail"]},
             "swap": sw, "independent_verification": ver}
    return {"checks": items, "blockers": [f"{k}: {v['detail']}" for k, v in items.items() if not v["passed"]]}


def registry(symbol: str = "XAUUSD", timeframe: str = "1d") -> list[dict]:
    """Every strategy with its status for this market and timeframe, and why."""
    daily = daily_evidence(symbol) if timeframe == "1d" else {
        "trades": 0, "passed": False, "failed": [f"the daily robot is only tested on 1d, not {timeframe}"]}
    sc = scalping_evidence()
    trend = {"strategy": "TREND_FOLLOWING", "engine": "daily assistant robot", "status": "SHADOW", "evidence": daily}
    if daily.get("passed"):
        promo = promotion(symbol, daily)
        trend["status"] = "VALIDATED" if not promo["blockers"] else "PROVISIONALLY_VALIDATED"
        trend["promotion"] = promo
    out = [
        trend,
        {"strategy": "SCALPING", "engine": "demo scalper",
         "status": "DEMO_ONLY", "evidence": sc},
        {"strategy": "RANGE_STRATEGY", "engine": "stand-alone range / band fade",
         "status": "SHADOW", "evidence": {"trades": 0, "passed": False, "failed": [
             "no stand-alone validation; fading 20-candle range edges lost on gold, BTC, ETH and EURUSD at 1h/4h/1d "
             "(chart scan replay)"]}},
        {"strategy": "CANDLESTICK", "engine": "candlestick intelligence (patterns + price action, 15m setup)",
         "status": "SHADOW", "evidence": {"trades": 0, "passed": False, "failed": [
             "SHADOW_MODE by design: decisions are shown and recorded only; the local gold history scan "
             "(reports/studies/candlestick_patterns.json) shows no pattern with a reliably positive result after costs"]}},
        {"strategy": "CHART_PATTERN", "engine": "chart pattern intelligence (formations + breakout / retest, 15m setup)",
         "status": "SHADOW", "evidence": {"trades": 0, "passed": False, "failed": [
             "SHADOW_MODE by design until independently validated; history scan in "
             "reports/studies/chart_patterns.json (aggressive and conservative entries tested separately)"]}},
        {"strategy": "QUANT", "engine": "SPARKZ QUANT (quantitative market intelligence, 1h)",
         "status": "SHADOW", "evidence": {"trades": 0, "passed": False, "failed": [
             "SHADOW_MODE by design: no forecast model passed out-of-sample validation (reports/quant/study.json); "
             "models need owner approval before any probability is shown"]}},
        {"strategy": "POSITION_INCREASING", "engine": "press / ladder / grid / video-style lot escalation",
         "status": "RESEARCH_ONLY", "evidence": {"passed": False, "failed": [
             "lost in every test and blew small accounts (report sections 20 and 26); never on a real account"]}},
    ]
    for x in out:
        x["live_eligible"] = x["status"] in LIVE_STATUSES
    return out


def status_of(strategy: str, symbol: str, timeframe: str) -> dict:
    return next(x for x in registry(symbol, timeframe) if x["strategy"] == strategy)


def may_execute(status: str, account: str) -> bool:
    """account: 'real', 'demo' or 'simulation'."""
    if status in LIVE_STATUSES:
        return True
    if status in ("PROVISIONALLY_VALIDATED", "DEMO_ONLY"):
        return account in ("demo", "simulation")
    if status == "RESEARCH_ONLY":
        return account == "simulation"            # demo research runs only through modules that check demo themselves
    return False                                   # SHADOW
