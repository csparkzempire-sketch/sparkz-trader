"""
Total risk limit: the most the whole MT5 account can lose at once if every open SPARKZ trade hits its stop loss.

  open risk = the gold robot's basket: its loss down to its stop loss (the plan's, or its loss limit)
            + every trade of the multi-market robot sent to MT5 or open: its planned risk (APPROVAL_RISK)

A new trade is refused when open risk + its own risk would go above TOTAL_RISK_PERCENT of the MT5 equity (default
3 %; 0 or "off" disables). Checked before the gold robot's opening orders and before every approval, manual or
automatic. Closing a trade is never blocked. The daily loss stop (LIVE_DAILY_LOSS_PERCENT) is separate: it looks at
losses already made today; this looks at losses still possible.
"""

from __future__ import annotations

import os


def total_risk_percent(env=os.environ) -> float:
    raw = env.get("TOTAL_RISK_PERCENT", "3").strip().lower()
    if raw in ("off", "none", "false", ""):
        return 0.0
    try:
        return max(0.0, min(100.0, float(raw)))
    except ValueError:
        return 3.0


class PortfolioRisk:
    def __init__(self, percent: float, book, robot_fn=lambda: None, approvals_fn=lambda: None):
        self.percent, self.book = percent, book
        self.robot_fn, self.approvals_fn = robot_fn, approvals_fn

    # ------------------------------------------------------------------ measuring
    def equity(self) -> float | None:
        acc = self.book.account_report()
        if acc and acc.get("equity"):
            return float(acc["equity"])
        r = self.robot_fn()
        return float(r.account.equity) if r is not None else None

    def robot_risk(self) -> float:
        """Loss of the gold robot's open basket if it reached its stop loss now."""
        r = self.robot_fn()
        if r is None:
            return 0.0
        b = r.strategy.basket
        if b is None:
            return 0.0
        t = r.last_tick
        mid = t.mid if t is not None else b.avg_entry
        st = r.strategy
        try:
            stop = b.stop_exit_price(st.inst, mid, st.comm)
            return max(0.0, -b.pnl(stop, st.inst, mid, st.comm))
        except Exception:
            return float(b.loss_limit_usd)

    def items(self) -> list[dict]:
        out = []
        r = self.robot_fn()
        if r is not None and r.strategy.basket is not None:
            b = r.strategy.basket
            out.append({"source": "gold robot", "symbol": r.inst.symbol, "side": b.direction,
                        "risk": round(self.robot_risk(), 2)})
        m = self.approvals_fn()
        if m is not None:
            for p in list(m.proposals.values()):
                if p.get("status") in ("SENT", "OPEN", "CLOSING"):
                    out.append({"source": "multi-market robot", "symbol": p["symbol"], "side": p["side"],
                                "risk": float(p.get("risk_per_trade") or m.cfg.risk), "id": p["id"]})
        return out

    def open_risk(self) -> float:
        return round(sum(i["risk"] for i in self.items()), 2)

    # ------------------------------------------------------------------ the check
    def check(self, new_risk: float, what: str) -> str | None:
        """None when `what` (risking `new_risk`) fits under the limit, else the reason it does not."""
        if not self.percent:
            return None
        eq = self.equity()
        if not eq or eq <= 0:
            return None                                # no equity known yet: the other checks decide
        cap = eq * self.percent / 100
        now = self.open_risk()
        if now + new_risk > cap + 1e-9:
            return (f"total risk limit: open trades could lose {now:,.2f} at their stop losses; {what} adds "
                    f"{new_risk:,.2f}, above {self.percent:g}% of the equity ({cap:,.2f}). Wait for a trade to close, "
                    f"lower the risk per trade, or raise TOTAL_RISK_PERCENT")
        return None

    def robot_intent_risk(self, intent) -> float:
        """What a new basket of the gold robot risks: to the plan's stop loss, else its loss limit."""
        r = self.robot_fn()
        if r is None:
            return 0.0
        st = r.strategy
        ex = (intent.meta or {}).get("exits")
        t = r.last_tick
        if ex and t is not None:
            entry = t.ask if intent.direction == "BUY" else t.bid
            return abs(entry - ex["stop"]) * st.inst.usd_per_price_unit(intent.lots, t.mid)
        s = r.s.risk
        eq = r.account.equity
        loss = eq * s.max_basket_loss_percent / 100
        return min(loss, s.max_basket_loss_usd) if s.max_basket_loss_usd is not None else loss

    def check_robot_intent(self, intent) -> str | None:
        return self.check(self.robot_intent_risk(intent), f"this {intent.direction} {intent.symbol} trade")

    def snapshot(self) -> dict:
        eq = self.equity()
        cap = None if not self.percent or not eq else round(eq * self.percent / 100, 2)
        now = self.open_risk()
        return {"percent": self.percent, "equity": eq, "cap": cap, "open_risk": now,
                "used_pct": None if not cap else round(100 * now / cap, 1), "items": self.items()}
