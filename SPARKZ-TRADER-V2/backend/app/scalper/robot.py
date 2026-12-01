"""
The scalping robot (DEMO accounts only): short gold scalps of minutes (30 at most) with a rising lot size,
exactly as you described it. Tested first on real 2025 gold (reports/studies/scalp_ladder.json, technical report
section 26): it lost on every account size, so it trades only DEMO money; the server and the bridge both refuse a
real account, whatever MT5_LIVE / --live say.

One CYCLE:
  1. analysis, every 5 minutes while flat: the trend of the last CLOSED 4h and 1h candles (4h EMA20 above EMA50
     and the 1h close above its EMA50 = up; mirror = down; anything else = wait). Also waits while paused, while
     a high-impact news window is near, or when MT5 is not fit to trade;
  2. first trade: `lot` lots in the trend's direction, stop loss SCALP_SL dollars away, take profit SCALP_TP
     dollars away, both set in MT5 on the order;
  3. adds: each time price moves SCALP_STEP more dollars its way, a new trade of DOUBLE the previous one's lots
     (at most SCALP_MAX_ADDS); the stop loss of every trade of the cycle moves up to the previous entry;
  4. the cycle ends at the take profit or the stop loss (MT5 closes the trades itself), or after
     SCALP_MAX_MINUTES (the robot closes them).
  NEXT LOT: after a winning cycle the first lot doubles (up to SCALP_LOT_CAP); after a losing one, back to
  SCALP_LOT_START (0.01).

START / STOP (dashboard, phone, Telegram /scalp_start, /scalp_stop): STOP ends new cycles; a cycle already open
keeps its stop loss and take profit (or "Close now"). The robot starts STOPPED. Saved in data/scalper.json.
Orders go through the MT5 bridge (kinds SCALP_OPEN / SCALP_CLOSE, magic number 26112028, comment SPARKZ-S<cycle>).
"""

from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from app.config import DATA_DIR
from app.execution.mt5_executor import ORDERS, OrderBook
from app.market.watch import WATCH, WatchStore

ORDER_BASE = 3_000_000_000           # order ids of the scalper (robot ids are small, approvals use 2e9+)
FEATURE = "scalper"                  # a bridge that understands SCALP_OPEN / SCALP_CLOSE says so


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


@dataclass
class ScalpConfig:
    enabled: bool = True
    symbol: str = "XAUUSD"
    sl: float = 3.0
    tp: float = 6.0
    step: float = 2.0
    max_adds: int = 3
    add_double: bool = True
    win_double: bool = True
    lot_start: float = 0.01
    lot_cap: float = 1.28
    max_minutes: float = 30.0
    every_minutes: int = 5
    quote_max_age: float = 30.0

    @classmethod
    def from_env(cls, env=os.environ) -> "ScalpConfig":
        def num(key, default, lo, hi):
            try:
                return min(hi, max(lo, float(env.get(key, default))))
            except ValueError:
                return default

        def flag(key, default):
            return str(env.get(key, "on" if default else "off")).strip().lower() not in ("off", "0", "false", "no")
        return cls(enabled=flag("SCALPER", True), symbol=env.get("SCALP_SYMBOL", "XAUUSD").strip().upper() or "XAUUSD",
                   sl=num("SCALP_SL", 3.0, 0.5, 100), tp=num("SCALP_TP", 6.0, 0.5, 200),
                   step=num("SCALP_STEP", 2.0, 0.2, 100), max_adds=int(num("SCALP_MAX_ADDS", 3, 0, 6)),
                   add_double=flag("SCALP_ADD_DOUBLE", True), win_double=flag("SCALP_WIN_DOUBLE", True),
                   lot_start=round(num("SCALP_LOT_START", 0.01, 0.01, 1.0), 2),
                   lot_cap=round(num("SCALP_LOT_CAP", 1.28, 0.01, 5.0), 2),
                   max_minutes=num("SCALP_MAX_MINUTES", 30, 1, 240))


def ema(values: list[float], n: int) -> float | None:
    if len(values) < n:
        return None
    k, e = 2 / (n + 1), sum(values[:n]) / n
    for v in values[n:]:
        e = e + k * (v - e)
    return e


def trend_from(h1_closes: list[float], h4_closes: list[float]) -> int:
    """+1 / -1 / 0 from CLOSED candles: 4h EMA20 vs EMA50, and the last 1h close vs the 1h EMA50."""
    e20, e50, h50 = ema(h4_closes, 20), ema(h4_closes, 50), ema(h1_closes, 50)
    if None in (e20, e50, h50) or not h1_closes:
        return 0
    last = h1_closes[-1]
    if e20 > e50 and last > h50:
        return 1
    if e20 < e50 and last < h50:
        return -1
    return 0


class ScalpRobot:
    def __init__(self, cfg: ScalpConfig | None = None, book: OrderBook = ORDERS, watch: WatchStore = WATCH,
                 executor_fn=lambda: None, clock=time.time, path: Path | None = DATA_DIR / "scalper.json", notify=None):
        self.cfg = cfg or ScalpConfig.from_env()
        self.book, self.watch, self.executor_fn, self.clock = book, watch, executor_fn, clock
        self.path, self.notify = path, notify
        self.lock = threading.RLock()
        self.running = False
        self.paused = False                       # app.control.TradingPause
        self.news = None
        self.lot = self.cfg.lot_start
        self.cycle: dict | None = None
        self.history: list[dict] = []
        self.seq = 0
        self.order_seq = 0
        self.inflight: int | None = None          # one order at a time
        self.last_slot: int | None = None         # the 5-minute slot last analysed
        self.status = "stopped"
        self.activity: list[dict] = []
        self._stop, self._thread = False, None
        self._load()

    # ------------------------------------------------------------------ persistence / log
    def _load(self) -> None:
        if not self.path or not self.path.exists():
            return
        try:
            d = json.loads(self.path.read_text())
            self.running = bool(d.get("running", False))
            self.lot = float(d.get("lot", self.cfg.lot_start))
            self.cycle, self.history = d.get("cycle"), d.get("history", [])[-300:]
            self.seq, self.order_seq = int(d.get("seq", 0)), int(d.get("order_seq", 0))
            if self.cycle and self.cycle.get("state") == "OPENING":      # first order in flight at the restart
                self.cycle["state"] = "OPEN"
                self.cycle["note"] = "server restarted while the first trade was being placed: following MT5"
        except Exception:
            pass

    def _save(self) -> None:
        if not self.path:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"running": self.running, "lot": self.lot, "cycle": self.cycle, "seq": self.seq,
                                       "order_seq": self.order_seq, "history": self.history[-300:]}, default=str))
            tmp.replace(self.path)
        except Exception:
            pass

    def _say(self, text: str, tell: bool = False) -> None:
        self.status = text
        if not self.activity or self.activity[-1]["text"] != text:
            self.activity.append({"time": _iso(self.clock()), "text": text})
            self.activity = self.activity[-50:]
        if tell and self.notify is not None:
            try:
                self.notify.message(f"⚡ Scalper (demo): {text}")
            except Exception:
                pass

    # ------------------------------------------------------------------ controls
    def start(self) -> dict:
        with self.lock:
            self.running = True
            self._say("started: analysing " + self.cfg.symbol, tell=True)
            self._save()
            return self.snapshot()

    def stop(self) -> dict:
        with self.lock:
            self.running = False
            self._say("stopped: no new cycle" + (" (the open cycle keeps its stop loss and take profit)"
                                                 if self.cycle else ""), tell=True)
            self._save()
            return self.snapshot()

    def close_now(self) -> dict:
        with self.lock:
            if not self.cycle or self.cycle["state"] not in ("OPEN",):
                raise ValueError("no open scalping cycle")
            self._close("closed by you")
            return self.snapshot()

    # ------------------------------------------------------------------ checks
    def problem(self) -> str | None:
        ex = self.executor_fn()
        if ex is None:
            return "the server runs EXECUTION_MODE=SIMULATION: the scalper needs MT5_DEMO and the bridge with --trade"
        acc = self.book.account_report()
        if acc is None:
            return "no recent report from the MT5 bridge (window 2 running with --trade?)"
        if not acc.get("demo"):
            return "the scalper trades DEMO accounts only, and MT5 is on a REAL account"
        if FEATURE not in (acc.get("features") or []):
            return "the MT5 bridge is an older version without the scalper: update SPARKZ and restart"
        return ex.account_problem()

    def _quote(self) -> dict | None:
        q, age = self.watch.tick(self.cfg.symbol), self.watch.age(self.cfg.symbol)
        if not q or age is None or age > self.cfg.quote_max_age or not q.get("bid") or not q.get("ask"):
            return None
        return q

    def trend(self) -> int:
        h1 = self.watch.frame(self.cfg.symbol, "1h", closed_only=True)
        h4 = self.watch.frame(self.cfg.symbol, "4h", closed_only=True)
        return trend_from(list(h1["close"]) if len(h1) else [], list(h4["close"]) if len(h4) else [])

    # ------------------------------------------------------------------ orders
    def _order(self, kind: str, **o) -> int:
        self.order_seq += 1
        oid = ORDER_BASE + self.order_seq
        self.book.add({"id": oid, "owner": "scalper", "kind": kind, "symbol": self.watch.broker_symbol(self.cfg.symbol)
                       or self.cfg.symbol, "cycle": self.cycle["id"], "comment": f"SPARKZ-S{self.cycle['id']}",
                       "created_at": _iso(self.clock()), **o})
        self.inflight = oid
        return oid

    def _open_cycle(self, d: int, q: dict) -> None:
        self.seq += 1
        side = "BUY" if d == 1 else "SELL"
        price = q["ask"] if d == 1 else q["bid"]
        lot = round(self.lot, 2)
        self.cycle = {"id": self.seq, "side": side, "d": d, "state": "OPENING", "opened_at": _iso(self.clock()),
                      "t0": self.clock(), "first": price, "stop": round(price - d * self.cfg.sl, 3),
                      "tp": round(price + d * self.cfg.tp, 3), "legs": [], "adds": 0, "start_lot": lot,
                      "prev": price, "profit": None}
        self._order("SCALP_OPEN", side=side, volume=lot, sl=self.cycle["stop"], tp=self.cycle["tp"], leg=0)
        self._say(f"{side} signal on {self.cfg.symbol}: opening {lot:g} lot (SL {self.cycle['stop']}, TP {self.cycle['tp']})",
                  tell=True)

    def _add(self, lvl: float) -> None:
        c = self.cycle
        last = c["legs"][-1]["volume"] if c["legs"] else c["start_lot"]
        vol = round(min(last * (2 if self.cfg.add_double else 1), self.cfg.lot_cap * 4), 2)
        new_sl = round(c["prev"], 3)
        c["adds"] += 1
        self._order("SCALP_OPEN", side=c["side"], volume=vol, sl=new_sl, tp=c["tp"], leg=c["adds"], move_sl=new_sl)
        c["pending_sl"], c["pending_level"] = new_sl, lvl
        self._say(f"price moved {self.cfg.step * c['adds']:g} $ in favour: adding {vol:g} lot, stop loss to {new_sl}")

    def _close(self, why: str) -> None:
        self.cycle["state"] = "CLOSING"
        self.cycle["close_reason"] = why
        self._order("SCALP_CLOSE")
        self._say(f"closing cycle #{self.cycle['id']}: {why}")

    def _finish(self, profit: float | None, why: str) -> None:
        c = self.cycle
        c.update(state="CLOSED", closed_at=_iso(self.clock()), profit=None if profit is None else round(profit, 2),
                 close_reason=c.get("close_reason") or why, minutes=round((self.clock() - c["t0"]) / 60, 1))
        win = profit is not None and profit > 0
        if win and self.cfg.win_double:
            self.lot = round(min(self.lot * 2, self.cfg.lot_cap), 2)
        elif not win:
            self.lot = self.cfg.lot_start
        self.history.append(c)
        self.history = self.history[-300:]
        self.cycle = None
        self._say(f"cycle #{c['id']} {c['side']} closed ({c['close_reason']}): "
                  f"{'+' if win else ''}{c['profit'] if c['profit'] is not None else '?'}; next lot {self.lot:g}", tell=True)

    # ------------------------------------------------------------------ loop
    def tick(self) -> None:
        with self.lock:
            changed = self._results()
            changed |= self._follow()
            if self.cycle is None:
                changed |= self._maybe_open()
            elif self.cycle["state"] == "OPEN" and self.inflight is None:
                q = self._quote()
                c = self.cycle
                if self.clock() - c["t0"] >= self.cfg.max_minutes * 60:
                    self._close(f"time limit ({self.cfg.max_minutes:g} min)")
                    changed = True
                elif q is not None and c["adds"] < self.cfg.max_adds and c["legs"]:
                    price = q["bid"] if c["d"] == 1 else q["ask"]
                    lvl = c["first"] + c["d"] * self.cfg.step * (c["adds"] + 1)
                    if (price - lvl) * c["d"] >= 0 and (c["tp"] - lvl) * c["d"] > 0:
                        self._add(lvl)
                        changed = True
            if changed:
                self._save()

    def _maybe_open(self) -> bool:
        if not self.running:
            self._say("stopped")
            return False
        if self.paused:
            self._say("paused (Telegram /resume or RESUME on the dashboard)")
            return False
        slot = int(self.clock() // (self.cfg.every_minutes * 60))
        if slot == self.last_slot:
            return False
        why = self.problem()
        if why:
            self._say(f"waiting: {why}")
            return False
        if self.news is not None:
            n = self.news.check(self.cfg.symbol)
            if n:
                self._say(f"waiting: {n}")
                return False
        q = self._quote()
        if q is None:
            self._say(f"waiting: no fresh {self.cfg.symbol} price from MT5")
            return False
        self.last_slot = slot
        d = self.trend()
        if d == 0:
            self._say(f"analysing {self.cfg.symbol}: no clear 1h/4h trend, waiting for a setup")
            return False
        self._open_cycle(d, q)
        return True

    def _results(self) -> bool:
        changed = False
        for r in self.book.take_results("scalper"):
            if r["id"] == self.inflight:
                self.inflight = None
            c, o = self.cycle, r["order"]
            if c is None or o.get("cycle") != c["id"]:
                continue
            changed = True
            ok = r.get("status") == "FILLED"
            if o["kind"] == "SCALP_OPEN" and o.get("leg") == 0:
                if ok:
                    c.update(state="OPEN", first=r.get("price") or c["first"], prev=r.get("price") or c["first"])
                    c["legs"].append({"volume": r.get("volume"), "price": r.get("price"),
                                      "tickets": r.get("tickets"), "risk_at_stop": r.get("risk_at_stop")})
                    self._say(f"order executed: {c['side']} {r.get('volume')} lot at {r.get('price')}", tell=True)
                else:
                    msg = r.get("message") or "refused"
                    if "money" in msg.lower() or "margin" in msg.lower():
                        self.lot = self.cfg.lot_start
                    c.update(state="FAILED", note=msg)
                    self.history.append(c)
                    self.cycle = None
                    self._say(f"MT5 refused the trade: {msg}", tell=True)
            elif o["kind"] == "SCALP_OPEN":
                if ok:
                    c["legs"].append({"volume": r.get("volume"), "price": r.get("price"), "tickets": r.get("tickets"),
                                      "risk_at_stop": r.get("risk_at_stop")})
                    c["stop"] = c.pop("pending_sl", c["stop"])
                    c["prev"] = r.get("price") or c.pop("pending_level", c["prev"])
                    self._say(f"add executed: {r.get('volume')} lot at {r.get('price')}; stop loss now {c['stop']}")
                else:
                    c.pop("pending_sl", None)
                    c["adds"] = self.cfg.max_adds          # no more adds this cycle
                    self._say(f"add refused by MT5: {r.get('message')}")
            elif o["kind"] == "SCALP_CLOSE" and not ok:
                c["state"] = "OPEN"
                self._say(f"close refused by MT5: {r.get('message')}")
        for o in self.book.expire("scalper"):
            if o["id"] == self.inflight:
                self.inflight = None
            c = self.cycle
            if c is not None and o.get("cycle") == c["id"]:
                changed = True
                if c["state"] == "OPENING":
                    c.update(state="FAILED", note="the MT5 bridge did not collect the order")
                    self.history.append(c)
                    self.cycle = None
                elif c["state"] == "CLOSING":
                    c["state"] = "OPEN"
                self._say("the MT5 bridge did not collect the order in time (is window 2 running with --trade?)")
        return changed

    def _follow(self) -> bool:
        """Cycle positions in MT5; when none is left, the cycle is over (SL/TP/time) and its profit is booked."""
        c = self.cycle
        acc = self.book.account_report()
        if c is None or acc is None or c["state"] not in ("OPEN", "CLOSING") or self.inflight is not None:
            return False
        if c.get("last_seq") == self.book.account_seq:
            return False
        c["last_seq"] = self.book.account_seq
        tag = f"SPARKZ-S{c['id']}"
        pos = [p for p in acc.get("scalp_positions") or [] if str(p.get("comment", "")).startswith(tag)]
        if pos:
            c.update(missing=0, seen=True, floating=round(sum(p.get("profit", 0.0) for p in pos), 2),
                     current=pos[0].get("price_current"))
            return False
        c["missing"] = c.get("missing", 0) + 1
        if c["missing"] < 2:
            return False
        tickets = {t for leg in c["legs"] for t in (leg.get("tickets") or [])}
        closed = {int(k): v for k, v in (acc.get("scalp_closed") or {}).items()}
        if tickets and not tickets <= set(closed) and c["missing"] < 6:
            return False                                  # wait a few reports for MT5's deal history
        profit = sum(closed[t] for t in tickets if t in closed) if tickets & set(closed) else c.get("floating")
        why = c.get("close_reason")
        if not why and profit is not None:
            why = "take profit" if profit > 0 else "stop loss"
        self._finish(profit, why or "closed")
        return True

    # ------------------------------------------------------------------ views
    def snapshot(self) -> dict:
        with self.lock:
            done = [c for c in self.history if c.get("state") == "CLOSED" and c.get("profit") is not None]
            return {"demo_only": True, "enabled": self.cfg.enabled, "running": self.running, "paused": self.paused,
                    "status": self.status, "next_lot": self.lot, "config": self.cfg.__dict__,
                    "problem": self.problem(), "cycle": self.cycle, "history": list(reversed(self.history[-100:])),
                    "activity": list(reversed(self.activity[-30:])),
                    "summary": {"cycles": len(done), "won": sum(c["profit"] > 0 for c in done),
                                "net_profit": round(sum(c["profit"] for c in done), 2),
                                "best": max((c["profit"] for c in done), default=None),
                                "worst": min((c["profit"] for c in done), default=None)}}

    def start_loop(self, every: float = 2.0) -> None:
        if self._thread is not None or not self.cfg.enabled:
            return
        self._stop = False

        def loop():
            while not self._stop:
                try:
                    self.tick()
                except Exception as e:
                    self._say(f"error: {type(e).__name__}: {e}"[:200])
                time.sleep(every)
        self._thread = threading.Thread(target=loop, daemon=True, name="scalper")
        self._thread.start()

    def stop_loop(self) -> None:
        self._stop = True
        self._thread = None
