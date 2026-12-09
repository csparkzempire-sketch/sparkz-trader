"""
Two account-wide rules every SPARKZ robot obeys before a new trade (the gold robot, the multi-market robot and the
demo scalper). Closing a trade is never blocked.

  Direction    TRADE_DIRECTION = auto (default) | buy_only | sell_only. In buy_only no robot opens a SELL, in
               sell_only no BUY; auto lets each robot follow its own analysis. Changing it never closes or reverses
               an open trade.
  Margin       MARGIN_MIN_LEVEL (default 1000 %): no new trade if the margin level (equity / used margin) would be
               below it after the trade (or already is, when the trade's margin cannot be worked out).
               MARGIN_ALERT_LEVEL (default 300 %): when the account falls below it while SPARKZ trades are open,
               Telegram is told and the NEWEST SPARKZ position is closed, one per minute at most, until the level
               is back above it. Brokers start force-closing trades far lower (Exness: margin call 60 %, stop out
               0 %); this keeps the account well away from that. 0 turns either rule off.
"""

from __future__ import annotations

import os
import time

DIRECTIONS = ("auto", "buy_only", "sell_only")


def _num(env, key: str, default: float) -> float:
    raw = str(env.get(key, default)).strip().lower()
    if raw in ("off", "none", "false", ""):
        return 0.0
    try:
        return max(0.0, float(raw))
    except ValueError:
        return float(default)


class TradeGuard:
    def __init__(self, book, direction: str = "auto", min_level: float = 1000.0, alert_level: float = 300.0,
                 clock=time.time):
        self.book, self.clock = book, clock
        self.direction = direction if direction in DIRECTIONS else "auto"
        self.min_level, self.alert_level = min_level, alert_level
        self.notify = None                  # (text) -> None: Telegram
        self.close_newest = None            # () -> str | None: closes the newest SPARKZ position, says which
        self.log = None                     # (kind, text) -> None: the event log
        self._last_action = 0.0
        self.last_alert: dict | None = None
        self.account = None                 # app.risk.account_guard.AccountGuard: daily loss + drawdown on MT5 equity

    @classmethod
    def from_env(cls, book, env=os.environ) -> "TradeGuard":
        d = str(env.get("TRADE_DIRECTION", "auto")).strip().lower().replace("-", "_")
        return cls(book, d, _num(env, "MARGIN_MIN_LEVEL", 1000), _num(env, "MARGIN_ALERT_LEVEL", 300))

    # ------------------------------------------------------------------ account
    def _equity_margin(self) -> tuple[float | None, float | None]:
        acc = (self.book.account_report() if self.book is not None else None) or {}
        eq, used = acc.get("equity"), acc.get("margin")
        return (float(eq) if eq else None), (float(used) if used is not None else None)

    def margin_level(self) -> float | None:
        eq, used = self._equity_margin()
        if eq is None or not used:
            return None                     # nothing open: no level
        return eq / used * 100

    # ------------------------------------------------------------------ the check before a new trade
    def direction_problem(self, side: str | None, symbol: str = "") -> str | None:
        side = (side or "").upper()
        if self.direction == "buy_only" and side == "SELL":
            return f"BUY-only mode: SPARKZ opens no SELL trades (switch to AUTO or SELL-only to allow {symbol} SELL)"
        if self.direction == "sell_only" and side == "BUY":
            return f"SELL-only mode: SPARKZ opens no BUY trades (switch to AUTO or BUY-only to allow {symbol} BUY)"
        return None

    def check(self, side: str | None, symbol: str = "", extra_margin: float | None = None) -> str | None:
        why = self.direction_problem(side, symbol)
        if why:
            return why
        if self.account is not None:
            eq, _ = self.account_equity()
            self.account.observe(eq)
            why = self.account.problem()
            if why:
                return why
        if not self.min_level:
            return None
        eq, used = self._equity_margin()
        if eq is None or used is None:
            return None                     # no MT5 report: the other checks decide
        after = used + (extra_margin or 0.0)
        if after <= 0:
            return None
        level = eq / after * 100
        if level < self.min_level:
            what = "after this trade" if extra_margin else "now"
            return (f"margin guard: the margin level would be {level:,.0f}% {what} (minimum {self.min_level:g}%, "
                    f"MARGIN_MIN_LEVEL). Close a trade or trade smaller")
        return None

    # ------------------------------------------------------------------ watching open trades
    def account_equity(self) -> tuple[float | None, float | None]:
        acc = (self.book.account_report() if self.book is not None else None) or {}
        eq = acc.get("equity")
        return (float(eq) if eq else None), acc.get("balance")

    def watch_account(self) -> list[str]:
        """Every few seconds: feed the account guard and send its alerts (each once)."""
        if self.account is None:
            return []
        eq, _ = self.account_equity()
        msgs = self.account.observe(eq)
        for m in msgs:
            if self.notify is not None:
                try:
                    self.notify(m)
                except Exception:
                    pass
            if self.log is not None:
                try:
                    self.log("ACCOUNT_GUARD", m)
                except Exception:
                    pass
        return msgs

    def watch(self) -> dict | None:
        """Called every few seconds: below MARGIN_ALERT_LEVEL, warn and close the newest SPARKZ position."""
        if not self.alert_level:
            return None
        level = self.margin_level()
        if level is None or level >= self.alert_level:
            return None
        now = self.clock()
        if now - self._last_action < 60:
            return self.last_alert
        self._last_action = now
        closed = None
        if self.close_newest is not None:
            try:
                closed = self.close_newest()
            except Exception as e:                     # never let the guard stop the server
                closed = f"could not close: {type(e).__name__}"
        text = (f"⚠️ SPARKZ margin guard: margin level {level:,.0f}% is below {self.alert_level:g}% "
                f"(MARGIN_ALERT_LEVEL). " + (f"Closing the newest SPARKZ position: {closed}." if closed
                                             else "No SPARKZ position to close: check MT5 now."))
        self.last_alert = {"time": now, "level": round(level, 1), "closed": closed, "text": text}
        if self.notify is not None:
            try:
                self.notify(text)
            except Exception:
                pass
        if self.log is not None:
            try:
                self.log("MARGIN_GUARD", text)
            except Exception:
                pass
        return self.last_alert

    # ------------------------------------------------------------------ background loop
    def start(self, every: float = 5.0, extra=None) -> None:
        """Watch the margin level every `every` seconds; `extra` () -> None runs in the same loop."""
        import threading
        if getattr(self, "_thread", None) is not None:
            return
        self._stop = False

        def loop():
            while not self._stop:
                for f in (self.watch_account, self.watch, extra):
                    if f is not None:
                        try:
                            f()
                        except Exception:
                            pass
                time.sleep(every)
        self._thread = threading.Thread(target=loop, daemon=True, name="trade-guard")
        self._thread.start()

    def stop(self) -> None:
        self._stop = True
        self._thread = None

    def snapshot(self) -> dict:
        lv = self.margin_level()
        return {"direction": self.direction, "margin_level": None if lv is None else round(lv, 1),
                "min_level": self.min_level, "alert_level": self.alert_level, "last_alert": self.last_alert,
                "account": self.account.snapshot() if self.account is not None else None}
