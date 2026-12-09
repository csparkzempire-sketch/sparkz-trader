"""
Account guard: the MT5 account as a whole (every SPARKZ robot together), measured on MT5 EQUITY and saved to
data/account_guard.json so a restart does not reset it.

  Daily loss   ACCOUNT_DAILY_LOSS_PERCENT (default: LIVE_DAILY_LOSS_PERCENT, else 3): when equity is this far below
               its first value of the UTC day, no robot opens a new trade until 00:00 UTC.
  Drawdown     ACCOUNT_MAX_DRAWDOWN_PERCENT (default 10): when equity is this far below its highest value, no robot
               opens a new trade until a person resets it (phone app / dashboard), after checking what happened.
0 turns either rule off. Open trades are never closed or changed by the guard: they keep their stop loss and take
profit in MT5 (the emergency stop is the tool to close them). Telegram is told once when a limit is reached.

Deposits and withdrawals move equity too: after one, press "reset the high point" so a withdrawal is not taken for
a loss (and a deposit does not raise the bar).
"""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path


def _pct(env, key: str, default: float) -> float:
    raw = str(env.get(key, "")).strip().lower()
    if raw in ("off", "none", "false"):
        return 0.0
    if raw == "":
        return default
    try:
        return max(0.0, min(100.0, float(raw)))
    except ValueError:
        return default


class AccountGuard:
    def __init__(self, path: Path | None, daily_loss_pct: float = 3.0, max_drawdown_pct: float = 10.0,
                 clock=time.time):
        self.path, self.clock = path, clock
        self.daily_loss_pct, self.max_drawdown_pct = daily_loss_pct, max_drawdown_pct
        self.lock = threading.Lock()
        self.state: dict = {"day": None, "day_start": None, "peak": None, "peak_at": None, "dd_halted_at": None,
                            "daily_told": None, "last_equity": None, "reset_log": []}
        self._load()

    @classmethod
    def from_env(cls, path: Path | None, env=os.environ, clock=time.time) -> "AccountGuard":
        daily = _pct(env, "ACCOUNT_DAILY_LOSS_PERCENT", _pct(env, "LIVE_DAILY_LOSS_PERCENT", 3.0))
        return cls(path, daily, _pct(env, "ACCOUNT_MAX_DRAWDOWN_PERCENT", 10.0), clock)

    # ------------------------------------------------------------------ storage
    def _load(self) -> None:
        try:
            if self.path and self.path.exists():
                self.state.update({k: v for k, v in json.loads(self.path.read_text()).items() if k in self.state})
        except Exception:
            pass                                       # unreadable file: start fresh (the next report sets it)

    def _save(self) -> None:
        if not self.path:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.state, indent=1))
            tmp.replace(self.path)
        except OSError:
            pass

    def _today(self) -> str:
        return datetime.fromtimestamp(self.clock(), timezone.utc).date().isoformat()

    # ------------------------------------------------------------------ measuring
    def observe(self, equity: float | None) -> list[str]:
        """A new MT5 equity reading. Returns the alerts to send (each limit is told once)."""
        if not equity or equity <= 0:
            return []
        out, changed = [], False
        with self.lock:
            s = self.state
            today = self._today()
            if s["day"] != today or s["day_start"] is None:
                s["day"], s["day_start"], changed = today, float(equity), True
            if s["peak"] is None or equity > s["peak"]:
                s["peak"], s["peak_at"], changed = float(equity), today, True
            s["last_equity"] = float(equity)
            if self.max_drawdown_pct and not s["dd_halted_at"] and self.drawdown_pct() >= self.max_drawdown_pct:
                s["dd_halted_at"] = datetime.fromtimestamp(self.clock(), timezone.utc).isoformat(timespec="seconds")
                changed = True
                out.append(f"🛑 SPARKZ account guard: MT5 equity {equity:,.2f} is {self.drawdown_pct():.1f}% below its "
                           f"high point {s['peak']:,.2f} (limit {self.max_drawdown_pct:g}%). No robot opens a new trade "
                           "until you reset it in the app (Bot screen). Open trades keep their stop loss.")
            if self.daily_loss_pct and s["daily_told"] != today and self.daily_loss_now() >= self.daily_loss_pct:
                s["daily_told"], changed = today, True
                out.append(f"⛔ SPARKZ account guard: MT5 equity is {self.daily_loss_now():.1f}% below today's start "
                           f"({s['day_start']:,.2f}); limit {self.daily_loss_pct:g}%. No new trades until 00:00 UTC.")
            if changed:
                self._save()
        return out

    def daily_loss_now(self) -> float:
        s = self.state
        if not s["day_start"] or s["last_equity"] is None or s["day"] != self._today():
            return 0.0
        return max(0.0, (s["day_start"] - s["last_equity"]) / s["day_start"] * 100)

    def drawdown_pct(self) -> float:
        s = self.state
        if not s["peak"] or s["last_equity"] is None:
            return 0.0
        return max(0.0, (s["peak"] - s["last_equity"]) / s["peak"] * 100)

    def day_start(self, equity: float | None = None) -> float | None:
        """Today's first equity (saved), for the executor's daily loss stop."""
        if equity:
            self.observe(equity)
        return self.state["day_start"] if self.state["day"] == self._today() else None

    # ------------------------------------------------------------------ the check before a new trade
    def problem(self) -> str | None:
        s = self.state
        if self.max_drawdown_pct and s["dd_halted_at"]:
            return (f"account guard: MT5 equity fell {self.max_drawdown_pct:g}% or more below its high point "
                    f"({s['peak']:,.2f}) on {s['dd_halted_at'][:16]} UTC; no new trades until it is reset in the app "
                    "(Bot screen) after you have checked what happened")
        if self.daily_loss_pct and self.daily_loss_now() >= self.daily_loss_pct:
            return (f"account guard: MT5 equity is {self.daily_loss_now():.1f}% below today's start "
                    f"({s['day_start']:,.2f}), limit {self.daily_loss_pct:g}%; no new trades until 00:00 UTC")
        return None

    def reset_peak(self, by: str = "the app") -> dict:
        """A person restarts the drawdown measure from the current equity (after checking, or after a deposit or
        withdrawal)."""
        with self.lock:
            s = self.state
            s["reset_log"] = (s.get("reset_log") or [])[-19:] + [{
                "at": datetime.fromtimestamp(self.clock(), timezone.utc).isoformat(timespec="seconds"), "by": by,
                "old_peak": s["peak"], "equity": s["last_equity"], "was_halted": bool(s["dd_halted_at"])}]
            s["peak"] = s["last_equity"]
            s["peak_at"], s["dd_halted_at"] = self._today(), None
            self._save()
        return self.snapshot()

    def snapshot(self) -> dict:
        s = self.state
        return {"daily_loss_limit_pct": self.daily_loss_pct, "max_drawdown_pct": self.max_drawdown_pct,
                "day": s["day"], "day_start_equity": s["day_start"], "equity": s["last_equity"],
                "daily_loss_pct": round(self.daily_loss_now(), 2), "peak_equity": s["peak"], "peak_since": s["peak_at"],
                "drawdown_pct": round(self.drawdown_pct(), 2), "drawdown_halted_at": s["dd_halted_at"],
                "problem": self.problem(), "resets": (s.get("reset_log") or [])[-5:]}
