"""
SUMI - adapters: each existing engine runs UNCHANGED on the snapshot's candles and its output is translated into
the shared EngineResult. Nothing is re-implemented except two thin readings that had no engine of their own
(market structure and momentum), which reuse the existing structure / feature code.

Group  Engine              Source (existing)                                   Timeframe / horizon
 S     validated_strategy  assistant daily robot (TREND_FOLLOWING) + eligibility   1d setup, days
 A     candlestick         app.market.candlestick_intelligence.decision          M15 setup, M5 confirm, 3 candles
 A     momentum            app.quant.features (slope change, pressure) + candlestick exhaustion events   M15 / H1
 B     chart_pattern       app.market.chart_patterns.decision                    M15 setup, H1/H4 context
 B     market_structure    app.assistant.context (BOS / CHoCH, sweeps) + price-action events (FVG, order block, retest)  H1 + M15
 C     quant               app.quant.decision                                    H1, 8 candles
 D     news                news risk monitor, released events (actual / forecast / previous), news-intelligence session
 E     cross_market        DXY / Treasury yields when a feed exists
 F     historical          quant analogues (+ pattern memories through the engines above)
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import numpy as np
import pandas as pd

from app.sumi.contract import EngineResult, unavailable

APP = Path(__file__).resolve().parents[1]


def code_version(*rel: str) -> str:
    h = hashlib.sha256()
    for r in rel:
        p = APP / r
        files = sorted(p.rglob("*.py")) if p.is_dir() else [p]
        for f in files:
            try:
                h.update(f.read_bytes())
            except OSError:
                pass
    return h.hexdigest()[:10]


VERSIONS = {"validated_strategy": code_version("assistant", "hybrid/eligibility.py"),
            "candlestick": code_version("market/candlestick_intelligence"),
            "chart_pattern": code_version("market/chart_patterns"),
            "market_structure": code_version("research/structure.py", "assistant/context.py"),
            "momentum": code_version("quant/features.py"), "quant": code_version("quant"),
            "news": code_version("news/risk.py", "news/centre.py", "news/intel/engine.py"),
            "cross_market": code_version("sumi/engines.py"), "historical": code_version("quant/analogues.py")}


_MEM: dict = {}


def _memory(kind: str, sym: str, tf: str) -> list:
    """Pattern memories are large; load each once per process."""
    key = (kind, sym, tf)
    if key not in _MEM:
        if kind == "candle":
            from app.market.candlestick_intelligence import memory as m
        else:
            from app.market.chart_patterns import memory as m
        _MEM[key] = m.load(sym, tf)
    return _MEM[key]


def _dir(x: str | int | None) -> str:
    if x in ("BUY", "BULLISH", "UP", 1):
        return "BULLISH"
    if x in ("SELL", "BEARISH", "DOWN", -1):
        return "BEARISH"
    return "NEUTRAL"


def _data_status(snap: dict, tfs: tuple) -> tuple[str, str]:
    q = snap.get("quality") or {}
    worst = "AVAILABLE"
    why = []
    for tf in tfs:
        v = q.get(tf) or {}
        if v.get("quality") == "MISSING":
            worst = "INSUFFICIENT_DATA" if worst == "AVAILABLE" else worst
            why.append(f"{tf}: no candles")
        elif not v.get("ok"):
            stale = any("stale" in p for p in v.get("problems") or [])
            worst = "STALE_DATA" if stale else "INSUFFICIENT_DATA"
            why.append(f"{tf}: " + "; ".join(v.get("problems") or []))
    return worst, "; ".join(why)


def _safety(snap: dict) -> dict:
    s = snap.get("safety") or {}
    return {"stopped": s.get("stopped"), "guard_problem": s.get("guard_problem")}


def _quote(snap: dict) -> dict | None:
    q = snap.get("quote")
    return {"mid": q["mid"], "age_s": q.get("age_s")} if q and q.get("mid") is not None else None


# ----------------------------------------------------------------------------------------------- engines
def candlestick(snap, frames, now) -> EngineResult:
    from app.market.candlestick_intelligence import memory as mem
    from app.market.candlestick_intelligence.decision import analyse
    sym, t, v = snap["instrument"], now.isoformat(), VERSIONS["candlestick"]
    st, why = _data_status(snap, ("15m",))
    if st != "AVAILABLE":
        return unavailable("candlestick", "A", sym, t, v, st, why)
    a = analyse(frames, now, symbol=sym, quote=_quote(snap), spread=snap.get("spread") or 0.0,
                news={"mode": "NORMAL"}, memory_events=_memory("candle", sym, "15m"))
    p = a.get("pattern") or {}
    d = _dir(a.get("decision")) if a.get("decision") in ("BUY", "SELL") else _dir(p.get("direction")) if p else "NEUTRAL"
    sig = ({"side": a["decision"], "plan": a.get("plan"), "strategy": "CANDLESTICK"} if a.get("decision") in ("BUY", "SELL")
           else None)
    pend = None
    if a.get("decision") == "WAIT" and a.get("preferred_direction") and \
            a.get("reason_code") in ("AWAITING_CONFIRMATION", "CONFIRMATION_TF_DISAGREES"):
        w = a.get("wait") or {}
        pend = {"direction": _dir(a["preferred_direction"]), "condition": w.get("price_condition"),
                "confirmation": w.get("confirmation_candle"), "timeframe": w.get("timeframe"),
                "expires_at": w.get("expires_at"), "invalidation": w.get("invalidation")}
    return EngineResult("candlestick", "A", sym, t, v, "SHADOW_ONLY", d, p.get("strength"), "15m", "3 x 15m",
                        supporting=a.get("supporting") or [], conflicting=a.get("conflicting") or [],
                        data_quality="GOOD", invalidation=(a.get("plan") or {}).get("invalidation") or [],
                        validation="NOT_VALIDATED (no pattern reliably positive after costs)", signal=sig, pending=pend,
                        detail={"decision": a.get("decision"), "reason_code": a.get("reason_code"),
                                "explanation": a.get("explanation"), "pattern": p.get("name"),
                                "candles": [p.get("range")] if p else []})


def chart_pattern(snap, frames, now) -> EngineResult:
    from app.market.chart_patterns import memory as mem
    from app.market.chart_patterns.decision import analyse
    sym, t, v = snap["instrument"], now.isoformat(), VERSIONS["chart_pattern"]
    st, why = _data_status(snap, ("15m",))
    if st != "AVAILABLE":
        return unavailable("chart_pattern", "B", sym, t, v, st, why)
    a = analyse(frames, now, symbol=sym, quote=_quote(snap), spread=snap.get("spread") or 0.0, news={"mode": "NORMAL"},
                memory_events=_memory("chart", sym, "15m"))
    p = a.get("pattern") or {}
    if p.get("state") in ("FAILED", "EXPIRED") or not p:
        d = "NEUTRAL"
    elif p.get("state") == "CONFIRMED":
        d = _dir(p.get("direction"))
    else:
        d = _dir(p.get("bias")) if p.get("bias") in ("BULLISH", "BEARISH") else "NEUTRAL"
    sig = ({"side": a["decision"], "plan": a.get("plan"), "strategy": "CHART_PATTERN"}
           if a.get("decision") in ("BUY", "SELL") else None)
    pend = None
    w = a.get("wait") or {}
    if a.get("decision") == "WAIT" and w.get("developing_pattern") and w.get("preferred_bias") not in (None, "NONE") \
            and a.get("reason_code") in ("PATTERN_DEVELOPING", "PATTERN_BREAKOUT_PENDING", "AWAITING_RETEST"):
        pend = {"direction": w.get("preferred_bias"), "condition": w.get("confirmation_required"),
                "level": {"resistance": w.get("resistance"), "support": w.get("support")}, "timeframe": w.get("timeframe"),
                "invalidation": w.get("invalidation"), "expires_in_candles": w.get("candles_before_expiry")}
    return EngineResult("chart_pattern", "B", sym, t, v, "SHADOW_ONLY", d, a.get("strength"), "15m",
                        "measured move, up to 60 x 15m", supporting=a.get("supporting") or [],
                        conflicting=a.get("conflicting") or [], data_quality="GOOD",
                        invalidation=(a.get("plan") or {}).get("invalidation") or [],
                        validation="NOT_VALIDATED (1h symmetrical-triangle breakout is the only candidate)",
                        signal=sig, pending=pend,
                        detail={"decision": a.get("decision"), "reason_code": a.get("reason_code"),
                                "explanation": a.get("explanation"), "pattern": p.get("pattern"), "state": p.get("state")})


def quant(snap, frames, now) -> tuple[EngineResult, dict]:
    from app.quant.decision import analyse
    sym, t, v = snap["instrument"], now.isoformat(), VERSIONS["quant"]
    q = snap.get("quote") or {}
    a = analyse(frames, now.to_pydatetime(), symbol=sym, feed_symbol=sym, quote=_quote(snap), spread=snap.get("spread") or 0.0, spec=snap.get("spec"),
                equity=(snap.get("account") or {}).get("equity"), free_margin=(snap.get("account") or {}).get("margin_free"),
                leverage=(snap.get("account") or {}).get("leverage"))
    if a.get("reason_code") == "DATA_QUALITY":
        stale = "stale" in (a.get("explanation") or "")
        return unavailable("quant", "C", sym, t, v, "STALE_DATA" if stale else "INSUFFICIENT_DATA", a["explanation"]), a
    d = a.get("direction") or "NEUTRAL"
    sig = {"side": a["decision"], "plan": a.get("plan"), "strategy": "QUANT"} if a.get("decision") in ("BUY", "SELL") else None
    w = a.get("wait") or {}
    pend = ({"direction": w.get("preferred_bias"), "condition": w.get("condition"), "timeframe": w.get("timeframe"),
             "invalidation": w.get("invalidation")} if w.get("preferred_bias") not in (None, "NONE") else None)
    votes = (a.get("evidence") or {}).get("votes") or []
    return EngineResult("quant", "C", sym, t, v, "SHADOW_ONLY", d, a.get("strength"), "1h", a.get("horizon"),
                        supporting=[x["why"] for x in votes if x["points"] * (1 if d == "BULLISH" else -1) > 0],
                        conflicting=[x["why"] for x in votes if x["points"] * (1 if d == "BULLISH" else -1) < 0],
                        data_quality=(a.get("data_quality") or {}).get("quality", "UNKNOWN"),
                        invalidation=[w.get("invalidation")] if w.get("invalidation") else [],
                        validation=(a.get("probability") or {}).get("status", "NOT_VALIDATED"), signal=sig, pending=pend,
                        detail={"decision": a.get("decision"), "reason_code": a.get("reason_code"),
                                "regime": (a.get("regime") or {}).get("labels"), "score": (a.get("evidence") or {}).get("score"),
                                "explanation": a.get("explanation")}), a


def market_structure(snap, frames, now) -> EngineResult:
    from app.assistant.context import build
    from app.market.candlestick_intelligence.context import context_at
    from app.market.candlestick_intelligence.geometry import geometry
    from app.market.candlestick_intelligence.price_action import events
    sym, t, v = snap["instrument"], now.isoformat(), VERSIONS["market_structure"]
    st, why = _data_status(snap, ("1h", "15m"))
    if st != "AVAILABLE":
        return unavailable("market_structure", "B", sym, t, v, st, why)
    per = {}
    sup, con, evs = [], [], []
    for tf in ("1h", "15m"):
        ctx = build(frames[tf].reset_index(drop=True), tf)
        i = len(ctx.f) - 1
        tr = int(ctx.st["trend"].iat[i])
        last_ev = next((str(e) for e in ctx.st["event"].iloc[::-1] if e), None)
        g = geometry(ctx.f)
        cx = context_at(ctx, g, i)
        pa = events(g, ctx, i, cx["support"], cx["resistance"])
        per[tf] = {"trend": {1: "UP", -1: "DOWN", 0: "UNDECIDED"}[tr], "last_event": last_ev, "support": cx["support"],
                   "resistance": cx["resistance"], "last_swing_high": float(ctx.st["sh"].iat[i]) if np.isfinite(ctx.st["sh"].iat[i]) else None,
                   "last_swing_low": float(ctx.st["sl"].iat[i]) if np.isfinite(ctx.st["sl"].iat[i]) else None,
                   "events_now": [e["name"] for e in pa]}
        evs += [f"{tf} {e['name']}" for e in pa]
    a, b = per["1h"]["trend"], per["15m"]["trend"]
    d = ("BULLISH" if a == b == "UP" else "BEARISH" if a == b == "DOWN" else
         "MIXED" if {a, b} == {"UP", "DOWN"} else _dir("UP" if "UP" in (a, b) else "DOWN" if "DOWN" in (a, b) else None))
    sup = [f"H1 structure {a}, last {per['1h']['last_event']}", f"M15 structure {b}, last {per['15m']['last_event']}"]
    if d == "MIXED":
        con.append("H1 and M15 structure point opposite ways")
    h1 = per["1h"]
    inv = []
    if d == "BULLISH" and h1["last_swing_low"]:
        inv.append(f"a 1h close below the last swing low {h1['last_swing_low']:.2f} (CHoCH down)")
    if d == "BEARISH" and h1["last_swing_high"]:
        inv.append(f"a 1h close above the last swing high {h1['last_swing_high']:.2f} (CHoCH up)")
    return EngineResult("market_structure", "B", sym, t, v, "AVAILABLE", d, None, "1h + 15m", "structure, open-ended",
                        supporting=sup + evs[:6], conflicting=con, data_quality="GOOD", invalidation=inv,
                        validation="descriptive (BOS / CHoCH are inputs of the tested strategies, not a strategy)",
                        detail=per)


def momentum(snap, frames, now, qa: dict | None) -> EngineResult:
    from app.quant.features import compute
    sym, t, v = snap["instrument"], now.isoformat(), VERSIONS["momentum"]
    st, why = _data_status(snap, ("15m",))
    if st != "AVAILABLE":
        return unavailable("momentum", "A", sym, t, v, st, why)
    f = compute(frames["15m"].tail(700))
    i = len(f) - 1
    tz = f["tz20"].to_numpy(float)
    acc = float(tz[i] - tz[i - 5]) if i >= 5 and np.isfinite(tz[i - 5]) else 0.0
    rng = (f["high"] - f["low"]).replace(0, np.nan)
    clv = ((f["close"] - f["low"]) / rng).iloc[-20:].mean() - 0.5               # buying (+) / selling (-) pressure
    pers = float(f["persist20"].iat[i])
    from app.quant.features import volatility_state
    vol = volatility_state(f.iloc[i].to_dict())
    sup, con = [f"slope(20) {tz[i]:+.2f}, change over 5 candles {acc:+.2f}",
                f"close location in range (20) {clv:+.2f}", f"up-candle share minus 0.5: {pers:+.2f}"], []
    score = np.sign(tz[i]) * (abs(tz[i]) >= 1) + np.sign(acc) * (abs(acc) >= 0.75) + np.sign(clv) * (abs(clv) >= 0.08)
    try:
        from app.assistant.context import build
        from app.market.candlestick_intelligence.geometry import geometry
        from app.market.candlestick_intelligence.price_action import events
        ctx = build(frames["15m"].tail(400).reset_index(drop=True), "15m")
        ex = [e["name"] for e in events(geometry(ctx.f), ctx, len(ctx.f) - 1, None, None) if "exhaustion" in e["name"]]
    except Exception:
        ex = []
    if ex:
        con.append(f"exhaustion: {', '.join(ex)}")
        score -= np.sign(score)
    d = "BULLISH" if score >= 2 else "BEARISH" if score <= -2 else "MIXED" if (abs(score) == 1 and ex) else "NEUTRAL"
    if vol.get("dynamics"):
        sup.append(vol["dynamics"].lower().replace("_", " "))
    return EngineResult("momentum", "A", sym, t, v, "AVAILABLE", d, None, "15m", "a few 15m candles",
                        supporting=sup, conflicting=con, data_quality="GOOD",
                        invalidation=["slope(20) changing sign"], validation="descriptive (not a tested strategy)",
                        detail={"acceleration": round(acc, 3), "pressure": round(float(clv), 3), "persistence": round(pers, 3),
                                "volatility": vol, "exhaustion": ex})


def news(snap, now) -> EngineResult:
    """Economic expectation (what the release has TENDED to mean for gold) vs the ACTUAL market reaction."""
    from app.news.intel.indicators import tilt  # noqa: F401  (kept: same reading rules as the news engine)
    sym, t, v = snap["instrument"], now.isoformat(), VERSIONS["news"]
    n = snap.get("news") or {}
    evs = n.get("recent_events") or []
    intel = n.get("intel") or {}
    if n.get("mode") == "UNKNOWN" and not evs and not intel:
        return unavailable("news", "D", sym, t, v, "INSUFFICIENT_DATA", "news centre not connected")
    exp_votes = []
    for e in evs:
        r = ((e.get("comparison") or {}).get("reading") or "").lower()
        if "headwind for gold" in r:
            exp_votes.append((-1, e["title"]))
        elif "supportive for gold" in r:
            exp_votes.append((1, e["title"]))
    expectation = int(np.sign(sum(x for x, _ in exp_votes))) if exp_votes else 0
    if exp_votes and len({x for x, _ in exp_votes}) > 1:
        expectation_label = "MIXED"
    else:
        expectation_label = {1: "BULLISH for gold", -1: "BEARISH for gold", 0: "NONE"}[expectation]
    market = intel.get("reaction_direction")
    md = 1 if market == "UP" else -1 if market == "DOWN" else 0
    if exp_votes and md and expectation:
        d = "BULLISH" if expectation == md == 1 else "BEARISH" if expectation == md == -1 else "MIXED"
    elif expectation_label == "MIXED":
        d = "MIXED"
    else:
        d = "NEUTRAL"
    sup = [f"{e.get('title')}: actual {e.get('actual')} vs forecast {e.get('forecast')} (previous {e.get('previous')})"
           for e in evs[-4:]]
    return EngineResult("news", "D", sym, t, v, "AVAILABLE", d, None, "event window", "hours",
                        supporting=sup, conflicting=[] if d != "MIXED" else ["economic expectation and market reaction disagree"],
                        data_quality="GOOD" if n.get("mode") not in ("UNKNOWN",) else "PARTIAL",
                        invalidation=["a new release that changes the reading"],
                        validation="news engine replay: too few recorded events to validate",
                        detail={"mode": n.get("mode"), "restriction": n.get("reason"), "economic_expectation": expectation_label,
                                "market_reaction": market or "not measured", "intel": intel,
                                "upcoming": [f"{e.get('time')} {e.get('currency')} {e.get('title')}" for e in n.get("upcoming") or []],
                                "note": "a mixed or neutral release does not block the other engines; news RESTRICTED "
                                        "windows still block new trades"})


def cross_market(snap, now) -> EngineResult:
    sym, t, v = snap["instrument"], now.isoformat(), VERSIONS["cross_market"]
    cm = snap.get("cross_market") or {}
    dxy, yl = cm.get("dxy") or {}, cm.get("us_yields") or {}
    if dxy.get("status") != "AVAILABLE" and yl.get("status") != "AVAILABLE":
        return unavailable("cross_market", "E", sym, t, v, "INSUFFICIENT_DATA",
                           "no DXY or Treasury-yield feed (set NEWS_DXY_SYMBOL and --watch it); not read as neutral")
    s = 0
    sup = []
    if dxy.get("status") == "AVAILABLE":
        dd = 1 if dxy.get("direction") == "UP" else -1 if dxy.get("direction") == "DOWN" else 0
        s -= dd                                    # a firmer dollar has tended to weigh on gold
        sup.append(f"DXY {dxy.get('direction')} {dxy.get('move')}")
    d = "BULLISH" if s > 0 else "BEARISH" if s < 0 else "NEUTRAL"
    return EngineResult("cross_market", "E", sym, t, v, "AVAILABLE", d, None, "event / intraday", "hours", supporting=sup,
                        data_quality="PARTIAL" if yl.get("status") != "AVAILABLE" else "GOOD",
                        validation="relationship described, not validated as a signal")


def historical(snap, now, qa: dict | None) -> EngineResult:
    from scipy.stats import binomtest
    sym, t, v = snap["instrument"], now.isoformat(), VERSIONS["historical"]
    an = (qa or {}).get("analogues") or {}
    if not an.get("available"):
        return unavailable("historical", "F", sym, t, v, "INSUFFICIENT_DATA", an.get("detail") or "no analogue database")
    o = an["outcomes"]
    up, dn = o["up_after_costs"], o["down_after_costs"]
    p = binomtest(up, up + dn, 0.5).pvalue if up + dn else 1.0
    d = ("BULLISH" if up > dn else "BEARISH") if p < 0.05 else "NEUTRAL"
    return EngineResult("historical", "F", sym, t, v, "SHADOW_ONLY", d, None, "1h", f"{an['horizon_candles']} x 1h",
                        supporting=[f"{an['n']} nearest analogues of {an['pool']}: up {up}, down {dn}, sideways {o['sideways']} "
                                    f"(binomial p {p:.2f})"],
                        conflicting=an.get("limitations") or [], data_quality="GOOD",
                        validation="NOT_VALIDATED (analogue probability failed its out-of-sample test)", detail=an)


def validated_strategy(snap, frames, now, selector=None, account_mode: str = "simulation") -> EngineResult:
    """The existing validated engine: the assistant daily robot (TREND_FOLLOWING), exactly as the robots run it,
    with its eligibility from the stored, independently verified evidence."""
    from app.assistant.engine import Assistant
    from app.hybrid import eligibility as elig
    sym, t, v = snap["instrument"], now.isoformat(), VERSIONS["validated_strategy"]
    st, why = _data_status(snap, ("1d",))
    if st != "AVAILABLE":
        return unavailable("validated_strategy", "S", sym, t, v, st, why)
    fr = {k: frames[k] for k in ("1h", "4h", "1d") if k in frames and len(frames[k]) >= 60}
    rep = Assistant(float(os.environ.get("APPROVAL_MIN_CONFIDENCE", 0.55))).analyze(fr, snap.get("spread") or 0.0, "1d",
                                                                                   with_history=False)
    status = elig.status_of("TREND_FOLLOWING", sym, "1d")
    plan = rep.get("plan")
    gate = None
    if rep.get("action") in ("BUY", "SELL") and plan and selector is not None:
        try:
            d = selector.decide(sym, "1d", frames.get("1d"), spread=snap.get("spread") or 0.0, account=account_mode,
                                proposed="TREND_FOLLOWING", side=rep["action"],
                                plan={"entry": plan["entry"], "stop": plan["stop"]}, record=False, source="SUMI")
            gate = None if d["selected"] != "NO_TRADE" else "; ".join(d["reasons"][:2])
        except Exception as e:
            gate = f"selector error: {type(e).__name__}"
    eligible = status["status"] in ("VALIDATED", "PROVISIONALLY_VALIDATED")
    sig = None
    if rep.get("action") in ("BUY", "SELL") and plan:
        sig = {"side": rep["action"], "strategy": "TREND_FOLLOWING", "eligibility": status["status"], "selector_gate": gate,
               "plan": {"entry": plan.get("entry"), "stop_loss": plan.get("stop"), "take_profit": [plan.get("target")],
                        "risk_reward": plan.get("risk_reward"), "timeframe": plan.get("tf"), "strategy_detector": plan.get("strategy")}}
    return EngineResult("validated_strategy", "S", sym, t, v, "AVAILABLE" if eligible else "SHADOW_ONLY",
                        _dir(rep.get("action")) if rep.get("action") in ("BUY", "SELL") else
                        _dir(rep.get("higher_timeframe_bias")) if rep.get("higher_timeframe_bias") in ("BULLISH", "BEARISH") else "NEUTRAL",
                        f"{rep.get('confidence_pct')}% strategy agreement", "1d", "days (daily robot)",
                        supporting=list(rep.get("reasons") or [])[:4], data_quality="GOOD",
                        invalidation=[f"stop {plan.get('stop')}"] if plan else [],
                        validation=f"{status['status']} (stored daily-history evidence)", signal=sig,
                        detail={"action": rep.get("action"), "eligibility": status, "selector_gate": gate})
