"""Real money on / off from the phone app, only when armed on the PC (app/live_switch.py)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.api.state import STATE
from app.auth import client_ip
from app.live_switch import LiveError

router = APIRouter(prefix="/api/live", tags=["live"])


class OnIn(BaseModel):
    password: str = Field(max_length=200)
    confirm: str = Field(max_length=20)


def _sw():
    if STATE.live_switch is None:
        raise HTTPException(503, "the server is starting")
    return STATE.live_switch


@router.get("")
def status():
    return _sw().status()


@router.post("/on")
def on(body: OnIn, request: Request):
    try:
        return _sw().turn_on(body.password, body.confirm, client_ip(request.headers, request.client))
    except LiveError as e:
        raise HTTPException(400, str(e))


@router.post("/off")
def off():
    return _sw().turn_off("the phone app / dashboard")
