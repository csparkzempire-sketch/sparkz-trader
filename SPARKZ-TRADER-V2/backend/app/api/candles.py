"""CANDLESTICK INTELLIGENCE: candlestick patterns, price action, multi-timeframe context and an explainable,
time-bounded BUY / SELL / WAIT / NO_TRADE decision (app/market/candlestick_intelligence). SHADOW_MODE: the
decisions are shown and recorded, never executed; the hybrid selector, strategy eligibility and the risk manager
are untouched and keep the final say. Read-only."""

from __future__ import annotations

import threading
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query

from app.api.state import STATE
from app.backtest.metrics import clean
from app.config import REPORTS_DIR
from app.market.candlestick_intelligence import memory as mem
from app.market.candlestick_intelligence.decision import analyse, timeframes
from app.market.candlestick_intelligence.patterns import INFO
from app.market.candlestick_intelligence.price_action import DIR as PA_DIR
from app.market.candlestick_intelligence.signals import Register

router = APIRouter(prefix="/api/candles", tags=["candlestick intelligence"])
REGISTER = Register()
_mem: dict[tuple[str, str], list[dict]] = {}
_lock = threading.Lock()


def _memory(symbol: str, tf: str) -> list[dict]:
    key = (symbol, tf)
    with _lock:
        if key not in _mem:
            from app.hybrid.eligibility import base_symbol
            _mem[key] = mem.load(base_symbol(symbol), tf)
        return _mem[key]


def _instrument(symbol: str):
    from app.market.instruments import get_instrument
    try:
        return get_instrument(symbol)
    except ValueError:
        return None


def _risk_settings() -> tuple[float, float]:
    r = STATE.runner
    try:
        return float(r.s.risk.risk_percent), float(r.s.risk.max_risk_percent)
    except AttributeError:
        return 0.25, 0.5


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
                  risk_percent=rp, max_risk_percent=mrp, memory_events=_memory(symbol, tfs["setup"]),
                  register=REGISTER)
    price = (quote or {}).get("mid") or out.get("price")
    ended = REGISTER.update(symbol, price, now, spread_bad=out.get("reason_code") == "SPREAD_TOO_HIGH",
                            stale=out.get("reason_code") == "DATA_STALE",
                            news_restricted=out.get("reason_code") == "NEWS_RESTRICTED",
                            structure_event=(out.get("market") or {}).get("structure_event"))
    out["feed"] = feed
    out["news"] = {"mode": news.get("mode"), "reason": news.get("reason")}
    out["signals"] = REGISTER.recent(symbol)
    out["signals_ended_now"] = ended
    out["governance"] = {
        "mode": "SHADOW_MODE", "execution": "Nothing is executed: candlestick decisions are strategy evidence only",
        "eligibility": "CANDLESTICK strategy registered as SHADOW; it may not execute on any account",
        "risk_manager": "unchanged: the risk manager keeps final authority over every order",
        "gold_eligibility": "unchanged (no automatic upgrade)"}
    return clean(out)


@router.get("/patterns")
def patterns():
    """The pattern and price-action catalogue with each definition's category, direction and kind."""
    return {"patterns": [{"name": k, "category": v[0], "direction": v[1], "kind": v[2], "needs_confirmation": v[3]}
                         for k, v in INFO.items()],
            "price_action": [{"name": k, "direction": v} for k, v in PA_DIR.items()]}


@router.get("/history")
def history(symbol: str = Query("XAUUSD", max_length=20), tf: str = Query("15m"),
            pattern: str | None = Query(None, max_length=40), location: str | None = Query(None, max_length=20),
            htf: str | None = Query(None, pattern="^(AGREE|OPPOSE|MIXED)$")):
    """Comparable past cases from the local history scan. Never an invented rate: n, wins, intervals."""
    ev = _memory(symbol.upper(), tf)
    if not ev:
        raise HTTPException(404, f"no history scan for {symbol} {tf}: run python -m app.market.candlestick_intelligence.memory")
    if pattern and location and htf:
        return clean({"comparable": mem.comparable(ev, pattern, tf, location, htf)})
    xs = [x for x in ev if (pattern is None or x["pattern"] == pattern)]
    return clean({"stats": mem.stats(xs), "recent": xs[-25:][::-1]})


@router.get("/backtest")
def backtest():
    """The last saved backtest report (reports/studies/candlestick_patterns.json)."""
    import json
    p = REPORTS_DIR / "studies" / "candlestick_patterns.json"
    if not p.exists():
        raise HTTPException(404, "no backtest report yet: run python -m app.market.candlestick_intelligence.memory")
    return json.loads(p.read_text())


@router.get("/signals")
def signals(symbol: str | None = Query(None, max_length=20)):
    return clean({"signals": REGISTER.recent(symbol.upper() if symbol else None, 100)})
