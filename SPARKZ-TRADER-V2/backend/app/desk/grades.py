"""
ANALYSIS DESK - grades. Every trade idea carries the grade its strategy EARNED in the stored tests (never assumed):

  PROVEN      the strategy's own trade history passed the eligibility checks for this market
              (hybrid eligibility: VALIDATED / PROVISIONALLY_VALIDATED) - today: daily trend-following on gold,
              BTC and ETH
  PROMISING   a positive out-of-sample result that is not yet proven (multiple-testing risk) - today: the 1h
              symmetrical-triangle breakout (aggressive entry) on gold
  UNPROVEN / LOSING   everything else - not shown as a trade idea (the owner chose "proven + promising")
"""

from __future__ import annotations

import json

from app.config import REPORTS_DIR

SHOWN = ("PROVEN", "PROMISING")


def _read(p):
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None


def trend_following(base: str) -> dict:
    from app.hybrid import eligibility as elig
    try:
        st = elig.status_of("TREND_FOLLOWING", base, "1d")["status"]
    except Exception:
        st = "SHADOW"
    d = _read(REPORTS_DIR / "studies" / f"portfolio_trades_{base}.json")
    o = (d or {}).get("overall") or {}
    ev = (f"{o['trades']} daily trades, {o['expectancy_r']:+.2f} R per trade, win {o['win_rate_pct']}%, PF "
          f"{o['profit_factor']} (t {o.get('t_stat')})" if o else "no stored trade history for this market")
    grade = "PROVEN" if st in ("VALIDATED", "PROVISIONALLY_VALIDATED") else "UNPROVEN"
    return {"strategy": "Daily trend-following", "key": "TREND_FOLLOWING", "grade": grade, "eligibility": st,
            "evidence": ev, "timeframe": "1d", "caveat": "tests charged no overnight swap; demo forward test pending"}


def triangle(base: str) -> dict:
    d = _read(REPORTS_DIR / "studies" / "chart_patterns.json")
    try:
        x = d["timeframes"]["1h"]["patterns"]["symmetrical_triangle"]["AGGRESSIVE"]
        a, e = x["all"], x["evaluation"]
        ok = base == (d.get("symbol") or "XAUUSD") and a["n"] >= 30 and a["expectancy_r"]["ci95"][0] > 0
        ev = (f"{a['n']} trades, {a['expectancy_r']['mean']:+.2f} R per trade (95 % CI {a['expectancy_r']['ci95'][0]:+.2f} to "
              f"{a['expectancy_r']['ci95'][1]:+.2f}); later holdout {e['expectancy_r']['mean']:+.2f} R over {e['n']} trades")
    except (TypeError, KeyError):
        ok, ev = False, "no stored chart-pattern study"
    return {"strategy": "1h symmetrical-triangle breakout", "key": "CHART_TRIANGLE_1H", "grade": "PROMISING" if ok else "UNPROVEN",
            "evidence": ev if ok else (ev if base == "XAUUSD" else "tested on gold only"), "timeframe": "1h",
            "caveat": "1 of 66 pattern / entry combinations tested: could be luck; 15m version was negative"}
