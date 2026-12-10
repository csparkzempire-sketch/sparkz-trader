"""
MT5 order execution for SPARKZ TRADER V2: a DEMO account, or a REAL account when deliberately allowed.

Loaded by mt5_bridge.py only when it runs with --trade. The server must run with EXECUTION_MODE=MT5_DEMO (demo
only) or MT5_LIVE (real allowed too), and MARKET_DATA_PROVIDER=BRIDGE; otherwise it hands out no orders.
A real account also needs the bridge's --live (typed confirmation at start).

Every couple of seconds the bridge:
  1. reports the MT5 account (demo or real, balance, equity, free margin, SPARKZ positions; never the login);
  2. collects the robot's orders (GET /api/bridge/orders) and, for each one,
       - refuses it if MT5 is not on a DEMO account (unless --live was confirmed at start),
         if algo trading is off in MT5, if it is older than --max-age seconds, or above --max-lots;
       - opens at market with its stop loss and take profit set in MT5 (the assistant plan's, or a protective
         stop), or closes every SPARKZ position (magic number) of the symbol;
  3. reports MT5's result (POST /api/bridge/orders/result): the fill price and volume, or the refusal reason.

SPARKZ positions carry magic number MAGIC and the comment "SPARKZ <order>"; positions you open by hand are never touched.

The scalper (backend/app/scalper/robot.py) sends SCALP_OPEN (a trade of the given lots with its stop loss and take
profit; an add also moves the stop loss of the cycle's other trades) and SCALP_CLOSE (every trade of the cycle).
They carry magic number MAGIC_SCALP and the comment "SPARKZ-S<cycle>". DEMO ONLY: refused on a real account even
with --live. Each trade is capped by --max-scalp-lots.

Before every OPENING order (closing is never blocked):
  - the MT5 terminal must be connected to the broker, the symbol must allow new trades, and its latest price must be
    under --max-tick-age seconds old (a frozen or closed market sends nothing);
  - MT5's own order_check must accept the order (margin, volume, stop levels) before order_send;
  - MT5's order_calc_profit gives the money lost at the stop loss; an order carrying `max_risk` is refused above it,
    and the figure is reported with the fill;
  - the same order is never sent twice: each order's id is remembered on disk (--done-file), so a restarted bridge
    does not repeat one, and an order whose position already exists in MT5 (same comment) is reported, not resent.

Trades you approve on the dashboard (Trade approvals page; any market the bridge watches) arrive as OPEN_PLAN
orders: the lot size is worked out HERE from MT5's own contract data so the stop loss risks about `risk` in the
account currency (never more than --max-approval-lots), and the stop loss and take profit are set in MT5 on the
order itself. They carry magic number MAGIC_APPROVED and the comment "SPARKZ-A<id>"; CLOSE_TICKET closes one of
them. The same account checks apply (demo unless --live, algo trading on, order age).
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

MAGIC = 26_11_2026
COMMENT = "SPARKZ"
MAGIC_APPROVED = 26_11_2027
MAGIC_SCALP = 26_11_2028
DONE = (10009, 10010)            # TRADE_RETCODE_DONE, TRADE_RETCODE_DONE_PARTIAL
INVALID_STOPS = 10016            # TRADE_RETCODE_INVALID_STOPS
CHECK_OK = (0, 10009)            # order_check: 0 = "Done"
MAX_DONE = 2000                  # order ids kept in the done file


def http_get(url: str, token: str) -> dict:
    req = urllib.request.Request(url, headers={"X-Bridge-Token": token})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"server answered HTTP {e.code}: {e.read().decode(errors='replace')[:300]}") from None


class SimpleResult:
    def __init__(self, retcode: int, comment: str):
        self.retcode, self.comment, self.price, self.volume, self.order = retcode, comment, 0.0, 0.0, 0


class Trader:
    def __init__(self, mt5, symbol: str, server: str, token: str, post, get=http_get, allow_real: bool = False,
                 max_lots: float = 0.01, max_age: float = 20.0, deviation: int = 30, log=print,
                 max_approval_lots: float = 0.1, done_path: str | None = None, max_tick_age: float = 60.0,
                 clock=time.time, max_scalp_lots: float = 1.28):
        self.mt5, self.symbol, self.token = mt5, symbol, token
        base = server.rstrip("/")
        self.orders_url, self.result_url = base + "/api/bridge/orders", base + "/api/bridge/orders/result"
        self.post, self.get, self.log = post, get, log
        self.allow_real, self.max_lots, self.max_age, self.deviation = allow_real, max_lots, max_age, deviation
        self.max_approval_lots = max_approval_lots
        self.done_path, self.max_tick_age, self.clock = done_path, max_tick_age, clock
        self.max_scalp_lots = max_scalp_lots
        self.offset: float | None = None     # broker server time - UTC, hours (set by the bridge)
        self.spec_symbols: list[str] = [symbol]   # symbols whose contract / swap specs are reported (the bridge's --watch)
        self._specs: tuple[float, list] | None = None
        self.last_risk: float | None = None  # money lost at the stop loss of the last opening order (MT5's figure)
        self.done: list[str] = self._load_done()     # order keys already handled (never executed twice)

    # ---------------------------------------------------------------- never twice
    @staticmethod
    def key(o: dict) -> str:
        return str(o.get("uid") or o["id"])

    def _load_done(self) -> list[str]:
        if not self.done_path or not os.path.exists(self.done_path):
            return []
        try:
            with open(self.done_path, encoding="utf-8") as f:
                return [str(k) for k in json.load(f)][-MAX_DONE:]
        except Exception:
            return []

    def _mark_done(self, k: str) -> None:
        """Saved BEFORE the order goes to MT5: a crash can lose an order, never send it twice."""
        self.done = (self.done + [k])[-MAX_DONE:]
        if self.done_path:
            tmp = self.done_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.done, f)
            os.replace(tmp, self.done_path)

    # ---------------------------------------------------------------- account
    def _c(self, name: str, default):
        return getattr(self.mt5, name, default)

    def is_demo(self, info) -> bool:
        return info is not None and info.trade_mode == self._c("ACCOUNT_TRADE_MODE_DEMO", 0)

    def check_account(self) -> None:
        """At start: stop at once on a real account (unless unlocked) or when algo trading is off."""
        info = self.mt5.account_info()
        if info is None:
            raise RuntimeError(f"cannot read the MT5 account: {self.mt5.last_error()}")
        if not self.is_demo(info) and not self.allow_real:
            raise RuntimeError("MT5 is logged into a REAL (or contest) account. Without --live the bridge trades "
                               "DEMO accounts only: log MT5 into a demo account, or add --live to trade real money")
        term = self.mt5.terminal_info()
        if term is not None and not term.trade_allowed:
            self.log("WARNING: algo trading is OFF in MT5 (the Algo Trading button): orders will be refused")
        self.log(f"trading enabled on a {'DEMO' if self.is_demo(info) else 'REAL'} account "
                 f"({info.currency}, balance {info.balance:.2f}); max {self.max_lots:g} lots per order")

    def _positions(self) -> list:
        pos = self.mt5.positions_get(symbol=self.symbol) or ()
        return [p for p in pos if p.magic == MAGIC]

    def account_payload(self) -> dict | None:
        info = self.mt5.account_info()
        if info is None:
            return None
        term = self.mt5.terminal_info()
        return {"demo": self.is_demo(info), "real_allowed": self.allow_real,
                "trade_allowed": bool(term is not None and term.trade_allowed and info.trade_allowed),
                "currency": str(info.currency)[:8], "balance": float(info.balance), "equity": float(info.equity),
                "margin_free": float(info.margin_free), "leverage": int(info.leverage),
                "margin": float(getattr(info, "margin", 0.0) or 0.0),
                "margin_level": float(getattr(info, "margin_level", 0.0) or 0.0),
                "server": str(getattr(info, "server", ""))[:64], "company": str(getattr(info, "company", ""))[:64],
                "connected": bool(getattr(term, "connected", True)) if term is not None else False,
                "symbol": self.symbol, "symbol_tradable": self.symbol_problem(self.symbol) is None,
                "tick_age_seconds": self.tick_age(self.symbol),
                "positions": [{"ticket": int(p.ticket), "side": "BUY" if p.type == self._c("POSITION_TYPE_BUY", 0)
                               else "SELL", "volume": float(p.volume), "price_open": float(p.price_open),
                               "sl": float(p.sl), "tp": float(getattr(p, "tp", 0.0)), "profit": float(p.profit)}
                              for p in self._positions()],
                "approved_positions": self._approved_payload(),
                "scalp_positions": self._scalp_payload(), "scalp_closed": self._scalp_closed(),
                "symbol_specs": self.symbol_specs(), "server_utc_offset_hours": self.offset,
                "features": ["approvals", "scalper", "close_any", "symbol_specs"]}    # OPEN_PLAN / CLOSE_TICKET, SCALP_OPEN / SCALP_CLOSE

    SWAP_MODES = {0: "DISABLED", 1: "POINTS", 2: "CURRENCY_SYMBOL", 3: "CURRENCY_MARGIN", 4: "CURRENCY_DEPOSIT",
                  5: "INTEREST_CURRENT", 6: "INTEREST_OPEN", 7: "REOPEN_CURRENT", 8: "REOPEN_BID"}
    WEEKDAYS = {0: "Sunday", 1: "Monday", 2: "Tuesday", 3: "Wednesday", 4: "Thursday", 5: "Friday", 6: "Saturday"}

    def symbol_specs(self) -> list[dict]:
        """The broker's own contract and swap specification of each reported symbol (MT5 symbol_info), refreshed
        every 5 minutes. MT5's Python API gives no trading-session or rollover-time data, so none is reported."""
        now = self.clock()
        if self._specs is not None and now - self._specs[0] < 300:
            return self._specs[1]
        out = []
        for sym in list(dict.fromkeys(self.spec_symbols)):
            info = self.mt5.symbol_info(sym)
            if info is None:
                continue

            def g(name, default=None):
                v = getattr(info, name, default)
                return v if isinstance(v, (int, float, str)) or v is None else default
            mode = g("swap_mode")
            out.append({"symbol": sym, "swap_long": g("swap_long"), "swap_short": g("swap_short"),
                        "swap_mode": mode, "swap_mode_name": self.SWAP_MODES.get(mode, "UNKNOWN") if mode is not None else None,
                        "swap_rollover3days": g("swap_rollover3days"),
                        "swap_rollover3days_name": self.WEEKDAYS.get(g("swap_rollover3days")),
                        "contract_size": g("trade_contract_size"), "point": g("point"), "digits": g("digits"),
                        "tick_value": g("trade_tick_value"), "tick_size": g("trade_tick_size"),
                        "currency_profit": g("currency_profit"), "currency_margin": g("currency_margin"),
                        "spread_points": g("spread"), "trade_calc_mode": g("trade_calc_mode")})
        self._specs = (now, out)
        return out

    def _approved_payload(self) -> list[dict]:
        out = []
        for p in self.mt5.positions_get() or ():
            if p.magic != MAGIC_APPROVED:
                continue
            out.append({"ticket": int(p.ticket), "symbol": str(p.symbol)[:32],
                        "side": "BUY" if p.type == self._c("POSITION_TYPE_BUY", 0) else "SELL",
                        "volume": float(p.volume), "price_open": float(p.price_open), "sl": float(p.sl),
                        "tp": float(p.tp), "profit": float(p.profit), "comment": str(p.comment)[:32],
                        "price_current": float(getattr(p, "price_current", 0.0))})
        return out

    def _scalp_payload(self) -> list[dict]:
        out = []
        for p in self.mt5.positions_get() or ():
            if p.magic != MAGIC_SCALP:
                continue
            out.append({"ticket": int(p.ticket), "symbol": str(p.symbol)[:32],
                        "side": "BUY" if p.type == self._c("POSITION_TYPE_BUY", 0) else "SELL",
                        "volume": float(p.volume), "price_open": float(p.price_open), "sl": float(p.sl),
                        "tp": float(p.tp), "profit": float(p.profit), "comment": str(p.comment)[:32],
                        "price_current": float(getattr(p, "price_current", 0.0))})
        return out

    def _scalp_closed(self) -> dict[str, float]:
        """Closed scalper positions of the last 2 days: position ticket -> profit incl. commission and swap."""
        get = getattr(self.mt5, "history_deals_get", None)
        if get is None:
            return {}
        now = datetime.now(timezone.utc)
        try:
            deals = get(now.replace(tzinfo=None) - timedelta(days=2),
                        now.replace(tzinfo=None) + timedelta(days=1)) or ()
        except Exception:
            return {}
        total, closed = {}, set()
        for d in deals:
            if getattr(d, "magic", 0) != MAGIC_SCALP:
                continue
            pid = int(getattr(d, "position_id", 0))
            total[pid] = total.get(pid, 0.0) + float(d.profit) + float(getattr(d, "commission", 0.0)) + float(getattr(d, "swap", 0.0))
            if getattr(d, "entry", 0) in (self._c("DEAL_ENTRY_OUT", 1), self._c("DEAL_ENTRY_OUT_BY", 3)):
                closed.add(pid)
        return {str(k): round(v, 2) for k, v in list(total.items())[-200:] if k in closed}

    def scalp_open(self, o: dict, now: str) -> dict:
        sym, side, comment = o["symbol"], o["side"], str(o["comment"])[:31]
        info0 = self.mt5.account_info()
        if not self.is_demo(info0):
            return {"id": o["id"], "status": "REJECTED", "message": "the scalper trades DEMO accounts only"}
        vol = float(o["volume"])
        if vol > self.max_scalp_lots + 1e-9:
            return {"id": o["id"], "status": "REJECTED",
                    "message": f"{vol:g} lots is above the bridge's --max-scalp-lots {self.max_scalp_lots:g}"}
        legs = [p for p in self.mt5.positions_get(symbol=sym) or () if p.magic == MAGIC_SCALP
                and str(getattr(p, "comment", "")) == comment]
        if int(o.get("leg", 0)) == 0 and legs:
            p = legs[0]
            return {"id": o["id"], "status": "FILLED", "price": float(p.price_open), "volume": float(p.volume),
                    "time": now, "tickets": [int(p.ticket)], "message": "already open in MT5 (not sent twice)"}
        if not self.mt5.symbol_select(sym, True):
            return {"id": o["id"], "status": "REJECTED", "message": f"{sym} is not in this MT5 terminal"}
        why = self.open_problem(sym)
        if why:
            return {"id": o["id"], "status": "REJECTED", "message": why}
        info, tick = self.mt5.symbol_info(sym), self.mt5.symbol_info_tick(sym)
        if info is None or tick is None or not tick.bid or not tick.ask:
            return {"id": o["id"], "status": "REJECTED", "message": f"no price for {sym} from MT5"}
        price = tick.ask if side == "BUY" else tick.bid
        sign = 1 if side == "BUY" else -1
        sl, tp = float(o["sl"]), float(o["tp"])
        if (price - sl) * sign <= 0 or (tp - price) * sign <= 0:
            return {"id": o["id"], "status": "REJECTED",
                    "message": f"price {price} is no longer between the stop loss {sl} and the take profit {tp}"}
        digits = int(getattr(info, "digits", 2))
        req = {"action": self._c("TRADE_ACTION_DEAL", 1), "symbol": sym, "volume": vol,
               "type": self._c("ORDER_TYPE_BUY", 0) if side == "BUY" else self._c("ORDER_TYPE_SELL", 1),
               "price": price, "sl": round(sl, digits), "tp": round(tp, digits), "deviation": self.deviation,
               "magic": MAGIC_SCALP, "comment": comment, "type_time": self._c("ORDER_TIME_GTC", 0),
               "type_filling": self._filling(sym)}
        self.last_risk = self.risk_at_stop(req)
        res = self._send(req, True)
        if res is None:
            return {"id": o["id"], "status": "REJECTED", "message": f"order_send failed: {self.mt5.last_error()}"}
        if res.retcode not in DONE:
            return {"id": o["id"], "status": "REJECTED", "message": f"retcode {res.retcode}: {res.comment}"}
        moved = []
        if o.get("move_sl") is not None:                 # an add: the cycle's other trades get the new stop loss
            for p in legs:
                r2 = self.mt5.order_send({"action": self._c("TRADE_ACTION_SLTP", 6), "symbol": sym,
                                          "position": int(p.ticket), "sl": round(float(o["move_sl"]), digits),
                                          "tp": float(p.tp), "magic": MAGIC_SCALP})
                moved.append(r2 is not None and r2.retcode in DONE)
        msg = f"opened {vol:g} lots" + (f"; stop loss moved on {sum(moved)}/{len(moved)} trades" if moved else "")
        return {"id": o["id"], "status": "FILLED", "price": float(res.price), "volume": float(res.volume), "time": now,
                "tickets": [int(res.order)], "risk_at_stop": self.last_risk, "message": msg}

    def scalp_close(self, o: dict, now: str) -> dict:
        comment = str(o["comment"])[:31]
        legs = [p for p in self.mt5.positions_get(symbol=o["symbol"]) or () if p.magic == MAGIC_SCALP
                and str(getattr(p, "comment", "")) == comment]
        if not legs:
            return {"id": o["id"], "status": "FILLED", "price": None, "volume": 0.0, "time": now,
                    "message": "no trade of this cycle is open in MT5"}
        filled, value, tickets, errors = 0.0, 0.0, [], []
        for p in legs:
            tick = self.mt5.symbol_info_tick(p.symbol)
            buy = p.type == self._c("POSITION_TYPE_BUY", 0)
            req = {"action": self._c("TRADE_ACTION_DEAL", 1), "symbol": p.symbol, "volume": float(p.volume),
                   "type": self._c("ORDER_TYPE_SELL", 1) if buy else self._c("ORDER_TYPE_BUY", 0),
                   "price": (tick.bid if buy else tick.ask) if tick else 0.0, "position": int(p.ticket),
                   "deviation": self.deviation, "magic": MAGIC_SCALP, "comment": "SPARKZ-S close",
                   "type_time": self._c("ORDER_TIME_GTC", 0), "type_filling": self._filling(p.symbol)}
            res = self.mt5.order_send(req)
            if res is None or res.retcode not in DONE:
                errors.append(f"#{p.ticket}: " + (str(self.mt5.last_error()) if res is None else f"retcode {res.retcode}"))
                continue
            filled += float(res.volume)
            value += float(res.price) * float(res.volume)
            tickets.append(int(p.ticket))
        if errors and not filled:
            return {"id": o["id"], "status": "REJECTED", "message": "; ".join(errors)[:300]}
        return {"id": o["id"], "status": "FILLED", "price": value / filled if filled else None, "volume": filled,
                "time": now, "tickets": tickets, "message": ("; ".join(errors) if errors else "closed")[:300]}

    # ---------------------------------------------------------------- market checks
    def tick_age(self, symbol: str) -> float | None:
        """Seconds since MT5's latest price for `symbol` (None: unknown)."""
        tick = self.mt5.symbol_info_tick(symbol)
        if tick is None or self.offset is None or not getattr(tick, "time_msc", 0):
            return None
        return round(max(0.0, self.clock() - (tick.time_msc / 1000.0 - self.offset * 3600)), 1)

    def symbol_problem(self, symbol: str) -> str | None:
        info = self.mt5.symbol_info(symbol)
        if info is None:
            return f"MT5 has no information for {symbol}"
        mode = getattr(info, "trade_mode", None)
        if mode is not None and mode in (self._c("SYMBOL_TRADE_MODE_DISABLED", 0), self._c("SYMBOL_TRADE_MODE_CLOSEONLY", 3)):
            return f"the broker allows no new trades on {symbol} now"
        return None

    def open_problem(self, symbol: str) -> str | None:
        """Checks before any opening order: broker connection, symbol, fresh price."""
        term = self.mt5.terminal_info()
        if term is None or not getattr(term, "connected", True):
            return "the MT5 terminal is not connected to the broker"
        why = self.symbol_problem(symbol)
        if why:
            return why
        age = self.tick_age(symbol)
        if age is not None and age > self.max_tick_age:
            return f"the latest {symbol} price is {age:.0f} s old (limit {self.max_tick_age:g} s): market closed or frozen"
        return None

    def _send(self, req: dict, opening: bool):
        """order_send, after MT5's own order_check for an opening order (margin, volume, stops)."""
        check = getattr(self.mt5, "order_check", None)
        if opening and check is not None:
            chk = check(req)
            if chk is None:
                return SimpleResult(-1, f"order_check failed: {self.mt5.last_error()}")
            if chk.retcode not in CHECK_OK:
                return SimpleResult(chk.retcode, f"MT5 order check: {chk.comment}")
        return self.mt5.order_send(req)

    def risk_at_stop(self, req: dict) -> float | None:
        """MT5's money lost if the stop loss is hit (order_calc_profit)."""
        calc = getattr(self.mt5, "order_calc_profit", None)
        if calc is None or not req.get("sl"):
            return None
        v = calc(req["type"], req["symbol"], req["volume"], req["price"], req["sl"])
        return None if v is None else round(abs(float(v)), 2)

    def risk_problem(self, req: dict, max_risk: float | None) -> str | None:
        self.last_risk = self.risk_at_stop(req)
        if max_risk is not None and self.last_risk is not None and self.last_risk > max_risk * 1.0001:
            return (f"the stop loss would lose {self.last_risk:.2f} (MT5's figure), above the "
                    f"{max_risk:.2f} allowed for this trade")
        return None

    def _existing(self, magic: int, comment: str, symbol: str):
        for p in self.mt5.positions_get(symbol=symbol) or ():
            if p.magic == magic and str(getattr(p, "comment", "")) == comment:
                return p
        return None

    # ---------------------------------------------------------------- orders
    def _filling(self, symbol: str | None = None) -> int:
        info = self.mt5.symbol_info(symbol or self.symbol)
        fm = getattr(info, "filling_mode", 0) if info is not None else 0
        if fm & 1:
            return self._c("ORDER_FILLING_FOK", 0)
        if fm & 2:
            return self._c("ORDER_FILLING_IOC", 1)
        return self._c("ORDER_FILLING_RETURN", 2)

    def _deal(self, side: str, volume: float, position: int | None = None, sl: float | None = None,
              sl_price: float | None = None, tp_price: float | None = None, comment: str = COMMENT,
              max_risk: float | None = None):
        tick = self.mt5.symbol_info_tick(self.symbol)
        if tick is None:
            return None, "no price from MT5"
        price = tick.ask if side == "BUY" else tick.bid
        sign = 1 if side == "BUY" else -1
        if sl_price is not None and (price - sl_price) * sign <= 0:
            sl_price = None                          # the price already passed it: keep the protective stop
        if tp_price is not None and (tp_price - price) * sign <= 0:
            tp_price = None
        req = {"action": self._c("TRADE_ACTION_DEAL", 1), "symbol": self.symbol, "volume": float(volume),
               "type": self._c("ORDER_TYPE_BUY", 0) if side == "BUY" else self._c("ORDER_TYPE_SELL", 1),
               "price": price, "deviation": self.deviation, "magic": MAGIC, "comment": comment[:31],
               "type_time": self._c("ORDER_TIME_GTC", 0), "type_filling": self._filling()}
        if position is not None:
            req["position"] = position
        digits = getattr(self.mt5.symbol_info(self.symbol), "digits", 2)
        if sl_price is not None:
            req["sl"] = round(sl_price, digits)
        elif sl is not None:
            req["sl"] = round(price - sl if side == "BUY" else price + sl, digits)
        if tp_price is not None:
            req["tp"] = round(tp_price, digits)
        opening = position is None
        if opening:
            why = self.risk_problem(req, max_risk)
            if why:
                return None, why
        res = self._send(req, opening)
        if res is not None and res.retcode == INVALID_STOPS and (sl_price is not None or tp_price is not None):
            req.pop("tp", None)                      # MT5 refused the levels (too close): protective stop only
            if sl is not None:
                req["sl"] = round(price - sl if side == "BUY" else price + sl, digits)
            else:
                req.pop("sl", None)
            if opening:
                why = self.risk_problem(req, max_risk)
                if why:
                    return None, why
            res = self._send(req, opening)
        if res is None:
            return None, f"order_send failed: {self.mt5.last_error()}"
        if res.retcode not in DONE:
            return None, f"retcode {res.retcode}: {res.comment}"
        return res, ""

    def refuse_reason(self, o: dict) -> str | None:
        info = self.mt5.account_info()
        if not self.is_demo(info) and not self.allow_real:
            return "MT5 is not on a DEMO account"
        term = self.mt5.terminal_info()
        if o["kind"] in ("OPEN_PLAN", "SCALP_OPEN") and term is not None and not term.trade_allowed:
            return "algo trading is OFF in MT5 (press the Algo Trading button)"
        if o.get("age_seconds", 0) > self.max_age:
            return f"order is {o['age_seconds']:.0f} s old (limit {self.max_age:g} s): not sent late"
        if o["kind"] == "OPEN" and o["volume"] > self.max_lots + 1e-9:
            return f"{o['volume']:g} lots is above the bridge's --max-lots {self.max_lots:g}"
        return None

    # ---------------------------------------------------------------- approved trades (any watched market)
    def plan_lots(self, info, entry: float, stop: float, risk: float) -> tuple[float | None, str]:
        """Lots so that the stop loss costs about `risk` (account currency), from MT5's tick value and lot steps."""
        tick_value = float(getattr(info, "trade_tick_value", 0) or 0)
        tick_size = float(getattr(info, "trade_tick_size", 0) or getattr(info, "point", 0) or 0)
        vmin = float(getattr(info, "volume_min", 0.01) or 0.01)
        vstep = float(getattr(info, "volume_step", 0.01) or 0.01)
        vmax = float(getattr(info, "volume_max", 100.0) or 100.0)
        if tick_value <= 0 or tick_size <= 0:
            return None, "MT5 gives no tick value for this market: cannot size the trade"
        loss_per_lot = abs(entry - stop) / tick_size * tick_value
        if loss_per_lot <= 0:
            return None, "the stop loss is at the entry price"
        raw = risk / loss_per_lot
        lots = int(raw / vstep + 1e-9) * vstep
        if lots < vmin:
            if vmin * loss_per_lot > risk * 1.5:
                return None, (f"the smallest lot ({vmin:g}) would risk {vmin * loss_per_lot:.2f} at the stop loss, "
                              f"more than 1.5 x your {risk:g} per trade")
            lots = vmin
        cap = min(vmax, self.max_approval_lots)
        if lots > cap:
            lots = int(cap / vstep + 1e-9) * vstep
            if lots < vmin:
                return None, f"--max-approval-lots {self.max_approval_lots:g} is below this market's smallest lot {vmin:g}"
        return round(lots, 8), ""

    def open_plan(self, o: dict, now: str) -> dict:
        sym = o["symbol"]
        if not self.mt5.symbol_select(sym, True):
            return {"id": o["id"], "status": "REJECTED", "message": f"{sym} is not in this MT5 terminal"}
        info, tick = self.mt5.symbol_info(sym), self.mt5.symbol_info_tick(sym)
        if info is None or tick is None or not tick.bid or not tick.ask:
            return {"id": o["id"], "status": "REJECTED", "message": f"no price for {sym} from MT5 (market closed?)"}
        comment = f"SPARKZ-A{o['proposal']}"[:31]
        p = self._existing(MAGIC_APPROVED, comment, sym)
        if p is not None:
            return {"id": o["id"], "status": "FILLED", "price": float(p.price_open), "volume": float(p.volume),
                    "time": now, "tickets": [int(p.ticket)], "message": "already open in MT5 (not sent twice)"}
        why = self.open_problem(sym)
        if why:
            return {"id": o["id"], "status": "REJECTED", "message": why}
        side, stop, target = o["side"], float(o["stop"]), float(o["target"])
        price = tick.ask if side == "BUY" else tick.bid
        sign = 1 if side == "BUY" else -1
        if (price - stop) * sign <= 0 or (target - price) * sign <= 0:
            return {"id": o["id"], "status": "REJECTED",
                    "message": f"price {price} is no longer between the stop loss {stop} and the take profit {target}"}
        lots, why = self.plan_lots(info, price, stop, float(o["risk"]))
        if lots is None:
            return {"id": o["id"], "status": "REJECTED", "message": why}
        digits = int(getattr(info, "digits", 5))
        req = {"action": self._c("TRADE_ACTION_DEAL", 1), "symbol": sym, "volume": float(lots),
               "type": self._c("ORDER_TYPE_BUY", 0) if side == "BUY" else self._c("ORDER_TYPE_SELL", 1),
               "price": price, "sl": round(stop, digits), "tp": round(target, digits), "deviation": self.deviation,
               "magic": MAGIC_APPROVED, "comment": comment,
               "type_time": self._c("ORDER_TIME_GTC", 0), "type_filling": self._filling(sym)}
        why = self.risk_problem(req, float(o["risk"]) * 1.5)
        if why:
            return {"id": o["id"], "status": "REJECTED", "message": why}
        res = self._send(req, True)
        if res is None:
            return {"id": o["id"], "status": "REJECTED", "message": f"order_send failed: {self.mt5.last_error()}"}
        if res.retcode not in DONE:
            return {"id": o["id"], "status": "REJECTED", "message": f"retcode {res.retcode}: {res.comment}"}
        return {"id": o["id"], "status": "FILLED", "price": float(res.price), "volume": float(res.volume), "time": now,
                "tickets": [int(res.order)], "risk_at_stop": self.last_risk, "message": f"opened {lots:g} lots"}

    def close_ticket(self, o: dict, now: str) -> dict:
        """Close one position. Approved trades by default; with "any": true any SPARKZ position (the gold robot,
        approved trades, the scalper) - "close one position" on the phone and the margin guard. Never a position
        SPARKZ did not open."""
        magics = (MAGIC, MAGIC_APPROVED, MAGIC_SCALP) if o.get("any") else (MAGIC_APPROVED,)
        pos = [p for p in (self.mt5.positions_get(ticket=int(o["ticket"])) or ()) if p.magic in magics]
        if not pos:
            return {"id": o["id"], "status": "FILLED", "price": None, "volume": 0.0, "time": now,
                    "message": "the position was already closed in MT5"}
        p = pos[0]
        tick = self.mt5.symbol_info_tick(p.symbol)
        if tick is None:
            return {"id": o["id"], "status": "REJECTED", "message": f"no price for {p.symbol}"}
        buy = p.type == self._c("POSITION_TYPE_BUY", 0)
        req = {"action": self._c("TRADE_ACTION_DEAL", 1), "symbol": p.symbol, "volume": float(p.volume),
               "type": self._c("ORDER_TYPE_SELL", 1) if buy else self._c("ORDER_TYPE_BUY", 0),
               "price": tick.bid if buy else tick.ask, "position": int(p.ticket), "deviation": self.deviation,
               "magic": int(p.magic), "comment": "SPARKZ close", "type_time": self._c("ORDER_TIME_GTC", 0),
               "type_filling": self._filling(p.symbol)}
        res = self.mt5.order_send(req)
        if res is None or res.retcode not in DONE:
            why = f"order_send failed: {self.mt5.last_error()}" if res is None else f"retcode {res.retcode}: {res.comment}"
            return {"id": o["id"], "status": "REJECTED", "message": why}
        return {"id": o["id"], "status": "FILLED", "price": float(res.price), "volume": float(res.volume), "time": now,
                "tickets": [int(p.ticket)], "message": "closed"}

    def execute(self, o: dict) -> dict:
        now = datetime.now(timezone.utc).isoformat()
        why = self.refuse_reason(o)
        if why:
            return {"id": o["id"], "status": "REJECTED", "message": why}
        if o["kind"] == "OPEN_PLAN":
            return self.open_plan(o, now)
        if o["kind"] == "SCALP_OPEN":
            return self.scalp_open(o, now)
        if o["kind"] == "SCALP_CLOSE":
            return self.scalp_close(o, now)
        if o["kind"] == "CLOSE_TICKET":
            return self.close_ticket(o, now)
        if o["kind"] == "OPEN":
            comment = f"{COMMENT} {self.key(o)}"[:31]
            p = self._existing(MAGIC, comment, self.symbol)
            if p is not None:
                return {"id": o["id"], "status": "FILLED", "price": float(p.price_open), "volume": float(p.volume),
                        "time": now, "tickets": [int(p.ticket)], "message": "already open in MT5 (not sent twice)"}
            why = self.open_problem(self.symbol)
            if why:
                return {"id": o["id"], "status": "REJECTED", "message": why}
            res, err = self._deal(o["side"], o["volume"], sl=o.get("protective_distance"),
                                  sl_price=o.get("sl_price"), tp_price=o.get("tp_price"), comment=comment,
                                  max_risk=o.get("max_risk"))
            if res is None:
                return {"id": o["id"], "status": "REJECTED", "message": err}
            return {"id": o["id"], "status": "FILLED", "price": float(res.price), "volume": float(res.volume),
                    "time": now, "tickets": [int(res.order)], "risk_at_stop": self.last_risk, "message": "opened"}
        # CLOSE: every SPARKZ position of the symbol
        pos = self._positions()
        if not pos:
            tick = self.mt5.symbol_info_tick(self.symbol)
            px = (tick.bid if o["side"] == "SELL" else tick.ask) if tick else None
            return {"id": o["id"], "status": "FILLED", "price": px, "volume": 0.0, "time": now,
                    "message": "no SPARKZ position was open in MT5"}
        filled, value, tickets, errors = 0.0, 0.0, [], []
        for p in pos:
            side = "SELL" if p.type == self._c("POSITION_TYPE_BUY", 0) else "BUY"
            res, err = self._deal(side, p.volume, position=p.ticket)
            if res is None:
                errors.append(f"#{p.ticket}: {err}")
                continue
            filled += float(res.volume)
            value += float(res.price) * float(res.volume)
            tickets.append(int(p.ticket))
        if errors and not filled:
            return {"id": o["id"], "status": "REJECTED", "message": "; ".join(errors)[:300]}
        return {"id": o["id"], "status": "FILLED", "price": value / filled, "volume": filled, "time": now,
                "tickets": tickets, "message": ("; ".join(errors) if errors else "closed")[:300]}

    def step(self) -> list[dict]:
        data = self.get(self.orders_url, self.token)
        out = []
        for o in data.get("orders", []):
            if self.key(o) in self.done:
                continue
            self._mark_done(self.key(o))
            r = self.execute(o)
            what = o.get("symbol") or self.symbol
            self.log(f"order {o['id']} {o['kind']} {what} {o.get('side', '')} {o.get('volume', '')}: "
                     f"{r['status']} {r.get('message', '')}")
            self.post(self.result_url, self.token, r)
            out.append(r)
        return out
