"""SPARKZ QUANT - QUANTITATIVE MARKET INTELLIGENCE (app/quant). Numbers only: no chart is rendered or read.
SHADOW_MODE: assessments are shown and recorded, never executed; the hybrid selector, eligibility, news protection,
account guard, emergency stop and the risk manager are unchanged and keep the final say. Read-only."""

from __future__ import annotations

import json
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query

from app.api.state import STATE
from app.backtest.metrics import clean
from app.config import REPORTS_DIR
from app.market.instruments import INSTRUMENTS
from app.quant import models as M
from app.quant import store
from app.quant.consolidate import consolidate
from app.quant.data import exact_spec
from app.quant.decision import analyse, settings, study_summary

router = APIRouter(prefix="/api/quant", tags=["sparkz quant"])


def _account() -> dict:
    from app.execution.mt5_executor import ORDERS
    try:
        return ORDERS.account_report() or {}
    except Exception:
        return {}


def run(symbol: str, source: str = "auto") -> dict:
    from app.api.candles import _risk_settings
    from app.api.chart import _live_quote, _load
    symbol = symbol.upper()
    cfg = settings()
    frames, _display, tick, spread, _digits, feed = _load(symbol, cfg["setup"], source)
    now = datetime.now(timezone.utc)
    quote = None
    q = _live_quote(symbol, tick)
    if q and q.get("bid") is not None and q.get("ask") is not None:
        quote = {"mid": (q["bid"] + q["ask"]) / 2, "age_s": max(0.0, now.timestamp() - q["epoch"]), "bid": q["bid"],
                 "ask": q["ask"]}
    news = {"mode": "NORMAL", "reason": "news monitor not connected"}
    if STATE.news is not None:
        try:
            news = STATE.news.mode(symbol)
        except Exception as e:
            news = {"mode": "NORMAL", "reason": f"news monitor error: {type(e).__name__}"}
    acc = _account()
    rp, mrp = _risk_settings()
    inst = INSTRUMENTS.get(symbol)
    try:
        comm = float(STATE.runner.s.execution.commission_per_lot_side) if STATE.runner else 0.0
    except AttributeError:
        comm = 0.0
    try:
        from app.market.watch import WATCH
        broker = WATCH.broker_symbol(symbol) or symbol
    except Exception:
        broker = symbol
    spec = exact_spec(broker)                          # the broker's own name (XAUUSDm), never a guess
    a = analyse(frames, now, symbol=symbol, feed_symbol=symbol, quote=quote, spread=spread,
                stopped=STATE._intel_stopped(), guard_problem=STATE._intel_guard(), news=news,
                equity=acc.get("equity"), free_margin=acc.get("margin_free"), leverage=acc.get("leverage") or None,
                risk_percent=rp, max_risk_percent=mrp, spec=spec, slippage=inst.slippage if inst else 0.0,
                commission=comm)
    a["feed"] = feed
    a["news"] = {"mode": news.get("mode"), "reason": news.get("reason")}
    a["quote"] = quote
    a["broker_spec"] = f"MT5 spec for {broker}" if spec else (
        f"no MT5 spec reported for {broker} (run COLLECT_MT5_SPECS.bat); sizing not available")
    a["governance"] = {"mode": "SHADOW_MODE", "execution": "Nothing is executed: research assessment only",
                       "eligibility": "QUANT strategy registered as SHADOW; it may not execute on any account",
                       "risk_manager": "unchanged: the risk manager keeps final authority over every order",
                       "demo_auto": "disabled", "live": "locked"}
    store.record(a)
    return a


@router.get("/intelligence")
def intelligence(symbol: str = Query("XAUUSD", max_length=20), source: str = Query("auto", pattern="^(auto|mt5|yahoo)$")):
    return clean(run(symbol, source))


@router.get("/consolidated")
def consolidated(symbol: str = Query("XAUUSD", max_length=20)):
    """The quantitative, candlestick, chart-pattern, structure and news engines side by side, and the final view."""
    from app.api import candles, chart_patterns
    q = run(symbol)
    c = cp = None
    try:
        c = candles.intelligence(symbol=symbol, source="auto")
    except HTTPException:
        pass
    try:
        cp = chart_patterns.intelligence(symbol=symbol, source="auto")
    except HTTPException:
        pass
    sw = (q.get("swings") or {}).get("structure", "")
    structure = {"decision": None, "direction": "BULLISH" if sw.startswith("BULLISH") else "BEARISH" if sw.startswith("BEARISH")
                 else "NEUTRAL", "explanation": f"swing structure {sw}"}
    news = None
    ni = getattr(STATE, "news_intel", None)
    if ni is not None:
        try:
            s = ni.current() or {}
            d = s.get("decision") or {}
            news = {"decision": d.get("decision"), "direction": (d.get("macro_bias") or ""), "explanation":
                    d.get("reason_text") or s.get("title") or "", "reason_code": None}
        except Exception:
            news = None
    if news is None:
        news = {"decision": None, "direction": "NEUTRAL", "explanation": f"news mode {(q.get('news') or {}).get('mode')}"}
    return clean({"symbol": symbol.upper(), "time": q.get("analysis_time"),
                  **consolidate(q, c, cp, structure, news, study_summary().get("engine_agreement"))})


@router.get("/study")
def study():
    p = REPORTS_DIR / "quant" / "study.json"
    if not p.exists():
        raise HTTPException(404, "no study yet: run python -m app.quant.research")
    s = json.loads(p.read_text())
    for fc in s.get("forecasts", []):
        for t in ("up", "dn"):
            for m in (fc.get(t) or {}).values():
                m.pop("per_fold", None)
    return s


@router.get("/models")
def models():
    reg = M.load_registry()
    return clean({k: {x: v.get(x) for x in ("version", "validation", "approved", "trained_until", "outcome", "horizon")}
                  for k, v in reg.get("models", {}).items()})
