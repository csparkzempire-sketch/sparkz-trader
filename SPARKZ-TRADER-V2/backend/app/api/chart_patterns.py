"""CHART PATTERN INTELLIGENCE: chart formations (double tops / bottoms, head and shoulders, wedges, flags, pennants,
triangles, rectangles, channels), their breakout / retest / failure, combined with the candlestick engine, market
structure and the higher timeframes into one BUY / SELL / WAIT / NO_TRADE (app/market/chart_patterns).
SHADOW_MODE: shown and recorded, never executed; the hybrid selector, eligibility, news protection, approvals and
the risk manager are unchanged and keep the final say. Read-only."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query

from app.api.candles import _instrument, _risk_settings
from app.api.state import STATE
from app.backtest.metrics import clean
from app.config import DATA_DIR, REPORTS_DIR
from app.market.candlestick_intelligence.signals import Register
from app.market.chart_patterns import memory as mem
from app.market.chart_patterns.decision import analyse, timeframes
from app.market.chart_patterns.formations import FAMILY

router = APIRouter(prefix="/api/chart-patterns", tags=["chart pattern intelligence"])
REGISTER = Register(DATA_DIR / "chart_patterns" / "signals.json")
_mem: dict[tuple[str, str], list[dict]] = {}
_lock = threading.Lock()


def _memory(symbol: str, tf: str) -> list[dict]:
    from app.hybrid.eligibility import base_symbol
    key = (base_symbol(symbol), tf)
    with _lock:
        if key not in _mem:
            _mem[key] = mem.load(*key)
        return _mem[key]


@router.get("/intelligence")
def intelligence(symbol: str = Query("XAUUSD", max_length=20), source: str = Query("auto", pattern="^(auto|mt5|yahoo)$")):
    """One analysis cycle on the latest closed candles. Nothing is traded."""
    from app.api.chart import _live_quote, _load
    symbol = symbol.upper()
    tfs = timeframes()
    frames, _display, tick, spread, _digits, feed = _load(symbol, tfs["setup"], source)
    now = datetime.now(timezone.utc)
    quote = None
    q = _live_quote(symbol, tick)
    if q and q.get("bid") is not None and q.get("ask") is not None:
        quote = {"mid": (q["bid"] + q["ask"]) / 2, "age_s": max(0.0, now.timestamp() - q["epoch"])}
    news = {"mode": "NORMAL", "reason": "news monitor not connected"}
    if STATE.news is not None:
        try:
            news = STATE.news.mode(symbol)
        except Exception as e:                                       # the monitor must never break the analysis
            news = {"mode": "NORMAL", "reason": f"news monitor error: {type(e).__name__}"}
    equity = None
    if STATE.guard is not None:
        try:
            equity, _ = STATE.guard.account_equity()
        except Exception:
            equity = None
    rp, mrp = _risk_settings()
    out = analyse(frames, now, symbol=symbol, quote=quote, spread=spread, stopped=STATE._intel_stopped(),
                  guard_problem=STATE._intel_guard(), news=news, equity=equity, instrument=_instrument(symbol),
                  risk_percent=rp, max_risk_percent=mrp, memory_events=_memory(symbol, tfs["setup"]), register=REGISTER)
    price = (quote or {}).get("mid") or out.get("price")
    out["signals_ended_now"] = REGISTER.update(
        symbol, price, now, spread_bad=out.get("reason_code") == "SPREAD_TOO_HIGH",
        stale=out.get("reason_code") in ("DATA_STALE", "DATA_MISSING"),
        news_restricted=out.get("reason_code") == "NEWS_RESTRICTED",
        structure_event=(out.get("market") or {}).get("structure_event"))
    out["signals"] = REGISTER.recent(symbol)
    out["feed"] = feed
    out["news"] = {"mode": news.get("mode"), "reason": news.get("reason")}
    out["governance"] = {
        "mode": "SHADOW_MODE", "execution": "Nothing is executed: chart patterns are strategy evidence only",
        "eligibility": "CHART_PATTERN strategy registered as SHADOW; it may not execute on any account",
        "risk_manager": "unchanged: the risk manager keeps final authority over every order",
        "gold_eligibility": "unchanged (no automatic upgrade)"}
    return clean(out)


@router.get("/catalogue")
def catalogue():
    return {"patterns": [{"name": k, "family": v[0], "bias": v[1]} for k, v in FAMILY.items()],
            "states": ["PROVISIONAL", "DEVELOPING", "BREAKOUT_PENDING", "CONFIRMED", "FAILED", "EXPIRED"]}


@router.get("/history")
def history(symbol: str = Query("XAUUSD", max_length=20), tf: str = Query("15m"),
            pattern: str = Query(..., max_length=40), direction: str | None = Query(None, pattern="^(UP|DOWN)$"),
            style: str = Query("CONSERVATIVE", pattern="^(AGGRESSIVE|CONSERVATIVE)$")):
    ev = _memory(symbol.upper(), tf)
    if not ev:
        raise HTTPException(404, f"no history scan for {symbol} {tf}: run python -m app.market.chart_patterns.memory")
    return clean({"comparable": mem.comparable(ev, pattern, tf, direction, None, style=style)})


@router.get("/backtest")
def backtest():
    p = REPORTS_DIR / "studies" / "chart_patterns.json"
    if not p.exists():
        raise HTTPException(404, "no backtest report yet: run python -m app.market.chart_patterns.memory")
    return json.loads(p.read_text())


@router.get("/signals")
def signals(symbol: str | None = Query(None, max_length=20)):
    return clean({"signals": REGISTER.recent(symbol.upper() if symbol else None, 100)})
