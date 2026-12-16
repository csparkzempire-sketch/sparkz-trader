"""DEMO FORWARD TEST (app/forward): every strategy traded side by side on the MT5 DEMO account (and on paper), with a
scoreboard per strategy next to its historical result. Off unless FORWARD_TEST=on. Never trades a real account."""

from __future__ import annotations

import json

from fastapi import APIRouter

from app.api.state import STATE
from app.backtest.metrics import clean
from app.config import REPORTS_DIR
from app.forward.runner import ForwardTest, baselines, settings

router = APIRouter(prefix="/api/forward", tags=["demo forward test"])


@router.get("")
def scoreboard():
    ft = STATE.forward or ForwardTest(book=None)
    out = ft.scoreboard(baselines())
    acc = None
    try:
        from app.execution.mt5_executor import ORDERS
        a = ORDERS.account_report() or {}
        acc = {"demo": a.get("demo"), "trading_bridge": "approvals" in (a.get("features") or []), "server": a.get("server")}
    except Exception:
        pass
    out["account"] = acc
    out["how_to_turn_on"] = ("SETUP_SPARKZ.bat or .env: FORWARD_TEST=on (optional FORWARD_SYMBOLS, FORWARD_RISK_USD, "
                             "FORWARD_STRATEGIES), MT5 logged into a DEMO account, START_SPARKZ.bat with the trading "
                             "bridge; restart SPARKZ")
    return clean(out)


@router.get("/historical")
def historical():
    """Every strategy's stored historical result (the studies), best first. Nothing is recomputed or invented."""
    rows = []
    for sym in ("XAUUSD", "BTCUSD", "ETHUSD"):
        try:
            d = json.loads((REPORTS_DIR / "studies" / f"portfolio_trades_{sym}.json").read_text())["overall"]
            rows.append({"strategy": "TREND_FOLLOWING (daily robot)", "market": sym, "timeframe": "1d",
                         "trades": d["trades"], "expectancy_r": d["expectancy_r"], "win_rate_pct": d["win_rate_pct"],
                         "profit_factor": d["profit_factor"], "t_stat": d.get("t_stat"), "status": "PROVISIONALLY_VALIDATED",
                         "note": "historical tests charged no swap: see the swap sensitivity study"})
        except (OSError, ValueError, KeyError):
            pass
    try:
        c = json.loads((REPORTS_DIR / "sumi" / "comparison.json").read_text())["comparison"]
        for k, lab, st in (("B_quant_rule", "QUANT (trend rule)", "SHADOW"), ("B_quant_model", "QUANT (model)", "SHADOW"),
                           ("C_candles_and_chart_patterns", "CANDLESTICK + CHART_PATTERN", "SHADOW")):
            x = c[k]
            rows.append({"strategy": lab, "market": "XAUUSD", "timeframe": "1h", "trades": x["trades"],
                         "expectancy_r": x["expectancy_r"]["mean"], "win_rate_pct": round(100 * x["win_rate"], 1),
                         "profit_factor": x["profit_factor"], "ci95": x["expectancy_r"]["ci95"], "status": st})
    except (OSError, ValueError, KeyError):
        pass
    try:
        p = json.loads((REPORTS_DIR / "studies" / "chart_patterns.json").read_text())
        st = p["timeframes"]["1h"]["patterns"]["symmetrical_triangle"]["AGGRESSIVE"]["all"]
        rows.append({"strategy": "CHART_PATTERN (1h symmetrical triangle, aggressive)", "market": "XAUUSD", "timeframe": "1h",
                     "trades": st["n"], "expectancy_r": st["expectancy_r"]["mean"], "ci95": st["expectancy_r"]["ci95"],
                     "win_rate_pct": round(100 * (st["win_rate"]["value"] or 0), 1), "status": "SHADOW (best candidate)",
                     "note": "one of 66 combinations tested: could be luck"})
    except (OSError, ValueError, KeyError):
        pass
    from app.hybrid.eligibility import scalping_evidence
    try:
        s = scalping_evidence()
        rows.append({"strategy": "SCALPING (demo scalper)", "market": "XAUUSD", "timeframe": "1m/5m", "trades": s.get("trades"),
                     "expectancy_r": s.get("avg_r"), "status": "DEMO_ONLY", "note": (s.get("failed") or [""])[0]})
    except Exception:
        pass
    rows.sort(key=lambda r: r.get("expectancy_r") if r.get("expectancy_r") is not None else -9, reverse=True)
    return clean({"strategies": rows, "settings": settings()})
