"""Weekly report: preview it, or send it to Telegram now (normally sent by itself every Sunday evening)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.api.state import STATE
from app.weekly_report import DAYS

router = APIRouter(prefix="/api/weekly-report", tags=["weekly report"])


def _w():
    if STATE.weekly is None:
        raise HTTPException(503, "the weekly report is not running")
    return STATE.weekly


@router.get("")
def preview():
    w = _w()
    text, _ = w.text()
    return {"enabled": w.enabled, "when": f"{DAYS[w.day].title()} {w.hour:02d}:00 UTC", "last_sent": w.state.get("last_sent"),
            "last_error": w.last_error, "text": text}


@router.post("/send")
def send_now():
    w = _w()
    try:
        return {"sent": True, "text": w.send_now()}
    except Exception as e:
        raise HTTPException(409, f"not sent: {e}")
