"""Market assistant: the latest multi-timeframe, multi-strategy analysis (refreshed every assistant.refresh_seconds)."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.state import runner
from app.backtest.metrics import clean

router = APIRouter(prefix="/api/assistant", tags=["assistant"])


@router.get("")
def assistant():
    from app.assistant.calibration import agreement_history
    r = runner()
    snap = dict(r.assistant_snapshot())
    rep = snap.get("report") or {}
    snap["agreement_history"] = agreement_history(r.s.market.symbol, r.s.market.timeframe, rep.get("confidence_pct"))
    return clean(snap)
