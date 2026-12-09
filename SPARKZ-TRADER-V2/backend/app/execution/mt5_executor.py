"""
MT5 execution: the robot's approved orders are sent to the user's own MetaTrader 5 terminal through the bridge
(bridge/mt5_bridge.py --trade, which loads bridge/mt5_trader.py), and the fills MT5 reports come back.

  DEMO account:  EXECUTION_MODE=MT5_DEMO  +  python bridge/mt5_bridge.py --symbol XAUUSDm --trade
  REAL account:  EXECUTION_MODE=MT5_LIVE  +  python bridge/mt5_bridge.py --symbol XAUUSDm --trade --live
                 (--live asks you to type a confirmation; MT5_LIVE also trades a demo account)
  Both need MARKET_DATA_PROVIDER=BRIDGE on the server.

The flow, one order at a time:

  Robot -> RiskManager -> MT5BridgeExecutor.submit -> ORDERS (queued)
        bridge: GET /api/bridge/orders -> order_send in MT5 -> POST /api/bridge/orders/result
  ORDERS (result) -> MT5BridgeExecutor.process -> Fill (MT5's price) -> strategy / account

Safety (each one is checked on its own; any one refuses the order):
- a REAL account trades only when BOTH sides allow it: the server runs EXECUTION_MODE=MT5_LIVE and the bridge was
  started with --live (typed confirmation). Otherwise the bridge stops at start, and the server refuses to queue
  an order, whenever MT5 is logged into a real account;
- daily loss stop: no new trade once the MT5 account's equity is execution.live_daily_loss_percent (default 3 %)
  below its first value of the UTC day (closing trades always goes through);
- lots above execution.max_live_lots (default 0.01) are refused here and again by the bridge (--max-lots);
- every opening order carries a stop loss in MT5, so a position is protected even if this server or the bridge
  stops: the assistant plan's stop loss AND take profit when the robot trades the plan (entry mode ASSISTANT,
  assistant.use_plan_exits), otherwise a protective stop at twice the basket loss limit;
- an order the bridge has not collected within ORDER_TTL seconds is dropped (never sent late), and the bridge
  refuses orders older than its own limit;
- no new trade unless the bridge reports MT5 connected to the broker, the symbol open for new trades, and a price
  under STALE_TICK seconds old (the bridge checks the same again, then runs MT5's order_check before order_send);
- every order carries a `uid` unique to this server run, so the bridge (which remembers handled orders on disk)
  never mixes up an order of this run with one of an earlier run that had the same number;
- if MT5 reports no SPARKZ position while the robot holds a basket (the protective stop hit, or the user closed
  it in MT5), the robot books the close at the current price and logs BROKER_CLOSED.

The robot's account on the dashboard stays its own ledger (fills at MT5's prices); the MT5 account itself
(balance, equity, open SPARKZ positions) is shown next to it as reported by the bridge.
"""

from __future__ import annotations

import secrets
import threading
import time
from datetime import datetime, timezone

from app.config import Settings
from app.execution.order_intent import Fill, IntentType, OrderIntent
from app.execution.simulator import ExecutionAdapter
from app.market.instruments import Instrument
from app.market.providers.base import Tick

ORDER_TTL = 30.0            # seconds an order may wait for the bridge to collect it
ACCOUNT_TTL = 60.0          # an account report older than this does not count
STALE_TICK = 60.0           # no new trade when MT5's latest price is older than this (seconds)
RUN_ID = secrets.token_hex(4)   # this server run: order uids are "<RUN_ID>-<id>"


class OrderBook:
    """Orders waiting for / sent to the bridge, their results, and the MT5 account as the bridge last saw it.
    Shared by the API (bridge side) and the executor (robot side)."""

    def __init__(self, clock=time.time):
        self.lock = threading.Lock()
        self.clock = clock
        self.reset()

    def reset(self) -> None:
        with self.lock:
            self.enabled = False
            self.mode = "SIMULATION"
            self.orders: dict[int, dict] = {}          # id -> order (state QUEUED / SENT)
            self.results: list[dict] = []
            self.account: dict | None = None
            self.account_at: float | None = None
            self.account_seq = 0

    # ---------------------------------------------------------------- robot side
    def add(self, order: dict) -> None:
        """`owner`: "robot" (the gold robot, default) or "approval" (trades you approve): each reads only the
        results of its own orders."""
        with self.lock:
            self.orders[order["id"]] = {"owner": "robot", "uid": f"{RUN_ID}-{order['id']}", **order, "state": "QUEUED",
                                        "queued_at": self.clock()}

    def expire(self, owner: str = "robot") -> list[dict]:
        """Orders the bridge never collected in time: dropped, never sent late."""
        now = self.clock()
        with self.lock:
            old = [o for o in self.orders.values() if o["state"] == "QUEUED" and o["owner"] == owner
                   and now - o["queued_at"] > ORDER_TTL]
            for o in old:
                del self.orders[o["id"]]
        return old

    def cancel_queued(self, owner: str = "robot") -> list[dict]:
        with self.lock:
            q = [o for o in self.orders.values() if o["state"] == "QUEUED" and o["owner"] == owner]
            for o in q:
                del self.orders[o["id"]]
        return q

    def take_results(self, owner: str = "robot") -> list[dict]:
        with self.lock:
            out = [r for r in self.results if r["order"].get("owner", "robot") == owner]
            self.results = [r for r in self.results if r["order"].get("owner", "robot") != owner]
        return out

    def open_orders(self, owner: str | None = "robot") -> list[dict]:
        with self.lock:
            return [o for o in self.orders.values() if owner is None or o["owner"] == owner]

    def account_report(self) -> dict | None:
        with self.lock:
            if self.account is None or self.account_at is None or self.clock() - self.account_at > ACCOUNT_TTL:
                return None
            return dict(self.account)

    # ---------------------------------------------------------------- bridge side
    def fetch(self) -> list[dict]:
        now = self.clock()
        with self.lock:
            out = []
            for o in self.orders.values():
                if o["state"] == "QUEUED":
                    o["state"], o["sent_at"] = "SENT", now
                    out.append({k: v for k, v in o.items() if k not in ("state", "queued_at", "sent_at", "owner")}
                               | {"age_seconds": round(now - o["queued_at"], 1)})
            return out

    def report(self, result: dict) -> bool:
        with self.lock:
            o = self.orders.pop(result["id"], None)
            if o is None:
                return False
            self.results.append({**result, "order": o})
            return True

    def set_account(self, account: dict) -> None:
        with self.lock:
            self.account, self.account_at = dict(account), self.clock()
            self.account_seq += 1


ORDERS = OrderBook()


class MT5BridgeExecutor(ExecutionAdapter):
    simulated = False

    def __init__(self, inst: Instrument, settings: Settings, book: OrderBook | None = None):
        self.inst, self.s = inst, settings
        self.book = book or ORDERS
        self.mode = settings.execution.mode
        self.book.enabled, self.book.mode = True, self.mode
        self.day: str | None = None
        self.day_start_equity: float | None = None
        self.account_guard = None            # app.risk.account_guard.AccountGuard: the day's start saved on disk
        self.intents: dict[int, OrderIntent] = {}
        self.rejected: list[tuple[OrderIntent, str]] = []
        self.last_quote: Tick | None = None  # the robot's latest quote (set by the robot on every tick)
        self.quotes: dict[int, dict] = {}    # order id -> quote and time when the order was made
        self.executions: list[dict] = []     # execution quality of every fill: slippage, delay
        self.flat_reports = 0               # consecutive account reports with no SPARKZ position
        self._seen_seq = -1
        self.fill_seq = 0                    # account report number when the last fill arrived
        self.portfolio_check = None          # (intent) -> reason or None: the total risk limit (app/risk/portfolio.py)
        self.news_check = None               # (symbol) -> reason or None: the news filter (app/market/news.py)

    # ---------------------------------------------------------------- checks
    def account_type(self) -> str:
        acc = self.book.account_report()
        return "?" if acc is None else ("DEMO" if acc.get("demo") else "REAL")

    def _daily(self, acc: dict) -> dict:
        """MT5 equity against its first value of the UTC day (the daily loss stop)."""
        today = datetime.now(timezone.utc).date().isoformat()
        eq = float(acc.get("equity") or 0.0)
        limit = self.s.execution.live_daily_loss_percent
        ag = self.account_guard
        if ag is not None and eq > 0:               # saved on disk: a restart does not reset the day's start
            start = ag.day_start(eq)
            if start:
                self.day, self.day_start_equity = today, start
            limit = ag.daily_loss_pct or limit
        if self.day != today or self.day_start_equity is None:
            self.day, self.day_start_equity = today, eq
        start = self.day_start_equity
        loss = (start - eq) / start * 100 if start > 0 else 0.0
        return {"day": today, "start_equity": start, "equity": eq, "loss_pct": round(loss, 2),
                "limit_pct": limit, "stopped": bool(limit) and loss >= limit}

    def account_problem(self) -> str | None:
        acc = self.book.account_report()
        if acc is None:
            return "no recent account report from the MT5 bridge (is it running with --trade?)"
        if not acc.get("trade_allowed", False):
            return "MT5 does not allow automated trading (press the Algo Trading button in MT5)"
        if acc.get("connected") is False:
            return "the MT5 terminal is not connected to the broker"
        if acc.get("symbol_tradable") is False:
            return f"the broker allows no new trades on {acc.get('symbol') or 'the symbol'} now"
        age = acc.get("tick_age_seconds")
        if age is not None and age > STALE_TICK:
            return f"MT5's latest price is {age:.0f} s old (limit {STALE_TICK:g} s): market closed or frozen"
        if not acc.get("demo", False):
            if self.mode != "MT5_LIVE":
                return "MT5 is logged into a REAL account but the server runs EXECUTION_MODE=MT5_DEMO (demo only)"
            if not acc.get("real_allowed"):
                return "MT5 is logged into a REAL account but the bridge was not started with --live"
        d = self._daily(acc)
        if d["stopped"]:
            return (f"daily loss stop: MT5 equity is {d['loss_pct']:.1f}% below today's start "
                    f"(limit {d['limit_pct']:g}%); no new trades until 00:00 UTC")
        return None

    def verify(self) -> list[dict]:
        """Every check an opening order must pass, for the dashboard / phone (never the account login)."""
        acc = self.book.account_report()
        out = [{"check": "MT5 bridge reporting", "ok": acc is not None,
                "detail": "account report under 60 s old" if acc else "no recent report: start the bridge with --trade"}]
        if acc is None:
            return out
        demo = bool(acc.get("demo"))
        age = acc.get("tick_age_seconds")
        d = self._daily(acc)
        out += [
            {"check": "Broker server", "ok": bool(acc.get("server")), "detail": acc.get("server") or "unknown"},
            {"check": "Account type", "ok": demo or (self.mode == "MT5_LIVE" and bool(acc.get("real_allowed"))),
             "detail": "DEMO" if demo else ("REAL (allowed)" if self.mode == "MT5_LIVE" and acc.get("real_allowed")
                                            else "REAL: refused (demo-only mode)")},
            {"check": "Connected to broker", "ok": acc.get("connected") is not False,
             "detail": "yes" if acc.get("connected") is not False else "no"},
            {"check": "Algo trading allowed", "ok": bool(acc.get("trade_allowed")),
             "detail": "yes" if acc.get("trade_allowed") else "press Algo Trading in MT5"},
            {"check": "Symbol open for trading", "ok": acc.get("symbol_tradable") is not False,
             "detail": acc.get("symbol") or "?"},
            {"check": "Fresh price", "ok": age is None or age <= STALE_TICK,
             "detail": "unknown" if age is None else f"{age:.0f} s old (limit {STALE_TICK:g} s)"},
            {"check": "Daily loss stop", "ok": not d["stopped"],
             "detail": f"{d['loss_pct']:.1f}% today (limit {d['limit_pct']:g}%)"},
        ]
        return out

    def protective_distance(self, lots: float) -> float:
        r = self.s.risk
        usd = r.max_basket_loss_usd if r.max_basket_loss_usd else r.initial_capital * r.max_basket_loss_percent / 100
        return round(2 * usd / max(lots * self.inst.contract_size, 1e-9), 2)

    # ---------------------------------------------------------------- adapter
    def submit(self, intent: OrderIntent, now: datetime, ref_mid: float | None = None) -> None:
        problem = None if intent.type == IntentType.CLOSE_BASKET else self.account_problem()
        cap = self.s.execution.max_live_lots
        if problem is None and intent.type != IntentType.CLOSE_BASKET and intent.lots > cap + 1e-9:
            problem = f"{intent.lots:g} lots is above the live limit of {cap:g} (execution.max_live_lots)"
        if problem is None and intent.type == IntentType.OPEN_BASKET and self.portfolio_check is not None:
            problem = self.portfolio_check(intent)
        if problem is None and intent.type == IntentType.OPEN_BASKET and self.news_check is not None:
            problem = self.news_check(intent.symbol)
        if problem:
            self.rejected.append((intent, problem))
            return
        side = intent.direction if intent.type != IntentType.CLOSE_BASKET else (
            "SELL" if intent.direction == "BUY" else "BUY")
        self.intents[intent.id] = intent
        q = self.last_quote
        self.quotes[intent.id] = {"time": now, "bid": q.bid if q else None, "ask": q.ask if q else None}
        self.book.add({"id": intent.id, "kind": "CLOSE" if intent.type == IntentType.CLOSE_BASKET else "OPEN",
                       "side": side, "volume": round(intent.lots, 2), "basket_id": intent.basket_id,
                       "reason": intent.reason[:60],
                       "protective_distance": None if intent.type == IntentType.CLOSE_BASKET
                       else self.protective_distance(intent.lots),
                       **self._exits(intent),
                       **({"max_risk": (intent.meta or {}).get("max_risk")}
                          if intent.type == IntentType.OPEN_BASKET and (intent.meta or {}).get("max_risk") else {}),
                       "created_at": now.isoformat()})

    @staticmethod
    def _exits(intent: OrderIntent) -> dict:
        """The plan's stop loss and take profit, set in MT5 on the opening order (the bridge falls back to the
        protective stop if MT5 refuses them)."""
        ex = (intent.meta or {}).get("exits") if intent.type == IntentType.OPEN_BASKET else None
        return {"sl_price": ex["stop"], "tp_price": ex["target"]} if ex else {}

    def pending(self) -> list[OrderIntent]:
        ids = {o["id"] for o in self.book.open_orders()}
        return [i for k, i in self.intents.items() if k in ids]

    def cancel_all(self) -> list[OrderIntent]:
        """Orders not yet collected by the bridge are cancelled; one already sent to MT5 cannot be."""
        out = []
        for o in self.book.cancel_queued():
            it = self.intents.pop(o["id"], None)
            if it is not None:
                out.append(it)
        return out

    def take_rejections(self) -> list[tuple[OrderIntent, str]]:
        for o in self.book.expire():
            it = self.intents.pop(o["id"], None)
            if it is not None:
                self.rejected.append((it, f"the MT5 bridge did not collect the order within {ORDER_TTL:.0f} s; "
                                          "it was dropped, not sent"))
        out, self.rejected = self.rejected, []
        return out

    def process(self, tick: Tick) -> list[Fill]:
        fills = []
        for r in self.book.take_results():
            it = self.intents.pop(r["id"], None)
            if it is None:
                continue
            if r.get("status") != "FILLED":
                self.rejected.append((it, f"MT5 refused the order: {r.get('message') or r.get('status')}"))
                continue
            price = float(r.get("price") or tick.mid)
            t = datetime.fromisoformat(r["time"]) if r.get("time") else tick.time
            if t.tzinfo is None:
                t = t.replace(tzinfo=timezone.utc)
            q = self.quotes.pop(r["id"], {})
            side = it.direction if it.type != IntentType.CLOSE_BASKET else ("SELL" if it.direction == "BUY" else "BUY")
            expected = q.get("ask") if side == "BUY" else q.get("bid")
            slip = None if expected is None else round((price - expected) if side == "BUY" else (expected - price), 6)
            ref_mid = (q["bid"] + q["ask"]) / 2 if q.get("bid") is not None else tick.mid
            self.executions.append({"id": it.id, "type": it.type.value, "side": side, "time": t.isoformat(),
                                    "quoted": expected, "filled": price, "slippage": slip,
                                    "spread_at_order": None if q.get("bid") is None else round(q["ask"] - q["bid"], 6),
                                    "delay_seconds": round((t - q["time"]).total_seconds(), 1) if q.get("time") else None})
            self.executions = self.executions[-1000:]
            fills.append(Fill(it.id, it.type, it.symbol, it.direction, float(r.get("volume") or it.lots), price,
                              ref_mid, tick.spread, slip or 0.0, abs(float(r.get("commission") or 0.0)), t,
                              it.basket_id, it.reason, it.close_reason))
            self.flat_reports = 0
            self.fill_seq = self.book.account_seq
        return fills

    def settled(self) -> bool:
        """Two account reports have arrived since the last fill: MT5's position list reflects the robot's trades."""
        return self.book.account_seq >= self.fill_seq + 2

    def broker_flat(self) -> bool | None:
        """False: MT5 holds SPARKZ positions. True: two consecutive fresh account reports showed none. None: not
        known yet."""
        acc = self.book.account_report()
        if acc is None:
            return None
        if acc.get("positions"):
            self.flat_reports = 0
            return False
        if self.book.account_seq != self._seen_seq:         # count each report once
            self._seen_seq = self.book.account_seq
            self.flat_reports += 1
        return True if self.flat_reports >= 2 else None

    def close_fill(self, intent: OrderIntent, tick: Tick) -> Fill:
        """The robot's record of a basket MT5 already closed (protective stop or closed by the user)."""
        price = tick.bid if intent.direction == "BUY" else tick.ask
        return Fill(intent.id, intent.type, intent.symbol, intent.direction, intent.lots, price, tick.mid,
                    tick.spread, 0.0, 0.0, tick.time, intent.basket_id, intent.reason, intent.close_reason)

    def describe(self) -> dict:
        acc = self.book.account_report()
        return {"kind": self.mode, "account_type": self.account_type(), "account": acc,
                "problem": self.account_problem(), "checks": self.verify(), "daily": self._daily(acc) if acc else None,
                "max_live_lots": self.s.execution.max_live_lots, "orders": self.book.open_orders()}
