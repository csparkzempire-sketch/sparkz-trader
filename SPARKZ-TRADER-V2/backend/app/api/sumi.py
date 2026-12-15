"""SPARKZ UNIFIED MARKET INTELLIGENCE (app/sumi): one snapshot, every engine, grouped evidence, one decision.
The orchestrator never places orders; the hybrid selector, strategy eligibility and the risk manager keep the final
say; DEMO AUTO stays disabled and LIVE stays locked. Read-only."""

from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Query

from app.api.state import STATE
from app.backtest.metrics import clean
from app.config import REPORTS_DIR
from app.market.instruments import INSTRUMENTS
from app.sumi import memory as SM
from app.sumi import snapshot as S
from app.sumi.orchestrator import assess

router = APIRouter(prefix="/api/sumi", tags=["unified intelligence"])
MEMORY = SM.Memory()


def _risk_ctx(symbol: str) -> dict:
    from app.api.candles import _risk_settings
    rp, mrp = _risk_settings()
    inst = INSTRUMENTS.get(symbol)
    try:
        comm = float(STATE.runner.s.execution.commission_per_lot_side) if STATE.runner else 0.0
    except AttributeError:
        comm = 0.0
    return {"risk_percent": rp, "max_risk_percent": mrp, "slippage": inst.slippage if inst else 0.0, "commission": comm,
            "portfolio": STATE.portfolio, "guard": STATE.guard}


@router.get("/assessment")
def assessment(symbol: str = Query("XAUUSD", max_length=20), source: str = Query("auto", pattern="^(auto|mt5|yahoo)$")):
    from app.execution.mt5_executor import ORDERS
    from app.hybrid.selector import account_mode
    snap = S.live(symbol, source)
    a = assess(snap, selector=STATE.selector, risk_ctx=_risk_ctx(symbol.upper()), account_mode=account_mode(ORDERS))
    a["recorded"] = MEMORY.record(a, snap)
    a["display_tz"] = S.DISPLAY_TZ
    a["governance"] = {"orchestrator": "never places orders", "final_authority": "risk manager",
                       "new_strategies": "SHADOW_MODE", "signals": "MANUAL SIGNAL MODE", "demo_auto": "disabled",
                       "live": "locked", "llm": "not used for any number or permission"}
    a["snapshot_summary"] = {"hash": snap["hash"], "broker_symbol": snap["broker_symbol"], "spec": snap["spec_status"],
                             "volume": snap["volume"], "cross_market": {k: (v or {}).get("status") if isinstance(v, dict) else
                                                                        len(v) for k, v in snap["cross_market"].items()},
                             "news_mode": snap["news"]["mode"], "upcoming": snap["news"]["upcoming"][:4]}
    return clean(a)


@router.get("/decisions")
def decisions(limit: int = Query(50, ge=1, le=500)):
    return clean({"decisions": MEMORY.read("decisions", limit)[::-1], "shadow_signals": MEMORY.read("shadow", limit)[::-1]})


@router.get("/replay/{rec_id}")
def replay(rec_id: str):
    r = MEMORY.replay(rec_id)
    if not r.get("found"):
        raise HTTPException(404, f"no decision {rec_id}")
    return clean(r)


@router.get("/catalogue")
def catalogue():
    return SM.catalogue()


@router.get("/research")
def research():
    p = REPORTS_DIR / "sumi" / "comparison.json"
    if not p.exists():
        raise HTTPException(404, "no research yet: run python -m app.sumi.research")
    d = json.loads(p.read_text())
    (d.get("shadow_replay") or {}).pop("records", None)
    return d
