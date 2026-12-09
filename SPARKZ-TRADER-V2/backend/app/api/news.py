"""Economic News & Market Intelligence: calendar, released values, headlines, AI analysis, alerts, news risk policy.
All data comes from the sources in app/news/providers.py; nothing is invented. Read-only for trading: the news
centre never places, changes or closes a trade."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.api.state import STATE
from app.backtest.metrics import clean
from app.news import gold_notes

router = APIRouter(prefix="/api/news", tags=["news"])
CURRENCIES = ("USD", "EUR", "GBP", "JPY", "CNY", "CHF", "CAD", "AUD", "NZD")


def centre():
    if STATE.news_centre is None:
        raise HTTPException(503, "the server is starting")
    return STATE.news_centre


def _range(when: str, tz: str) -> tuple[datetime, datetime]:
    try:
        z = ZoneInfo(tz)
    except Exception:
        raise HTTPException(422, f"unknown timezone {tz!r}")
    now = datetime.now(z)
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if when == "today":
        a, b = day, day + timedelta(days=1)
    elif when == "tomorrow":
        a, b = day + timedelta(days=1), day + timedelta(days=2)
    elif when == "this_week":
        a = day - timedelta(days=day.weekday())
        b = a + timedelta(days=7)
    elif when == "next_week":
        a = day - timedelta(days=day.weekday()) + timedelta(days=7)
        b = a + timedelta(days=7)
    elif when == "recent":
        a, b = now - timedelta(days=3), now
    else:
        raise HTTPException(422, "when: today, tomorrow, this_week, next_week or recent")
    return a.astimezone(timezone.utc), b.astimezone(timezone.utc)


@router.get("/overview")
def overview():
    c = centre()
    out = c.overview()
    out["risk"] = STATE.news.snapshot(["XAUUSD"]) if STATE.news is not None else []
    out["timezone"] = c.prefs()["display"]["timezone"]
    return clean(out)


@router.get("/calendar")
def calendar(when: str = Query("this_week"), impact: str = Query("all"), currency: str = Query("all"),
             tz: str | None = Query(None)):
    c = centre()
    tz = tz or c.prefs()["display"]["timezone"]
    a, b = _range(when, tz)
    impacts = None if impact == "all" else [x.strip().title() for x in impact.split(",")]
    if impacts and any(i not in ("High", "Medium", "Low", "Holiday") for i in impacts):
        raise HTTPException(422, "impact: all, or High / Medium / Low (comma separated)")
    curs = None if currency == "all" else [x.strip().upper() for x in currency.split(",")]
    evs = c.events(a, b, impacts, curs)
    if when == "recent":
        evs = [e for e in evs if e["seconds_to"] <= 0][::-1]
    return clean({"events": evs, "from": a.isoformat(), "to": b.isoformat(), "timezone": tz,
                  "calendar": c.calendar_state(), "currencies": CURRENCIES})


@router.get("/events/{event_id}")
def event(event_id: int):
    d = centre().event_detail(event_id)
    if d is None:
        raise HTTPException(404, "no such event")
    return clean(d)


@router.post("/events/{event_id}/analyse")
def analyse(event_id: int, force: bool = False):
    try:
        return clean(centre().analyse(event_id, force=force))
    except LookupError:
        raise HTTPException(404, "no such event")
    except RuntimeError as e:
        raise HTTPException(409, str(e))


@router.get("/gold")
def gold():
    """Gold market intelligence: the release types that matter, the next ones on the calendar, the notes."""
    c = centre()
    now = datetime.now(timezone.utc)
    evs = c.events(now - timedelta(days=3), now + timedelta(days=14))
    by_family: dict[str, dict] = {}
    for e in evs:
        if e["family"] in gold_notes.NOTES:
            slot = by_family.setdefault(e["family"], {"next": None, "last": None})
            if e["seconds_to"] > 0 and slot["next"] is None:
                slot["next"] = e
            if e["seconds_to"] <= 0:
                slot["last"] = e
    groups = {"A": "United States economic data", "B": "Federal Reserve", "C": "Other central banks and global events"}
    items = [{"family": k, **v, **by_family.get(k, {"next": None, "last": None})} for k, v in gold_notes.NOTES.items()]
    return clean({"groups": groups, "items": items, "geopolitics": gold_notes.GEOPOLITICS,
                  "disclaimer": gold_notes.DISCLAIMER,
                  "headlines": c.headlines(20, instrument="XAUUSD")})


@router.get("/feed")
def feed(limit: int = Query(60, ge=1, le=200), category: str | None = None, instrument: str | None = None):
    c = centre()
    return clean({"headlines": c.headlines(limit, category, instrument), "sources": c.sources()})


@router.get("/sentiment")
def sentiment(refresh: bool = False):
    return clean(centre().sentiment(refresh=refresh))


@router.get("/alerts")
def alerts(limit: int = Query(50, ge=1, le=200)):
    a = centre().alerts(limit)
    return {"alerts": a, "unread": sum(1 for x in a if not x["read"])}


class ReadIn(BaseModel):
    ids: list[int] = Field(default_factory=list)


@router.post("/alerts/read")
def read(body: ReadIn):
    centre().mark_read(body.ids or None)
    return {"ok": True}


@router.get("/prefs")
def prefs():
    return centre().prefs()


@router.post("/prefs/{name}")
def set_prefs(name: str, body: dict):
    try:
        v = centre().set_prefs(name, body)
    except ValueError as e:
        raise HTTPException(422, str(e))
    return {name: v}


@router.get("/risk")
def risk(symbols: str = Query("XAUUSD")):
    if STATE.news is None:
        raise HTTPException(503, "the server is starting")
    syms = [s.strip().upper() for s in symbols.split(",") if s.strip()][:20]
    return clean({"markets": STATE.news.snapshot(syms), "status": STATE.news.status()})


@router.get("/sources")
def sources():
    c = centre()
    return clean({"sources": c.sources(), "ai": dict(zip(("available", "why"), c.ai.available()))})


@router.post("/refresh")
def refresh():
    c = centre()
    c.tick(force=True, parts=("calendar", "actuals", "news", "alerts"))     # data only: no AI cost
    return clean({"sources": c.sources()})
