"""
The robot: wires market data, strategy, risk, execution and the paper account
together, and keeps the audit log and the status the dashboard shows.

  closed candle -> MarketEngine -> Strategy.on_bar  -> intents -+
  tick          -> MarketEngine -> Strategy.on_tick -> intents -+-> RiskManager -> SimulationExecutor
                                                                                       |
  account & basket <- Strategy.on_fill <---------------------- fills <-----------------+

The SAME Robot class runs a backtest (bars and synthetic intrabar ticks from
the backtester) and paper trading (bars and ticks from a live provider).

Status (ROBOT STATUS on the dashboard):
  ANALYZING, WAITING, ENTRY, ADDING_POSITION, MANAGING_BASKET, TARGET_REACHED,
  CLOSING, COOLDOWN, STOPPED

Safety:
- EMERGENCY STOP: no new entries, no grid adds, no strategy processing, pending
  orders cancelled, simulation state preserved (an open basket stays open and is
  still marked to market). Only a person can resume.
- Account drawdown limit: the open basket is closed and the robot STOPS until
  a person resumes it.
- Stale data (paper): no new positions until fresh data arrives.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import pandas as pd

from app.config import TIMEFRAMES, Settings
from app.engine.event_log import EventLog
from app.execution.order_intent import Fill, IntentType, OrderIntent
from app.execution.simulator import SimulationExecutor
from app.market.instruments import get_instrument
from app.market.market_engine import MarketEngine, MarketState
from app.market.providers.base import Tick
from app.paper.account import PaperAccount
from app.paper.positions import open_positions
from app.paper.trades import TradeLedger
from app.risk.risk_manager import RiskContext, RiskManager, session_of
from app.strategy.basket_manager import CompletedBasket
from app.strategy.position_sizing import describe as describe_sizing
from app.strategy.strategy import AdaptiveGridBasketStrategy, Event, StrategyView

STATUSES = ["ANALYZING", "WAITING", "ENTRY", "ADDING_POSITION", "MANAGING_BASKET", "TARGET_REACHED", "CLOSING",
            "COOLDOWN", "STOPPED"]


@dataclass
class EquityPoint:
    time: datetime
    equity: float
    balance: float
    floating: float
    positions: int
    lots: float = 0.0
    notional: float = 0.0
    margin: float = 0.0
    price: float = 0.0


class Robot:
    def __init__(self, settings: Settings, mode: str = "PAPER", precomputed: pd.DataFrame | None = None,
                 log: EventLog | None = None, log_analysis: bool = True, keep_fills: int | None = None):
        self.s, self.mode = settings, mode
        self.inst = get_instrument(settings.market.symbol)
        self.bar_seconds = TIMEFRAMES[settings.market.timeframe]
        self.market = MarketEngine(settings, precomputed)
        self.strategy = AdaptiveGridBasketStrategy(settings)
        self.account = PaperAccount(settings.risk.initial_capital)
        self.risk = RiskManager(settings, self.inst, self.account.dd)
        if mode == "PAPER" and settings.execution.mode in ("MT5_DEMO", "MT5_LIVE"):
            from app.execution.mt5_executor import MT5BridgeExecutor
            self.executor = MT5BridgeExecutor(self.inst, settings)
        else:
            self.executor = SimulationExecutor(self.inst, settings.execution)
        self.live = not getattr(self.executor, "simulated", True)
        self._broker_warned = False
        self._balance_synced = False
        self.ledger = TradeLedger(keep=keep_fills)
        self.log = log or EventLog()
        self.log_analysis = log_analysis
        self.bar = 0
        self.status = "WAITING"
        self.emergency: str | None = None
        self.halted: str | None = None
        self.data_ok, self.data_reason = True, ""
        self.last_mid: float | None = None
        self.last_tick: Tick | None = None
        self.equity_curve: list[EquityPoint] = []
        self.completed: list[CompletedBasket] = []
        self.peak_positions = 0

    # ------------------------------------------------------------------ status
    @property
    def stopped(self) -> str | None:
        return self.emergency or self.halted

    def _set_status(self, status: str, when: datetime, why: str = "") -> None:
        if status != self.status:
            prev, self.status = self.status, status
            routine = status == "ANALYZING" or (prev == "ANALYZING" and status == "WAITING")
            if (self.mode == "PAPER" and not routine) or status == "STOPPED":
                self.log.add(when, "STATUS", f"Robot status: {status}" + (f" ({why})" if why else ""))

    def _derive_status(self, when: datetime) -> None:
        st = self.strategy
        if self.stopped:
            self._set_status("STOPPED", when, self.stopped)
        elif st.pending_close:
            self._set_status("CLOSING", when)
        elif st.pending_add:
            self._set_status("ADDING_POSITION", when)
        elif st.pending_open:
            self._set_status("ENTRY", when)
        elif st.basket is not None:
            self._set_status("MANAGING_BASKET", when)
        elif self.bar < st.cooldown_until:
            self._set_status("COOLDOWN", when)
        else:
            self._set_status("WAITING", when)

    def _emit(self, when: datetime, events: list[Event]) -> None:
        for e in events:
            if e.type == "MARKET_ANALYZED" and not self.log_analysis:
                continue
            self.log.add(when, e.type, e.message, e.data)

    # ------------------------------------------------------------------ marking
    def _mark(self, when: datetime) -> None:
        b = self.strategy.basket
        lt = self.market.live or self.market.last_bar
        if b is None or lt is None:
            self.account.mark(0.0, 0.0, 0, 0.0, when)
            return
        fe = self.strategy.fe
        exit_px = fe.close_price(b.direction, lt.mid, lt.spread)
        pnl = b.pnl(exit_px, self.inst, lt.mid, self.s.execution.commission_per_lot_side)
        b.mark(pnl, lt.mid, self.inst)
        self.account.mark(pnl, self.inst.margin_usd(b.total_lots, lt.mid), b.n, b.total_lots, when)

    def _risk_ctx(self, price: float, when: datetime | None = None) -> RiskContext:
        b = self.strategy.basket
        when = when or (self.last_tick.time if self.last_tick else datetime.now(timezone.utc))
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        sess = session_of(when.astimezone(timezone.utc))
        opened = [c.opened_at for c in self.completed] + ([b.opened_at] if b else [])
        n_sess = sum(1 for t in opened if t is not None and session_of((t if t.tzinfo else t.replace(tzinfo=timezone.utc))
                                                                         .astimezone(timezone.utc)) == sess)
        streak, last_loss = 0, None
        for c in reversed(self.completed):
            if c.pnl > 0:
                break
            streak += 1
            last_loss = last_loss or c.closed_at
        pause_until = None
        if last_loss is not None:
            ll = last_loss if last_loss.tzinfo else last_loss.replace(tzinfo=timezone.utc)
            pause_until = ll + timedelta(hours=self.s.risk.loss_streak_pause_hours)
        broker = None
        if self.live:
            acc = self.executor.book.account_report()
            broker = float(acc["equity"]) if acc and acc.get("equity") else None
        return RiskContext(self.account.equity, price, b.n if b else 0, b.total_lots if b else 0.0,
                           b.last_pnl if b else 0.0, self.bar, self.strategy.cooldown_until, self.stopped, self.data_ok,
                           broker_equity=broker, session_trades=n_sess, session=sess, loss_streak=streak,
                           streak_pause_until=pause_until, now=when)

    # ------------------------------------------------------------------ order flow
    def _max_risk(self, equity: float | None) -> float | None:
        """The most a new trade may lose at its stop (the bridge checks it again with MT5's own figures)."""
        if equity is None and self.live:
            acc = self.executor.book.account_report()
            equity = float(acc["equity"]) if acc and acc.get("equity") else None
        return round(equity * self.s.risk.max_risk_percent / 100, 2) if equity else None

    def _submit(self, intents: list[OrderIntent], when: datetime, price: float) -> int:
        n = 0
        for it in intents:
            d = self.risk.check(it, self._risk_ctx(price, when))
            if not d.allowed:
                self._emit(when, self.strategy.on_reject(it, d))
                continue
            if d.lots is not None and it.type == IntentType.OPEN_BASKET:
                it.lots = d.lots                          # the risk manager decides the size, never the strategy
                cap = self.account.equity if not self.live else None
                it.meta = {**(it.meta or {}), "risk_usd": d.risk_usd,
                           "max_risk": self._max_risk(cap)}
                self.log.add(when, "RISK_APPROVED", f"Risk manager approved {it.direction}: {d.detail}",
                             {"lots": d.lots, "risk_usd": d.risk_usd})
            if it.type == IntentType.ADD_POSITION:
                self.log.add(when, "GRID_CHECK", f"Grid conditions checked: additional {it.direction} permitted "
                             f"({it.reason})", {"intent": it.to_dict()})
            self.log.add(when, "ORDER_INTENT", f"{it.type.value} {it.direction} {it.lots:g} lots sent to "
                         + (f"MT5 ({self.executor.account_type()} account) via the bridge" if self.live
                            else "the simulated executor"),
                         {"intent": it.to_dict()})
            self.executor.submit(it, when, it.trigger_price if it.trigger_price is not None else price)
            n += 1
        return n

    def _process(self, tick: Tick) -> list[Fill]:
        """Fills that became due; orders refused on the way (live execution) free the strategy to decide again."""
        fills = self.executor.process(tick)
        take = getattr(self.executor, "take_rejections", None)
        for it, why in (take() if take else []):
            self.strategy.on_cancel()
            self.log.add(tick.time, "ORDER_REJECTED", f"{it.type.value} {it.direction} {it.lots:g} lots NOT executed: "
                         f"{why}", {"intent": it.to_dict()})
        return fills

    def poll_executor(self) -> None:
        """Live execution: collect fills that arrived without a new tick, and notice a basket MT5 already closed
        (its protective stop, or closed by hand in MT5)."""
        if not self.live or self.last_tick is None:
            return
        tick = self.last_tick
        self._sync_balance(tick.time)
        self._apply(self._process(tick))
        b, st = self.strategy.basket, self.strategy
        flat = self.executor.broker_flat()
        if (b is None and flat is False and not st.pending_open and self.s.execution.adopt_mt5_positions
                and self.executor.settled() and not self.executor.pending()):
            if self._adopt(tick):
                self._derive_status(tick.time)
                return
        if b is not None and not (st.pending_close or st.pending_add) and flat:
            it = st.close_intent("BROKER_CLOSED", tick.time, "MT5 shows no SPARKZ position (protective stop or "
                                 "closed in MT5)")
            if it is not None:
                self.log.add(tick.time, "BROKER_CLOSED", f"{b.uid}: MT5 has no open SPARKZ position any more; the "
                             "basket is booked as closed at the current price")
                self._apply([self.executor.close_fill(it, tick)])
        elif (b is None and flat is False and not st.pending_open and not self._broker_warned
              and not self.s.execution.adopt_mt5_positions):
            self._broker_warned = True
            self.log.add(tick.time, "WARNING", "MT5 holds SPARKZ positions the robot is not managing (opened before "
                         "a restart?). Manage or close them in MT5.")
        self._derive_status(tick.time)

    def _sync_balance(self, when: datetime) -> None:
        """Once, before any trade: the robot's account starts from the MT5 account's balance."""
        if self._balance_synced or not self.s.execution.sync_mt5_balance:
            return
        acc = self.executor.book.account_report()
        if acc is None or not acc.get("balance"):
            return
        self._balance_synced = True
        if self.completed or self.strategy.basket is not None or self.ledger.to_list(1):
            return
        bal = float(acc["balance"])
        a = self.account
        a.initial_balance = a.balance = bal
        a.dd.peak, a.dd.max_drawdown_pct, a.dd.max_drawdown_usd, a.dd.day = bal, 0.0, 0.0, None
        self.log.add(when, "ACCOUNT_SYNCED", f"Robot account set to the MT5 balance: {bal:,.2f} "
                     f"{acc.get('currency', '')} ({'demo' if acc.get('demo') else 'REAL'} account)",
                     {"balance": bal, "currency": acc.get("currency", ""), "demo": bool(acc.get("demo"))})

    def _adopt(self, tick: Tick) -> bool:
        """SPARKZ positions open in MT5 while the robot holds none (a restart): take them over as one basket."""
        acc = self.executor.book.account_report() or {}
        pos = acc.get("positions") or []
        sides = {p["side"] for p in pos}
        if not pos or len(sides) != 1:
            if not self._broker_warned:
                self._broker_warned = True
                self.log.add(tick.time, "WARNING", "MT5 holds SPARKZ positions in both directions; not taken over. "
                             "Manage or close them in MT5.")
            return False
        side = sides.pop()
        fills = [Fill(-(k + 1), IntentType.OPEN_BASKET if k == 0 else IntentType.ADD_POSITION, self.inst.symbol,
                      side, float(p["volume"]), float(p["price_open"]), tick.mid, tick.spread, 0.0, 0.0, tick.time,
                      None, "taken over from MT5") for k, p in enumerate(sorted(pos, key=lambda p: p["ticket"]))]
        self._apply(fills)
        b = self.strategy.basket
        if b is not None and self.s.entry.mode.value == "ASSISTANT" and self.s.assistant.use_plan_exits:
            sl, tp = float(pos[0].get("sl") or 0), float(pos[0].get("tp") or 0)    # the levels set in MT5
            sign = 1 if side == "BUY" else -1
            if sl > 0 and (b.avg_entry - sl) * sign > 0:
                b.plan_stop = sl
            if tp > 0 and (tp - b.avg_entry) * sign > 0:
                b.plan_target = tp
        self.log.add(tick.time, "ADOPTED", f"Took over {len(pos)} SPARKZ position(s) open in MT5: {side} "
                     f"{sum(float(p['volume']) for p in pos):g} lots, average {b.avg_entry if b else 0:.2f}; the robot "
                     "now manages them (target and loss limit)", {"tickets": [p["ticket"] for p in pos]})
        return True

    def _apply(self, fills: list[Fill]) -> None:
        for f in fills:
            self.ledger.record(f)
            events, rec = self.strategy.on_fill(f, self.account.equity)
            self._emit(f.time, events)
            if rec is not None:
                self.account.realize(rec.pnl, f.time)
                self.completed.append(rec)
                self.log.add(f.time, "ACCOUNT_UPDATED", f"Balance {self.account.balance:.2f}, "
                             f"realized P&L {self.account.realized_pnl:+.2f}")
            b = self.strategy.basket
            if b is not None:
                self.peak_positions = max(self.peak_positions, b.n)
            self._mark(f.time)

    # ------------------------------------------------------------------ inputs
    def warm_up(self, candles: pd.DataFrame) -> None:
        """Paper start: load closed history (counts as bars already seen; no trading on them)."""
        st = self.market.load_history(candles)
        if st is not None:
            self.log.add(st.timestamp, "MARKET_DATA", f"Loaded {len(self.market.candles)} closed candles; "
                         f"last {st.timestamp:%Y-%m-%d %H:%M} UTC, regime {st.regime}")

    def process_bar_close(self, candle, index: int | None = None) -> MarketState | None:
        st = self.market.on_candle_close(candle, index)
        if st is None:
            return None
        self.bar += 1
        when = st.timestamp + timedelta(seconds=self.bar_seconds)
        self._mark(when)
        a = self.account
        self.equity_curve.append(EquityPoint(when, a.equity, a.balance, a.floating_pnl, a.open_positions, a.open_lots,
                                             self.inst.notional_usd(a.open_lots, st.close), a.used_margin, st.close))
        if self.stopped:
            self._derive_status(when)
            return st
        if self.strategy.basket is None and not self.strategy.pending_open:
            self._set_status("ANALYZING", when)
        intents, events = self.strategy.on_bar(st, self.bar, StrategyView(a.equity, self.data_ok), when)
        self._emit(when, events)
        self._submit(intents, when, st.close)
        self._derive_status(when)
        return st

    def process_tick(self, tick: Tick) -> None:
        st = self.market.on_tick(tick)
        self.last_tick = tick
        if self.live:
            self.executor.last_quote = tick
        if st is None:
            return
        prev = self.last_mid if self.last_mid is not None else tick.mid
        self._apply(self._process(tick))          # orders that became due
        self._mark(tick.time)
        if not self.halted and self.risk.check_account(self.account.equity) == "CLOSE_AND_HALT":
            self._halt(tick.time)
            self._apply(self._process(tick))
        if self.stopped:
            self.last_mid = tick.mid
            self._derive_status(tick.time)
            return
        view = StrategyView(self.account.equity, self.data_ok)
        for _ in range(4 * self.s.risk.max_positions + 4):
            intents, events = self.strategy.on_tick(st, prev, view)
            self._emit(tick.time, events)
            if not intents:
                break
            if not self._submit(intents, tick.time, tick.mid):
                # refused (an add, never a close): the strategy has recorded the refusal, so asking
                # again evaluates the rest of the path, e.g. a loss limit beyond the refused add
                continue
            fills = self._process(tick)
            if not fills:
                break           # delayed execution: fills arrive on a later tick
            self._apply(fills)
            prev = fills[-1].reference_mid
            view = StrategyView(self.account.equity, self.data_ok)
        self.last_mid = tick.mid
        self._derive_status(tick.time)

    # ------------------------------------------------------------------ controls
    def _halt(self, when: datetime) -> None:
        dd = self.account.dd.current_pct(self.account.equity)
        self.halted = f"account drawdown {dd:.1f}% reached the {self.s.risk.max_account_drawdown_percent}% limit"
        self.log.add(when, "HALT", f"ACCOUNT DRAWDOWN LIMIT: {self.halted}. Closing the basket and stopping the robot.")
        it = self.strategy.close_intent("ACCOUNT_DRAWDOWN", when, "account drawdown limit")
        if it is not None:
            self.executor.submit(it, when)
        self._set_status("STOPPED", when, self.halted)

    def emergency_stop(self, reason: str = "STOP ROBOT pressed", when: datetime | None = None) -> None:
        when = when or (self.last_tick.time if self.last_tick else datetime.now(timezone.utc))
        if self.emergency:
            return
        self.emergency = reason
        cancelled = self.executor.cancel_all()
        self.strategy.on_cancel()
        self.log.add(when, "EMERGENCY_STOP", f"EMERGENCY STOP: {reason}. New entries, grid expansion and strategy "
                     f"processing stopped; {len(cancelled)} pending order(s) cancelled; positions preserved.",
                     {"cancelled": [i.to_dict() for i in cancelled]})
        self._set_status("STOPPED", when, reason)

    def resume(self, when: datetime | None = None) -> None:
        """A person decides to restart after an emergency stop or a drawdown halt."""
        when = when or (self.last_tick.time if self.last_tick else datetime.now(timezone.utc))
        was = self.stopped
        self.emergency = None
        if self.halted:
            self.halted = None
            self.account.dd.peak = self.account.equity     # the drawdown limit restarts from here
        self.log.add(when, "RESUMED", f"Robot resumed by the user (was: {was})")
        self._derive_status(when)

    def close_basket_manually(self, when: datetime | None = None) -> bool:
        when = when or (self.last_tick.time if self.last_tick else datetime.now(timezone.utc))
        it = self.strategy.close_intent("MANUAL", when, "closed by the user")
        if it is None:
            return False
        self.log.add(when, "MANUAL_CLOSE", f"User asked to close {it.basket_id}")
        self.executor.submit(it, when)
        if self.last_tick is not None:
            self._apply(self._process(self.last_tick))
        self._derive_status(when)
        return True

    def set_data_status(self, ok: bool, reason: str, when: datetime) -> None:
        if ok != self.data_ok:
            self.data_ok, self.data_reason = ok, reason
            self.log.add(when, "DATA_OK" if ok else "DATA_STALE",
                         ("Market data fresh again: " if ok else "MARKET DATA STALE, new entries blocked: ") + reason)

    # ------------------------------------------------------------------ dashboard
    def snapshot(self) -> dict:
        lt = self.market.live or self.market.last_bar
        b = self.strategy.basket
        fe = self.strategy.fe
        basket = None
        if b is not None and lt is not None:
            basket = b.status(fe.close_price(b.direction, lt.mid, lt.spread), lt.mid, lt.atr or 0.0, self.inst,
                              fe.half_cost(lt.spread), self.s.execution.commission_per_lot_side)
        a = self.strategy.last_analysis
        d = self.strategy.last_decision
        return {
            "mode": self.mode, "environment": self.s.environment.value, "live_trading_enabled": False,
            "execution": self.executor.describe() if self.live else {"kind": "SIMULATION"},
            "strategy": self.strategy.name, "video_style_mode": self.s.video_style_mode, "preset": self.s.name,
            "status": self.status, "emergency_stop": self.emergency, "halted": self.halted,
            "data_ok": self.data_ok, "data_reason": self.data_reason, "bar": self.bar,
            "market": lt.to_dict() if lt else None,
            "analysis": a.to_dict() if a else None,
            "signal": {"action": d.action, "reasons": d.reasons} if d else None,
            "basket": basket,
            "positions": open_positions(b, fe.close_price(b.direction, lt.mid, lt.spread), lt.mid, self.inst)
            if b and lt else [],
            "account": self.account.snapshot(),
            "pending_orders": [i.to_dict() for i in self.executor.pending()],
            "completed_baskets": len(self.completed),
            "sizing": describe_sizing(self.s.sizing, self.s.risk.max_positions, self.inst),
            "high_risk_settings": self.s.high_risk,
            "indicators": self.indicators(),
            "trade_rules": self.trade_rules(),
        }

    def indicators(self) -> dict | None:
        """EMA/RSI/MACD/ATR/Bollinger/support-resistance on the robot's closed candles (cached per candle)."""
        c = self.market.candles
        if c is None or len(c) < 60:
            return None
        key = (len(c), str(c["timestamp"].iloc[-1]))
        if getattr(self, "_ind_key", None) != key:
            from app.market.indicator_table import table
            try:
                self._ind = table(c.tail(400))
            except Exception:
                self._ind = None
            self._ind_key = key
        return self._ind

    def trade_rules(self) -> dict:
        """The risk rules as they stand now (shown in the phone app)."""
        r = self.s.risk
        ctx = self._risk_ctx(self.last_tick.mid if self.last_tick else 0.0)
        paused = (r.max_consecutive_losses and ctx.loss_streak >= r.max_consecutive_losses and ctx.streak_pause_until
                  and ctx.now < ctx.streak_pause_until)
        return {"risk_percent": r.risk_percent, "max_risk_percent": r.max_risk_percent,
                "max_trades_per_session": r.max_trades_per_session, "session": ctx.session,
                "session_trades": ctx.session_trades, "max_consecutive_losses": r.max_consecutive_losses,
                "loss_streak": ctx.loss_streak,
                "paused_until": ctx.streak_pause_until.isoformat() if paused else None}
