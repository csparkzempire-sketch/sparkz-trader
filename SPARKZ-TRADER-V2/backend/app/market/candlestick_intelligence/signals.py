"""
The signal register: once a BUY / SELL is shown it lives here until it ends, and an ended signal is never shown
again as an opportunity. Every cycle each ACTIVE signal is checked against:
  EXPIRED        its validity (N completed candles of its timeframe) has passed
  ENTRY_MISSED   price reached the first target (or ran beyond the entry zone by > 0.25 ATR... checked by the
                 decision) before an entry was possible
  INVALIDATED    price went through the stop-loss level
  STRUCTURE_CHANGED  a break of structure against the signal on its timeframe
  SPREAD / STALE / NEWS  the spread became excessive, data went stale, or a high-impact news window began
SHADOW_MODE: these are recorded signals, not orders.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path

from app.config import DATA_DIR


class Register:
    def __init__(self, path: Path | None = None):
        self.path = path or DATA_DIR / "candlestick" / "signals.json"
        self.lock = threading.Lock()
        try:
            self.items = json.loads(self.path.read_text())
        except (OSError, ValueError):
            self.items = []

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.items[-500:], indent=1))
        except OSError:
            pass

    @staticmethod
    def key(symbol, tf, pattern, side, candle) -> str:
        return f"{symbol}|{tf}|{pattern}|{side}|{candle}"

    def offer(self, symbol, tf, pattern, side, candle, plan, now: datetime) -> dict:
        """The register's view of a signal the decision wants to show: an existing ended one stays ended."""
        k = self.key(symbol, tf, pattern, side, candle)
        with self.lock:
            for s in self.items:
                if s["key"] == k:
                    return s
            s = {"key": k, "symbol": symbol, "timeframe": tf, "pattern": pattern, "side": side, "candle": candle,
                 "created": now.isoformat(timespec="seconds"), "expires_at": plan.get("expires_at"),
                 "entry_zone": plan["entry_zone"], "stop_loss": plan["stop_loss"], "take_profit": plan["take_profit"],
                 "status": "ACTIVE", "reason": None, "mode": "SHADOW_MODE", "best": 0.0, "worst": 0.0}
            self.items.append(s)
            self._save()
            return s

    def update(self, symbol: str, price: float | None, now: datetime, *, spread_bad: bool = False, stale: bool = False,
               news_restricted: bool = False, structure_event: str | None = None) -> list[dict]:
        """Ends ACTIVE signals whose conditions no longer hold; returns those ended now."""
        ended = []
        with self.lock:
            for s in self.items:
                if s["symbol"] != symbol or s["status"] != "ACTIVE":
                    continue
                sgn = 1 if s["side"] == "BUY" else -1
                why = None
                if s.get("expires_at") and now >= datetime.fromisoformat(s["expires_at"]):
                    why = ("EXPIRED", "validity period ended")
                elif price is not None and (price - s["stop_loss"]) * sgn <= 0:
                    why = ("INVALIDATED", f"price {price:.2f} went through the stop {s['stop_loss']}")
                elif price is not None and s["take_profit"] and (price - s["take_profit"][0]) * sgn >= 0:
                    why = ("ENTRY_MISSED", f"price reached the first target {s['take_profit'][0]} without an entry")
                elif structure_event and ((sgn == 1 and structure_event.endswith("DOWN")) or
                                          (sgn == -1 and structure_event.endswith("UP"))):
                    why = ("STRUCTURE_CHANGED", f"{structure_event.replace('_', ' ').lower()} against the signal")
                elif spread_bad:
                    why = ("EXPIRED", "spread became excessive")
                elif stale:
                    why = ("EXPIRED", "market data became stale")
                elif news_restricted:
                    why = ("EXPIRED", "a high-impact news window began")
                if price is not None:
                    ref = (s["entry_zone"][0] + s["entry_zone"][1]) / 2
                    mv = (price - ref) * sgn
                    s["best"], s["worst"] = round(max(s["best"], mv), 3), round(min(s["worst"], mv), 3)
                if why:
                    s.update(status=why[0], reason=why[1], ended=now.isoformat(timespec="seconds"))
                    ended.append(s)
            if ended:
                self._save()
        return ended

    def recent(self, symbol: str | None = None, n: int = 30) -> list[dict]:
        with self.lock:
            xs = [s for s in self.items if symbol is None or s["symbol"] == symbol]
        return xs[-n:][::-1]
