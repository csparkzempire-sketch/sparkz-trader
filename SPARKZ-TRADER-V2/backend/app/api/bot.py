"""
Bot commands for the phone app (and anything else): one state for every SPARKZ robot.

  POST /api/bot/start            allow new trades again (clears a pause, a stop or an emergency stop)
  POST /api/bot/pause            no new trades for now (open trades keep their stop loss and take profit)
  POST /api/bot/resume           end a pause
  POST /api/bot/stop             no new trades until START; the scalper is switched off too
  POST /api/bot/emergency-stop   block new orders at once and cancel orders not yet sent to MT5; with
                                 EMERGENCY_CLOSE_POSITIONS=true (or ?close_positions=true) also close every SPARKZ
                                 trade (gold robot, multi-market robot, scalper). Positions you opened by hand are
                                 never touched.
  GET  /api/bot/status

The trading engine runs on the PC with MT5: losing the phone's connection changes nothing.
"""

from __future__ import annotations

import os

from fastapi import APIRouter, HTTPException, Query

from app.api.state import STATE
from app.execution.mt5_executor import ORDERS

router = APIRouter(prefix="/api/bot", tags=["bot"])


def _control():
    if STATE.control is None:
        raise HTTPException(503, "the server is starting")
    return STATE.control


def overall() -> str:
    c = STATE.control
    if c is None:
        return "STARTING"
    if c.paused:
        return {"stop": "STOPPED", "emergency": "EMERGENCY STOP"}.get(c.state.get("kind") or "", "PAUSED")
    return "RUNNING"


def status() -> dict:
    c = _control()
    r = STATE.runner
    rb = r.robot if r else None
    sc = STATE.scalper
    a = STATE.approvals
    on = [m for m, v in (a.modes.items() if a else []) if v != "off"]
    return {"state": overall(), "since": c.state.get("since"), "by": c.state.get("by"),
            "emergency_close_positions": _close_default(),
            "robots": [
                {"id": "gold", "name": "Gold robot", "status": rb.status if rb else None,
                 "detail": f"{r.s.market.symbol} {r.s.market.timeframe}" if r else None},
                {"id": "multi", "name": "Multi-market robot", "status": f"{len(on)} market(s) on" if a else "off",
                 "detail": ", ".join(on[:6])},
                {"id": "scalper", "name": "Scalper (demo)", "status": ("ON: " if sc and sc.running else "off: ")
                 + (sc.status if sc else ""), "detail": "demo accounts only"},
            ]}


def _close_default() -> bool:
    return os.getenv("EMERGENCY_CLOSE_POSITIONS", "false").strip().lower() in ("1", "true", "on", "yes")


@router.get("/status")
def get_status():
    return status()


@router.post("/start")
def start():
    _control().resume(by="START (phone/dashboard)")
    return status()


@router.post("/resume")
def resume():
    _control().resume(by="RESUME (phone/dashboard)")
    return status()


@router.post("/pause")
def pause():
    _control().pause(by="PAUSE (phone/dashboard)", kind="pause")
    return status()


@router.post("/stop")
def stop():
    _control().pause(by="STOP (phone/dashboard)", kind="stop")
    if STATE.scalper is not None and STATE.scalper.running:
        STATE.scalper.stop()
    return status()


@router.post("/emergency-stop")
def emergency_stop(close_positions: bool | None = Query(None)):
    _control().pause(by="EMERGENCY STOP (phone/dashboard)", kind="emergency")
    done = {"cancelled_orders": 0, "closing": []}
    done["cancelled_orders"] += len(ORDERS.cancel_queued("approval"))
    if STATE.scalper is not None:
        done["cancelled_orders"] += STATE.scalper.cancel_queued()
    if close_positions if close_positions is not None else _close_default():
        r = STATE.runner
        if r is not None:
            with r.lock:
                if r.robot.strategy.basket is not None and r.robot.close_basket_manually():
                    done["closing"].append("gold robot trade")
        a = STATE.approvals
        if a is not None:
            for p in list(a.proposals.values()):
                if p["status"] == "OPEN":
                    try:
                        a.close(p["id"], via="EMERGENCY STOP")
                        done["closing"].append(f"#{p['id']} {p['symbol']}")
                    except Exception as e:
                        done["closing"].append(f"#{p['id']} not closed: {e}")
        sc = STATE.scalper
        if sc is not None and sc.cycle:
            try:
                sc.close_now()
                done["closing"].append("scalper runs")
            except Exception as e:
                done["closing"].append(f"scalper not closed: {e}")
    return {**status(), "emergency": done}
