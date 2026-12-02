"""
Real money ON / OFF from the phone app, only when the PC has armed it.

ARMED ON THE PC: .env LIVE_SWITCH=armed (SETUP_SPARKZ.bat asks), and at every start the MT5 bridge (window 2) asks you
to type a confirmation before it accepts a real account. Without both, the phone can never turn real money on.

ON (POST /api/live/on): your dashboard password again (with the login lockout) AND the word LIVE typed, the server
running MT5_DEMO / MT5_LIVE with the bridge, and the bridge confirmed for real money. Then the gold robot and the
multi-market robot may trade the REAL account MT5 is logged into (the scalper never: demo only). Telegram is told.
OFF (POST /api/live/off, Telegram /live_off): one tap, always allowed: real accounts are refused again at once.

After a restart real money is OFF until you switch it on again (unless .env says EXECUTION_MODE=MT5_LIVE, the PC's own
choice). Logged in the event log and data/live_switch.json.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path


class LiveError(Exception):
    pass


class LiveSwitch:
    def __init__(self, state, env=os.environ, path: Path | None = None):
        from app.config import DATA_DIR
        self.state, self.env = state, env
        self.path = path or DATA_DIR / "live_switch.json"
        self.log: list[dict] = self._read()

    @property
    def armed(self) -> bool:
        return self.env.get("LIVE_SWITCH", "").strip().lower() == "armed"

    def _read(self) -> list[dict]:
        try:
            return json.loads(self.path.read_text()).get("log", [])[-50:] if self.path.exists() else []
        except Exception:
            return []

    def _record(self, on: bool, by: str) -> None:
        self.log.append({"time": datetime.now(timezone.utc).isoformat(), "live": on, "by": by})
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps({"log": self.log[-50:]}))
        except OSError:
            pass
        S = self.state
        text = ("🔴 SPARKZ: REAL MONEY trading switched ON" if on else "🟢 SPARKZ: real money OFF: demo accounts only") + \
            f" ({by})."
        if S.runner is not None:
            try:
                S.runner.robot.log.add(datetime.now(timezone.utc), "LIVE_SWITCH", text)
            except Exception:
                pass
        if S.approval_bot is not None:
            try:
                S.approval_bot.message(text)
            except Exception:
                pass

    def _executor(self):
        r = self.state.runner
        if r is None or not getattr(r.robot, "live", False):
            return None
        return r.robot.executor

    def status(self) -> dict:
        ex = self._executor()
        acc = ex.book.account_report() if ex is not None else None
        live = ex is not None and ex.mode == "MT5_LIVE"
        why = None
        if ex is None:
            why = "the server runs EXECUTION_MODE=SIMULATION: no orders reach MT5"
        elif not self.armed:
            why = "not armed on the PC (SETUP_SPARKZ.bat: allow switching to real money)"
        elif not (acc or {}).get("real_allowed"):
            why = "the MT5 bridge (window 2) has not confirmed real money at its start"
        return {"armed": self.armed, "live": live, "available": why is None or live, "why_not": why,
                "account_type": None if acc is None else ("DEMO" if acc.get("demo") else "REAL"),
                "bridge_confirmed": bool((acc or {}).get("real_allowed")), "log": list(reversed(self.log[-10:]))}

    def turn_on(self, password: str, confirm: str, ip: str) -> dict:
        from app.auth import get_auth
        if (confirm or "").strip() != "LIVE":
            raise LiveError("type LIVE (capital letters) to confirm real money")
        a = get_auth()
        if not a.enabled:
            raise LiveError("set a dashboard password first (SETUP_SPARKZ.bat): real money needs it")
        ok, why = a.check_password(password or "", ip)
        if not ok:
            raise LiveError(why or "wrong password")
        st = self.status()
        if st["live"]:
            return st
        if st["why_not"]:
            raise LiveError(f"real money cannot be switched on: {st['why_not']}")
        self._set("MT5_LIVE")
        self._record(True, f"the phone app, {ip}")
        return self.status()

    def turn_off(self, by: str = "the phone app") -> dict:
        if self._executor() is not None and self._executor().mode == "MT5_LIVE":
            self._set("MT5_DEMO")
            self._record(False, by)
        return self.status()

    def _set(self, mode: str) -> None:
        ex = self._executor()
        r = self.state.runner
        with r.lock:
            ex.mode = mode
            ex.book.mode = mode
            r.s.execution.mode = mode
