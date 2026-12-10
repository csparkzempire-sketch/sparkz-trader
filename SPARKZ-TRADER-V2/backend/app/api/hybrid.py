"""Hybrid strategy selector: which strategy may trade where (from the stored evidence), its decisions, and an
on-demand decision for any market the chart can load. Read-only: it never places or changes a trade."""

from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Query

from app.api.state import STATE
from app.backtest.metrics import clean
from app.config import REPORTS_DIR
from app.hybrid import eligibility

router = APIRouter(prefix="/api/hybrid", tags=["hybrid"])


@router.get("/status")
def status(symbol: str = Query("XAUUSD", max_length=20), tf: str = Query("1d")):
    try:
        rf = json.loads((REPORTS_DIR / "studies" / "regime_filter.json").read_text())
        regime_test = {"verdict": rf.get("verdict"), "rule": rf.get("rule"), "trades": rf.get("trades_labelled"),
                       "filters": {k: v["all"] for k, v in rf.get("filters", {}).items()},
                       "by_regime": {k: {f: v[f] for f in ("trades", "avg_r", "total_r")} for k, v in rf.get("by_regime", {}).items()}}
    except (OSError, ValueError):
        regime_test = None
    return clean({"mode": STATE.selector.mode if STATE.selector else None, "symbol": symbol.upper(), "timeframe": tf,
                  "strategies": eligibility.registry(symbol, tf), "criteria": eligibility.CRITERIA,
                  "regime_filter_test": regime_test})


@router.get("/decisions")
def decisions(limit: int = Query(50, ge=1, le=500), symbol: str | None = None):
    if STATE.selector is None:
        raise HTTPException(503, "the server is starting")
    return clean({"decisions": STATE.selector.history(limit, symbol.upper() if symbol else None)})


@router.get("/decide")
def decide(symbol: str = Query("XAUUSD", max_length=20), tf: str = Query("1d"),
           strategy: str = Query("TREND_FOLLOWING", pattern="^(TREND_FOLLOWING|SCALPING|RANGE_STRATEGY)$")):
    """What the selector would decide now for this market (recorded, source 'dashboard'). Nothing is traded."""
    if STATE.selector is None:
        raise HTTPException(503, "the server is starting")
    from app.api.chart import _load
    from app.execution.mt5_executor import ORDERS
    from app.hybrid.selector import account_mode
    frames, _display, _tick, spread, _digits, feed = _load(symbol.upper(), tf, "auto")
    d = STATE.selector.decide(symbol.upper(), tf, frames.get(tf), spread=spread, account=account_mode(ORDERS),
                              proposed=strategy, source=f"dashboard ({feed})")
    return clean(d)
