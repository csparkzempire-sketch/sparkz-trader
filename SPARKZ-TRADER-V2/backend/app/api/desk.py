"""ANALYSIS DESK: every watched market analysed for MANUAL trading - direction, levels and trade ideas from PROVEN and
PROMISING strategies only, with the lines to draw. SPARKZ never places these trades. Read-only.

  GET /api/desk                    all markets (latest analysis of each)
  GET /api/desk/{symbol}?tf=       one market in full, with candles for the chart
  GET /api/bridge/desk/{symbol}    the drawings for the SPARKZ_Desk MT5 Expert Advisor (X-Bridge-Token; text lines)
"""

from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd
from fastapi import APIRouter, Header, HTTPException, Query
from fastapi.responses import PlainTextResponse

from app.backtest.metrics import clean
from app.desk.scanner import DESK

router = APIRouter(tags=["analysis desk"])


def _fresh(sym: str) -> dict:
    r = DESK.results.get(sym)
    if r is not None:
        age = (datetime.now(timezone.utc) - pd.Timestamp(r["analysed_at"]).to_pydatetime()).total_seconds()
        if age <= 2 * DESK.every:
            return r
    return DESK.analyse_one(sym)


@router.get("/api/desk")
def desk(refresh: bool = False):
    if refresh or not DESK.results:
        DESK.sweep()
    rows = []
    for sym, r in sorted(DESK.results.items()):
        best = next((s for s in r.get("setups") or [] if s.get("status") == "ACTIVE"), None) or \
            next((s for s in r.get("setups") or [] if s.get("status") == "DEVELOPING"), None)
        rows.append({"symbol": sym, "broker_symbol": r.get("broker_symbol"), "price": r.get("price"),
                     "direction": r.get("direction"), "status": r.get("status"), "summary": r.get("summary"),
                     "best": {k: best.get(k) for k in ("strategy", "grade", "status", "side", "entry", "stop", "tp1", "rr")}
                     if best else None, "warning": r.get("warning"), "analysed_at": r.get("analysed_at")})
    order = {"ACTIVE": 0, "DEVELOPING": 1, "HELD": 2, "NO_SETUP": 3, "DATA_PROBLEM": 4}
    rows.sort(key=lambda x: (order.get(x["status"], 3), x["symbol"]))
    return clean({"markets": rows, "errors": DESK.errors, "last_sweep": DESK.last_sweep, "scanning": DESK.enabled,
                  "every_seconds": DESK.every,
                  "note": "trade ideas only from PROVEN and PROMISING strategies; SPARKZ never places them - you do, in MT5"})


@router.get("/api/desk/{symbol}")
def market(symbol: str, tf: str | None = Query(None, pattern="^(15m|1h|4h|1d)$")):
    from app.api.chart import _load
    sym = symbol.upper()
    try:
        r = _fresh(sym)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(503, f"analysis failed: {type(e).__name__}: {e}")
    want = tf or ("1d" if any(s.get("key") == "TREND_FOLLOWING" and s.get("status") == "ACTIVE" for s in r.get("setups") or [])
                  else "1h")
    frames, *_ = _load(sym, "1h", "auto")
    df = frames.get(want)
    candles = []
    if df is not None and len(df):
        d = df.tail(160)
        candles = [{"t": pd.Timestamp(t).isoformat(), "o": float(o), "h": float(h), "l": float(l), "c": float(c)}
                   for t, o, h, l, c in zip(d["timestamp"], d["open"], d["high"], d["low"], d["close"])]
    return clean({**r, "chart": {"timeframe": want, "candles": candles}})


@router.get("/api/bridge/desk/{symbol}", response_class=PlainTextResponse)
def mt5_drawings(symbol: str, x_bridge_token: str | None = Header(default=None)):
    """One object per line: TYPE|name|time1|price1|time2|price2|color|style|label (times = unix seconds UTC; the EA
    shifts them to the broker's server time). First line: STATUS|text."""
    from app.api.bridge import _authorise
    from app.market.watch import canonical
    _authorise(x_bridge_token)
    sym = canonical(symbol)
    try:
        r = _fresh(sym)
    except Exception as e:
        return f"STATUS|SPARKZ: no analysis for {symbol} ({type(e).__name__})\n"
    if r.get("broker_symbol") and r["broker_symbol"] != symbol:
        return f"STATUS|SPARKZ analyses {r['broker_symbol']}, not {symbol}: open that chart\n"
    lines = [f"STATUS|SPARKZ {r.get('direction', '')}: {r.get('summary', '')}"[:250]]
    for d in r.get("drawings") or []:
        col = d.get("color", "#cccccc").lstrip("#")
        style = d.get("style", "solid")
        lab = str(d.get("label", "")).replace("|", "/")[:60]
        if d["type"] == "hline" and d.get("price") is not None:
            lines.append(f"HLINE|{d['name']}|0|{d['price']}|0|0|{col}|{style}|{lab}")
        elif d["type"] == "trend":
            t1 = int(pd.Timestamp(d["t1"]).timestamp())
            t2 = int(pd.Timestamp(d["t2"]).timestamp())
            lines.append(f"TREND|{d['name']}|{t1}|{d['p1']}|{t2}|{d['p2']}|{col}|{style}|{lab}")
    return "\n".join(lines) + "\n"
