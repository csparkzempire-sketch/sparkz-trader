"""
Read-only collector of the broker's symbol specifications (swaps, contract, costs) from an open MetaTrader 5.

  python bridge/collect_mt5_specs.py --symbols XAUUSDm,BTCUSDm,ETHUSDm
  (or double-click COLLECT_MT5_SPECS.bat)

What it does, and nothing else:
  1. attaches to the MT5 terminal that is already open and logged in (no login, no password is ever used);
  2. for each symbol you name: symbol_select() (makes it visible in Market Watch) and symbol_info();
  3. reads account_info() only to tell a DEMO from a REAL account and to name the broker server;
  4. sends the specifications to the SPARKZ server, POST /api/costs/swaps/report, with SPARKZ_BRIDGE_TOKEN;
  5. prints what was collected, what failed and what the server accepted, then exits.

Zero-trading guarantee:
  - MT5 is reached only through ReadOnlyMT5 below, which exposes the read functions in ALLOWED and raises on
    anything else (order_send, order_check, positions_get, ... cannot even be looked up);
  - it does not import the trading bridge's Trader (bridge/mt5_trader.py) and never reads or changes BRIDGE_TRADE,
    EXECUTION_MODE or any live-trading switch; it works the same whatever they are set to;
  - it never sends the MT5 login number, password, investor password or account name: only demo/real, the broker
    server name and company.
Symbol names are used exactly as given (broker suffixes differ: XAUUSD, XAUUSDm, XAUUSD.r ...). A symbol that is
not in this MT5 is reported as failed, with similar names as a hint; another symbol is never substituted.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mt5_bridge import ENV_FILE, http_post, load_env  # noqa: E402  (price-bridge helpers; no trading code)

DEFAULT_SYMBOLS = "XAUUSD,BTCUSD,ETHUSD"
REPORT_PATH = "/api/costs/swaps/report"
ALLOWED = frozenset({"initialize", "shutdown", "last_error", "version", "terminal_info", "account_info",
                     "symbol_select", "symbol_info", "symbols_get", "ACCOUNT_TRADE_MODE_DEMO",
                     "ACCOUNT_TRADE_MODE_CONTEST", "ACCOUNT_TRADE_MODE_REAL"})
SWAP_MODES = {0: "DISABLED", 1: "POINTS", 2: "CURRENCY_SYMBOL", 3: "CURRENCY_MARGIN", 4: "CURRENCY_DEPOSIT",
              5: "INTEREST_CURRENT", 6: "INTEREST_OPEN", 7: "REOPEN_CURRENT", 8: "REOPEN_BID"}
WEEKDAYS = {0: "Sunday", 1: "Monday", 2: "Tuesday", 3: "Wednesday", 4: "Thursday", 5: "Friday", 6: "Saturday"}
FIELDS = {  # payload name: MT5 symbol_info attribute
    "swap_long": "swap_long", "swap_short": "swap_short", "swap_mode": "swap_mode",
    "swap_rollover3days": "swap_rollover3days", "contract_size": "trade_contract_size", "point": "point",
    "digits": "digits", "tick_value": "trade_tick_value", "tick_size": "trade_tick_size",
    "currency_profit": "currency_profit", "currency_margin": "currency_margin", "spread_points": "spread",
    "volume_min": "volume_min", "volume_step": "volume_step", "volume_max": "volume_max",
    "trade_calc_mode": "trade_calc_mode", "bid": "bid", "ask": "ask",
}
REQUIRED = ("swap_long", "swap_short", "swap_mode", "swap_rollover3days", "contract_size", "point", "digits")


class ReadOnlyMT5:
    """The MetaTrader5 module with every trading function removed: only names in ALLOWED can be reached."""

    def __init__(self, mt5):
        object.__setattr__(self, "_mt5", mt5)

    def __getattr__(self, name):
        if name not in ALLOWED:
            raise PermissionError(f"collect_mt5_specs is read-only: MT5 function {name!r} is not allowed")
        return getattr(object.__getattribute__(self, "_mt5"), name)

    def __setattr__(self, name, value):
        raise PermissionError("collect_mt5_specs is read-only")


def _value(info, attr):
    v = getattr(info, attr, None)
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        return None
    if isinstance(v, float) and not math.isfinite(v):
        return None
    return v


def similar(mt5: ReadOnlyMT5, symbol: str, limit: int = 5) -> list[str]:
    """Names in this MT5 that contain the symbol's first six letters (a hint only, never used instead)."""
    try:
        found = mt5.symbols_get(group=f"*{symbol[:6]}*") or ()
    except Exception:
        return []
    return [s.name for s in found if getattr(s, "name", None) and s.name != symbol][:limit]


def collect(mt5: ReadOnlyMT5, symbols: list[str]) -> tuple[list[dict], list[dict]]:
    """(collected specifications, failed symbols with the reason)."""
    ok, failed = [], []
    for sym in dict.fromkeys(symbols):
        if not mt5.symbol_select(sym, True):
            hint = similar(mt5, sym)
            failed.append({"symbol": sym, "reason": "not in this MT5 terminal" +
                           (f" (similar: {', '.join(hint)})" if hint else "")})
            continue
        info = mt5.symbol_info(sym)
        if info is None:
            failed.append({"symbol": sym, "reason": f"symbol_info returned nothing ({mt5.last_error()})"})
            continue
        spec = {"symbol": sym, **{k: _value(info, a) for k, a in FIELDS.items()}}
        missing = [k for k in REQUIRED if spec[k] is None]
        if missing:
            failed.append({"symbol": sym, "reason": f"MT5 gave no {', '.join(missing)}"})
            continue
        spec["swap_mode_name"] = SWAP_MODES.get(spec["swap_mode"], "UNKNOWN")
        spec["swap_rollover3days_name"] = WEEKDAYS.get(spec["swap_rollover3days"])
        ok.append(spec)
    return ok, failed


def account(mt5: ReadOnlyMT5) -> dict:
    """Demo or real, broker server and company. Never the login, password or account holder's name."""
    acc = mt5.account_info()
    if acc is None:
        return {"account_demo": None, "server": "", "company": ""}
    demo_mode = getattr(mt5, "ACCOUNT_TRADE_MODE_DEMO", 0)
    return {"account_demo": getattr(acc, "trade_mode", None) == demo_mode,
            "server": str(getattr(acc, "server", "") or "")[:64], "company": str(getattr(acc, "company", "") or "")[:64]}


def build_report(mt5: ReadOnlyMT5, symbols: list[str], clock=lambda: datetime.now(timezone.utc)) -> dict:
    specs, failed = collect(mt5, symbols)
    return {"collector": "collect_mt5_specs", "collected_at": clock().isoformat(timespec="seconds"),
            **account(mt5), "specs": specs, "failed": failed}


def print_report(report: dict, answer: dict | None, out=print) -> None:
    kind = {True: "DEMO", False: "REAL", None: "unknown"}[report.get("account_demo")]
    out(f"MT5 account: {kind}, server {report.get('server') or '?'} ({report.get('company') or '?'})")
    for s in report["specs"]:
        out(f"  OK    {s['symbol']:<12} swap long {s['swap_long']}, short {s['swap_short']} ({s['swap_mode_name']}), "
            f"triple day {s['swap_rollover3days_name']}, contract {s['contract_size']}, spread {s['spread_points']} points")
    for f in report["failed"]:
        out(f"  FAIL  {f['symbol']:<12} {f['reason']}")
    if answer is not None:
        out(f"Server stored: {', '.join(answer.get('stored', [])) or 'nothing'}"
            + (f"; refused: {answer.get('refused')}" if answer.get("refused") else ""))


def parse_args(argv=None, environ=os.environ) -> argparse.Namespace:
    env = environ.get
    ap = argparse.ArgumentParser(description="Read-only: collect the broker's swap and contract specifications from "
                                             "the open MT5 terminal and send them to the SPARKZ server. Never trades.")
    ap.add_argument("--symbols", nargs="+", default=[env("SPECS_SYMBOLS") or DEFAULT_SYMBOLS],
                    help="MT5 symbol names exactly as in Market Watch, separated by commas or spaces, e.g. XAUUSDm,BTCUSDm,ETHUSDm "
                         "(default: .env SPECS_SYMBOLS, else XAUUSD,BTCUSD,ETHUSD)")
    ap.add_argument("--server", default=env("BRIDGE_SERVER") or "http://127.0.0.1:8000", help="the SPARKZ server")
    ap.add_argument("--mt5-path", default=env("BRIDGE_MT5_PATH") or None, help="terminal64.exe, if MT5 is not open")
    ap.add_argument("--dry-run", action="store_true", help="collect and print only: send nothing")
    ap.add_argument("--out", default=None, help="also save the report (no secrets) to this JSON file")
    return ap.parse_args(argv)


def main(argv=None, environ=os.environ, mt5_module=None, post=http_post, out=print) -> int:
    load_env(ENV_FILE, environ=environ)
    a = parse_args(argv, environ)
    # commas, spaces or both (Windows cmd splits "A,B,C" into separate words before Python sees it)
    symbols = [s.strip() for part in a.symbols for s in part.replace(";", ",").split(",") if s.strip()]
    if not symbols:
        out("no symbols given")
        return 2
    token = environ.get("SPARKZ_BRIDGE_TOKEN", "")
    if not token and not a.dry_run:
        out("set SPARKZ_BRIDGE_TOKEN in SPARKZ-TRADER-V2/.env (run SETUP_SPARKZ.bat) or use --dry-run")
        return 2
    if mt5_module is None:
        try:
            import MetaTrader5 as mt5_module
        except ImportError:
            out("pip install MetaTrader5   (Windows only)")
            return 2
    mt5 = ReadOnlyMT5(mt5_module)
    started = mt5.initialize(path=a.mt5_path) if a.mt5_path else mt5.initialize()
    if not started:
        out(f"could not attach to MT5 ({mt5.last_error()}): open MT5 and log in first")
        return 3
    try:
        report = build_report(mt5, symbols)
    finally:
        mt5.shutdown()
    answer = None
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=1)
    if not a.dry_run and report["specs"]:
        try:
            answer = post(a.server.rstrip("/") + REPORT_PATH, token, report)
        except Exception as e:                                   # the server's reason; the token is never printed
            print_report(report, None, out)
            out(f"could not send to the SPARKZ server at {a.server}: {e}. Is START_SPARKZ.bat running?")
            return 4
    print_report(report, answer, out)
    if not report["specs"]:
        out("nothing collected: check the symbol names in MT5 Market Watch")
        return 1
    return 1 if report["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
