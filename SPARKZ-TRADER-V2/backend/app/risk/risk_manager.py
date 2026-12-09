"""
Risk manager: a pre-trade gate between the strategy and execution.

Strategy -> OrderIntent -> RiskManager.check -> ExecutionAdapter

Every OPEN_BASKET and ADD_POSITION intent must pass; CLOSE intents are never
blocked (reducing risk is always allowed). Refusal codes, in check order:

  STOPPED          emergency stop or account-drawdown halt active
  DATA_STALE       market data is stale (no new risk on old prices)
  POSITION_LIMIT   basket already holds max_positions (hard ceiling in config)
  BASKET_DRAWDOWN  basket floating loss beyond max_basket_drawdown_usd: stop adding
  DAILY_LOSS       today's loss >= max_daily_loss_percent
  COOLDOWN         new baskets only, during the post-close cooldown
  EXPOSURE         notional after the fill / equity > max_exposure_leverage
  MARGIN           margin after the fill / equity > max_margin_usage_percent
  NO_EQUITY        equity at or below zero

For the trading robot (entry mode ASSISTANT), a new trade also needs:

  SESSION_LIMIT    at most risk.max_trades_per_session trades opened in this session (UTC: Asia 00-07, London
                   07-12, New York 12-21, late 21-24)
  LOSS_STREAK      after risk.max_consecutive_losses losing trades in a row, no new trade for
                   risk.loss_streak_pause_hours
  NO_STOP          no stop loss: never trade without one (no plan stop: the basket loss limit is the stop)
  RISK_TOO_HIGH    the LOT SIZE comes from the CURRENT equity (MT5's when trading through the bridge): the lots that
                   lose risk.risk_percent of it at the stop loss, rounded DOWN to the lot step. If even the
                   smallest lot would lose more than risk.max_risk_percent, the trade is skipped. Lots are never
                   raised after a loss (no martingale): only the equity and the stop distance decide them.

`check_account` runs on every tick: at max_account_drawdown_percent below the
equity peak it returns CLOSE_AND_HALT, and the robot closes the basket and stops
(fail closed) until a person resumes it.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.config import HARD_MAX_POSITIONS, Settings
from app.execution.order_intent import IntentType, OrderIntent
from app.market.instruments import Instrument
from app.risk.drawdown import DrawdownTracker
from app.risk.exposure import leverage
from app.risk.margin import margin_usage_pct


@dataclass
class RiskDecision:
    allowed: bool
    code: str = "OK"
    detail: str = ""
    lots: float | None = None          # the lot size set by the risk manager (None: unchanged)
    risk_usd: float | None = None      # money lost at the stop with those lots


@dataclass
class RiskContext:
    equity: float
    price: float
    basket_positions: int
    basket_lots: float
    basket_floating_pnl: float
    bar: int
    cooldown_until_bar: int
    stopped: str | None
    data_ok: bool
    broker_equity: float | None = None     # MT5 equity (trading through the bridge): used for the lot size
    session_trades: int = 0                # trades opened in the current session
    session: str = ""
    loss_streak: int = 0                   # losing trades in a row, newest first
    streak_pause_until: object = None      # datetime: no new trade before (after a losing streak)
    now: object = None                     # datetime of the decision


SESSIONS = (("Asia", 0, 7), ("London", 7, 12), ("New York", 12, 21), ("late", 21, 24))


def session_of(t) -> str:
    """'2026-12-02 London' for a UTC datetime."""
    h = t.hour
    name = next(n for n, a, b in SESSIONS if a <= h < b)
    return f"{t.date().isoformat()} {name}"


class RiskManager:
    def __init__(self, settings: Settings, inst: Instrument, tracker: DrawdownTracker):
        self.s, self.inst, self.dd = settings, inst, tracker
        self.risk_scale_fn = None       # (symbol) -> (scale <= 1, reason): the news risk monitor's CAUTION mode

    @property
    def max_positions(self) -> int:
        return min(self.s.risk.max_positions, HARD_MAX_POSITIONS)

    def check(self, intent: OrderIntent, ctx: RiskContext) -> RiskDecision:
        if intent.type == IntentType.CLOSE_BASKET:
            return RiskDecision(True)
        r = self.s.risk
        if ctx.stopped:
            return RiskDecision(False, "STOPPED", ctx.stopped)
        if not ctx.data_ok:
            return RiskDecision(False, "DATA_STALE", "market data is stale: no new positions")
        if intent.type == IntentType.ADD_POSITION:
            if ctx.basket_positions >= self.max_positions:
                return RiskDecision(False, "POSITION_LIMIT", f"basket holds {ctx.basket_positions} of max {self.max_positions}")
            if r.max_basket_drawdown_usd is not None and -ctx.basket_floating_pnl >= r.max_basket_drawdown_usd:
                return RiskDecision(False, "BASKET_DRAWDOWN",
                                    f"floating loss {-ctx.basket_floating_pnl:.2f} >= {r.max_basket_drawdown_usd:.2f} USD")
        if ctx.equity <= 0:
            return RiskDecision(False, "NO_EQUITY", "equity at or below zero")
        if self.dd.daily_loss_pct(ctx.equity) >= r.max_daily_loss_percent:
            return RiskDecision(False, "DAILY_LOSS", f"daily loss {self.dd.daily_loss_pct(ctx.equity):.2f}% "
                                f">= {r.max_daily_loss_percent}%")
        if intent.type == IntentType.OPEN_BASKET and ctx.bar < ctx.cooldown_until_bar:
            return RiskDecision(False, "COOLDOWN", f"cooldown until bar {ctx.cooldown_until_bar}")
        sized: RiskDecision | None = None
        if intent.type == IntentType.OPEN_BASKET and self.s.entry.mode.value == "ASSISTANT":
            rule = self.trade_rules(intent, ctx)
            if not rule.allowed:
                return rule
            sized = rule
        lots = sized.lots if sized is not None and sized.lots is not None else intent.lots
        lots_after = ctx.basket_lots + lots
        lev = leverage(lots_after, ctx.price, ctx.equity, self.inst)
        if lev > r.max_exposure_leverage:
            return RiskDecision(False, "EXPOSURE", f"leverage would be {lev:.1f}x > {r.max_exposure_leverage}x")
        mu = margin_usage_pct(lots_after, ctx.price, ctx.equity, self.inst)
        if mu > r.max_margin_usage_percent:
            return RiskDecision(False, "MARGIN", f"margin use would be {mu:.1f}% > {r.max_margin_usage_percent}%")
        return sized or RiskDecision(True)

    def trade_rules(self, intent: OrderIntent, ctx: RiskContext) -> RiskDecision:
        """Session limit, losing streak, stop loss required, and the lot size from the current equity."""
        r = self.s.risk
        if ctx.session_trades >= r.max_trades_per_session:
            return RiskDecision(False, "SESSION_LIMIT", f"{ctx.session_trades} trades already opened this session "
                                f"({ctx.session}); limit {r.max_trades_per_session}")
        if (r.max_consecutive_losses and ctx.loss_streak >= r.max_consecutive_losses and ctx.streak_pause_until
                and ctx.now is not None and ctx.now < ctx.streak_pause_until):
            return RiskDecision(False, "LOSS_STREAK", f"{ctx.loss_streak} losing trades in a row: no new trade until "
                                f"{ctx.streak_pause_until:%Y-%m-%d %H:%M} UTC")
        exits = (intent.meta or {}).get("exits")
        equity = ctx.broker_equity if ctx.broker_equity else ctx.equity
        if r.risk_percent <= 0:
            return RiskDecision(True)
        if not exits or exits.get("stop") is None:
            # no usable plan stop: the robot's own basket loss limit is the stop (closed there, and a protective stop
            # is set in MT5); the preset's lots stay, the loss limit must fit under the maximum
            limit = r.max_basket_loss_usd if r.max_basket_loss_usd else equity * r.max_basket_loss_percent / 100
            if not limit or limit <= 0:
                return RiskDecision(False, "NO_STOP", "no stop loss and no loss limit: no trade without one")
            cap = equity * r.max_risk_percent / 100
            if limit > cap + 1e-9:
                return RiskDecision(False, "RISK_TOO_HIGH", f"the loss limit {limit:,.2f} is {100 * limit / equity:.2f}% "
                                    f"of equity {equity:,.2f}, above the {r.max_risk_percent:g}% maximum: trade skipped")
            return RiskDecision(True, "OK", f"{intent.lots:g} lot, stop = the loss limit {limit:,.2f} "
                                f"({100 * limit / equity:.2f}% of equity)", lots=intent.lots, risk_usd=round(limit, 2))
        dist = abs(ctx.price - float(exits["stop"]))
        per_lot = self.inst.contract_size * dist                       # money lost per 1.00 lot at the stop
        if per_lot <= 0:
            return RiskDecision(False, "NO_STOP", "the stop loss is at the entry price")
        step, lo = self.inst.lot_step, self.inst.min_lot
        pct, news = r.risk_percent, None
        if self.risk_scale_fn is not None:
            try:
                scale, news = self.risk_scale_fn(intent.symbol)
            except Exception:
                scale, news = 1.0, None
            pct = r.risk_percent * min(1.0, max(0.0, scale))        # the news can only make a trade smaller
        lots = int(equity * pct / 100 / per_lot / step + 1e-9) * step
        why = f"{pct:g}% of equity {equity:,.2f}" + (f" ({news})" if news else "")
        if lots < lo and news:
            return RiskDecision(False, "NEWS_CAUTION", f"{news}: even {lo:g} lot would risk more than the reduced "
                                f"{pct:g}% - trade skipped")
        if lots < lo:
            lots = lo
            why = f"smallest lot (the {r.risk_percent:g}% target is below {lo:g} lot)"
        risk = lots * per_lot
        cap = equity * r.max_risk_percent / 100
        if risk > cap + 1e-9:
            return RiskDecision(False, "RISK_TOO_HIGH", f"{lots:g} lot would lose {risk:,.2f} at the stop "
                                f"({dist:.2f} away) = {100 * risk / equity:.2f}% of equity {equity:,.2f}, above the "
                                f"{r.max_risk_percent:g}% maximum: trade skipped")
        return RiskDecision(True, "OK", f"{lots:g} lot from {why}: loses {risk:,.2f} at the stop "
                            f"({100 * risk / equity:.2f}% of equity)", lots=round(lots, 8), risk_usd=round(risk, 2))

    def check_account(self, equity: float) -> str | None:
        if self.dd.current_pct(equity) >= self.s.risk.max_account_drawdown_percent:
            return "CLOSE_AND_HALT"
        return None
