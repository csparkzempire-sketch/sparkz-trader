"""
Everything the SPARKZ phone app shows, in one call (GET /api/mobile/summary, polled every few seconds) plus the
trade history and analytics (GET /api/mobile/history). Every figure comes from MT5 through the bridge, or from the
robots' own records of their trades; nothing is made up. Without MT5 (SIMULATION) the paper account is shown and
labelled as such.
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter

from app.api.bot import status as bot_status
from app.api.state import STATE
from app.backtest.metrics import clean
from app.execution.mt5_executor import ORDERS

router = APIRouter(prefix="/api/mobile", tags=["mobile"])


def _positions(acc: dict | None, symbol: str, bid: float | None, ask: float | None) -> list[dict]:
    out = []
    for p in (acc or {}).get("positions") or []:
        cur = (bid if p["side"] == "BUY" else ask)
        out.append({**p, "robot": "Gold robot", "symbol": symbol, "price_current": cur})
    for p in (acc or {}).get("approved_positions") or []:
        out.append({**p, "robot": "Multi-market"})
    for p in (acc or {}).get("scalp_positions") or []:
        out.append({**p, "robot": "Scalper"})
    return out


@router.get("/summary")
def summary():
    r = STATE.runner
    if r is None:
        return {"ready": False}
    with r.lock:
        rb = r.robot
        live = bool(getattr(rb, "live", False))
        snap = rb.snapshot()
        events = rb.log.tail(25)
        tick = r.last_tick
    acc = ORDERS.account_report() if live else None
    daily = rb.executor._daily(acc) if live and acc else None
    bid, ask = (tick.bid, tick.ask) if tick else (None, None)
    if acc:
        account = {"source": "MT5", "type": "DEMO" if acc.get("demo") else "REAL", "server": acc.get("server"),
                   "currency": acc.get("currency"), "balance": acc.get("balance"), "equity": acc.get("equity"),
                   "margin": acc.get("margin"), "free_margin": acc.get("margin_free"),
                   "margin_level": acc.get("margin_level") or None,
                   "floating": round((acc.get("equity") or 0) - (acc.get("balance") or 0), 2),
                   "daily": round((acc.get("equity") or 0) - daily["start_equity"], 2) if daily else None,
                   "connected": acc.get("connected") is not False, "trade_allowed": acc.get("trade_allowed")}
    else:
        a = snap.get("account") or {}
        account = {"source": "PAPER" if not live else "NO MT5 REPORT", "type": "SIMULATION" if not live else "?",
                   "currency": "USD", "balance": a.get("balance"), "equity": a.get("equity"),
                   "floating": round((a.get("equity") or 0) - (a.get("balance") or 0), 2) if a else None,
                   "margin": a.get("used_margin"), "free_margin": None, "margin_level": None, "daily": None,
                   "connected": not live, "trade_allowed": None}
    positions = _positions(acc, r.s.market.symbol, bid, ask) if acc else [
        {"robot": "Gold robot (paper)", "symbol": r.s.market.symbol, "side": p.get("direction"), "volume": p.get("lots"),
         "price_open": p.get("entry"), "price_current": None, "sl": None, "tp": None, "profit": p.get("pnl"),
         "ticket": None} for p in snap.get("positions") or []]
    sc = STATE.scalper
    activity = [{"time": e.get("time"), "robot": "Gold robot", "text": e.get("message")} for e in events]
    if sc is not None:
        activity += [{"time": x["time"], "robot": "Scalper", "text": x["text"]} for x in sc.activity[-25:]]
    if STATE.approvals is not None:
        for p in list(STATE.approvals.proposals.values())[-15:]:
            for ev in (p.get("events") or [])[-2:]:
                activity.append({"time": ev["time"], "robot": "Multi-market", "text": f"#{p['id']} {p['side']} "
                                 f"{p['symbol']}: {ev['note']}"})
    activity.sort(key=lambda x: str(x.get("time") or ""), reverse=True)
    sig = snap.get("signal") or {}
    decisions = [{"robot": "Gold robot", "action": sig.get("action"), "reasons": (sig.get("reasons") or [])[:3],
                  "indicators": snap.get("indicators"), "rules": snap.get("trade_rules")}]
    if sc is not None and sc.analysis:
        decisions.append({"robot": "Scalper", "action": {1: "BUY", -1: "SELL"}.get(sc.analysis.get("side"), "WAIT"),
                          "reasons": [sc.analysis.get("reason")], "time": sc.analysis.get("time")})
    return clean({"ready": True, "time": datetime.utcnow().isoformat() + "Z", "bot": bot_status(),
                  "symbol": r.s.market.symbol, "price": {"bid": bid, "ask": ask, "time": tick.time.isoformat() if tick else None},
                  "account": account, "positions": positions, "activity": activity[:40], "decisions": decisions,
                  "execution_mode": r.s.execution.mode, "problem": rb.executor.account_problem() if live else None,
                  "scalper": None if sc is None else {"running": sc.running, "status": sc.status, "next_lot": sc.lot,
                                                       "enabled": sc.cfg.enabled}})


def _closed_trades() -> list[dict]:
    rows = []
    try:
        from app.api.trades import trades
        t = trades(mode=None)
        for x in t.get("trades") or []:
            rows.append({"robot": "Gold robot", "symbol": t.get("symbol"), "side": x.get("direction"), "lots": x.get("lots"),
                         "entry": x.get("entry"), "exit": x.get("exit"), "profit": x.get("pnl"), "opened_at": x.get("opened_at"),
                         "closed_at": x.get("closed_at"), "minutes": x.get("duration_minutes"),
                         "reason": x.get("close_reason"), "strategy": "daily assistant"})
    except Exception:
        pass
    a = STATE.approvals
    if a is not None:
        for p in a.proposals.values():
            if p["status"] == "CLOSED" and p.get("profit") is not None:
                rows.append({"robot": "Multi-market", "symbol": p["symbol"], "side": p["side"], "lots": p.get("volume"),
                             "entry": p.get("fill_price"), "exit": p.get("exit_price"), "profit": p["profit"],
                             "opened_at": p.get("opened_at"), "closed_at": p.get("closed_at"), "minutes": None,
                             "reason": p.get("close_reason"), "strategy": str(p.get("strategy", "")).replace("_", " ")})
    sc = STATE.scalper
    if sc is not None:
        for c in sc.history:
            if c.get("state") == "CLOSED" and c.get("profit") is not None:
                legs = c.get("legs") or []
                rows.append({"robot": "Scalper", "symbol": c.get("symbol") or sc.cfg.symbol, "side": c["side"],
                             "lots": round(sum(l.get("volume") or 0 for l in legs), 2),
                             "entry": legs[0].get("price") if legs else None, "exit": None, "profit": c["profit"],
                             "opened_at": c.get("opened_at"), "closed_at": c.get("closed_at"), "minutes": c.get("minutes"),
                             "reason": c.get("close_reason"),
                             "strategy": "scalper press (close in profit, double)" if c.get("mode") == "press"
                             else "scalper (trend pullback)"})
    rows.sort(key=lambda x: str(x.get("closed_at") or ""))
    return rows


def analytics(rows: list[dict], start_balance: float | None) -> dict:
    p = [float(x["profit"]) for x in rows]
    wins, losses = [v for v in p if v > 0], [v for v in p if v <= 0]
    curve, run, peak, max_dd, max_dd_pct = [], 0.0, 0.0, 0.0, None
    base = start_balance
    for x, v in zip(rows, p):
        run += v
        peak = max(peak, run)
        max_dd = max(max_dd, peak - run)
        if base:
            hi = base + peak
            max_dd_pct = max(max_dd_pct or 0.0, 100 * (peak - run) / hi if hi > 0 else 0.0)
        curve.append({"time": x["closed_at"], "equity": round((base or 0) + run, 2), "balance": round((base or 0) + run, 2)})
    gl = -sum(losses)
    by = {}
    for x in rows:
        b = by.setdefault(x["robot"], {"trades": 0, "net": 0.0, "wins": 0})
        b["trades"] += 1
        b["net"] = round(b["net"] + x["profit"], 2)
        b["wins"] += x["profit"] > 0
    return {"trades": len(p), "wins": len(wins), "losses": len(losses),
            "win_rate_pct": round(100 * len(wins) / len(p), 1) if p else None, "net_profit": round(sum(p), 2),
            "profit_factor": round(sum(wins) / gl, 2) if gl > 0 else None,
            "avg_win": round(sum(wins) / len(wins), 2) if wins else None,
            "avg_loss": round(sum(losses) / len(losses), 2) if losses else None,
            "max_drawdown": round(max_dd, 2), "max_drawdown_pct": round(max_dd_pct, 1) if max_dd_pct is not None else None,
            "equity_curve": curve, "start_balance": start_balance, "by_robot": by}


@router.get("/history")
def history():
    rows = _closed_trades()
    acc = ORDERS.account_report()
    start = None
    if acc and acc.get("balance") is not None:
        start = round(float(acc["balance"]) - sum(float(x["profit"]) for x in rows), 2)     # balance before these trades
    return clean({"trades": rows[::-1][:300], "analytics": analytics(rows, start),
                  "currency": (acc or {}).get("currency", "")})
