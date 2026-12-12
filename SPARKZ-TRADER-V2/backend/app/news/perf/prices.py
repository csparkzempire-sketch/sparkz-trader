"""
Historical prices around an event, from the best source available, with an honest quality label.

  BID_ASK                Dukascopy BID and ASK 1-minute files (data/cache/dukascopy/<SYM>/<day>_BID|ASK.bi5):
                         real bid and ask; executable results can be computed.
  BID_PLUS_MT5_SPREAD    an MT5 history export (bridge/export_mt5_history.py -> data/news_perf/prices/): MT5 candles
                         are BID prices with the broker's recorded spread per candle; ask = bid + spread x point.
                         Executable results are computed and labelled with this approximation.
  MID_ONLY               mid candles only (data/candles/dukascopy/<SYM>_1m.csv.gz): direction and size of the move
                         can be measured, executable returns CANNOT and are never produced from them.
  NONE                   nothing covers the window: the evaluation is INCOMPLETE.
Nothing is interpolated or invented: a minute with no candle stays missing.
"""

from __future__ import annotations

import gzip
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from app.config import DATA_DIR

FACTOR = {"XAUUSD": 1000}
QUALITY_EXECUTABLE = ("BID_ASK", "BID_PLUS_MT5_SPREAD")


class Prices:
    def __init__(self, data_dir: Path | None = None):
        self.dir = data_dir or DATA_DIR

    def window(self, symbol: str, start: datetime, end: datetime) -> tuple[pd.DataFrame | None, dict]:
        """1-minute candles covering [start, end] with columns timestamp, bid_*, ask_close (when known), mid_close."""
        for fn in (self._mt5_export, self._dukascopy_bid_ask, self._mid_only):
            df, info = fn(symbol.upper(), start, end)
            if df is not None and len(df):
                ts = pd.to_datetime(df["timestamp"], utc=True)
                df = df[(ts >= pd.Timestamp(start)) & (ts <= pd.Timestamp(end))].reset_index(drop=True)
                if len(df):
                    info["coverage"] = {"first": str(df["timestamp"].iloc[0]), "last": str(df["timestamp"].iloc[-1]),
                                        "candles": int(len(df))}
                    return df, info
        return None, {"quality": "NONE", "source": None,
                      "why": f"no {symbol} 1-minute history covers {start:%Y-%m-%d %H:%M}-{end:%H:%M} UTC on this PC"}

    # ---------------------------------------------------------------- sources
    def _mt5_export(self, sym, start, end):
        folder = self.dir / "news_perf" / "prices"
        frames = []
        for day in {start.date(), end.date()}:
            for p in folder.glob(f"{sym}*_{day:%Y-%m-%d}.csv"):
                d = pd.read_csv(p)
                frames.append(d)
        if not frames:
            return None, {}
        d = pd.concat(frames).drop_duplicates("time_utc").sort_values("time_utc")
        pt = float(d["point"].iloc[0])
        out = pd.DataFrame({"timestamp": pd.to_datetime(d["time_utc"], utc=True), "bid_open": d["open"],
                            "bid_high": d["high"], "bid_low": d["low"], "bid_close": d["close"]})
        out["ask_close"] = d["close"].to_numpy() + d["spread_points"].to_numpy() * pt
        out["mid_close"] = (out["bid_close"] + out["ask_close"]) / 2
        return out.reset_index(drop=True), {"quality": "BID_PLUS_MT5_SPREAD",
                                            "source": f"MT5 history export ({d['broker_symbol'].iloc[0]})",
                                            "note": "ask = bid + the spread MT5 recorded for the candle"}

    def _dukascopy_bid_ask(self, sym, start, end):
        from app.market.dukascopy import decode_day
        folder = self.dir / "cache" / "dukascopy" / sym
        bids, asks = [], []
        day = pd.Timestamp(start.date(), tz="UTC")
        while day <= pd.Timestamp(end.date(), tz="UTC"):
            b, a = folder / f"{day:%Y-%m-%d}_BID.bi5", folder / f"{day:%Y-%m-%d}_ASK.bi5"
            if b.exists() and a.exists() and b.stat().st_size and a.stat().st_size:
                bids.append(decode_day(b.read_bytes(), day, FACTOR.get(sym, 100000)))
                asks.append(decode_day(a.read_bytes(), day, FACTOR.get(sym, 100000)))
            day += pd.Timedelta(days=1)
        if not bids:
            return None, {}
        b, a = pd.concat(bids), pd.concat(asks)
        m = b.merge(a, on="timestamp", suffixes=("_b", "_a"))
        m = m[(m["volume_b"] > 0) | (m["volume_a"] > 0)]
        out = pd.DataFrame({"timestamp": pd.to_datetime(m["timestamp"], utc=True), "bid_open": m["open_b"],
                            "bid_high": m["high_b"], "bid_low": m["low_b"], "bid_close": m["close_b"],
                            "ask_high": m["high_a"], "ask_low": m["low_a"], "ask_close": m["close_a"]})
        out["mid_close"] = (out["bid_close"] + out["ask_close"]) / 2
        return out.sort_values("timestamp").reset_index(drop=True), {"quality": "BID_ASK",
                                                                     "source": "Dukascopy BID + ASK 1-minute files"}

    def _mid_only(self, sym, start, end):
        p = self.dir / "candles" / "dukascopy" / f"{sym}_1m.csv.gz"
        if not p.exists():
            return None, {}
        with gzip.open(p, "rt") as f:
            d = pd.read_csv(f)
        ts = pd.to_datetime(d["timestamp"], utc=True)
        d = d[(ts >= pd.Timestamp(start) - pd.Timedelta(minutes=1)) & (ts <= pd.Timestamp(end))]
        if not len(d):
            return None, {}
        out = pd.DataFrame({"timestamp": pd.to_datetime(d["timestamp"], utc=True), "mid_open": d["open"],
                            "mid_high": d["high"], "mid_low": d["low"], "mid_close": d["close"]})
        return out.reset_index(drop=True), {"quality": "MID_ONLY", "source": "Dukascopy mid 1-minute candles",
                                            "note": "no bid / ask: executable returns are not computed"}


def utc(s: str | datetime) -> datetime:
    d = datetime.fromisoformat(s) if isinstance(s, str) else s
    return d.astimezone(timezone.utc)


def event_window(release: datetime) -> tuple[datetime, datetime]:
    return release - timedelta(minutes=60), release + timedelta(hours=4, minutes=5)
