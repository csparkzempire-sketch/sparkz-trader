"""
Hybrid strategy selector ("INTELLIGENT HYBRID" mode). For a market at a moment it decides which strategy may act:
TREND_FOLLOWING, SCALPING, RANGE_STRATEGY or NO_TRADE, records why (every decision is stored in
strategy_decisions), and gives the robots a gate. It never sizes, opens or closes a trade: the risk manager keeps
the final say, and every existing check (news, account guard, margin, total risk, direction) still runs after it.

Order of checks (any one gives NO_TRADE for the strategy asked about):
  1. data          the candles must be trustworthy (app/hybrid/regime.data_problem)
  2. eligibility   the strategy must be allowed on this account: VALIDATED anywhere; PROVISIONALLY_VALIDATED and
                   DEMO_ONLY on demo / simulation; SHADOW never executed; RESEARCH_ONLY in simulation only
                   (app/hybrid/eligibility.py). Only VALIDATED is live-eligible.
  3. account       the account guard / risk checks must have no problem (daily loss, drawdown)
  4. news          RESTRICTED (inside a high-impact news window) = NEWS_RISK
  5. spread        the spread may not exceed SPREAD_MAX_SHARE (10 %) of the planned risk to the stop
  6. regime        for short-term strategies (scalping, range): only in a fitting, calm regime. For the validated
                   daily robots the regime is ADVISORY ONLY: tested on their 925 trades (report section 30), every
                   regime filter cut total profit by more than half in- and out-of-sample, so it never blocks them.

HYBRID_MODE=off switches the gate off for demo and simulation accounts only (decisions are still recorded). On a
REAL account the eligibility rule always applies, whatever the mode: off can never let a strategy that is not
VALIDATED trade real money.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone

import pandas as pd

from app.assistant.context import build
from app.hybrid import eligibility as elig
from app.hybrid.regime import DIRECTION, classify, data_problem

SPREAD_MAX_SHARE = 0.10
SHORT_TERM_OK = {"SCALPING": {"STRONG_BULLISH", "STRONG_BEARISH", "WEAK_BULLISH", "WEAK_BEARISH"},
                 "RANGE_STRATEGY": {"RANGING"}}


def account_mode(book) -> str:
    acc = book.account_report() if book is not None else None
    if not acc:
        return "simulation"
    return "demo" if acc.get("demo") else "real"


class HybridSelector:
    def __init__(self, Session=None, news=None, guard=None, clock=lambda: datetime.now(timezone.utc), env=os.environ):
        self.Session, self.news, self.guard, self.clock = Session, news, guard, clock
        self.mode = env.get("HYBRID_MODE", "on").strip().lower()     # on | off (off: decisions recorded, no gate)
        self.recent: list[dict] = []

    # ------------------------------------------------------------------ the decision
    def decide(self, symbol: str, timeframe: str, candles: pd.DataFrame | None, *, spread: float = 0.0,
               account: str = "simulation", proposed: str = "TREND_FOLLOWING", side: str | None = None,
               plan: dict | None = None, now: pd.Timestamp | None = None, record: bool = True,
               source: str = "") -> dict:
        now = now if now is not None else pd.Timestamp(self.clock())
        problem = data_problem(candles, timeframe, now)
        reg = {"regime": "UNCERTAIN", "direction": 0, "evidence": [f"data problem: {problem}"], "data_ok": False}
        ctx = None
        news = {"mode": "NORMAL", "reason": "news monitor not connected"}
        if self.news is not None:
            try:
                news = self.news.mode(symbol)
            except Exception as e:
                news = {"mode": "NORMAL", "reason": f"news monitor error: {type(e).__name__}"}
        if problem is None:
            ctx = build(candles.reset_index(drop=True), timeframe)
            reg = classify(ctx, len(ctx.f) - 1, news.get("mode", "NORMAL"))
        regime = reg["regime"]
        reg_list = elig.registry(symbol, timeframe)
        risk_problem = None
        if self.guard is not None and getattr(self.guard, "account", None) is not None:
            risk_problem = self.guard.account.problem()
        rejected, reasons = [], []
        chosen = None
        order = [proposed] + [s["strategy"] for s in reg_list if s["strategy"] not in (proposed, "POSITION_INCREASING")]
        for name in order:
            st = next(s for s in reg_list if s["strategy"] == name)
            why = self._why_not(name, st, account, problem, risk_problem, news, regime, reg, side, spread, plan)
            if why:
                rejected.append({"strategy": name, "status": st["status"], "why": why})
            elif chosen is None and name == proposed:
                chosen = name
                reasons = self._why_yes(name, st, regime, reg, side)
            elif chosen is None:
                rejected.append({"strategy": name, "status": st["status"], "why": f"not the strategy asked for ({proposed})"})
        rejected.append({"strategy": "POSITION_INCREASING", "status": "RESEARCH_ONLY",
                         "why": "research only: blocked in MT5 execution; never increases lots after a loss"})
        decision = {
            "time": now.isoformat(), "symbol": symbol, "timeframe": timeframe, "account": account,
            "selected": chosen or "NO_TRADE", "proposed": proposed, "side": side, "regime": regime,
            "regime_evidence": reg["evidence"], "reasons": reasons or [r["why"] for r in rejected if r["strategy"] == proposed],
            "rejected": rejected,
            "news": {"mode": news.get("mode"), "reason": news.get("reason"), "event": (news.get("event") or {}).get("title")},
            "risk": {"account_guard": risk_problem or "ok", "spread": spread,
                     "spread_share_of_risk": self._spread_share(spread, plan)},
            "invalidation": self._invalidation(ctx, reg, side, plan, news),
            "evidence": next(s for s in reg_list if s["strategy"] == proposed)["evidence"],
            "source": source,
        }
        if record:
            self._record(decision)
        return decision

    def gate(self, *args, **kwargs) -> str | None:
        """None when the selector lets the proposed strategy act, else why not (for the robots)."""
        d = self.decide(*args, **kwargs)
        if d["selected"] != "NO_TRADE":
            return None
        if self.mode == "off":
            if d["account"] != "real":
                return None
            st = elig.status_of(d["proposed"], d["symbol"], d["timeframe"])
            if elig.may_execute(st["status"], "real"):
                return None                      # off: only the eligibility rule is kept on real accounts
            return (f"hybrid selector (mode off, real account): {d['proposed']} is {st['status']}, "
                    "not live-eligible")
        return "hybrid selector: NO_TRADE - " + "; ".join(d["reasons"][:2])

    # ------------------------------------------------------------------ rules
    @staticmethod
    def _spread_share(spread: float, plan: dict | None) -> float | None:
        if not plan or plan.get("entry") is None or plan.get("stop") is None:
            return None
        risk = abs(float(plan["entry"]) - float(plan["stop"]))
        return round(spread / risk, 3) if risk > 0 else None

    def _why_not(self, name, st, account, problem, risk_problem, news, regime, reg, side, spread, plan) -> str | None:
        if problem:
            return f"invalid market data: {problem}"
        if not elig.may_execute(st["status"], account):
            failed = "; ".join((st["evidence"] or {}).get("failed", [])[:2]) or "not validated"
            return f"{st['status']} on a {account} account ({failed})"
        if risk_problem:
            return risk_problem
        if news.get("mode") == "RESTRICTED":
            return f"NEWS_RISK: {news.get('reason')}"
        share = self._spread_share(spread, plan)
        if share is not None and share > SPREAD_MAX_SHARE:
            return f"spread is {100 * share:.0f}% of the risk to the stop (limit {100 * SPREAD_MAX_SHARE:.0f}%)"
        if name in SHORT_TERM_OK:
            if regime not in SHORT_TERM_OK[name]:
                return f"{name.lower().replace('_', ' ')} only in {', '.join(sorted(SHORT_TERM_OK[name]))}; now {regime}"
            if name == "SCALPING" and side and DIRECTION.get(regime) != (1 if side == "BUY" else -1):
                return f"scalping {side} against a {regime} market"
        return None

    @staticmethod
    def _why_yes(name, st, regime, reg, side) -> list[str]:
        ev = st["evidence"] or {}
        out = []
        if st["status"] == "VALIDATED":
            out.append(f"validated: {ev.get('trades')} trades {ev.get('period', '')}, {ev.get('avg_r'):+.3f}R per trade "
                       f"after costs, out-of-sample {ev.get('oos_avg_r'):+.3f}R, {ev.get('positive_windows')} positive "
                       f"3-year windows, max drawdown {ev.get('max_drawdown_r')}R")
            for c in ev.get("caveats") or []:
                out.append(f"caveat: {c}")
        elif st["status"] == "PROVISIONALLY_VALIDATED":
            out.append(f"provisionally validated (demo / research only, not live): {ev.get('trades')} trades "
                       f"{ev.get('period', '')}, {ev.get('avg_r'):+.3f}R per trade after spread, conservative t "
                       f"{ev.get('conservative_t')}, out-of-sample {ev.get('oos_avg_r'):+.3f}R")
            for b in (st.get("promotion") or {}).get("blockers", [])[:4]:
                out.append(f"not yet VALIDATED - {b}")
            for c in ev.get("caveats") or []:
                out.append(f"caveat: {c}")
        else:
            out.append(f"{st['status']}: allowed here for research only; not validated ({'; '.join(ev.get('failed', [])[:1])})")
        if name == "TREND_FOLLOWING":
            d = DIRECTION.get(regime)
            out.append(f"regime {regime} (advisory: the regime never blocks this robot - it earned in every regime "
                       "in history, most in RANGING)")
            if side and d and d != (1 if side == "BUY" else -1):
                out.append(f"note: the robot's {side} goes against the {regime} regime")
        else:
            out.append(f"regime {regime} fits {name.lower().replace('_', ' ')}")
        return out

    @staticmethod
    def _invalidation(ctx, reg, side, plan, news) -> list[str]:
        out = []
        if plan and plan.get("stop") is not None:
            out.append(f"price reaches the stop loss {plan['stop']}")
        if ctx is not None and reg.get("data_ok"):
            i = len(ctx.f) - 1
            sh, sl = ctx.st["sh"].iat[i], ctx.st["sl"].iat[i]
            d = 1 if side == "BUY" else -1 if side == "SELL" else DIRECTION.get(reg["regime"], 0)
            if d == 1 and pd.notna(sl):
                out.append(f"a candle closes below the last swing low {float(sl):.5g} (change of character)")
            if d == -1 and pd.notna(sh):
                out.append(f"a candle closes above the last swing high {float(sh):.5g} (change of character)")
            out.append("ATR rises to 1.8 x its normal level (HIGH_VOLATILITY)")
        out.append("a high-impact news window for this market starts (NEWS_RISK)")
        out.append("the account guard reaches its daily loss or drawdown limit")
        return out

    # ------------------------------------------------------------------ records
    def _record(self, d: dict) -> None:
        self.recent = (self.recent + [d])[-200:]
        if self.Session is None:
            return
        from app.hybrid.models import StrategyDecision
        try:
            with self.Session() as s:
                s.add(StrategyDecision(time=self.clock(), symbol=d["symbol"], timeframe=d["timeframe"],
                                       account=d["account"], proposed=d["proposed"], selected=d["selected"],
                                       regime=d["regime"], side=d["side"], source=d["source"],
                                       detail=json.loads(json.dumps(d, default=str))))
                s.commit()
        except Exception:
            pass                                     # a failed record never blocks trading decisions

    def history(self, limit: int = 50, symbol: str | None = None) -> list[dict]:
        if self.Session is None:
            return [d for d in self.recent if symbol is None or d["symbol"] == symbol][-limit:][::-1]
        from sqlalchemy import select

        from app.hybrid.models import StrategyDecision
        with self.Session() as s:
            q = select(StrategyDecision).order_by(StrategyDecision.time.desc()).limit(limit)
            if symbol:
                q = q.where(StrategyDecision.symbol == symbol)
            return [r.detail for r in s.scalars(q)]
