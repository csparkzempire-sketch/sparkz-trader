"""Trading costs as the broker reports them now (MT5 symbol_info via the trading bridge) and the swap study.
Read-only."""

from __future__ import annotations

import json

from fastapi import APIRouter

from app.backtest.metrics import clean
from app.config import REPORTS_DIR
from app.costs.swaps import MODES, ROLLOVER_HOUR_UTC, SPECS
from app.hybrid import eligibility

router = APIRouter(prefix="/api/costs", tags=["costs"])


@router.get("/swaps")
def swaps():
    try:
        study = json.loads((REPORTS_DIR / "studies" / "swap_sensitivity.json").read_text())
        study = {m: {"break_even": d["break_even"], "exposure": d["exposure"], "original": d["original"]}
                 for m, d in study.get("markets", {}).items()}
    except (OSError, ValueError, KeyError):
        study = None
    specs = SPECS.all()
    return clean({
        "broker_specs": specs,
        "note": ("Current broker rates only: MT5 keeps no swap history and gives no session or rollover-time table. "
                 f"Rollover is assumed at {ROLLOVER_HOUR_UTC}:00 UTC. Annual % is the cost of holding, as a share of the "
                 "position value; a broker credit counts as 0."),
        "modes": MODES,
        "sensitivity": study,
        "swap_check": {m: eligibility.swap_check(m) for m in eligibility.TRADE_FILES},
    })
