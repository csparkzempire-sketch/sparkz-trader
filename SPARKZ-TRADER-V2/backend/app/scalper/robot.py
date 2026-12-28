"""
The scalping robot (DEMO accounts only): short gold scalps of minutes (30 at most) with a rising lot size,
exactly as you described it. Tested first on real 2025 gold (reports/studies/scalp_ladder.json, technical report
section 26): it lost on every account size, so it trades only DEMO money; the server and the bridge both refuse a
real account, whatever MT5_LIVE / --live say.

One CYCLE:
  1. analysis at every closed 5-minute candle while flat (app/scalper/signals.py): FOLLOW THE TREND (1h EMAs and
     the 15m market structure must agree: up = buys only, down = sells only), WAIT in consolidation (15m ADX
     below SCALP_ADX_MIN), and enter only after a PULLBACK to support (resistance) confirmed by a 5m candle.
     Also waits while paused, near high-impact news, when MT5 is not fit to trade, and SCALP_COOLDOWN_MINUTES
     after a losing cycle;
  2. first trade: `lot` lots, stop loss beyond the pullback (SCALP_MIN_SL..SCALP_MAX_SL dollars), take profit at
     SCALP_RR x that distance, both set in MT5 on the order;
  3. adds: each time price moves SCALP_STEP more dollars its way, a new trade of DOUBLE the previous one's lots
     (at most SCALP_MAX_ADDS); the stop loss of every trade of the cycle moves up to the previous entry;
  4. the cycle ends at the take profit or the stop loss (MT5 closes the trades itself), when the 15m structure
     turns against it ("trend changed"), or after SCALP_MAX_MINUTES (the robot closes them).
  NEXT LOT: after a winning cycle the first lot doubles (up to SCALP_LOT_CAP); after a losing one, back to
  SCALP_LOT_START (0.01).

PRESS MODE (SCALP_MODE=press, the default; the user's strategy, report section 26.5):
  the same analysis starts a RUN in the trend's direction at SCALP_LOT_START (0.01) with a small take profit
  (SCALP_PRESS_TP dollars, "$1 or $2") and a stop loss (SCALP_PRESS_SL dollars), both set in MT5. When MT5 closes it
  in profit, the next trade opens at once at DOUBLE the lots (0.02, 0.04 ..., up to SCALP_LOT_CAP) if the market
  still agrees: the 1h + 15m trend unchanged and not consolidating, no change of character (CHoCH) on the 1-minute
  structure, and the last SCALP_SECONDS_WINDOW seconds of prices not moving against it. Any of these turning, a
  stop loss, or SCALP_MAX_MINUTES (30) ends the run (an open trade is closed); the next run starts at 0.01 again.
  "Close first": each trade is closed (its take profit in MT5) BEFORE the next, bigger one is opened, after the
  trend has been checked again; two trades of a run are never open together.
MANY MARKETS (SCALP_MARKETS=all, the default: every market the MT5 bridge watches, gold included; or a list such as
  XAUUSD,EURUSD,BTCUSD): one scalper per market, each with its own analysis, runs and lot ladder, at most
  SCALP_MAX_MARKETS runs open at the same time. Gold's take profit / stop are in dollars (SCALP_PRESS_TP / _SL);
  every other market's are SCALP_PRESS_TP_ATR / SCALP_PRESS_SL_ATR x its 5-minute ATR (a dollar means nothing on
  EURUSD). Other markets have no 1-minute candles from the bridge: their fastest structure is the 5-minute one.
HOUSE MONEY (SCALP_SIZING=house; docs/SCALPER_TRIAL.md): the next, bigger trade of a run may risk at most the
  run's banked profit plus the first trade's risk (MT5's risk_at_stop), so a run never loses more than its first trade
  could. With a take profit smaller than the stop it can never double; with TP >= 2 x SL it can. SCALP_MAX_DOUBLINGS
  banks the run after that many bigger trades (0 = no limit).
BASKET MODE (SCALP_MODE=basket; the stacked-trade robots of the owner's videos, with a stop): the same analysis
  opens SCALP_BASKET_COUNT identical trades one after another, each with the same take profit (SCALP_BASKET_TP $
  on gold) and the same stop in MT5, so they close together. Lots per trade grow with the balance (0.01 per
  SCALP_BASKET_BALANCE_PER_001 $). The stop sits where all trades together lose SCALP_BASKET_STOP_PCT of equity;
  if that is closer than 2 x the take profit (or SCALP_MIN_SL), the lots are cut, and with no room at 0.01 there is
  no basket. Time limit and a 15m trend change close it. No doubling inside a basket.
LADDER MODE (SCALP_MODE=ladder): the earlier version below (adds while holding, next cycle's lot doubled).

START / STOP (dashboard, phone, Telegram /scalp_start, /scalp_stop): STOP ends new cycles; a cycle already open
keeps its stop loss and take profit (or "Close now"). The robot starts STOPPED. Saved in data/scalper.json.
Orders go through the MT5 bridge (kinds SCALP_OPEN / SCALP_CLOSE, magic number 26112028, comment SPARKZ-S<cycle>).
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections import deque
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

from app.config import DATA_DIR
from app.execution.mt5_executor import ORDERS, OrderBook
from app.market.watch import WATCH, WatchStore
from app.research.structure import structure
from app.scalper.signals import SignalCfg, against, decide, features, trend as trend_of

ORDER_BASE = 3_000_000_000           # order ids of the scalper (robot ids are small, approvals use 2e9+)
FEATURE = "scalper"                  # a bridge that understands SCALP_OPEN / SCALP_CLOSE says so
GOLD = ("XAUUSD", "GOLD")
MARKET_BLOCK = 10_000_000            # order ids per market: ORDER_BASE + index x MARKET_BLOCK + sequence


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


@dataclass
class ScalpConfig:
    enabled: bool = True
    symbol: str = "XAUUSD"
    min_sl: float = 1.5
    max_sl: float = 8.0
    rr: float = 2.0
    adx_min: float = 20.0
    cooldown_minutes: float = 30.0
    step: float = 2.0
    max_adds: int = 3
    add_double: bool = True
    win_double: bool = True
    lot_start: float = 0.01
    lot_cap: float = 1.28
    max_minutes: float = 30.0
    quote_max_age: float = 30.0
    mode: str = "press"
    press_tp: float = 1.5
    press_sl: float = 3.0
    seconds_window: float = 30.0
    markets: str = "all"
    max_markets: int = 4
    press_tp_atr: float = 0.4
    press_sl_atr: float = 0.8
    sizing: str = "double"          # press: "double" = 0.01, 0.02, 0.04 ...; "house" = risk only the run's winnings
    max_doublings: int = 0          # press: bank the run after this many bigger trades (0 = no limit)
    basket_count: int = 5           # basket: identical trades opened together
    basket_tp: float = 1.0          # basket: take profit distance, $ on gold (other markets: press_tp_atr x ATR)
    basket_stop_pct: float = 5.0    # basket: all trades stopped together lose at most this % of equity
    basket_per_001: float = 200.0   # basket: $ of balance per 0.01 lot per trade (the lots grow with the balance)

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
                   min_sl=num("SCALP_MIN_SL", 1.5, 0.3, 50), max_sl=num("SCALP_MAX_SL", 8.0, 0.5, 100),
                   rr=num("SCALP_RR", 2.0, 0.5, 10), adx_min=num("SCALP_ADX_MIN", 20.0, 0, 60),
                   cooldown_minutes=num("SCALP_COOLDOWN_MINUTES", 30.0, 0, 600),
                   step=num("SCALP_STEP", 2.0, 0.2, 100), max_adds=int(num("SCALP_MAX_ADDS", 3, 0, 6)),
                   add_double=flag("SCALP_ADD_DOUBLE", True), win_double=flag("SCALP_WIN_DOUBLE", True),
                   lot_start=round(num("SCALP_LOT_START", 0.01, 0.01, 1.0), 2),
                   lot_cap=round(num("SCALP_LOT_CAP", 1.28, 0.01, 5.0), 2),
                   max_minutes=num("SCALP_MAX_MINUTES", 30, 1, 240),
                   mode={"ladder": "ladder", "basket": "basket"}.get(env.get("SCALP_MODE", "press").strip().lower(),
                                                                       "press"),
                   press_tp=num("SCALP_PRESS_TP", 1.5, 0.1, 50), press_sl=num("SCALP_PRESS_SL", 3.0, 0.2, 100),
                   seconds_window=num("SCALP_SECONDS_WINDOW", 30, 4, 600),
                   markets=(env.get("SCALP_MARKETS", "all").strip() or "all"),
                   max_markets=int(num("SCALP_MAX_MARKETS", 4, 1, 20)),
                   press_tp_atr=num("SCALP_PRESS_TP_ATR", 0.4, 0.05, 10), press_sl_atr=num("SCALP_PRESS_SL_ATR", 0.8, 0.05, 20),
                   sizing="house" if env.get("SCALP_SIZING", "double").strip().lower() == "house" else "double",
                   max_doublings=int(num("SCALP_MAX_DOUBLINGS", 0, 0, 20)),
                   basket_count=int(num("SCALP_BASKET_COUNT", 5, 1, 20)), basket_tp=num("SCALP_BASKET_TP", 1.0, 0.1, 50),
                   basket_stop_pct=num("SCALP_BASKET_STOP_PCT", 5.0, 0.5, 50),
                   basket_per_001=num("SCALP_BASKET_BALANCE_PER_001", 200.0, 1, 1_000_000))


class ScalpRobot:
    def __init__(self, cfg: ScalpConfig | None = None, book: OrderBook = ORDERS, watch: WatchStore = WATCH,
                 executor_fn=lambda: None, clock=time.time, path: Path | None = DATA_DIR / "scalper.json", notify=None,
                 store=None, order_base: int = ORDER_BASE, tag: str = "SPARKZ-S", owner: str = "scalper"):
        self.order_base, self.tag, self.owner = order_base, tag, owner
        self.can_start = lambda: True             # set by ScalpManager: the limit of runs open together
        self.trial_block = lambda: None           # set by ScalpManager: the demo trial's safety stops (why not)
        self.lot_limit = lambda: None             # set by ScalpManager: the demo trial's lot cap
        self.on_finish = None                     # set by ScalpManager: the demo trial's scorecard
        self.cfg = cfg or ScalpConfig.from_env()
        if store is None:
            from app.market.providers.bridge_provider import STORE as store
        self.store = store                        # the bridge's 2-second ticks and 1m candles (fastest view)
        self.ticks: deque = deque(maxlen=600)     # (time, mid) of recent quotes: the seconds view
        self._m1_key, self._m1_trend = None, 0
        self.book, self.watch, self.executor_fn, self.clock = book, watch, executor_fn, clock
        self.path, self.notify = path, notify
        self.lock = threading.RLock()
        self.running = False
        self.paused = False                       # app.control.TradingPause
        self.news = None
        self.guard = None                    # app.risk.guard.TradeGuard: BUY/SELL-only mode, margin level
        self.selector = None                 # app.hybrid.selector.HybridSelector: SCALPING only where allowed
        self.lot = self.cfg.lot_start
        self.cycle: dict | None = None
        self.history: list[dict] = []
        self.seq = 0
        self.order_seq = 0
        self.inflight: int | None = None          # one order at a time
        self.last_slot = None                     # the closed 5m candle last analysed
        self.last_15m = None                      # the closed 15m candle last checked for a trend change
        self.cool_until = 0.0                     # no new cycle before (after a losing one)
        self.analysis: dict | None = None         # the latest decision and its reason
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
        st = self.store
        if st is not None and st.symbol == self.cfg.symbol and st.tick is not None and st.tick_received is not None \
                and self.clock() - st.tick_received <= self.cfg.quote_max_age:
            q = {"bid": st.tick.bid, "ask": st.tick.ask}             # every 2 seconds from the bridge
        else:
            q, age = self.watch.tick(self.cfg.symbol), self.watch.age(self.cfg.symbol)
            if not q or age is None or age > self.cfg.quote_max_age or not q.get("bid") or not q.get("ask"):
                return None
        mid = (q["bid"] + q["ask"]) / 2
        if not self.ticks or self.ticks[-1][0] != self.clock():
            self.ticks.append((self.clock(), mid))
        return q

    def seconds_against(self, d: int) -> bool:
        """The seconds view: price over the last SCALP_SECONDS_WINDOW seconds moving against `d`."""
        if len(self.ticks) < 2:
            return False
        now, mid = self.ticks[-1]
        old = next((m for t, m in self.ticks if now - t <= self.cfg.seconds_window), None)
        return old is not None and (mid - old) * d < 0

    def m1_trend(self) -> int:
        """The 1-minute market structure (+1 / -1 / 0): a CHoCH against the run flips it."""
        st = self.store
        f = st.frame() if st is not None and st.symbol == self.cfg.symbol else self.watch.frame(self.cfg.symbol, "5m", closed_only=True)
        if len(f) < 30:
            return 0
        key = (len(f), str(f["timestamp"].iloc[-1]))
        if key != self._m1_key:
            self._m1_key, self._m1_trend = key, int(structure(f.tail(300).reset_index(drop=True), 3)["trend"].iloc[-1])
        return self._m1_trend

    def press_check(self, d: int) -> str | None:
        """None when the market still agrees with the run; otherwise why the run stops."""
        if self.clock() - self.cycle["t0"] >= self.cfg.max_minutes * 60:
            return f"time limit ({self.cfg.max_minutes:g} min)"
        f = self.frames()
        if min(len(f["15m"]), len(f["1h"])) >= 60:
            t, why = trend_of(features(f["15m"], "15m").iloc[-1], features(f["1h"], "1h").iloc[-1], self.signal_cfg())
            if t != d:
                return f"trend check: {why}"
        if self.m1_trend() == -d:
            return "change of character (CHoCH) on the 1-minute structure"
        if self.seconds_against(d):
            return f"the last {self.cfg.seconds_window:g} seconds moved against the trend"
        return None

    def signal_cfg(self) -> SignalCfg:
        return SignalCfg(adx_min=self.cfg.adx_min, min_sl=self.cfg.min_sl, max_sl=self.cfg.max_sl, rr=self.cfg.rr)

    def frames(self):
        f = {tf: self.watch.frame(self.cfg.symbol, tf, closed_only=True) for tf in ("5m", "15m", "1h")}
        return f

    def analyse(self, f=None) -> dict:
        """The decision on the latest CLOSED candles (signals.decide)."""
        f = f or self.frames()
        if min(len(f["5m"]), len(f["15m"]), len(f["1h"])) < 60:
            return {"side": 0, "trend": 0, "reason": "not enough candle history from MT5 yet", "stop": None, "tp": None}
        r15 = features(f["15m"], "15m").iloc[-1]
        r1h = features(f["1h"], "1h").iloc[-1]
        return decide(f["5m"].tail(10).reset_index(drop=True), r15, r1h, self.signal_cfg())

    def trend_against(self, side: int) -> bool:
        f15 = self.watch.frame(self.cfg.symbol, "15m", closed_only=True)
        if len(f15) < 60:
            return False
        last = f15["timestamp"].iloc[-1]
        if last == self.last_15m:
            return False
        self.last_15m = last
        return against(features(f15, "15m").iloc[-1], side)

    # ------------------------------------------------------------------ orders
    def _order(self, kind: str, **o) -> int:
        self.order_seq += 1
        oid = self.order_base + self.order_seq
        self.book.add({"id": oid, "owner": self.owner, "kind": kind, "symbol": self.watch.broker_symbol(self.cfg.symbol)
                       or self.cfg.symbol, "cycle": self.cycle["id"], "comment": self.comment(),
                       "created_at": _iso(self.clock()), **o})
        self.inflight = oid
        return oid

    def comment(self, cid: int | None = None) -> str:
        return f"{self.tag}{self.cycle['id'] if cid is None else cid}"[:31]

    def press_distances(self) -> tuple[float, float]:
        """Take profit and stop distances of one press trade: dollars on gold, x the 5-minute ATR elsewhere."""
        if self.cfg.symbol in GOLD:
            return self.cfg.press_tp, self.cfg.press_sl
        f5 = self.watch.frame(self.cfg.symbol, "5m", closed_only=True)
        a = float(features(f5, "5m")["atr"].iloc[-1]) if len(f5) >= 30 else float("nan")
        if not a == a or a <= 0:
            raise ValueError("no 5-minute ATR yet")
        return self.cfg.press_tp_atr * a, self.cfg.press_sl_atr * a

    def basket_plan(self) -> dict:
        """Basket: lots per trade from the balance, the take profit distance, and the stop distance at which all the
        trades together lose basket_stop_pct of equity. Raises ValueError when no safe basket fits."""
        acc = self.book.account_report() or {}
        balance = float(acc.get("balance") or 0)
        equity = float(acc.get("equity") or balance)
        if balance <= 0:
            raise ValueError("no MT5 balance yet")
        n = self.cfg.basket_count
        lot = max(self.cfg.lot_start, int(balance / self.cfg.basket_per_001 + 1e-9) / 100)
        lot = self._capped(round(min(lot, self.cfg.lot_cap), 2))
        if self.cfg.symbol in GOLD:
            tp_dist, per_lot = self.cfg.basket_tp, 100.0                   # 100 oz per lot: $100 per $1 per lot
            stop_money = equity * self.cfg.basket_stop_pct / 100
            min_sl = max(self.cfg.min_sl, 2 * tp_dist)
            while True:
                sl_dist = stop_money / (n * lot * per_lot)
                if sl_dist >= min_sl or lot <= self.cfg.lot_start:
                    break
                lot = round(lot - 0.01, 2)                                 # smaller lots until the stop has room
            if sl_dist < min_sl:
                raise ValueError(f"basket stop would be {sl_dist:.2f} $ away (at least {min_sl:g} needed): "
                                 f"{n} x {lot:g} lot is too big for {self.cfg.basket_stop_pct:g}% of {equity:.2f}")
            sl_dist = min(sl_dist, self.cfg.max_sl * 4)
        else:
            tp_dist, sl_dist = self.press_distances()
            stop_money = None
        return {"count": n, "lot": lot, "tp_dist": tp_dist, "sl_dist": sl_dist, "stop_money": stop_money,
                "balance": balance, "equity": equity}

    def _open_basket(self, d: int, q: dict, sig: dict) -> None:
        plan = self.basket_plan()
        self.seq += 1
        side = "BUY" if d == 1 else "SELL"
        price = q["ask"] if d == 1 else q["bid"]
        self.cycle = {"id": self.seq, "side": side, "d": d, "state": "OPENING", "opened_at": _iso(self.clock()),
                      "t0": self.clock(), "first": price, "stop": round(price - d * plan["sl_dist"], 3),
                      "tp": round(price + d * plan["tp_dist"], 3), "legs": [], "adds": 0, "start_lot": plan["lot"],
                      "prev": price, "profit": None, "why": sig["reason"], "mode": "basket", "wins": 0,
                      "symbol": self.cfg.symbol, "tp_dist": plan["tp_dist"], "sl_dist": plan["sl_dist"],
                      "sizing": "basket", "basket": plan, "target": plan["count"]}
        self._order("SCALP_OPEN", side=side, volume=plan["lot"], sl=self.cycle["stop"], tp=self.cycle["tp"], leg=0)
        self._say(f"{side} basket on {self.cfg.symbol}: {sig['reason']}. Opening {plan['count']} x {plan['lot']:g} lot "
                  f"(TP {self.cycle['tp']}, basket stop {self.cycle['stop']}"
                  + (f" = -{plan['stop_money']:.2f}" if plan["stop_money"] else "") + ")", tell=True)

    def _basket_next(self) -> None:
        c = self.cycle
        leg = len(c["legs"])
        self._order("SCALP_OPEN", side=c["side"], volume=c["start_lot"], sl=c["stop"], tp=c["tp"], leg=leg)

    def _open_cycle(self, d: int, q: dict, sig: dict) -> None:
        if self.cfg.mode == "basket":
            self._open_basket(d, q, sig)
            return
        self.seq += 1
        side = "BUY" if d == 1 else "SELL"
        price = q["ask"] if d == 1 else q["bid"]
        press = self.cfg.mode == "press"
        lot = self._capped(round(self.cfg.lot_start if press else self.lot, 2))
        if press:
            tp_dist, risk = self.press_distances()
        else:
            risk = abs(sig["tp"] - sig["stop"]) / (1 + self.cfg.rr)
            tp_dist = self.cfg.rr * risk
        self.cycle = {"id": self.seq, "side": side, "d": d, "state": "OPENING", "opened_at": _iso(self.clock()),
                      "t0": self.clock(), "first": price, "stop": round(price - d * risk, 3),
                      "tp": round(price + d * tp_dist, 3), "legs": [], "adds": 0, "start_lot": lot,
                      "prev": price, "profit": None, "why": sig["reason"], "mode": self.cfg.mode, "wins": 0,
                      "symbol": self.cfg.symbol, "tp_dist": tp_dist, "sl_dist": risk,
                      "sizing": self.cfg.sizing if press else "ladder"}
        self._order("SCALP_OPEN", side=side, volume=lot, sl=self.cycle["stop"], tp=self.cycle["tp"], leg=0)
        self._say(f"{side} on {self.cfg.symbol}: {sig['reason']}. Opening {lot:g} lot (SL {self.cycle['stop']}, "
                  f"TP {self.cycle['tp']})", tell=True)

    def house_lot(self, c: dict, wanted: float) -> tuple[float, dict]:
        """House money: the next trade's stop loss may cost at most the run's banked profit plus the first trade's
        risk, so a run never loses more than its first trade could. Returns (lots, how it was worked out)."""
        first = c["legs"][0] if c["legs"] else {}
        per_lot = None
        if first.get("risk_at_stop") and first.get("volume"):
            per_lot = float(first["risk_at_stop"]) / float(first["volume"])          # MT5's own money at the stop
        elif self.cfg.symbol in GOLD:
            per_lot = 100.0 * float(c.get("sl_dist", self.cfg.press_sl))               # 100 oz per lot
        banked = sum(leg.get("profit") or 0.0 for leg in c["legs"])
        if not per_lot or per_lot <= 0:
            lot = c["start_lot"]
            return lot, {"lot": lot, "why": "risk per lot unknown: next trade kept at the start lot"}
        budget = max(0.0, banked) + per_lot * c["start_lot"]
        lot = max(c["start_lot"], min(wanted, int(budget / per_lot * 100 + 1e-9) / 100))
        return round(lot, 2), {"lot": round(lot, 2), "banked": round(banked, 2), "budget": round(budget, 2),
                               "risk_per_lot": round(per_lot, 2), "wanted": wanted}

    def _capped(self, lot: float) -> float:
        cap = self.lot_limit()
        return lot if cap is None else round(min(lot, cap), 2)

    def _add(self, lvl: float) -> None:
        c = self.cycle
        last = c["legs"][-1]["volume"] if c["legs"] else c["start_lot"]
        vol = self._capped(round(min(last * (2 if self.cfg.add_double else 1), self.cfg.lot_cap * 4), 2))
        new_sl = round(c["prev"], 3)
        c["adds"] += 1
        self._order("SCALP_OPEN", side=c["side"], volume=vol, sl=new_sl, tp=c["tp"], leg=c["adds"], move_sl=new_sl)
        c["pending_sl"], c["pending_level"] = new_sl, lvl
        self._say(f"price moved {self.cfg.step * c['adds']:g} $ in favour: adding {vol:g} lot, stop loss to {new_sl}")

    def _press_next(self) -> None:
        """Press mode: the last trade closed in profit and the market still agrees: the next one at double lots."""
        c, q = self.cycle, self._quote()
        if q is None:
            self._finish(self._run_profit(), "no fresh price to continue")
            return
        d = c["d"]
        if self.guard is not None:
            why = self.guard.check(c["side"], self.cfg.symbol)
            if why:
                self._finish(self._run_profit(), f"run ended: {why}")
                return
        if self.cfg.max_doublings and c["adds"] >= self.cfg.max_doublings:
            self._finish(self._run_profit(), f"{c['wins']} profits taken: banked after {c['adds']} bigger trade(s) "
                                             f"(SCALP_MAX_DOUBLINGS)")
            return
        price = q["ask"] if d == 1 else q["bid"]
        last = c["legs"][-1]["volume"] or c["start_lot"]
        vol = self._capped(round(min(last * (2 if self.cfg.win_double else 1), self.cfg.lot_cap), 2))
        if self.cfg.sizing == "house":
            vol, c["house"] = self.house_lot(c, vol)
        tp_d, sl_d = c.get("tp_dist", self.cfg.press_tp), c.get("sl_dist", self.cfg.press_sl)
        c["stop"], c["tp"] = round(price - d * sl_d, 6), round(price + d * tp_d, 6)
        c["adds"] += 1
        self._order("SCALP_OPEN", side=c["side"], volume=vol, sl=c["stop"], tp=c["tp"], leg=c["adds"])
        self._say(f"{self.cfg.symbol}: trade closed in profit ({c['wins']} in a row), trend checked again: "
                  f"{c['side']} {vol:g} lot (TP {c['tp']:.5g}, SL {c['stop']:.5g})")

    @staticmethod
    def _leg_profit(leg: dict, closed: dict) -> float | None:
        ts = [t for t in (leg.get("tickets") or []) if t in closed]
        return round(sum(closed[t] for t in ts), 2) if ts else None

    def _run_profit(self) -> float | None:
        ps = [leg.get("profit") for leg in self.cycle["legs"] if leg.get("profit") is not None]
        return round(sum(ps), 2) if ps else self.cycle.get("floating")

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
        if not win:
            self.cool_until = self.clock() + self.cfg.cooldown_minutes * 60
        if c.get("mode") == "press":
            self.lot = self.cfg.lot_start                     # every run starts at 0.01
        elif win and self.cfg.win_double:
            self.lot = round(min(self.lot * 2, self.cfg.lot_cap), 2)
        elif not win:
            self.lot = self.cfg.lot_start
        self.history.append(c)
        self.history = self.history[-300:]
        self.cycle = None
        if self.on_finish is not None:
            try:
                self.on_finish(c)
            except Exception as e:
                self._say(f"demo trial could not record the run: {type(e).__name__}")
        self._say(f"cycle #{c['id']} {c['side']} closed ({c['close_reason']}): "
                  f"{'+' if win else ''}{c['profit'] if c['profit'] is not None else '?'}; next lot {self.lot:g}", tell=True)

    # ------------------------------------------------------------------ loop
    def tick(self) -> None:
        with self.lock:
            changed = self._results()
            changed |= self._follow()
            if self.cycle is None:
                changed |= self._maybe_open()
            elif self.cycle["state"] == "OPEN" and self.inflight is None and self.cycle.get("mode") == "basket":
                c = self.cycle
                if self.clock() - c["t0"] >= self.cfg.max_minutes * 60:
                    self._close(f"time limit ({self.cfg.max_minutes:g} min)")
                    changed = True
                elif self.trend_against(c["d"]):
                    self._close("trend changed (the 15m structure turned against the basket)")
                    changed = True
                elif len(c["legs"]) < c.get("target", 1):
                    self._basket_next()
                    changed = True
            elif self.cycle["state"] == "OPEN" and self.inflight is None and self.cycle.get("mode") == "press":
                self._quote()                                      # keep the seconds view fresh
                c = self.cycle
                if self.clock() - c["t0"] >= self.cfg.max_minutes * 60:
                    self._close(f"time limit ({self.cfg.max_minutes:g} min)")
                    changed = True
                elif self.trend_against(c["d"]) or self.m1_trend() == -c["d"]:
                    self._close("change of character: the structure turned against the run")
                    changed = True
            elif self.cycle["state"] == "OPEN" and self.inflight is None:
                q = self._quote()
                c = self.cycle
                if self.clock() - c["t0"] >= self.cfg.max_minutes * 60:
                    self._close(f"time limit ({self.cfg.max_minutes:g} min)")
                    changed = True
                elif self.trend_against(c["d"]):
                    self._close("trend changed (the 15m structure turned against the trade)")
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
        if self.clock() < self.cool_until:
            self._say(f"pause after a losing cycle until {_iso(self.cool_until)[11:16]} UTC")
            return False
        if not self.can_start():
            self._say(f"waiting: {self.cfg.max_markets} markets already have a run open (SCALP_MAX_MARKETS)")
            return False
        why = self.trial_block()
        if why:
            self._say(f"waiting: {why}")
            return False
        f = self.frames()
        slot = f["5m"]["timestamp"].iloc[-1] if len(f["5m"]) else None
        if slot is None or slot == self.last_slot:
            return False
        why = self.problem()
        if why:
            self._say(f"waiting: {why}")
            return False
        if self.news is not None:
            n = getattr(self.news, "check_scalper", self.news.check)(self.cfg.symbol)
            if n:
                self._say(f"waiting: {n}")
                return False
        q = self._quote()
        if q is None:
            self._say(f"waiting: no fresh {self.cfg.symbol} price from MT5")
            return False
        self.last_slot = slot
        sig = self.analyse(f)
        self.analysis = {"time": _iso(self.clock()), "symbol": self.cfg.symbol,
                         **{k: sig[k] for k in ("side", "trend", "reason")}}
        if not sig["side"]:
            self._say(f"{self.cfg.symbol}: {sig['reason']}")
            return False
        if self.guard is not None:
            why = self.guard.check("BUY" if sig["side"] == 1 else "SELL", self.cfg.symbol)
            if why:
                self._say(f"{self.cfg.symbol}: waiting ({why})")
                return False
        if self.selector is not None:
            from app.hybrid.selector import account_mode
            side = "BUY" if sig["side"] == 1 else "SELL"
            five = f["5m"]
            why = self.selector.gate(self.cfg.symbol, "5m", five, spread=max(0.0, q["ask"] - q["bid"]),
                                     account=account_mode(self.book), proposed="SCALPING", side=side,
                                     source="scalper")
            if why:
                self._say(f"{self.cfg.symbol}: waiting ({why})")
                return False
        try:
            self._open_cycle(sig["side"], q, sig)
        except ValueError as e:
            self.cycle = None
            self._say(f"{self.cfg.symbol}: waiting ({e})")
            return False
        return True

    def _results(self) -> bool:
        changed = False
        for r in self.book.take_results(self.owner):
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
            elif o["kind"] == "SCALP_OPEN" and c.get("mode") == "basket":
                if ok:
                    c["legs"].append({"volume": r.get("volume"), "price": r.get("price"), "tickets": r.get("tickets"),
                                      "risk_at_stop": r.get("risk_at_stop")})
                    if len(c["legs"]) >= c.get("target", 1):
                        self._say(f"basket complete: {len(c['legs'])} x {c['start_lot']:g} lot {c['side']}")
                else:
                    c["target"] = len(c["legs"])                 # no more trades for this basket
                    self._say(f"basket stays at {len(c['legs'])} trade(s): MT5 refused the next ({r.get('message')})")
            elif o["kind"] == "SCALP_OPEN" and c.get("mode") == "press":
                if ok:
                    c["legs"].append({"volume": r.get("volume"), "price": r.get("price"), "tickets": r.get("tickets"),
                                      "risk_at_stop": r.get("risk_at_stop")})
                    c.update(missing=0, seen=False)
                    self._say(f"order executed: {c['side']} {r.get('volume')} lot at {r.get('price')}")
                else:
                    self._finish(self._run_profit(), f"next trade refused by MT5: {r.get('message')}")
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
        for o in self.book.expire(self.owner):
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
        tag = self.comment(c["id"])
        pos = [p for p in acc.get("scalp_positions") or [] if str(p.get("comment", "")) == tag]
        if pos:
            c.update(missing=0, seen=True, floating=round(sum(p.get("profit", 0.0) for p in pos), 2),
                     current=pos[0].get("price_current"))
            return False
        c["missing"] = c.get("missing", 0) + 1
        if c["missing"] < 2:
            return False
        closed = {int(k): v for k, v in (acc.get("scalp_closed") or {}).items()}
        if c.get("mode") == "press" and c["legs"]:
            leg = c["legs"][-1]
            p = self._leg_profit(leg, closed)
            if p is None and c["missing"] < 6:
                return False                              # wait a few reports for MT5's deal history
            leg["profit"] = p if p is not None else c.get("floating")
            if c["state"] == "CLOSING":
                self._finish(self._run_profit(), c.get("close_reason") or "closed")
            elif leg["profit"] is not None and leg["profit"] > 0:
                c["wins"] += 1
                why = self.press_check(c["d"])
                if why is None:
                    self._press_next()
                else:
                    self._finish(self._run_profit(), f"{c['wins']} profits taken, stopped: {why}")
            else:
                self._finish(self._run_profit(), "stop loss")
            return True
        tickets = {t for leg in c["legs"] for t in (leg.get("tickets") or [])}
        if tickets and not tickets <= set(closed) and c["missing"] < 6:
            return False                                  # wait a few reports for MT5's deal history
        profit = sum(closed[t] for t in tickets if t in closed) if tickets & set(closed) else c.get("floating")
        if c.get("mode") == "basket":
            for leg in c["legs"]:
                leg["profit"] = self._leg_profit(leg, closed)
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
                    "problem": self.problem(), "cycle": self.cycle, "analysis": self.analysis,
                    "cooling_until": _iso(self.cool_until) if self.clock() < self.cool_until else None, "history": list(reversed(self.history[-100:])),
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


class ScalpManager:
    """One ScalpRobot per market (SCALP_MARKETS), started and stopped together, at most SCALP_MAX_MARKETS runs open
    together. Gold keeps the original order ids, trade comments and data/scalper.json."""

    def __init__(self, cfg: ScalpConfig | None = None, book: OrderBook = ORDERS, watch: WatchStore = WATCH,
                 executor_fn=lambda: None, clock=time.time, data_dir: Path | None = DATA_DIR, notify=None, store=None):
        self.cfg = cfg or ScalpConfig.from_env()
        self.book, self.watch, self.executor_fn, self.clock = book, watch, executor_fn, clock
        self.data_dir, self._notify, self.store = data_dir, notify, store
        self.lock = threading.RLock()
        self.robots: dict[str, ScalpRobot] = {}
        self.index: dict[str, int] = {}
        self._paused, self._news, self._guard, self._selector = False, None, None, None
        self.trial = None                             # app.scalper.trial.ScalpTrial (the demo trial)
        self.running = False
        self._stop, self._thread = False, None
        self._load()

    # ------------------------------------------------------------------ markets
    def _state_file(self) -> Path | None:
        return self.data_dir / "scalper_markets.json" if self.data_dir else None

    def _load(self) -> None:
        f = self._state_file()
        try:
            d = json.loads(f.read_text()) if f and f.exists() else {}
        except Exception:
            d = {}
        self.index = {k: int(v) for k, v in (d.get("index") or {}).items()}
        self.running = bool(d.get("running", False))
        if not d:                                     # before many markets: gold's own saved switch
            g = self._robot(self.cfg.symbol if self.cfg.markets.lower() != "all" else "XAUUSD")
            self.running = g.running

    def _save(self) -> None:
        f = self._state_file()
        if not f:
            return
        try:
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps({"running": self.running, "index": self.index}))
        except Exception:
            pass

    def symbols(self) -> list[str]:
        m = self.cfg.markets.strip()
        if m.lower() == "all":
            out = [w["symbol"] for w in self.watch.symbols()]
            if not out:
                out = ["XAUUSD"]
        else:
            out = [x.strip().upper() for x in m.split(",") if x.strip()]
        gold = [x for x in out if x in GOLD]
        return gold + [x for x in out if x not in GOLD]

    def _robot(self, sym: str) -> ScalpRobot:
        r = self.robots.get(sym)
        if r is not None:
            return r
        if sym not in self.index:
            self.index[sym] = 0 if sym in GOLD else max([0] + list(self.index.values())) + 1
            self._save()
        i = self.index[sym]
        path = None if not self.data_dir else (self.data_dir / ("scalper.json" if i == 0 else f"scalper_{sym}.json"))
        r = ScalpRobot(replace(self.cfg, symbol=sym), book=self.book, watch=self.watch, executor_fn=self.executor_fn,
                       clock=self.clock, path=path, notify=self._notify, store=self.store,
                       order_base=ORDER_BASE + i * MARKET_BLOCK, tag="SPARKZ-S" if i == 0 else f"SPARKZ-S{sym[:7]}-",
                       owner="scalper" if i == 0 else f"scalper:{sym}")
        r.can_start = self._room
        r.trial_block = lambda: self.trial.block() if self.trial is not None else None
        r.lot_limit = lambda: self.trial.lot_limit() if self.trial is not None else None
        r.on_finish = lambda c: self.trial.record(c) if self.trial is not None else None
        r.paused, r.news, r.guard, r.selector = self._paused, self._news, self._guard, self._selector
        self.robots[sym] = r
        return r

    def _room(self) -> bool:
        return sum(1 for r in self.robots.values() if r.cycle is not None) < self.cfg.max_markets

    # ------------------------------------------------------------------ the same face as one ScalpRobot
    @property
    def paused(self) -> bool:
        return self._paused

    @paused.setter
    def paused(self, v: bool) -> None:
        self._paused = v
        for r in self.robots.values():
            r.paused = v

    @property
    def news(self):
        return self._news

    @news.setter
    def news(self, v) -> None:
        self._news = v
        for r in self.robots.values():
            r.news = v

    @property
    def selector(self):
        return self._selector

    @selector.setter
    def selector(self, v) -> None:
        self._selector = v
        for r in self.robots.values():
            r.selector = v

    @property
    def guard(self):
        return self._guard

    @guard.setter
    def guard(self, v) -> None:
        self._guard = v
        for r in self.robots.values():
            r.guard = v

    @property
    def notify(self):
        return self._notify

    @notify.setter
    def notify(self, v) -> None:
        self._notify = v
        for r in self.robots.values():
            r.notify = v

    @property
    def lot(self) -> float:
        return self.cfg.lot_start

    @property
    def cycle(self) -> dict | None:
        return next((r.cycle for r in self.robots.values() if r.cycle), None)

    @property
    def status(self) -> str:
        open_ = [f"{s}: {r.status}" for s, r in self.robots.items() if r.cycle]
        if open_:
            return "; ".join(open_)[:300]
        if not self.running:
            return "stopped"
        return f"watching {len(self.robots)} market(s): " + "; ".join(f"{s}: {r.status}" for s, r in self.robots.items())[:280]

    @property
    def activity(self) -> list[dict]:
        rows = [{**a, "text": a["text"] if a["text"].startswith(s) else f"{s}: {a['text']}"}
                for s, r in self.robots.items() for a in r.activity]
        return sorted(rows, key=lambda a: a["time"])[-60:]

    @property
    def analysis(self) -> dict | None:
        xs = [r.analysis for r in self.robots.values() if r.analysis]
        return max(xs, key=lambda a: a["time"]) if xs else None

    @property
    def history(self) -> list[dict]:
        return sorted([c for r in self.robots.values() for c in r.history], key=lambda c: str(c.get("opened_at")))

    def problem(self) -> str | None:
        return self._robot(self.symbols()[0]).problem()

    def start(self) -> dict:
        with self.lock:
            self.running = True
            for s in self.symbols():
                self._robot(s).running = True
                self.robots[s]._save()
            self._save()
            self._tell(f"started on {', '.join(self.symbols())} (demo accounts only)")
            return self.snapshot()

    def stop(self) -> dict:
        with self.lock:
            self.running = False
            for r in self.robots.values():
                r.running = False
                r._save()
            self._save()
            self._tell("stopped: no new run (open runs keep their stop loss and take profit)")
            return self.snapshot()

    def _tell(self, text: str) -> None:
        if self._notify is not None:
            try:
                self._notify.message(f"⚡ Scalper (demo): {text}")
            except Exception:
                pass

    def close_now(self) -> dict:
        with self.lock:
            done = 0
            for r in self.robots.values():
                if r.cycle and r.cycle.get("state") == "OPEN":
                    r.close_now()
                    done += 1
            if not done:
                raise ValueError("no open scalping run")
            return self.snapshot()

    def cancel_queued(self) -> int:
        owners = {"scalper"} | {r.owner for r in self.robots.values()}
        return sum(len(self.book.cancel_queued(o)) for o in owners)

    def tick(self) -> None:
        with self.lock:
            syms = self.symbols()
        if self.trial is not None and self.trial.want_stop:
            self.trial.want_stop = False
            if self.running:
                self.stop()
        for s in syms:
            r = self._robot(s)
            r.running = self.running
            r.tick()
        for s, r in list(self.robots.items()):          # a market no longer watched: finish what is open
            if s not in syms and r.cycle is not None:
                r.running = False
                r.tick()

    def snapshot(self) -> dict:
        with self.lock:
            for s in self.symbols():
                self._robot(s)
            markets = []
            for s, r in self.robots.items():
                sn = r.snapshot()
                markets.append({"symbol": s, "status": sn["status"], "cycle": sn["cycle"], "analysis": sn["analysis"],
                                "summary": sn["summary"], "cooling_until": sn["cooling_until"]})
            hist = self.history
            done = [c for c in hist if c.get("state") == "CLOSED" and c.get("profit") is not None]
            open_ = [r.cycle for r in self.robots.values() if r.cycle]
            return {"demo_only": True, "enabled": self.cfg.enabled, "running": self.running, "paused": self._paused,
                    "status": self.status, "next_lot": self.cfg.lot_start, "config": self.cfg.__dict__,
                    "problem": self.problem(), "cycle": open_[0] if open_ else None, "cycles_open": open_,
                    "analysis": self.analysis, "cooling_until": None, "markets": markets,
                    "trial": None if self.trial is None else {
                        k: v for k, v in self.trial.snapshot().items() if k in ("state", "progress", "verdict", "safety")},
                    "history": list(reversed(hist[-100:])), "activity": list(reversed(self.activity[-40:])),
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
                except Exception:
                    pass
                time.sleep(every)
        self._thread = threading.Thread(target=loop, daemon=True, name="scalper")
        self._thread.start()

    def stop_loop(self) -> None:
        self._stop = True
        self._thread = None
