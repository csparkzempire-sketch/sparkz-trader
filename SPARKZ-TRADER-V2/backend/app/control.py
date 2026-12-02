"""
One pause switch for all of SPARKZ: Telegram /pause (or its button), the dashboard's PAUSE ALL TRADING, or
POST /api/control/pause.

Paused: the gold robot makes no new trade (its emergency stop: pending orders cancelled, open trades kept) and the
multi-market robot neither proposes nor places trades, and the
scalper (demo) opens no new cycle. Open trades keep their stop loss and take profit in MT5;
closing is never blocked. The pause is saved (data/paused.json), so SPARKZ stays paused after a restart until you
resume it.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path

from app.config import DATA_DIR

PREFIX = "paused"


class TradingPause:
    def __init__(self, robot_fn, approvals_fn, lock_fn=None, path: Path | None = DATA_DIR / "paused.json",
                 scalper_fn=lambda: None):
        self.robot_fn, self.approvals_fn, self.scalper_fn = robot_fn, approvals_fn, scalper_fn
        self.lock_fn = lock_fn or (lambda: threading.RLock())
        self.path = path
        self.state = {"paused": False, "since": None, "by": None, "kind": None}
        if path and path.exists():
            try:
                self.state.update(json.loads(path.read_text()))
            except Exception:
                pass

    @property
    def paused(self) -> bool:
        return bool(self.state.get("paused"))

    def _save(self) -> None:
        if self.path:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(json.dumps(self.state))
            except Exception:
                pass

    def _apply(self) -> None:
        r, m = self.robot_fn(), self.approvals_fn()
        if m is not None:
            m.paused = self.paused
        sc = self.scalper_fn()
        if sc is not None:
            sc.paused = self.paused
        if r is None:
            return
        with self.lock_fn():
            if self.paused and not r.emergency:
                r.emergency_stop(f"{PREFIX} from {self.state.get('by') or 'the dashboard'}")
            elif not self.paused and r.stopped:
                r.resume()

    def apply_saved(self) -> None:
        """At start: a pause saved before the restart is applied again."""
        if self.paused:
            self._apply()

    def pause(self, by: str = "the dashboard", kind: str = "pause") -> dict:
        """kind: pause (temporary), stop (no new trading until START) or emergency (EMERGENCY STOP)."""
        self.state.update(paused=True, since=datetime.now(timezone.utc).isoformat(), by=by, kind=kind)
        self._save()
        self._apply()
        return self.status()

    def resume(self, by: str = "the dashboard") -> dict:
        self.state.update(paused=False, since=datetime.now(timezone.utc).isoformat(), by=by, kind=None)
        self._save()
        self._apply()
        return self.status()

    def status(self) -> dict:
        r = self.robot_fn()
        return {**self.state, "robot_status": None if r is None else r.status,
                "robot_stopped": None if r is None else bool(r.stopped)}
