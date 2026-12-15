"""
Read-only export of MT5 1-minute history around an economic release, for the AI NEWS PERFORMANCE evaluation.

  python bridge/export_mt5_history.py --date 2026-12-10                 (BRIDGE_SYMBOL from .env, else XAUUSD)
  python bridge/export_mt5_history.py --date 2026-12-10 --symbol XAUUSDm

Writes data/news_perf/prices/<SYMBOL>_<date>.csv: time_utc, open, high, low, close (MT5 candles are BID prices),
spread_points (the spread MT5 recorded for the candle), point, broker_symbol. Times are converted from the broker
clock to UTC with the offset measured from a fresh tick (or --utc-offset / BRIDGE_UTC_OFFSET); the offset used is
printed. The evaluation labels these prices BID_PLUS_MT5_SPREAD: ask = bid + spread x point, an approximation.
Zero trading: only copy_rates_range / symbol_info / symbol_info_tick are reachable (read-only proxy); the Trader is
not imported.
"""

from __future__ import annotations

import argparse
import csv
import os
import sys
import time
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mt5_bridge import ENV_FILE, detect_offset_hours, load_env  # noqa: E402

ALLOWED = frozenset({"initialize", "shutdown", "last_error", "symbol_select", "symbol_info", "symbol_info_tick",
                     "copy_rates_range", "TIMEFRAME_M1"})
OUT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "news_perf", "prices")


class ReadOnlyMT5:
    def __init__(self, mt5):
        object.__setattr__(self, "_mt5", mt5)

    def __getattr__(self, name):
        if name not in ALLOWED:
            raise PermissionError(f"export_mt5_history is read-only: MT5 function {name!r} is not allowed")
        return getattr(object.__getattribute__(self, "_mt5"), name)

    def __setattr__(self, name, value):
        raise PermissionError("export_mt5_history is read-only")


def export(mt5: ReadOnlyMT5, symbol: str, day: str, offset: float | None, out_dir: str = OUT_DIR,
           now=None) -> tuple[str, int, float]:
    if not mt5.symbol_select(symbol, True):
        raise SystemExit(f"{symbol} is not in this MT5 terminal (check the exact name in Market Watch)")
    info = mt5.symbol_info(symbol)
    if offset is None:
        tick = mt5.symbol_info_tick(symbol)
        offset = detect_offset_hours(tick.time_msc / 1000.0, (now or time.time)()) if tick else None
        if offset is None:
            raise SystemExit("cannot measure the broker clock offset (market closed?): pass --utc-offset")
    d = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    # MT5 takes and returns broker-clock times: ask for the whole UTC day in broker time
    a, b = d + timedelta(hours=offset), d + timedelta(days=1, hours=offset)
    # (tz-aware datetimes: the MetaTrader5 package reads a naive datetime as the PC's local time)
    rates = mt5.copy_rates_range(symbol, mt5.TIMEFRAME_M1, a, b)
    if rates is None or not len(rates):
        raise SystemExit(f"MT5 has no 1-minute history for {symbol} on {day} ({mt5.last_error()}): open the chart "
                         "on M1 and scroll back so MT5 downloads it, then run again")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"{symbol.upper()}_{day}.csv")
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["time_utc", "open", "high", "low", "close", "spread_points", "point", "broker_symbol"])
        for r in rates:
            t = datetime.fromtimestamp(float(r["time"]) - offset * 3600, timezone.utc).isoformat()
            w.writerow([t, r["open"], r["high"], r["low"], r["close"], int(r["spread"]), info.point, symbol])
    return path, len(rates), offset


def main(argv=None, environ=os.environ, mt5_module=None, out=print, out_dir=OUT_DIR) -> int:
    load_env(ENV_FILE, environ=environ)
    ap = argparse.ArgumentParser(description="Read-only MT5 1-minute history export for news evaluation.")
    ap.add_argument("--date", required=True, help="UTC day, e.g. 2026-12-10")
    ap.add_argument("--symbol", default=environ.get("BRIDGE_SYMBOL") or "XAUUSD")
    ap.add_argument("--utc-offset", type=float,
                    default=float(environ["BRIDGE_UTC_OFFSET"]) if environ.get("BRIDGE_UTC_OFFSET") else None)
    a = ap.parse_args(argv)
    if mt5_module is None:
        try:
            import MetaTrader5 as mt5_module
        except ImportError:
            out("pip install MetaTrader5   (Windows only)")
            return 2
    mt5 = ReadOnlyMT5(mt5_module)
    if not mt5.initialize():
        out(f"cannot attach to MT5 ({mt5.last_error()}): open MT5 and log in first")
        return 3
    try:
        path, n, off = export(mt5, a.symbol, a.date, a.utc_offset, out_dir)
    finally:
        mt5.shutdown()
    out(f"saved {n} one-minute candles of {a.symbol} for {a.date} (broker clock UTC{off:+g}) to {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
