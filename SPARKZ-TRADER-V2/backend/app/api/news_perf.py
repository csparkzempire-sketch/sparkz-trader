"""AI NEWS PERFORMANCE: recorded economic events, the engine's decisions (LIVE) and research replays (REPLAY),
the market's subsequent reaction and the assessment. Read-only."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.backtest.metrics import clean
from app.news.perf.service import Performance, horizon_table

router = APIRouter(prefix="/api/news/performance", tags=["news performance"])
PERF = Performance()


@router.get("")
def overview():
    return clean(PERF.overview())


@router.get("/events/{key}")
def event(key: str):
    e = PERF.evaluate(key)
    if not e.get("event"):
        raise HTTPException(404, f"no record of event {key}")
    e["horizon_table"] = horizon_table(e["market"])
    return clean(e)
