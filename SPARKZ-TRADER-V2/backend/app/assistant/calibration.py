"""
"Strategy agreement" (the assistant's confidence_pct) is the share of the strategies' weighted votes that point the
same way. It is NOT a probability of winning. In the daily history studies, more agreement did not mean better
results (e.g. gold 2008-2026: 55-65 % agreement +0.27R per trade, 85 %+ +0.11R), so the app never shows it as a
chance of success.

What can be shown honestly is how trades at the same agreement level actually did in the history study of that
market and timeframe: number of trades, share that won, average R after costs. This module reads those results from
reports/studies/assistant_<market>_1d.json (the daily studies; other timeframes have no such study, so nothing is
shown for them).
"""

from __future__ import annotations

import json
import re
from functools import lru_cache

from app.config import REPORTS_DIR

BANDS = [("55-65", 55, 65), ("65-75", 65, 75), ("75-85", 75, 85), ("85+", 85, 101)]
FILES = {"XAUUSD": "assistant_dukascopy_1d.json"}           # gold's study ran on Dukascopy XAUUSD
NOT_A_PROBABILITY = ("Strategy agreement = the share of the strategies' votes that agree. It is not a chance of "
                     "winning: in the history tests, higher agreement did not give better results.")


def _base(symbol: str) -> str:
    s = re.sub(r"[^A-Z0-9]", "", symbol.upper())
    for known in ("XAUUSD", "BTCUSD", "ETHUSD", "EURUSD", "GBPUSD", "USDJPY", "EURJPY", "GBPJPY"):
        if s.startswith(known):
            return known
    return s


@lru_cache(maxsize=32)
def _study(symbol: str) -> dict | None:
    base = _base(symbol)
    name = FILES.get(base, f"assistant_{base.lower()}_1d.json")
    p = REPORTS_DIR / "studies" / name
    try:
        d = json.loads(p.read_text())
    except (OSError, ValueError):
        return None
    if d.get("meta", {}).get("symbol") not in (None, base):
        return None
    return d


def band_of(agreement_pct: float | None) -> str | None:
    if agreement_pct is None:
        return None
    return next((b for b, lo, hi in BANDS if lo <= agreement_pct < hi), None)


def agreement_history(symbol: str, timeframe: str, agreement_pct: float | None) -> dict:
    """How trades at this agreement level did in the market's daily history study, or why nothing is shown."""
    out = {"agreement_pct": agreement_pct, "is_probability": False, "note": NOT_A_PROBABILITY}
    if timeframe != "1d":
        return {**out, "available": False, "why": f"no history study of the assistant on {timeframe} for {symbol}"}
    d = _study(symbol)
    if d is None:
        return {**out, "available": False, "why": f"no daily history study for {symbol}"}
    band = band_of(agreement_pct)
    meta = d.get("meta", {})
    period = f"{str(meta.get('first_decision', ''))[:4]}-{str(meta.get('last_decision', ''))[:4]}"
    bands = {k: {f: v.get(f) for f in ("trades", "win_rate_pct", "expectancy_r")} for k, v in d.get("by_band", {}).items()}
    rec = bands.get(band) if band else None
    exp = [bands.get(b, {}).get("expectancy_r") for b, _, _ in BANDS]
    rising = all(a is not None and b is not None and b >= a for a, b in zip(exp, exp[1:]))
    out.update({"available": rec is not None, "band": band, "period": period, "bands": bands,
                "overall": {f: d.get("overall", {}).get(f) for f in ("trades", "win_rate_pct", "expectancy_r")},
                "higher_is_better_in_history": rising})
    if rec:
        out["record"] = rec
        out["text"] = (f"in the {period} test, trades at {band} % agreement: {rec['trades']} trades, "
                       f"{rec['win_rate_pct']} % won, {rec['expectancy_r']:+.2f}R per trade after costs")
    else:
        out["why"] = "agreement below the robot's minimum: no trades in the study"
    return out
