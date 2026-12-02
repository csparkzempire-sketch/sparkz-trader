"""Settings you may change from the phone app (app/settings_store.py)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.api.state import STATE
from app.settings_store import SettingsError

router = APIRouter(prefix="/api/settings", tags=["settings"])


class ChangeIn(BaseModel):
    changes: dict = Field(default_factory=dict)


def _store():
    if STATE.settings_store is None:
        raise HTTPException(503, "the server is starting")
    return STATE.settings_store


@router.get("")
def get_settings():
    return _store().view()


@router.post("")
def change(body: ChangeIn):
    try:
        changed = _store().apply(body.changes, by="the phone app / dashboard")
    except SettingsError as e:
        raise HTTPException(400, str(e))
    return {"changed": changed, **_store().view()}


@router.post("/reset/{key}")
def reset(key: str):
    try:
        _store().reset(key)
    except SettingsError as e:
        raise HTTPException(400, str(e))
    return _store().view()
