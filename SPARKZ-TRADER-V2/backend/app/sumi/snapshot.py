"""
SUMI - the canonical market snapshot. Every engine of one assessment reads THIS object, so they all see the same
prices at the same instant; it is saved with the decision so the decision can be replayed exactly.

Contents: instrument and EXACT broker symbol, bid / ask / mid / spread with their age, closed candles for
M1 / M5 / M15 / H1 / H4 / D1 (tick volume as reported; no real volume is claimed), ATR per timeframe, a data-quality
verdict per timeframe (app.quant.data.validate: missing, duplicate, invalid, non-finite, stale), the broker symbol
specification (exact symbol only), market session, account numbers, safety state (emergency stop / pause, account
guard), economic calendar context (news mode, recent releases with actual / forecast / previous, upcoming events),
the news-intelligence session, and cross-market data (DXY, Treasury yields) ONLY when a feed exists - otherwise
marked UNAVAILABLE. Times are UTC (ISO); the dashboard shows Africa/Lagos.
"""

from __future__ import annotations

import gzip
import hashlib
import json
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

from app.quant.data import TF_MIN, validate

TFS = ("1m", "5m", "15m", "1h", "4h", "1d")
KEEP = {"1m": 600, "5m": 600, "15m": 800, "1h": 1600, "4h": 700, "1d": 600}
DISPLAY_TZ = "Africa/Lagos"
VERSION = "sumi-snapshot/1"


def _atr(df: pd.DataFrame, n: int = 14) -> float | None:
    if df is None or len(df) < n + 1:
        return None
    from app.market.indicators import atr
    v = float(atr(df.reset_index(drop=True), n).iat[-1])
    return round(v, 6) if np.isfinite(v) else None


def _enc(df: pd.DataFrame) -> dict:
    d = {"timestamp": pd.to_datetime(df["timestamp"], utc=True).dt.strftime("%Y-%m-%dT%H:%M:%SZ").tolist()}
    for k in ("open", "high", "low", "close"):
        d[k] = [float(x) for x in df[k]]
    if "volume" in df:
        d["tick_volume"] = [float(x) for x in df["volume"]]
    return d


def frames_of(snap: dict) -> dict[str, pd.DataFrame]:
    out = {}
    for tf, d in (snap.get("candles") or {}).items():
        df = pd.DataFrame({k: d[k] for k in ("open", "high", "low", "close")})
        df.insert(0, "timestamp", pd.to_datetime(d["timestamp"], utc=True))
        if "tick_volume" in d:
            df["volume"] = d["tick_volume"]
        out[tf] = df
    return out


def build(symbol: str, frames: dict[str, pd.DataFrame | None], now: datetime, *, broker_symbol: str | None = None,
          quote: dict | None = None, spread: float | None = None, spec: dict | None = None, account: dict | None = None,
          stopped: str | None = None, guard_problem: str | None = None, news: dict | None = None,
          recent_events: list | None = None, upcoming: list | None = None, intel: dict | None = None,
          dxy: dict | None = None, yields: dict | None = None, feed: str = "") -> dict:
    """A snapshot from frames already restricted to CLOSED candles."""
    now = pd.Timestamp(now).tz_convert("UTC") if pd.Timestamp(now).tzinfo else pd.Timestamp(now, tz="UTC")
    candles, quality, atrs = {}, {}, {}
    for tf in TFS:
        df = frames.get(tf)
        if df is None or not len(df):
            quality[tf] = {"ok": False, "quality": "MISSING", "problems": ["no candles"]}
            continue
        df = df.tail(KEEP[tf]).reset_index(drop=True)
        ts = pd.to_datetime(df["timestamp"], utc=True)
        df = df[(ts + pd.Timedelta(minutes=TF_MIN[tf])) <= now].reset_index(drop=True)   # closed candles only
        # the feed's broker symbol is recorded by the MT5 watch (an exact mapping, e.g. XAUUSD <- XAUUSDm): the data
        # is validated as that broker symbol; a different broker symbol would be a different snapshot
        bs = broker_symbol or symbol
        q = validate(df, tf, now=now.to_pydatetime(), symbol=bs, feed_symbol=bs)
        quality[tf] = {k: q.get(k) for k in ("ok", "quality", "problems", "warnings", "age_seconds", "missing_candles",
                                              "last", "rows")}
        if len(df):
            candles[tf] = _enc(df)
            atrs[tf] = _atr(df)
    sp = spread if spread is not None else ((quote or {}).get("ask", 0) - (quote or {}).get("bid", 0) if quote else None)
    snap = {"version": VERSION, "instrument": symbol.upper(), "broker_symbol": broker_symbol or symbol.upper(),
            "created_utc": now.isoformat(), "display_tz": DISPLAY_TZ, "feed": feed,
            "quote": quote, "spread": None if sp is None else round(float(sp), 6),
            "candles": candles, "quality": quality, "atr": atrs,
            "volume": {"tick_volume": any("tick_volume" in c for c in candles.values()),
                       "real_volume": False, "note": "MT5 tick volume only; no exchange (real) volume is claimed"},
            "spec": spec, "spec_status": "EXACT_BROKER_SPEC" if spec else "UNAVAILABLE",
            "session": session(now), "account": account or {}, "safety": {"stopped": stopped, "guard_problem": guard_problem},
            "news": {"mode": (news or {}).get("mode", "UNKNOWN"), "reason": (news or {}).get("reason"),
                     "recent_events": recent_events or [], "upcoming": upcoming or [], "intel": intel},
            "cross_market": {"dxy": dxy or {"status": "UNAVAILABLE", "why": "no DXY feed configured"},
                             "us_yields": yields or {"status": "UNAVAILABLE", "why": "no Treasury-yield feed configured"},
                             "central_bank": [e for e in (recent_events or []) + (upcoming or [])
                                              if (e.get("group") == "central_bank" or (e.get("family") or "") in
                                                  ("fomc", "ecb", "boe", "boj"))][:5]}}
    snap["hash"] = digest(snap)
    return snap


def digest(snap: dict) -> str:
    s = {k: v for k, v in snap.items() if k != "hash"}
    return hashlib.sha256(json.dumps(s, sort_keys=True, default=str).encode()).hexdigest()[:16]


def session(now: pd.Timestamp) -> dict:
    h = now.hour
    name = "Asia" if h < 7 else "London" if h < 12 else "New York" if h < 21 else "late / rollover"
    wd = now.weekday()
    weekend = wd == 5 or (wd == 6 and h < 22) or (wd == 4 and h >= 21)
    return {"name": name, "utc_hour": h, "weekend_closure_likely": bool(weekend),
            "local_time": now.tz_convert(DISPLAY_TZ).strftime("%Y-%m-%d %H:%M"), "local_tz": DISPLAY_TZ}


def save(snap: dict, root) -> str:
    p = root / "snapshots" / f"{snap['hash']}.json.gz"
    p.parent.mkdir(parents=True, exist_ok=True)
    if not p.exists():
        with gzip.open(p, "wt") as fh:
            json.dump(snap, fh)
    return str(p)


def load(h: str, root) -> dict | None:
    p = root / "snapshots" / f"{h}.json.gz"
    try:
        with gzip.open(p, "rt") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def live(symbol: str, source: str = "auto") -> dict:
    """The snapshot from the running server (MT5 bridge, news centre, account)."""
    from app.api.chart import _live_quote, _load
    from app.api.state import STATE
    from app.quant.data import exact_spec
    symbol = symbol.upper()
    frames, _display, tick, spread, _digits, feed = _load(symbol, "1h", source)
    frames = dict(frames)
    r = STATE.runner
    if r is not None and symbol == r.s.market.symbol.upper():
        try:
            m1 = r.provider.get_candles("1m", 600)
            if m1 is not None and len(m1):
                frames["1m"] = m1
        except Exception:
            pass
    now = datetime.now(timezone.utc)
    q = _live_quote(symbol, tick)
    quote = None
    if q and q.get("bid") is not None and q.get("ask") is not None:
        quote = {"bid": q["bid"], "ask": q["ask"], "mid": (q["bid"] + q["ask"]) / 2, "time_utc": q.get("time"),
                 "age_s": round(max(0.0, now.timestamp() - q["epoch"]), 1)}
    news, recent, upcoming, intel, dxy = None, [], [], None, None
    if STATE.news is not None:
        try:
            news = STATE.news.mode(symbol)
        except Exception as e:
            news = {"mode": "UNKNOWN", "reason": f"news monitor error: {type(e).__name__}"}
    nc = getattr(STATE, "news_centre", None)
    if nc is not None:
        try:
            evs = nc.events(now - timedelta(hours=12), now + timedelta(hours=24))
            recent = [e for e in evs if e.get("status") == "released" and e.get("impact") in ("High", "Medium")][-8:]
            upcoming = [e for e in evs if e.get("status") == "upcoming" and e.get("impact") == "High"][:6]
        except Exception:
            pass
    ni = getattr(STATE, "news_intel", None)
    if ni is not None:
        try:
            s = ni.current() or {}
            d = s.get("decision") or {}
            intel = {"title": s.get("title"), "phase": s.get("phase"), "decision": d.get("decision"),
                     "macro_bias": d.get("macro_bias"), "pathway": d.get("pathway"),
                     "reaction_direction": (s.get("reaction") or {}).get("direction"),
                     "scenario": (s.get("analysis") or {}).get("scenario")}
            if (s.get("dxy") or {}).get("status") == "AVAILABLE":
                dxy = s["dxy"]
        except Exception:
            intel = None
    acc = {}
    try:
        from app.execution.mt5_executor import ORDERS
        a = ORDERS.account_report() or {}
        acc = {k: a.get(k) for k in ("demo", "equity", "balance", "margin_free", "leverage", "currency", "server")}
    except Exception:
        pass
    broker = symbol
    try:
        from app.market.watch import WATCH
        broker = WATCH.broker_symbol(symbol) or symbol
    except Exception:
        pass
    return build(symbol, frames, now, broker_symbol=broker, quote=quote, spread=spread,
                 spec=exact_spec(broker) or (exact_spec(symbol) if broker.upper() == symbol else None),
                 account=acc, stopped=STATE._intel_stopped(), guard_problem=STATE._intel_guard(), news=news,
                 recent_events=recent, upcoming=upcoming, intel=intel, dxy=dxy, feed=feed)
