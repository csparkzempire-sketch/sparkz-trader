"""Trading costs: the broker's CURRENT swap specification (reported from MT5) and the HISTORICAL swap assumptions.

  GET  /api/costs/swaps          current broker specs + annual financing cost, the historical sensitivity study,
                                 and each daily robot's swap check (read-only)
  POST /api/costs/swaps/report   the read-only collector (bridge/collect_mt5_specs.py) reports specifications.
                                 Needs X-Bridge-Token = SPARKZ_BRIDGE_TOKEN. Only the swap-spec store is written:
                                 the trading account state (ORDERS) is never touched, and nothing is traded.
"""

from __future__ import annotations

import json
import math
import re

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field, ValidationError, field_validator

from app.api.bridge import _authorise
from app.backtest.metrics import clean
from app.config import REPORTS_DIR
from app.costs.swaps import MODES, ROLLOVER_HOUR_UTC, SPECS, annual_cost_pct, spec_price
from app.hybrid import eligibility

router = APIRouter(prefix="/api/costs", tags=["costs"])
SYMBOL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._#\-+]{0,31}$")
CURRENCY_RE = re.compile(r"^[A-Za-z]{2,8}$")


def _finite(v):
    if v is not None and (isinstance(v, bool) or not math.isfinite(float(v))):
        raise ValueError("must be a finite number")
    return v


class SpecIn(BaseModel):
    """One symbol's specification as MT5 symbol_info gives it. Required: what a swap cost cannot be computed without."""
    model_config = {"extra": "ignore"}
    symbol: str
    swap_long: float
    swap_short: float
    swap_mode: int = Field(ge=0, le=8)
    swap_rollover3days: int = Field(ge=0, le=6)
    contract_size: float = Field(gt=0)
    point: float = Field(gt=0)
    digits: int = Field(ge=0, le=10)
    tick_value: float | None = Field(default=None, ge=0)
    tick_size: float | None = Field(default=None, ge=0)
    currency_profit: str | None = None
    currency_margin: str | None = None
    spread_points: float | None = Field(default=None, ge=0)
    trade_calc_mode: int | None = Field(default=None, ge=0, le=100)
    volume_min: float | None = Field(default=None, gt=0)            # broker lot limits (optional; older collectors omit)
    volume_step: float | None = Field(default=None, gt=0)
    volume_max: float | None = Field(default=None, gt=0)
    bid: float | None = Field(default=None, ge=0)
    ask: float | None = Field(default=None, ge=0)

    @field_validator("symbol")
    @classmethod
    def _symbol(cls, v: str) -> str:
        if not SYMBOL_RE.match(v):
            raise ValueError("not a valid MT5 symbol name")
        return v

    @field_validator("currency_profit", "currency_margin")
    @classmethod
    def _currency(cls, v):
        if v not in (None, "") and not CURRENCY_RE.match(v):
            raise ValueError("not a currency code")
        return v or None

    @field_validator("swap_long", "swap_short", "contract_size", "point", "tick_value", "tick_size", "spread_points",
                     "bid", "ask", mode="before")
    @classmethod
    def _numbers(cls, v):
        return _finite(v)


class FailedIn(BaseModel):
    symbol: str = Field(max_length=64)
    reason: str = Field(max_length=300)


class SpecReportIn(BaseModel):
    """A collector report. Carries no login, password or account name (unknown fields are dropped, never stored)."""
    model_config = {"extra": "ignore"}
    collector: str = Field(default="", max_length=40)
    collected_at: str = Field(default="", max_length=40)
    account_demo: bool | None = None
    server: str = Field(default="", max_length=64)
    company: str = Field(default="", max_length=64)
    specs: list[SpecIn] = Field(min_length=1, max_length=50)
    failed: list[FailedIn] = Field(default_factory=list, max_length=50)


def _no_constant(name):
    raise ValueError(f"{name} is not a number SPARKZ accepts")


@router.post("/swaps/report", summary="Report MT5 symbol specifications (read-only collector)",
             openapi_extra={"requestBody": {"required": True, "content": {"application/json": {
                 "schema": SpecReportIn.model_json_schema()}}}})
async def report(request: Request, x_bridge_token: str | None = Header(default=None)):
    _authorise(x_bridge_token)
    raw = await request.body()
    if len(raw) > 200_000:
        raise HTTPException(413, "report too large")
    try:
        data = json.loads(raw, parse_constant=_no_constant)          # NaN / Infinity refused here
        body = SpecReportIn.model_validate(data)
    except ValueError as e:
        if isinstance(e, ValidationError):
            raise HTTPException(422, [{"field": ".".join(str(x) for x in err["loc"]), "problem": err["msg"]}
                                      for err in e.errors()][:20]) from None
        raise HTTPException(422, f"not valid JSON: {e}") from None
    specs = []
    for s in body.specs:
        d = s.model_dump()
        d["swap_mode_name"] = MODES.get(s.swap_mode, "UNKNOWN")
        d["swap_rollover3days_name"] = ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday",
                                        "Saturday")[s.swap_rollover3days]
        d["collected_at"] = body.collected_at
        specs.append(d)
    stored = SPECS.record(specs, demo=body.account_demo, server=body.server, company=body.company,
                          source="mt5_collector")
    return {"stored": stored, "refused": [], "failed_on_mt5": [f.model_dump() for f in body.failed],
            "account": {True: "demo", False: "real", None: "unknown"}[body.account_demo]}


@router.get("/swaps")
def swaps():
    try:
        study = json.loads((REPORTS_DIR / "studies" / "swap_sensitivity.json").read_text())
        study = {m: {"break_even": d["break_even"], "exposure": d["exposure"], "original": d["original"]}
                 for m, d in study.get("markets", {}).items()}
    except (OSError, ValueError, KeyError):
        study = None
    specs = SPECS.all()
    current = {}
    for key, s in specs.items():
        price = spec_price(s)
        current[key] = {"symbol": s.get("symbol"), "swap_long": s.get("swap_long"), "swap_short": s.get("swap_short"),
                        "swap_mode": MODES.get(s.get("swap_mode"), "UNKNOWN"),
                        "triple_swap_day": s.get("swap_rollover3days_name"),
                        "long_cost_pct_per_year": annual_cost_pct(s, "long", price) if price else None,
                        "short_cost_pct_per_year": annual_cost_pct(s, "short", price) if price else None,
                        "price_used": round(price, 6) if price else None,
                        "updated_at": s.get("received_at"), "source": s.get("source"),
                        "account": {True: "demo", False: "real"}.get(s.get("account_demo"), "unknown"),
                        "server": s.get("server")}
    return clean({
        "current_broker": {
            "what": "the broker's swap specification as reported from MT5 now (not history)",
            "symbols": current,
        },
        "historical_assumptions": {
            "what": ("the history tests charged NO swap; past broker rates are unknown. The sensitivity study charges "
                     "assumed annual rates instead (app/research/swap_sensitivity.py)"),
            "rollover_utc_hour": ROLLOVER_HOUR_UTC,
            "sensitivity": study,
        },
        "swap_check": {m: eligibility.swap_check(m) for m in eligibility.TRADE_FILES},
        # kept for the dashboard
        "broker_specs": specs,
        "sensitivity": study,
        "modes": MODES,
        "note": ("Current broker rates only: MT5 keeps no swap history and gives no session or rollover-time table. "
                 f"Rollover is assumed at {ROLLOVER_HOUR_UTC}:00 UTC. Annual % is the cost of holding, as a share of the "
                 "position value; a broker credit counts as 0."),
    })
