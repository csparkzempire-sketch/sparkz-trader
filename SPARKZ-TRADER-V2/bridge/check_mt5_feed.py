"""
Read-only check of the gold price feed, from the open MT5 terminal to the SPARKZ server.

  python bridge/check_mt5_feed.py                 (or double-click CHECK_MT5_FEED.bat)
  python bridge/check_mt5_feed.py --symbol XAUUSD

Steps (each printed OK / FAIL with the reason):
  1. attach to the open, logged-in MT5 (no login, no password);
  2. list every symbol whose name contains "XAU" - the exact names this broker uses (XAUUSD, XAUUSDm, ...);
  3. the symbol to check: --symbol, else BRIDGE_SYMBOL from .env, else XAUUSD. It is checked EXACTLY as written;
     if it does not exist, the check fails and lists the real names - nothing is substituted;
  4. symbol_select, symbol_info (digits, point, spread), symbol_info_tick (bid, ask, broker time) and the broker's
     UTC offset from the tick (compared with BRIDGE_UTC_OFFSET when set);
  5. the last closed 1-minute candles (copy_rates_from_pos);
  6. the SPARKZ server: GET /api/bridge/status - which symbol the bridge pushes, the last tick and the last
     1-minute candle the server holds, and how old they are (needs START_SPARKZ.bat running).
Zero trading: MT5 is reached only through ReadOnlyMT5 (read functions only; order_send, order_check, positions,
history and login cannot even be looked up). The trading bridge's Trader is not imported; BRIDGE_TRADE and
EXECUTION_MODE are never read or changed.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mt5_bridge import ENV_FILE, detect_offset_hours, load_env  # noqa: E402  (price-bridge helpers; no trading code)

ALLOWED = frozenset({"initialize", "shutdown", "last_error", "version", "terminal_info", "account_info",
                     "symbol_select", "symbol_info", "symbol_info_tick", "symbols_get", "copy_rates_from_pos",
                     "TIMEFRAME_M1", "ACCOUNT_TRADE_MODE_DEMO"})


class ReadOnlyMT5:
    """The MetaTrader5 module with every trading function removed."""

    def __init__(self, mt5):
        object.__setattr__(self, "_mt5", mt5)

    def __getattr__(self, name):
        if name not in ALLOWED:
            raise PermissionError(f"check_mt5_feed is read-only: MT5 function {name!r} is not allowed")
        return getattr(object.__getattribute__(self, "_mt5"), name)

    def __setattr__(self, name, value):
        raise PermissionError("check_mt5_feed is read-only")


def http_json(url: str, timeout: float = 10) -> dict:
    with urllib.request.urlopen(urllib.request.Request(url, headers={"Accept": "application/json"}), timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat(timespec="seconds")


def check(mt5: ReadOnlyMT5, symbol: str, server: str, env_offset: float | None, now=None, get=http_json) -> dict:
    """Every step's result; 'ok' is True only when MT5 and the server both have fresh data for `symbol`."""
    now = now or (lambda: time.time())
    r: dict = {"symbol": symbol, "steps": [], "ok": False}

    def step(name, ok, detail):
        r["steps"].append({"step": name, "ok": bool(ok), "detail": detail})
        return ok

    term = mt5.terminal_info()
    acc = mt5.account_info()
    connected = bool(getattr(term, "connected", False)) if term is not None else False
    if not step("MT5 terminal", term is not None and connected,
                "connected to the broker" if connected else "terminal not connected to the broker (bottom-right corner)"):
        return r
    demo = getattr(acc, "trade_mode", None) == getattr(mt5, "ACCOUNT_TRADE_MODE_DEMO", 0) if acc is not None else None
    r["account"] = {"demo": demo, "server": str(getattr(acc, "server", "") or "")}
    gold = sorted({s.name for s in (mt5.symbols_get(group="*XAU*") or ()) if getattr(s, "name", None)})
    r["gold_symbols"] = gold
    step("gold symbols in this terminal", bool(gold), ", ".join(gold) or "none found")
    if not step("symbol exists (exact name)", symbol in gold or mt5.symbol_info(symbol) is not None,
                f"{symbol} found" if symbol in gold else
                f"{symbol} is NOT in this terminal; real names: {', '.join(gold) or 'none'} - set BRIDGE_SYMBOL to one of them"):
        return r
    if not step("symbol_select", mt5.symbol_select(symbol, True), f"{symbol} shown in Market Watch"):
        return r
    info = mt5.symbol_info(symbol)
    point = float(getattr(info, "point", 0) or 0)
    step("symbol_info", info is not None, f"digits {getattr(info, 'digits', '?')}, point {point}, spread "
                                          f"{getattr(info, 'spread', '?')} points")
    tick = mt5.symbol_info_tick(symbol)
    if not step("symbol_info_tick", tick is not None and getattr(tick, "bid", 0) > 0, "live bid / ask" if tick else
                f"no tick ({mt5.last_error()})"):
        return r
    server_epoch = tick.time_msc / 1000.0
    offset = detect_offset_hours(server_epoch, now())
    r["tick"] = {"bid": tick.bid, "ask": tick.ask, "spread": round(tick.ask - tick.bid, 6),
                 "broker_time": iso(server_epoch).replace("+00:00", " (broker clock)"), "offset_hours": offset}
    step("tick time", offset is not None,
         f"broker clock = UTC{offset:+g} h" if offset is not None else
         "tick is not fresh (market closed or terminal frozen): offset cannot be measured")
    if offset is not None:
        tick_utc = server_epoch - offset * 3600
        r["tick"]["time_utc"], r["tick"]["age_s"] = iso(tick_utc), round(now() - tick_utc, 1)
        if env_offset is not None:
            step("BRIDGE_UTC_OFFSET", abs(env_offset - offset) < 0.01,
                 f".env says {env_offset:+g}, the broker clock says {offset:+g}" +
                 ("" if abs(env_offset - offset) < 0.01 else ": fix BRIDGE_UTC_OFFSET (or remove it to auto-detect)"))
    rates = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_M1, 1, 5)
    have = rates is not None and len(rates) > 0
    if have:
        last = float(rates[-1]["time"])
        last_utc = last - (offset or 0) * 3600
        r["m1"] = {"candles": len(rates), "last_open_utc": iso(last_utc), "age_s": round(now() - last_utc - 60, 1)}
    step("M1 candles (MT5)", have, f"last closed candle opened {r['m1']['last_open_utc']}" if have else
         f"no 1-minute candles ({mt5.last_error()})")
    try:
        st = get(server.rstrip("/") + "/api/bridge/status")
    except (urllib.error.URLError, OSError, ValueError) as e:
        step("SPARKZ server", False, f"{server} not reachable ({e}): start START_SPARKZ.bat")
        return r
    feed = {k: st.get(k) for k in ("symbol", "broker_symbol", "last_tick", "tick_age_seconds", "bars_1m", "last_bar")}
    r["server"] = feed
    step("SPARKZ server", True, f"reached {server}")
    if not step("bridge pushes this symbol", feed.get("broker_symbol") == symbol,
                f"the bridge pushes {feed.get('broker_symbol') or 'nothing yet'} as {feed.get('symbol') or '?'}" +
                ("" if feed.get("broker_symbol") == symbol else
                 f": the price bridge must run with BRIDGE_SYMBOL={symbol} (window 2 of START_SPARKZ.bat)")):
        return r
    age = feed.get("tick_age_seconds")
    step("server has a fresh quote", age is not None and age <= 20, f"last quote received {age} s ago")
    step("server has 1-minute candles", (feed.get("bars_1m") or 0) > 40,
         f"{feed.get('bars_1m')} candles, last {feed.get('last_bar')}")
    r["ok"] = all(x["ok"] for x in r["steps"] if x["step"] != "gold symbols in this terminal")
    return r


def main(argv=None, environ=os.environ, mt5_module=None, out=print, get=http_json) -> int:
    load_env(ENV_FILE, environ=environ)
    ap = argparse.ArgumentParser(description="Read-only MT5 -> SPARKZ gold feed check. Never trades.")
    ap.add_argument("--symbol", default=environ.get("BRIDGE_SYMBOL") or "XAUUSD")
    ap.add_argument("--server", default=environ.get("BRIDGE_SERVER") or "http://127.0.0.1:8000")
    ap.add_argument("--mt5-path", default=environ.get("BRIDGE_MT5_PATH") or None)
    a = ap.parse_args(argv)
    off = environ.get("BRIDGE_UTC_OFFSET")
    if mt5_module is None:
        try:
            import MetaTrader5 as mt5_module
        except ImportError:
            out("pip install MetaTrader5   (Windows only)")
            return 2
    mt5 = ReadOnlyMT5(mt5_module)
    if not (mt5.initialize(path=a.mt5_path) if a.mt5_path else mt5.initialize()):
        out(f"FAIL  cannot attach to MT5 ({mt5.last_error()}): open MT5 and log in first")
        return 3
    try:
        r = check(mt5, a.symbol, a.server, float(off) if off else None, get=get)
    finally:
        mt5.shutdown()
    out(f"Gold feed check for {a.symbol} (read-only)")
    for s in r["steps"]:
        out(f"  {'OK  ' if s['ok'] else 'FAIL'}  {s['step']}: {s['detail']}")
    if r.get("tick"):
        t = r["tick"]
        out(f"  bid {t['bid']}  ask {t['ask']}  spread {t['spread']}  tick {t.get('time_utc', '?')} UTC "
            f"({t.get('age_s', '?')} s old)")
    if r.get("m1"):
        out(f"  last closed M1 candle opened {r['m1']['last_open_utc']} UTC")
    out("RESULT: " + ("the news engine receives live gold data" if r["ok"] else "NOT ready - fix the FAIL lines above"))
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
