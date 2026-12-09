"""
Overnight swap (financing) costs: the broker's own specification and the arithmetic to charge it.

Where the numbers come from
  The trading bridge reads MT5 `symbol_info` for the traded symbol and every watched symbol and sends
  swap_long, swap_short, swap_mode, swap_rollover3days, contract size, point and currencies with each push
  (bridge/mt5_trader.py `symbol_specs`). The last specification seen is kept in data/symbol_specs.json, so it
  survives restarts. These are the CURRENT rates only: brokers change swaps often and MT5 gives no history,
  so every historical charge made from them is an assumption (see app/research/swap_sensitivity.py).
  MT5's Python API exposes no trading-session table and no rollover time: rollover is taken as 21:00 UTC
  (the usual 00:00 broker time on a UTC+3 summer server; 22:00 UTC in winter), stated wherever it is used.

Conversion to one comparable number
  Every mode is turned into an annual cost as a % of the position's value (positive = you PAY):
    POINTS (1)                 per lot per night = swap x point x contract   ->  daily = swap x point / price
    CURRENCY_* (2, 3, 4)       per lot per night = swap (money)              ->  daily = swap / (contract x price)
    INTEREST_* (5, 6)          swap is already an annual %                   ->  daily = swap / 100 / 360
    REOPEN_* (7, 8), DISABLED  not converted (reported as unknown / zero)
  Money modes assume the money is in the profit currency (USD for XAUUSD, BTCUSD, ETHUSD on a USD account);
  a different deposit currency makes the figure approximate.
  A positive broker swap (a credit) is never counted as income: conservative tests charge 0 for it.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone

from app.config import DATA_DIR

MODES = {0: "DISABLED", 1: "POINTS", 2: "CURRENCY_SYMBOL", 3: "CURRENCY_MARGIN", 4: "CURRENCY_DEPOSIT",
         5: "INTEREST_CURRENT", 6: "INTEREST_OPEN", 7: "REOPEN_CURRENT", 8: "REOPEN_BID"}
ROLLOVER_HOUR_UTC = 21


def annual_cost_pct(spec: dict, side: str, price: float) -> float | None:
    """Annual financing cost of holding `side` ('long'/'short'), % of position value; positive = a cost,
    0 when the broker pays a credit (never counted as income), None when it cannot be converted."""
    swap = spec.get(f"swap_{side}")
    mode = spec.get("swap_mode")
    if swap is None or mode is None:
        return None
    if mode == 0:
        return 0.0
    if mode == 1:
        point = spec.get("point")
        if not point or not price:
            return None
        daily = swap * point / price
    elif mode in (2, 3, 4):
        contract = spec.get("contract_size")
        if not contract or not price:
            return None
        daily = swap / (contract * price)
    elif mode in (5, 6):
        daily = swap / 100.0 / 360.0
    else:
        return None
    return round(max(0.0, -daily * 365.0 * 100.0), 4)


class SpecStore:
    def __init__(self, path=None):
        self.path = path or DATA_DIR / "symbol_specs.json"
        self.lock = threading.Lock()
        self._data: dict | None = None

    def _load(self) -> dict:
        if self._data is None:
            try:
                self._data = json.loads(self.path.read_text())
            except (OSError, ValueError):
                self._data = {}
        return self._data

    def record(self, specs: list[dict], demo: bool | None = None, server: str = "") -> None:
        specs = [s for s in specs if s.get("symbol") and s.get("swap_mode") is not None]   # only real swap specs
        if not specs:
            return
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self.lock:
            data = self._load()
            for s in specs:
                data[s["symbol"].upper()] = {**s, "received_at": now, "account_demo": demo, "server": server}
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(json.dumps(data, indent=1))
            except OSError:
                pass

    def get(self, symbol: str) -> dict | None:
        """The broker spec for a market: exact broker symbol first, else one whose name starts with it
        (XAUUSD -> XAUUSDm)."""
        with self.lock:
            data = self._load()
            s = symbol.upper()
            if s in data:
                return data[s]
            for k, v in data.items():
                if k.startswith(s) or s.startswith(k):
                    return v
            return None

    def all(self) -> dict:
        with self.lock:
            return dict(self._load())


SPECS = SpecStore()


def broker_rates(symbol: str, price: float) -> dict | None:
    """Current broker annual costs for a market (long and short), or None when no spec has been received."""
    spec = SPECS.get(symbol)
    if spec is None:
        return None
    return {"symbol": spec.get("symbol"), "long_pct": annual_cost_pct(spec, "long", price),
            "short_pct": annual_cost_pct(spec, "short", price), "mode": MODES.get(spec.get("swap_mode"), "UNKNOWN"),
            "triple_day": spec.get("swap_rollover3days_name"), "received_at": spec.get("received_at"),
            "price_used": price}
