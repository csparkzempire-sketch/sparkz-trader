"""Login for the dashboard and the phone app (app/auth.py)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.auth import client_ip, get_auth

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginIn(BaseModel):
    password: str = Field(max_length=200)
    # spam trap: the login forms have a hidden "website" field that people never see or fill in; bots that fill every
    # field are refused before the password is even checked
    website: str = Field(default="", max_length=200)


@router.get("/status")
def status():
    return {"login_required": get_auth().enabled}


@router.post("/login")
def login(body: LoginIn, request: Request):
    a = get_auth()
    if body.website.strip():
        raise HTTPException(400, "login refused")
    if not a.enabled:
        return {"token": "", "login_required": False}
    if not body.password.strip():
        raise HTTPException(422, "enter the dashboard password")
    ok, why = a.check_password(body.password, client_ip(request.headers, request.client))
    if not ok:
        raise HTTPException(429 if why and "locked" in why else 401, why or "wrong password")
    return {"token": a.token(), "days": a.days, "login_required": True}


@router.post("/logout-all")
def logout_all():
    """Ends every session on every device (the signing key is replaced)."""
    get_auth().sign_out_everywhere()
    return {"signed_out": True}
