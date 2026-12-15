"""
Live market evidence for the news engine, from the existing MT5 feeds only (never invented):

  - the robot's bridge feed (app.market.providers.bridge_provider.STORE): live bid/ask and 1-minute candles of the
    robot's own symbol (XAUUSD when the gold robot runs);
  - the bridge's watched markets (app.market.watch.WATCH): live bid/ask and 5m+ candles (EURUSD, DXY, ... when
    started with --watch).
DXY and US Treasury yields: only from a watched MT5 symbol named in NEWS_DXY_SYMBOL / NEWS_US10Y_SYMBOL /
NEWS_US02Y_SYMBOL (broker CFDs, if your broker has them). Otherwise they are reported UNAVAILABLE and the engine
lowers its confidence. Real yields have no intraday feed here: always UNAVAILABLE.

Reaction metrics (all measured from the price at the snapshot 5 minutes before the release, the reference):
  move, move in ATR units (M5 ATR14 measured before the release), pre-release 30-minute range and whether the
  price broke it, the post-release extreme and how much of the move has been given back (retracement), the last
  closed 1-minute candles' direction, spread vs its pre-release median.
"""

from __future__ import annotations

import os
import time
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

SNAPSHOT_OFFSETS = (("T-30m", -1800), ("T-5m", -300), ("T+0", 0), ("T+1m", 60), ("T+3m", 180), ("T+5m", 300),
                    ("T+15m", 900), ("T+30m", 1800))
TICK_MAX_AGE = 20.0          # seconds since the server last RECEIVED the quote from the bridge
TICK_TIME_MAX_AGE = 90.0     # seconds since the broker's own last tick time (MT5 repeats an old quote when the
                             # terminal loses the broker: receipt alone would make a frozen price look fresh)
BAR_MAX_AGE = 180.0          # seconds: the last 1m candle must be this recent


class Feed:
    """Quotes and candles for one symbol from the MT5 bridge feeds."""

    def __init__(self, store=None, watch=None, clock=time.time, env=os.environ):
        if store is None:
            from app.market.providers.bridge_provider import STORE as store
        if watch is None:
            from app.market.watch import WATCH as watch
        self.store, self.watch, self.clock, self.env = store, watch, clock, env

    def _robot(self, symbol: str) -> bool:
        """The robot feed serves `symbol` only under that exact name: the name the bridge was told to report it as
        (--as, XAUUSD for gold) or the exact broker symbol. Never a look-alike instrument."""
        want = symbol.upper()
        return want in ((self.store.symbol or "").upper(), (self.store.broker_symbol or "").upper()) and want != ""

    def quote(self, symbol: str) -> dict:
        """{bid, ask, spread, age_s, source} or {unavailable: why}."""
        if self._robot(symbol) and self.store.tick is not None:
            t = self.store.tick
            age = self.clock() - (self.store.tick_received or 0)
            tt = t.time.timestamp() if hasattr(t.time, "timestamp") else None
            tage = None if tt is None else round(self.clock() - tt, 1)
            return {"bid": t.bid, "ask": t.ask, "mid": (t.bid + t.ask) / 2, "spread": round(t.ask - t.bid, 6),
                    "age_s": round(age, 1), "tick_time": t.time.isoformat() if tt is not None else None,
                    "tick_time_age_s": tage, "source": f"MT5 bridge ({self.store.broker_symbol or symbol})"}
        if self.watch.has(symbol):
            t = self.watch.tick(symbol)
            age = self.watch.age(symbol)
            if t:
                return {"bid": t["bid"], "ask": t["ask"], "mid": (t["bid"] + t["ask"]) / 2,
                        "spread": round(t["ask"] - t["bid"], 6), "age_s": None if age is None else round(age, 1),
                        "source": f"MT5 bridge watch ({self.watch.broker_symbol(symbol) or symbol})"}
        return {"unavailable": f"no MT5 price for {symbol} (start the bridge; add it with --watch)"}

    def candles(self, symbol: str, tf: str) -> pd.DataFrame | None:
        """Candles (timestamp UTC, open, high, low, close), including the forming one. 1m only from the robot feed."""
        if self._robot(symbol):
            try:
                df = self.store.frame(None if tf == "1m" else tf)          # 1m = the bridge's own candles
                if df is not None and len(df):
                    return df
            except Exception:
                pass
        if tf != "1m" and self.watch.has(symbol):
            df = self.watch.frame(symbol, tf)
            return df if len(df) else None
        return None

    def status(self, symbol: str) -> dict:
        """Which MT5 symbol feeds `symbol`, and when the last price and the last 1-minute candle arrived."""
        out = {"requested": symbol, "robot_feed_reports_as": self.store.symbol, "broker_symbol": self.store.broker_symbol,
               "source": None, "live_ticks": False, "m1_candles": 0}
        if self._robot(symbol):
            out["source"] = "robot feed (bridge BRIDGE_SYMBOL)"
            q = self.quote(symbol)
            if "unavailable" not in q:
                out.update(live_ticks=True, last_tick_time=q.get("tick_time"), tick_time_age_s=q.get("tick_time_age_s"),
                           last_update=datetime.fromtimestamp(self.store.tick_received, timezone.utc).isoformat(timespec="seconds"),
                           tick_age_s=q["age_s"], bid=q["bid"], ask=q["ask"], spread=q["spread"])
            df = self.store.frame(None)
            out["m1_candles"] = int(len(df))
            if len(df):
                last = pd.Timestamp(df["timestamp"].iloc[-1])
                out["last_m1_candle"] = last.isoformat()
                out["m1_age_s"] = round(self.clock() - (last + pd.Timedelta(minutes=1)).timestamp(), 1)
            out.update(freshness(out))
        elif self.watch.has(symbol):
            out.update(source="bridge --watch (5m and slower candles only: no 1-minute candles)",
                       broker_symbol=self.watch.broker_symbol(symbol), live_ticks=self.watch.tick(symbol) is not None,
                       tick_age_s=self.watch.age(symbol))
        else:
            out["problem"] = (f"no MT5 feed reports {symbol}: the bridge's gold symbol is "
                              f"{self.store.broker_symbol or 'not connected'}; no other instrument is substituted")
        if "connection" not in out:
            out.update(connection="DISCONNECTED" if "problem" in out else "CONNECTED (no 1-minute candles)",
                       fresh=False, why=out.get("problem") or "only 5-minute and slower candles: no confirmation")
        return out

    def recent_spreads(self, symbol: str, since: float, until: float) -> list[float]:
        """Spreads of the distinct ticks the bridge sent between two epoch times (robot feed only)."""
        if not self._robot(symbol):
            return []
        try:
            out = []
            for t, sp in list(self.store.tick_spreads):
                tt = t.timestamp() if hasattr(t, "timestamp") else float(t)
                if since <= tt <= until:
                    out.append(float(sp))
            return out
        except Exception:
            return []

    def symbol_for(self, role: str) -> str | None:
        return (self.env.get({"DXY": "NEWS_DXY_SYMBOL", "US10Y": "NEWS_US10Y_SYMBOL",
                              "US02Y": "NEWS_US02Y_SYMBOL"}[role]) or "").strip() or None


def freshness(st: dict) -> dict:
    """CONNECTED + FRESH only when the quote was received recently, the broker's tick time is recent and a recent
    closed 1-minute candle exists; otherwise the exact reason."""
    if not st.get("live_ticks"):
        return {"connection": "DISCONNECTED", "fresh": False, "why": "no quote from the MT5 bridge"}
    why = []
    if st.get("tick_age_s") is None or st["tick_age_s"] > TICK_MAX_AGE:
        why.append(f"last quote received {st.get('tick_age_s')} s ago (limit {TICK_MAX_AGE:g} s): bridge stopped?")
    ta = st.get("tick_time_age_s")
    if ta is None or ta > TICK_TIME_MAX_AGE:
        why.append(f"the broker's last tick is {ta} s old (limit {TICK_TIME_MAX_AGE:g} s): MT5 lost the broker, the "
                   "market is closed, or the bridge's --utc-offset is wrong")
    if ta is not None and ta < -120:
        why.append(f"the tick time is {-ta:.0f} s in the future: the bridge's --utc-offset is wrong")
    m1 = st.get("m1_age_s")
    if m1 is None or m1 > BAR_MAX_AGE:
        why.append(f"latest closed 1-minute candle {m1} s old (limit {BAR_MAX_AGE:g} s)")
    return {"connection": "CONNECTED", "fresh": not why, "why": "; ".join(why) or "fresh"}


def atr(df: pd.DataFrame, n: int = 14) -> float | None:
    if df is None or len(df) < n + 1:
        return None
    h, l, c = df["high"].to_numpy(float), df["low"].to_numpy(float), df["close"].to_numpy(float)
    tr = np.maximum(h[1:] - l[1:], np.maximum(abs(h[1:] - c[:-1]), abs(l[1:] - c[:-1])))
    return float(np.mean(tr[-n:]))


def _ts(df: pd.DataFrame) -> pd.Series:
    return pd.to_datetime(df["timestamp"], utc=True)


def price_at(df: pd.DataFrame | None, when: datetime) -> float | None:
    """Close of the last 1-minute candle that ended at or before `when` (no look-ahead)."""
    if df is None or not len(df):
        return None
    end = _ts(df) + pd.Timedelta(minutes=1)
    ok = df[end <= pd.Timestamp(when)]
    return float(ok["close"].iloc[-1]) if len(ok) else None


def reaction(df1: pd.DataFrame | None, release: datetime, now: datetime, quote: dict, pre_spreads: list[float],
             ref_price: float | None) -> dict:
    """Price response so far. Everything uses only candles closed before `now`."""
    out: dict = {"available": False}
    if df1 is None or len(df1) < 40:
        out["why"] = "fewer than 40 one-minute candles from MT5"
        return out
    ts = _ts(df1)
    rel = pd.Timestamp(release)
    closed = df1[(ts + pd.Timedelta(minutes=1)) <= pd.Timestamp(now)]
    pre = closed[_ts(closed) < rel]
    post = closed[_ts(closed) >= rel]
    if len(pre) < 30:
        out["why"] = "not enough candles before the release"
        return out
    pre30 = pre[_ts(pre) >= rel - pd.Timedelta(minutes=30)]
    m5 = pre.set_index(_ts(pre)).resample("5min", label="left", closed="left").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last"}).dropna().reset_index()
    a5 = atr(m5, 14) or atr(pre, 14)
    ref = ref_price if ref_price is not None else float(pre["close"].iloc[-1])
    last = quote.get("mid") if "mid" in quote else (float(closed["close"].iloc[-1]) if len(closed) else None)
    hi, lo = (round(float(pre30["high"].max()), 3), round(float(pre30["low"].min()), 3)) if len(pre30) else (None, None)
    last_end = ts.iloc[-1] + pd.Timedelta(minutes=1)
    out["last_bar_time"] = ts.iloc[-1].isoformat()
    out["last_bar_age_s"] = round(max(0.0, (pd.Timestamp(now) - last_end).total_seconds()), 1)
    out.update(available=True, reference_price=round(ref, 3), last_price=None if last is None else round(last, 3),
               atr_m5=None if a5 is None else round(a5, 3), pre_range_high=hi, pre_range_low=lo,
               minutes_after=round((pd.Timestamp(now) - rel).total_seconds() / 60, 1), post_candles=len(post))
    if last is not None:
        move = last - ref
        out["move"] = round(move, 3)
        out["move_atr"] = round(move / a5, 2) if a5 else None
        out["direction"] = "UP" if move > 0 else "DOWN" if move < 0 else "FLAT"
        if hi is not None:
            buf = 0.25 * (a5 or 0)
            out["broke_range"] = "UP" if last > hi + buf else "DOWN" if last < lo - buf else None
    if len(post):
        ph, pl = round(float(post["high"].max()), 3), round(float(post["low"].min()), 3)
        out["post_high"], out["post_low"] = ph, pl
        if last is not None and out.get("direction") in ("UP", "DOWN"):
            ext = ph if out["direction"] == "UP" else pl
            span = abs(ext - ref)
            out["retracement"] = round(abs(ext - last) / span, 2) if span > 0 else 0.0
        c = post["close"].to_numpy(float)[-3:]
        o = post["open"].to_numpy(float)[-3:]
        out["last_closes"] = ["UP" if x > y else "DOWN" if x < y else "FLAT" for x, y in zip(c, o)]
        first = post.iloc[0]
        out["first_minute"] = "UP" if first["close"] > first["open"] else "DOWN" if first["close"] < first["open"] else "FLAT"
    sp = quote.get("spread")
    med = float(np.median(pre_spreads)) if pre_spreads else None
    out["spread"], out["spread_normal"] = sp, med
    out["spread_ratio"] = round(sp / med, 2) if sp is not None and med else None
    if a5 and len(post):
        rng = post["high"].astype(float) - post["low"].astype(float)
        out["volatility"] = round(float(rng.max()) / a5, 2)          # biggest post-release 1m range in M5 ATRs
    return out


def snapshot(feed: Feed, symbols: list[str], label: str, now: datetime) -> dict:
    """What MT5 shows right now for each symbol (with its age and source)."""
    snap = {"label": label, "taken_at": now.isoformat(timespec="seconds"), "prices": {}}
    for s in symbols:
        q = feed.quote(s)
        snap["prices"][s] = q if "unavailable" in q else {k: q[k] for k in ("bid", "ask", "mid", "spread", "age_s", "source")}
    return snap


def reconstructed(df1: pd.DataFrame | None, label: str, when: datetime) -> dict | None:
    """A snapshot rebuilt from the closed 1m candle (when the server was not running at that moment)."""
    p = price_at(df1, when)
    if p is None:
        return None
    return {"label": label, "taken_at": when.isoformat(timespec="seconds"), "reconstructed": True,
            "prices": {"XAUUSD": {"mid": p, "source": "MT5 1-minute candle close (reconstructed)"}}}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def offsets(release: datetime) -> list[tuple[str, datetime]]:
    return [(lab, release + timedelta(seconds=s)) for lab, s in SNAPSHOT_OFFSETS]
