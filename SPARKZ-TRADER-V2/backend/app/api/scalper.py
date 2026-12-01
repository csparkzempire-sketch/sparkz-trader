"""The scalping robot (DEMO only): status, Start / Stop, close the open cycle; see app/scalper/robot.py."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.api.state import STATE

router = APIRouter(prefix="/api/scalper", tags=["scalper"])


def _s():
    if STATE.scalper is None or not STATE.scalper.cfg.enabled:
        raise HTTPException(503, "the scalper is off (SCALPER=off) or the server is starting")
    return STATE.scalper


@router.get("")
def status():
    return _s().snapshot()


@router.post("/start")
def start():
    return _s().start()


@router.post("/stop")
def stop():
    return _s().stop()


@router.post("/close")
def close():
    try:
        return _s().close_now()
    except ValueError as e:
        raise HTTPException(400, str(e))
