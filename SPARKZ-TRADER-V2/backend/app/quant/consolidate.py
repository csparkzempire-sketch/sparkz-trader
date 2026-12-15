"""
SPARKZ QUANT - consolidated assessment across the engines (quantitative, candlestick, chart pattern, market structure,
economic news). Each engine is summarised as BULLISH / BEARISH / NEUTRAL plus whether its signal is actionable.

The engines are NOT treated as independent confirmations: the candlestick, chart-pattern, structure and quant trend
readings are all computed from the same candles. The study measures how often they agree (correlation of their
directions on the same candles) and the final rule does not add their votes up:
  NO_TRADE   any engine reports a safety / data restriction (emergency stop, account guard, stale data, spread, news)
  BUY/SELL   the quantitative engine says BUY / SELL and no other engine has an actionable or developing signal the
             other way (and the news engine is not against it)
  WAIT       anything else - with the reason (e.g. engines in conflict, or another engine bullish but the quantitative
             evidence not established: WAIT FOR PRICE CONFIRMATION)
Every engine stays SHADOW; the final assessment is research output, never an order.
"""

from __future__ import annotations

SAFETY = {"EMERGENCY_STOP", "ACCOUNT_GUARD_BLOCK", "DATA_QUALITY", "DATA_STALE", "DATA_MISSING", "SPREAD_TOO_HIGH",
          "NEWS_RESTRICTED", "RISK_REJECTED"}


def _side(d: str | None) -> int:
    return 1 if d in ("BUY", "BULLISH", "UP") else -1 if d in ("SELL", "BEARISH", "DOWN") else 0


def summarise(name: str, a: dict | None) -> dict:
    if not a:
        return {"engine": name, "direction": "UNAVAILABLE", "actionable": False, "text": "not available"}
    dec = a.get("decision")
    if name == "quant":
        d = _side(a.get("direction"))
    elif name == "chart_pattern":
        p = a.get("pattern") or {}
        d = 0 if p.get("state") in ("FAILED", "EXPIRED") else (_side(dec) or _side(p.get("direction")) or _side(p.get("bias")))
    elif name == "candlestick":
        d = _side(dec) or _side((a.get("pattern") or {}).get("direction")) or _side(a.get("preferred_direction"))
    else:
        d = _side(dec) or _side(a.get("direction"))
    text = a.get("explanation") or ""
    st = (a.get("pattern") or {}).get("state")
    if name == "chart_pattern" and st and st != "CONFIRMED" and not _side(dec):
        text = f"{(a['pattern'].get('pattern') or '').replace('_', ' ')} {st.lower().replace('_', ' ')} (not confirmed)"
    return {"engine": name, "decision": dec, "direction": {1: "BULLISH", -1: "BEARISH", 0: "NEUTRAL"}[d],
            "actionable": dec in ("BUY", "SELL"), "reason_code": a.get("reason_code"), "text": text[:240]}


def consolidate(quant: dict, candle: dict | None, chart: dict | None, structure: dict | None, news: dict | None,
                agreement: dict | None = None) -> dict:
    eng = [summarise("quant", quant), summarise("candlestick", candle), summarise("chart_pattern", chart),
           summarise("market_structure", structure), summarise("news", news)]
    out = {"engines": eng, "measured_agreement": agreement,
           "independence_note": "engines built from the same candles are not independent; votes are not added up"}
    blocked = [e for e in eng if e.get("reason_code") in SAFETY]
    if blocked:
        out.update(final="NO_TRADE", why=f"{blocked[0]['engine']}: {blocked[0]['text']}")
        return out
    q = eng[0]
    qs = _side(q["decision"]) if q["actionable"] else 0
    others = eng[1:]
    opp = [e for e in others if qs and _side(e["direction"]) == -qs and e["direction"] != "UNAVAILABLE"]
    if qs and not opp:
        out.update(final=q["decision"], why="quantitative evidence established; no other engine points the other way "
                                            "(SHADOW: research signal)")
        return out
    if qs and opp:
        out.update(final="WAIT", why="CONFLICTING ENGINES: " + ", ".join(f"{e['engine']} {e['direction'].lower()}" for e in opp))
        return out
    dirs = {_side(e["direction"]) for e in eng if e["direction"] not in ("NEUTRAL", "UNAVAILABLE")}
    if len(dirs) > 1:
        out.update(final="WAIT", why="CONFLICTING ENGINES - wait for price to resolve the disagreement")
    elif dirs:
        lean = "bullish" if dirs.pop() == 1 else "bearish"
        out.update(final="WAIT", why=f"WAIT FOR PRICE CONFIRMATION - other engines lean {lean}, but the quantitative "
                                     "evidence is not established")
    else:
        out.update(final="WAIT", why="no engine has a directional view")
    return out
