"""AI NEWS INTELLIGENCE: the release interpretation, the market reaction and the BUY / SELL / WAIT / NO_TRADE
decision of app/news/intel. Read-only except the owner's typed actual figures (labelled with their source). The
engine never places a trade itself in MANUAL mode; DEMO_AUTO goes through every existing check; LIVE is refused."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator

from app.api.state import STATE
from app.backtest.metrics import clean
from app.news.intel.indicators import CATALOG, indicator_for, rate_surprise, surprise, tilt

router = APIRouter(prefix="/api/news/intel", tags=["news intelligence"])


def engine():
    if STATE.news_intel is None:
        raise HTTPException(503, "the server is starting")
    return STATE.news_intel


@router.get("")
def current():
    s = engine().current()
    return clean({"session": s})


@router.get("/history")
def history():
    return clean({"events": engine().history()})


class ActualsIn(BaseModel):
    source: str = Field(min_length=3, max_length=120)          # e.g. "bls.gov CPI news release, 08:30 ET"
    cpi_mm: float | None = Field(default=None, ge=-5, le=5)
    cpi_yy: float | None = Field(default=None, ge=-5, le=30)
    core_cpi_mm: float | None = Field(default=None, ge=-5, le=5)
    core_cpi_yy: float | None = Field(default=None, ge=-5, le=30)

    @field_validator("source")
    @classmethod
    def _src(cls, v: str) -> str:
        return v.strip()


@router.post("/{sid}/actuals")
def enter_actuals(sid: str, body: ActualsIn):
    """The owner types the official figures when no API delivers them. Shown as 'entered by the owner from ...'."""
    e = engine()
    e.refresh_sessions()
    if sid not in e.sessions:
        raise HTTPException(404, f"no event session {sid}")
    vals = body.model_dump()
    if all(vals[k] is None for k in ("cpi_mm", "cpi_yy", "core_cpi_mm", "core_cpi_yy")):
        raise HTTPException(422, "enter at least one figure")
    return clean({"session": e.enter_actuals(sid, vals, body.source)})


@router.get("/interpret/{event_id}")
def interpret(event_id: int):
    """Any calendar event read with its economic meaning (not 'higher = good')."""
    if STATE.news_centre is None:
        raise HTTPException(503, "the server is starting")
    ev = STATE.news_centre.event_detail(event_id)
    if ev is None:
        raise HTTPException(404, "no such event")
    ind = indicator_for(ev["title"], ev["currency"])
    if ind is None:
        return {"event": ev["title"], "indicator": None, "reading": "no economic reading defined for this release"}
    s = rate_surprise(ind, ev["actual"], ev["forecast"], ev["previous"]) if ind.group == "rates" else \
        surprise(ind, ev["actual"], ev["forecast"])
    return clean({"event": ev["title"], "currency": ev["currency"], "indicator": ind.name, "group": ind.group,
                  "why_it_matters": ind.why, "higher_than_expected_is": ind.higher_is, "surprise": s,
                  "tendencies": tilt(ind.currency, s.get("policy")),
                  "caution": "Tendencies only: the reaction depends on what was expected, revisions, positioning and "
                             "the policy context; confirm with price.",
                  "catalog_size": len(CATALOG)})
