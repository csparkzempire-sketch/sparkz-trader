"""
Common risk authorisation - ONE interface over the existing controls, used by SUMI to check a proposed trade
(dry run: it never sends an order and never changes a robot). Each check reports PASS / FAIL / NOT_CHECKED with the
reason; the proposal is authorised only when no check fails and the account / eligibility checks pass.

  emergency        control pause / emergency stop (STATE._intel_stopped)
  account          an MT5 account is reported; a real account is refused (LIVE is locked); DEMO AUTO stays disabled
  eligibility      hybrid eligibility: may_execute(status, account) for the proposing strategy
  drawdown         the account guard (daily loss / drawdown) - STATE._intel_guard
  news             news risk monitor: RESTRICTED refuses
  spread           spread <= 20 % of the setup ATR
  slippage         assumed slippage <= 10 % of the stop distance
  sizing / risk    app.quant.sizing from the EXACT broker spec: RISK_TOO_HIGH when even the minimum lot loses more
                   than max_risk_percent; never forced
  margin           required margin within the free margin
  exposure         the total-risk limit (PortfolioRisk.check) across open trades
  direction        BUY-only / SELL-only mode and the margin-level guard (TradeGuard.check)
The existing robots keep their own checks (gold robot: RiskManager + selector gate + guard + total risk; multi-market
approvals: news + guard + selector + total risk + quote freshness + drift; scalper: demo-only + news + guard +
selector). This interface does not replace them; it lets SUMI ask the same questions before showing a plan.
"""

from __future__ import annotations


def authorise(proposal: dict, ctx: dict) -> dict:
    """proposal: {strategy, eligibility_status, side, entry, stop, symbol, atr}; ctx: {account, spec, spread, slippage,
    risk_percent, max_risk_percent, stopped, guard_problem, news_mode, news_reason, portfolio, guard}."""
    from app.hybrid.eligibility import may_execute
    from app.quant.sizing import size
    checks = []

    def add(name, ok, detail):
        checks.append({"check": name, "result": "PASS" if ok is True else "FAIL" if ok is False else "NOT_CHECKED",
                       "detail": detail})
    add("emergency", not ctx.get("stopped"), ctx.get("stopped") or "no emergency stop or pause")
    acc = ctx.get("account") or {}
    if not acc or acc.get("equity") is None:
        add("account", None, "no MT5 account reported: cannot verify")
        mode = "simulation"
    elif acc.get("demo") is False:
        add("account", False, "real account: LIVE trading is locked")
        mode = "real"
    else:
        add("account", True, "demo account (DEMO AUTO stays disabled; manual signal only)")
        mode = "demo"
    st = proposal.get("eligibility_status") or "SHADOW"
    add("eligibility", may_execute(st, mode) and st != "SHADOW",
        f"{proposal.get('strategy')} is {st} for a {mode} account")
    add("drawdown", not ctx.get("guard_problem"), ctx.get("guard_problem") or "account guard clear")
    nm = ctx.get("news_mode") or "UNKNOWN"
    add("news", nm != "RESTRICTED" if nm != "UNKNOWN" else None, ctx.get("news_reason") or f"news mode {nm}")
    a = proposal.get("atr")
    sp = ctx.get("spread")
    add("spread", (sp <= 0.2 * a) if a and sp is not None else None,
        f"spread {sp} vs 20 % of ATR {a}" if a and sp is not None else "spread or ATR unknown")
    dist = abs((proposal.get("entry") or 0) - (proposal.get("stop") or 0))
    sl = ctx.get("slippage") or 0.0
    add("slippage", (sl <= 0.1 * dist) if dist > 0 else None, f"assumed slippage {sl} vs stop distance {dist:.5g}")
    sz = size(proposal.get("side", "BUY"), proposal.get("entry") or 0, proposal.get("stop") or 0, spec=ctx.get("spec"),
              equity=acc.get("equity"), risk_percent=ctx.get("risk_percent", 0.25),
              max_risk_percent=ctx.get("max_risk_percent", 0.5), spread=sp or 0.0, slippage=sl,
              commission_per_lot_side=ctx.get("commission", 0.0), free_margin=acc.get("margin_free"),
              leverage=acc.get("leverage"))
    add("sizing", sz.get("ok"), sz.get("detail"))
    if sz.get("code") == "MARGIN":
        add("margin", False, sz["detail"])
    elif "margin_required" in sz:
        add("margin", True, f"margin {sz['margin_required']} within free margin")
    else:
        add("margin", None, "leverage or free margin unknown")
    pf = ctx.get("portfolio")
    if pf is not None and sz.get("loss_at_stop"):
        why = pf.check(sz["loss_at_stop"], f"SUMI {proposal.get('side')} {proposal.get('symbol')}")
        add("exposure", why is None, why or "within the total risk limit")
    else:
        add("exposure", None, "total-risk limit not checked (no portfolio state or no size)")
    g = ctx.get("guard")
    if g is not None:
        why = g.check(proposal.get("side"), proposal.get("symbol", ""))
        add("direction", why is None, why or "direction mode and margin level allow it")
    else:
        add("direction", None, "trade guard not connected")
    failed = [c for c in checks if c["result"] == "FAIL"]
    must = {c["check"]: c["result"] for c in checks}
    ok = not failed and must.get("account") == "PASS" and must.get("eligibility") == "PASS" and must.get("sizing") == "PASS"
    return {"authorised": ok, "mode": "DRY_RUN (nothing is sent)", "account_mode": mode, "checks": checks,
            "first_failure": failed[0] if failed else None, "sizing": sz}
