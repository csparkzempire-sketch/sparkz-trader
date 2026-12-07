"""Chart: candles of the robot's market, any market the MT5 bridge watches (`--watch`), or any Yahoo Finance
symbol (forex, commodities, index futures, stocks, crypto; app/market/catalog.py), with the strategy
labels (BOS / CHoCH, swings, sweeps, setups, levels, zones, trendlines) and the assistant's plan. Read-only."""

from __future__ import annotations

import math
import threading

import pandas as pd

from fastapi import APIRouter, HTTPException, Query

from app.api.state import runner
from app.assistant.chart import analyse_chart
from app.assistant.live import gather_frames
from app.assistant.structure_alerts import ALERTS
from app.assistant.context import TF_MINUTES
from app.backtest.metrics import clean
from app.market.catalog import CATALOG, NAMES, YAHOO, assumed_spread, category_of, digits_for, valid
from app.market.instruments import get_instrument
from app.market.providers.bridge_provider import STORE
from app.market.watch import WATCH, WATCH_TFS

router = APIRouter(prefix="/api/chart", tags=["chart"])
CHART_TFS = WATCH_TFS
_cache: dict[tuple, tuple] = {}
_lock = threading.Lock()


def _robot_frames(symbol: str) -> tuple[dict, float, int]:
    """The robot's own feed: what the provider serves, higher timeframes built from finer candles if needed."""
    r = runner()
    frames = {tf: df for tf, df in gather_frames(r.provider, r.s.market.timeframe).items() if tf in CHART_TFS}
    for tf in CHART_TFS:
        if tf in frames:
            continue
        try:
            df = r.provider.get_candles(tf, 1500)
        except Exception:
            continue
        if df is not None and len(df):
            frames[tf] = df
    return frames, r._spread(), _digits(r.robot.strategy.inst.point)


def _live_quote(symbol: str, watch_tick: dict | None) -> dict | None:
    """The freshest quote: the robot's own feed (every 2 s) for its symbol, else the watched market's tick."""
    t = STORE.tick if STORE.symbol == symbol else None
    if t is not None:
        return {"time": t.time.isoformat(), "epoch": t.time.timestamp(), "bid": t.bid, "ask": t.ask}
    if watch_tick:
        ts = pd.Timestamp(watch_tick["time"])
        return {**watch_tick, "epoch": ts.timestamp()}
    return None


def _digits(point: float) -> int:
    return max(0, min(6, round(-math.log10(point)))) if point > 0 else 2


@router.get("/symbols")
def symbols():
    r = runner()
    robot = r.s.market.symbol.upper()
    watched = WATCH.symbols()
    names = [robot] + [w["symbol"] for w in watched if w["symbol"] != robot]
    return {"robot_symbol": robot, "symbols": names, "watched": watched, "timeframes": list(CHART_TFS),
            "catalog": {cat: [{"symbol": s, "name": n} for s, n in items] for cat, items in CATALOG.items()},
            "catalog_note": "Yahoo Finance: free, delayed about 10-20 min for stocks and futures; chart only, never traded"}


def _load(symbol: str, tf: str, source: str):
    """The candles behind a chart: (frames of closed candles, display frame, tick, spread, digits, feed)."""
    if tf not in CHART_TFS:
        raise HTTPException(422, f"timeframe must be one of {', '.join(CHART_TFS)}")
    r = runner()
    display = None
    feed = "MT5"
    robot_symbol = symbol == r.s.market.symbol.upper()
    watch_ready = WATCH.has(symbol) and len(WATCH.frame(symbol, tf, closed_only=True)) >= 60
    if source == "yahoo" or (source == "auto" and not WATCH.has(symbol) and not robot_symbol):
        if not valid(symbol):
            raise HTTPException(422, f"not a market symbol: {symbol!r}")
        try:
            frames, full = YAHOO.frames(symbol)
        except LookupError as e:
            raise HTTPException(404, f"Yahoo has no data for {symbol}: {e}")
        if tf not in frames or not len(full.get(tf, [])):
            raise HTTPException(404, f"Yahoo has no {tf} candles for {symbol}")
        last_price = float(full[tf]["close"].iloc[-1])
        display, tick, feed = full[tf], None, "YAHOO"
        spread, digits = assumed_spread(symbol, last_price), digits_for(last_price)
    elif watch_ready or (WATCH.has(symbol) and not robot_symbol):
        frames = {t: WATCH.frame(symbol, t, closed_only=True) for t in CHART_TFS}
        display = WATCH.frame(symbol, tf)
        tick = WATCH.tick(symbol)
        spread = max(0.0, tick["ask"] - tick["bid"]) if tick else 0.0
        digits = WATCH.digits(symbol)
        if digits is None:
            try:
                digits = _digits(get_instrument(symbol).point)
            except ValueError:
                digits = 5 if len(frames[tf]) and frames[tf]["close"].iloc[-1] < 20 else 3
    elif robot_symbol:
        feed = "MT5" if r.info.kind == "BRIDGE" else r.info.kind          # the robot's own feed (MOCK in tests)
        with r.lock:
            frames, spread, digits = _robot_frames(symbol)
        tick = None
    else:
        raise HTTPException(404, f"no MT5 data for {symbol}: start the MT5 bridge with --watch {symbol}")
    return frames, display, tick, spread, digits, feed


def _analysed(symbol: str, tf: str, bars: int, frames, display, spread, digits, feed) -> dict:
    """analyse_chart, cached until a new candle closes."""
    last = tuple(str(df["timestamp"].iloc[-1]) if len(df) else "" for df in frames.values())
    key = (symbol, tf, bars, feed, last)
    with _lock:
        hit = _cache.get((symbol, tf, bars, feed))
    if hit and hit[0] == key:
        return dict(hit[1])
    out = analyse_chart(frames, tf, spread, bars, display, digits, runner().s.assistant.min_confidence)
    with _lock:
        _cache[(symbol, tf, bars, feed)] = (key, out)
        if len(_cache) > 300:
            for k in list(_cache)[:100]:
                del _cache[k]
    return dict(out)


@router.get("/scan")
def scan_chart(symbol: str = Query("XAUUSD", max_length=20), tf: str = Query("1h"),
               source: str = Query("auto", pattern="^(auto|mt5|yahoo)$")):
    """Scan the whole chart: market state with its track record on this chart, the strategy that fits, an
    entry / stop / target computed from the candles, and what to draw. Read-only."""
    from app.assistant.scan import scan
    symbol = symbol.upper()
    frames, display, tick, spread, digits, feed = _load(symbol, tf, source)
    base = _analysed(symbol, tf, 300, frames, display, spread, digits, feed)
    if base.get("error"):
        raise HTTPException(409, base["error"])
    last = tuple(str(df["timestamp"].iloc[-1]) if len(df) else "" for df in frames.values())
    key = ("scan", symbol, tf, feed, last)
    with _lock:
        hit = _cache.get(("scan", symbol, tf, feed))
    if hit and hit[0] == key:                                    # same closed candles: same answer
        out = dict(hit[1])
    else:
        out = scan(frames, tf, spread, digits, base)
        with _lock:
            _cache[("scan", symbol, tf, feed)] = (key, out)
        out = dict(out)
    if out.get("error"):
        raise HTTPException(409, out["error"])
    out.update({"symbol": symbol, "timeframe": tf, "feed": feed, "name": NAMES.get(symbol),
                "spread": spread, "spread_assumed": feed == "YAHOO", "tick": tick})
    return clean(out)


@router.get("")
def chart(symbol: str = Query("XAUUSD", max_length=20), tf: str = Query("1h"), bars: int = Query(300, ge=60, le=1000),
          source: str = Query("auto", pattern="^(auto|mt5|yahoo)$")):
    symbol = symbol.upper()
    r = runner()
    frames, display, tick, spread, digits, feed = _load(symbol, tf, source)
    out = _analysed(symbol, tf, bars, frames, display, spread, digits, feed)
    if display is not None and len(display):                     # the forming candle changes between closes
        from app.assistant.chart import candles_payload
        tail = candles_payload(display.tail(1), digits)
        if out.get("candles") and tail and tail[0]["time"] >= out["candles"][-1]["time"]:
            out["candles"] = [c for c in out["candles"] if c["time"] < tail[0]["time"]] + tail
    if feed == "MT5" and out.get("candles"):                     # the forming candle follows the latest quote
        q = _live_quote(symbol, tick)
        last_c = out["candles"][-1]
        if q is not None and last_c["time"] + TF_MINUTES[tf] * 60 > q["epoch"] >= last_c["time"]:
            px = round(q["bid"], digits)
            out["candles"] = out["candles"][:-1] + [{**last_c, "close": px, "high": max(last_c["high"], px),
                                                     "low": min(last_c["low"], px)}]
        if q is not None:
            out["tick"] = tick = {"time": q["time"], "bid": q["bid"], "ask": q["ask"]}
    try:                                                          # price action map (app/assistant/pa_map.py)
        from app.assistant.pa_map import pa_map
        out["pa"] = pa_map(frames.get(tf), TF_MINUTES[tf] * 60, digits or 2, bars)
    except Exception as e:
        out["pa"] = {"error": f"{type(e).__name__}: {e}"[:200]}
    out["symbol"] = symbol
    out["feed"] = feed
    out["name"] = NAMES.get(symbol)
    out["category"] = category_of(symbol) if feed == "YAHOO" else None
    out["spread_assumed"] = feed == "YAHOO"
    out["alerts"] = [a for a in ALERTS.recent if a["symbol"] == symbol][-10:][::-1]
    out["alert_timeframes"] = list(ALERTS.timeframes)
    if feed != "YAHOO" and symbol == r.s.market.symbol.upper():   # the robot's own trades on its market
        try:
            from app.api.trades import trades
            h = trades(mode=r.s.execution.mode)
            out["robot_trades"] = h["trades"][:100]
            ob = h.get("open_trade")
            out["robot_open"] = None if not ob else {k: ob.get(k) for k in (
                "direction", "average_entry", "total_lots", "opened_at", "floating_pnl", "target_price", "stop_price")}
        except Exception:
            out["robot_trades"], out["robot_open"] = [], None
    out["robot_symbol"] = r.s.market.symbol.upper()
    out["tick"] = tick
    out["seconds_per_candle"] = TF_MINUTES[tf] * 60
    return clean(out)
