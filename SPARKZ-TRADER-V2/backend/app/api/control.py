"""One pause switch for both robots (also Telegram /pause and /resume); see app/control.py."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.api.state import STATE, phone_link

router = APIRouter(prefix="/api/control", tags=["control"])


def _c():
    if STATE.control is None:
        raise HTTPException(503, "not running")
    return STATE.control


@router.get("")
def status():
    return {**_c().status(), "phone_link": phone_link()}


@router.post("/pause")
def pause():
    return _c().pause(by="the dashboard")


@router.post("/resume")
def resume():
    return _c().resume(by="the dashboard")
