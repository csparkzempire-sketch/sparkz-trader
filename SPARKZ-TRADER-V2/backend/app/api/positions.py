"""Open SPARKZ positions in MT5, closing one of them, and the trade guard (BUY/SELL-only mode, margin level)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.api.state import STATE
from app.approvals.manager import ApprovalError
from app.backtest.metrics import clean
from app.execution.mt5_executor import ORDERS
from app.positions import PositionError, close_position, collect_results, list_positions

router = APIRouter(prefix="/api/positions", tags=["positions"])


@router.get("")
def positions():
    acc = ORDERS.account_report()
    return clean({"positions": list_positions(ORDERS, STATE.approvals), "bridge_reporting": acc is not None,
                  "can_close_one": "close_any" in ((acc or {}).get("features") or []),
                  "recent_closes": collect_results(ORDERS)[-5:][::-1],
                  "guard": STATE.guard.snapshot() if STATE.guard is not None else None})


@router.post("/{ticket}/close")
def close(ticket: int):
    try:
        p = close_position(ticket, ORDERS, STATE.approvals, via="phone app / dashboard")
    except (PositionError, ApprovalError) as e:
        raise HTTPException(409, str(e))
    try:
        from datetime import datetime, timezone
        STATE.runner.robot.log.add(datetime.now(timezone.utc), "POSITION_CLOSE",
                                   f"Close of #{ticket} ({p['side']} {p['volume']} {p['symbol']}, {p['source']}) "
                                   "requested from the phone app / dashboard", {"ticket": ticket})
    except Exception:
        pass
    return clean(p)


@router.post("/guard/reset-peak")
def reset_peak():
    """Restart the account guard's drawdown measure from today's equity (after checking, or after a deposit or
    withdrawal). Logged and told to Telegram."""
    g = STATE.guard
    if g is None or g.account is None:
        raise HTTPException(503, "the server is starting")
    snap = g.account.reset_peak("the phone app / dashboard")
    text = f"Account guard reset from the app: drawdown now measured from equity {snap['equity']}"
    try:
        from datetime import datetime, timezone
        STATE.runner.robot.log.add(datetime.now(timezone.utc), "ACCOUNT_GUARD", text, {})
    except Exception:
        pass
    if g.notify is not None:
        try:
            g.notify("🔄 " + text)
        except Exception:
            pass
    return clean(snap)
