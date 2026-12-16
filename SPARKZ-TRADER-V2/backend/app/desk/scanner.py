"""
ANALYSIS DESK - the scanner. Every DESK_EVERY seconds (120) it analyses every market the MT5 bridge watches (plus the
gold robot's market) and keeps the latest analysis of each. A NEW active setup is sent once to Telegram. Read-only:
nothing here places an order. DESK=off turns it off.
"""

from __future__ import annotations

import os
import threading
import time
from datetime import datetime, timezone


class Desk:
    def __init__(self, env=os.environ):
        self.enabled = (env.get("DESK") or "on").strip().lower() not in ("off", "0", "false")
        try:
            self.every = max(60.0, float(env.get("DESK_EVERY", 120)))
        except ValueError:
            self.every = 120.0
        self.results: dict[str, dict] = {}
        self.errors: dict[str, str] = {}
        self.told: set = set()
        self.lock = threading.Lock()
        self.notify = None
        self.thread = None
        self._stop = False
        self.last_sweep = None

    def markets(self) -> list[str]:
        from app.api.state import STATE
        from app.market.watch import WATCH
        out = [w["symbol"] for w in WATCH.symbols()]
        r = STATE.runner
        if r is not None and r.s.market.symbol.upper() not in out:
            out.insert(0, r.s.market.symbol.upper())
        return out

    def analyse_one(self, sym: str) -> dict:
        from app.api.candles import _risk_settings
        from app.api.state import STATE
        from app.desk.analyse import analyse
        from app.execution.mt5_executor import ORDERS
        from app.hybrid.selector import account_mode
        from app.market.instruments import INSTRUMENTS
        from app.sumi import snapshot as S
        snap = S.live(sym)
        rp, mrp = _risk_settings()
        inst = INSTRUMENTS.get(sym[:6])
        res = analyse(snap, selector=STATE.selector, account_mode=account_mode(ORDERS), risk_percent=rp,
                      max_risk_percent=mrp, slippage=inst.slippage if inst else 0.0)
        res["analysed_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self.lock:
            self.results[sym] = res
            self.errors.pop(sym, None)
        self._announce(res)
        return res

    def sweep(self) -> None:
        for sym in self.markets():
            try:
                self.analyse_one(sym)
            except Exception as e:                       # one market never stops the others
                with self.lock:
                    self.errors[sym] = f"{type(e).__name__}: {e}"[:200]
        self.last_sweep = datetime.now(timezone.utc).isoformat(timespec="seconds")

    def _announce(self, r: dict) -> None:
        for s in r.get("setups") or []:
            if s.get("status") != "ACTIVE":
                continue
            key = f"{r['symbol']}|{s['key']}|{s.get('side')}|{s.get('stop')}"
            if key in self.told:
                continue
            self.told.add(key)
            lots = (s.get("sizing") or {}).get("lots")
            text = (f"📈 SPARKZ analysis desk: {s['side']} {r['symbol']} - {s['strategy']} ({s['grade']})\n"
                    f"entry {s.get('entry')}  stop {s.get('stop')}  TP1 {s.get('tp1')}  TP2 {s.get('tp2')}  R:R {s.get('rr')}"
                    + (f"\nsize {lots} lot" if lots else "") + f"\nvalid until {s.get('expires')}\nYou place it in MT5.")
            if self.notify is not None:
                try:
                    self.notify(text)
                except Exception:
                    pass

    def start(self) -> None:
        if not self.enabled or self.thread is not None:
            return

        def loop():
            time.sleep(20)                               # let the bridge deliver candles first
            while not self._stop:
                self.sweep()
                for _ in range(int(self.every)):
                    if self._stop:
                        return
                    time.sleep(1)
        self.thread = threading.Thread(target=loop, daemon=True, name="analysis-desk")
        self.thread.start()

    def stop(self) -> None:
        self._stop = True


DESK = Desk()
