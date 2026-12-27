"""The scalping robot (DEMO only): status, Start / Stop, close the open cycle; see app/scalper/robot.py."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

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


# ------------------------------------------------------------------ the demo trial (app/scalper/trial.py)
class TrialStart(BaseModel):
    target_runs: int | None = None


def _t():
    t = _s().trial
    if t is None:
        raise HTTPException(503, "the demo trial is not available")
    return t


@router.get("/trial")
def trial():
    return _t().snapshot()


@router.post("/trial/start")
def trial_start(body: TrialStart | None = None):
    try:
        return _t().begin(body.target_runs if body else None)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/trial/end")
def trial_end():
    try:
        return _t().end()
    except ValueError as e:
        raise HTTPException(400, str(e))
