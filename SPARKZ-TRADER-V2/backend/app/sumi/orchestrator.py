"""
SPARKZ UNIFIED MARKET INTELLIGENCE - the orchestrator. Deterministic: the same snapshot and code versions give the
same decision (no LLM takes part; it may only explain afterwards).

  1 snapshot      one canonical snapshot (snapshot.py) for every engine
  2 data quality  per timeframe; the setup timeframes (M15, H1) must be usable
  3 engines       run independently (threads) on the same snapshot -> EngineResult each
  4 groups        A price action + candlesticks, B chart geometry + structure, C quantitative, D economic,
                  E cross-market, F historical. Inside a group the engines are one view (agreeing engines count ONCE;
                  disagreeing engines make the group MIXED). Missing groups are listed as missing, never as neutral.
  5 aggregation   UNCALIBRATED: no measured weights exist (the out-of-sample study found no engine with a validated
                  edge and the engines are correlated through the same candles), so groups are not weighted; the
                  result is the count of bullish vs bearish groups with every conflict shown
  6 regime        condition label from the quant engine (informative only: NO universal regime veto)
  7 eligibility   only a strategy whose stored evidence makes it eligible (hybrid eligibility + selector) can make the
                  final decision BUY / SELL; signals from SHADOW engines are recorded as shadow signals
  8 decision      NO_TRADE  safety: emergency stop / pause, account guard, unusable setup data, spread > 20 % ATR,
                            news RESTRICTED, market closed, or the risk authorisation refusing an eligible signal
                  BUY/SELL  an eligible strategy's actionable signal, not expired, passing the dry-run authorisation
                            (conflicting evidence is shown, not used as a veto - the strategy was tested as it is)
                  WAIT      everything else, with direction, conditions, level, timeframe, expiry and invalidation
  9 risk          submits the proposal to the common risk authorisation (dry run); never places an order
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pandas as pd

from app.sumi import engines as E
from app.sumi.contract import GROUPS, EngineResult, unavailable
from app.sumi.snapshot import frames_of

VERSION = "sumi-orchestrator/1"
ELIGIBLE = ("VALIDATED", "PROVISIONALLY_VALIDATED")


def _run(fn, *a):
    try:
        return fn(*a)
    except Exception as e:                                            # an engine failure is visible, never silent
        name = getattr(fn, "__name__", "engine")
        snap = a[0]
        return unavailable(name, "?", snap["instrument"], pd.Timestamp.now(tz="UTC").isoformat(), "error", "ERROR",
                           f"{type(e).__name__}: {e}"[:300])


def run_engines(snap: dict, selector=None, account_mode: str = "simulation") -> tuple[list[EngineResult], dict]:
    frames = frames_of(snap)
    now = pd.Timestamp(snap["created_utc"])
    q = _run(E.quant, snap, frames, now)
    qres, qa = (q if isinstance(q, tuple) else (q, None))
    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = {"candlestick": ex.submit(_run, E.candlestick, snap, frames, now),
                "chart_pattern": ex.submit(_run, E.chart_pattern, snap, frames, now),
                "market_structure": ex.submit(_run, E.market_structure, snap, frames, now),
                "momentum": ex.submit(_run, E.momentum, snap, frames, now, qa),
                "validated_strategy": ex.submit(_run, E.validated_strategy, snap, frames, now, selector, account_mode)}
        res = {k: f.result() for k, f in futs.items()}
    res["quant"] = qres
    res["news"] = _run(E.news, snap, now)
    res["cross_market"] = _run(E.cross_market, snap, now)
    res["historical"] = _run(E.historical, snap, now, qa)
    groups_fix = {"candlestick": "A", "momentum": "A", "chart_pattern": "B", "market_structure": "B", "quant": "C",
                  "news": "D", "cross_market": "E", "historical": "F", "validated_strategy": "S"}
    for k, r in res.items():
        r.engine, r.group = k, groups_fix[k]
    order = ["validated_strategy", "quant", "candlestick", "momentum", "chart_pattern", "market_structure", "news",
             "cross_market", "historical"]
    return [res[k] for k in order], (qa or {})


def group_views(results: list[EngineResult]) -> dict:
    out = {}
    for g, name in GROUPS.items():
        rs = [r for r in results if r.group == g]
        live = [r for r in rs if r.direction != "UNAVAILABLE"]
        dirs = {r.direction for r in live if r.direction in ("BULLISH", "BEARISH")}
        if not live:
            d = "UNAVAILABLE"
        elif any(r.direction == "MIXED" for r in live) or len(dirs) > 1:
            d = "MIXED"
        elif dirs:
            d = dirs.pop()
        else:
            d = "NEUTRAL"
        agree = [r.engine for r in live if r.direction == d] if d in ("BULLISH", "BEARISH") else []
        out[g] = {"name": name, "direction": d, "engines": {r.engine: r.direction for r in rs},
                  "missing": [r.engine for r in rs if r.direction == "UNAVAILABLE"],
                  "counted_once": agree if len(agree) > 1 else []}
    return out


def condition(qa: dict) -> dict:
    reg = qa.get("regime") or {}
    labels = reg.get("labels") or []
    tr = (reg.get("trend") or {}).get("state")
    vol = (reg.get("volatility") or {}).get("level")
    out = []
    if tr in ("STRONGLY_BULLISH", "WEAKLY_BULLISH", "STRONGLY_BEARISH", "WEAKLY_BEARISH"):
        out.append(tr.replace("STRONGLY", "STRONG").replace("WEAKLY", "WEAK"))
    if "RANGING" in labels or tr == "RANGING":
        out.append("RANGING")
    if vol in ("HIGH_VOLATILITY", "EXTREME_VOLATILITY"):
        out.append("HIGH_VOLATILITY")
    for k in ("VOLATILITY_EXPANSION", "VOLATILITY_CONTRACTION", "MEAN_REVERTING"):
        if k in labels:
            out.append(k)
    if "STRUCTURAL_TRANSITION" in labels or tr == "CHANGING_REGIME":
        out.append("TRANSITIONING")
    if not out or "HIGH_UNCERTAINTY" in labels:
        out.append("UNCERTAIN")
    return {"primary": out[0], "all": out, "data": reg.get("data_quality"),
            "note": "informative only: no universal regime veto (tests showed blanket regime filters cut the validated "
                    "daily strategies' results)"}


def timeframe_view(results: list[EngineResult]) -> dict:
    rows = [{"engine": r.engine, "timeframe": r.timeframe, "horizon": r.horizon, "direction": r.direction}
            for r in results if r.direction != "UNAVAILABLE"]
    def bucket(tfs):
        ds = [r["direction"] for r in rows if r["timeframe"] in tfs]
        b, s_ = ds.count("BULLISH"), ds.count("BEARISH")
        if "MIXED" in ds and b == s_:
            return "MIXED"
        return "BULLISH" if b > s_ else "BEARISH" if s_ > b else ("MIXED" if b else "NEUTRAL")
    slow, fast = bucket(("1d", "1h", "1h + 15m")), bucket(("15m",))
    directional = ("BULLISH", "BEARISH")
    conflict = (slow in directional and fast in directional and slow != fast) or \
               (slow == "MIXED" and fast in directional) or (fast == "MIXED" and slow in directional)
    return {"rows": rows, "conflict": conflict, "slower_view": slow, "faster_view": fast,
            "explanation": ("faster (M15) readings point differently from slower (H1 / D1) ones: they answer "
                            "different horizons; a short move against the larger trend is possible, so confidence is "
                            "reduced and shadow setups wait") if conflict else "no timeframe conflict among available engines"}


def assess(snap: dict, *, selector=None, risk_ctx: dict | None = None, account_mode: str = "simulation") -> dict:
    from app.risk.authorise import authorise
    t0 = datetime.now()
    results, qa = run_engines(snap, selector, account_mode)
    by = {r.engine: r for r in results}
    groups = group_views(results)
    cond = condition(qa)
    tfv = timeframe_view(results)
    bull = [g for g, v in groups.items() if v["direction"] == "BULLISH"]
    bear = [g for g, v in groups.items() if v["direction"] == "BEARISH"]
    missing = [g for g, v in groups.items() if v["direction"] == "UNAVAILABLE"]
    lean = "BULLISH" if len(bull) > len(bear) else "BEARISH" if len(bear) > len(bull) else "NEUTRAL"
    warnings = []
    for g, v in groups.items():
        if v["counted_once"]:
            warnings.append(f"group {g}: {', '.join(v['counted_once'])} agree but measure the same moves - counted once")
    abc = [g for g in ("A", "B", "C") if groups[g]["direction"] in ("BULLISH", "BEARISH")]
    if len(abc) >= 2:
        warnings.append(f"groups {', '.join(abc)} are all computed from the same candles: their agreement is weaker "
                        "evidence than independent sources (measured engine correlation is shown in the study)")
    out = {"version": VERSION, "instrument": snap["instrument"], "broker_symbol": snap.get("broker_symbol"),
           "snapshot": snap["hash"], "analysis_time": snap["created_utc"], "engines": [r.to_dict() for r in results],
           "groups": groups, "evidence": {"bullish_groups": bull, "bearish_groups": bear, "missing_groups": missing,
                                          "lean": lean, "method": "UNCALIBRATED", "correlation_warnings": warnings},
           "condition": cond, "timeframes": tfv, "versions": {r.engine: r.model_version for r in results},
           "live": {"price": (snap.get("quote") or {}).get("mid"), "bid": (snap.get("quote") or {}).get("bid"),
                    "ask": (snap.get("quote") or {}).get("ask"), "spread": snap.get("spread"), "session": snap.get("session"),
                    "freshness": {tf: (snap["quality"].get(tf) or {}).get("age_seconds") for tf in snap.get("quality", {})},
                    "quality": {tf: (snap["quality"].get(tf) or {}).get("quality") for tf in snap.get("quality", {})}}}
    out["scenarios"] = scenarios(by, groups, qa)

    def finish(decision, code, text, **kw):
        out.update(decision=decision, reason_code=code, explanation=text, **kw)
        out["seconds"] = round((datetime.now() - t0).total_seconds(), 2)
        return out
    # ------------------------------------------------------------------ NO_TRADE: safety
    s = snap.get("safety") or {}
    if s.get("stopped"):
        return finish("NO_TRADE", "EMERGENCY_STOP", f"NO_TRADE - trading is stopped ({s['stopped']}).")
    if s.get("guard_problem"):
        return finish("NO_TRADE", "ACCOUNT_GUARD_BLOCK", f"NO_TRADE - account protection: {s['guard_problem']}.")
    for tf in ("1h", "15m"):
        q = snap["quality"].get(tf) or {}
        if not q.get("ok"):
            return finish("NO_TRADE", "DATA_QUALITY", f"NO_TRADE - {tf} market data unusable: "
                          + "; ".join(q.get("problems") or ["missing"]) + ".")
    if (snap.get("quote") or {}).get("age_s") is not None and snap["quote"]["age_s"] > 30:
        return finish("NO_TRADE", "DATA_QUALITY", f"NO_TRADE - the live price is {snap['quote']['age_s']:.0f} s old "
                      "(feed disconnected?).")
    a15 = (snap.get("atr") or {}).get("15m")
    if a15 and snap.get("spread") is not None and snap["spread"] > 0.2 * a15:
        return finish("NO_TRADE", "SPREAD_TOO_HIGH", f"NO_TRADE - spread {snap['spread']:g} is above 20 % of the 15m ATR "
                      f"({a15:g}).")
    nm = (snap.get("news") or {}).get("mode")
    if nm == "RESTRICTED":
        return finish("NO_TRADE", "NEWS_RESTRICTED", f"NO_TRADE - {(snap.get('news') or {}).get('reason')}.")
    if (snap.get("session") or {}).get("weekend_closure_likely") and not snap["instrument"].startswith(("BTC", "ETH")):
        return finish("NO_TRADE", "MARKET_CLOSED", "NO_TRADE - the market is closed for the weekend.")
    # ------------------------------------------------------------------ eligible strategy signals
    vs = by["validated_strategy"]
    shadow = [r for r in results if r.signal and r.engine != "validated_strategy"]
    out["shadow_signals"] = [{"engine": r.engine, **r.signal} for r in shadow]
    if vs.signal and vs.signal.get("eligibility") in ELIGIBLE:
        sig = vs.signal
        if sig.get("selector_gate"):
            return finish("WAIT", "SELECTOR_HELD", f"WAIT - the validated {sig['strategy']} {sig['side']} setup is held "
                          f"by the hybrid selector: {sig['selector_gate']}.", wait=_wait_from(vs, sig))
        pl = sig["plan"]
        prop = {"strategy": sig["strategy"], "eligibility_status": sig["eligibility"], "side": sig["side"],
                "entry": pl["entry"], "stop": pl["stop_loss"], "symbol": snap["instrument"],
                "atr": (snap.get("atr") or {}).get("1d")}
        auth = authorise(prop, {**(risk_ctx or {}), "account": snap.get("account"), "spec": snap.get("spec"),
                                "spread": snap.get("spread"), "stopped": s.get("stopped"),
                                "guard_problem": s.get("guard_problem"), "news_mode": nm,
                                "news_reason": (snap.get("news") or {}).get("reason")})
        out["risk_authorisation"] = auth
        out["plan"] = _plan(snap, sig, vs, by, auth)
        hard = [c for c in auth["checks"] if c["result"] == "FAIL" and c["check"] not in ("account", "eligibility")]
        if hard:
            return finish("NO_TRADE", "RISK_REJECTED", f"NO_TRADE - the {sig['strategy']} {sig['side']} plan is refused by "
                          f"the risk checks: {hard[0]['check']} - {hard[0]['detail']}.")
        opp = [g for g in (bear if sig["side"] == "BUY" else bull)]
        return finish(sig["side"], "VALIDATED_STRATEGY_SIGNAL",
                      f"{sig['side']} - the validated {sig['strategy']} strategy ({sig['eligibility']}) has an actionable "
                      f"daily setup ({sig['plan'].get('strategy_detector')}). Evidence groups for: "
                      f"{', '.join(bull if sig['side'] == 'BUY' else bear) or 'none'}; against: {', '.join(opp) or 'none'} "
                      "(shown, not a veto: the strategy was tested as it is). MANUAL SIGNAL: nothing is executed"
                      + ("" if auth["authorised"] else f"; authorisation pending: {_pending_checks(auth)}") + ".")
    # ------------------------------------------------------------------ WAIT (shadow signals, developing setups)
    if shadow:
        r = max(shadow, key=lambda x: {"quant": 3, "chart_pattern": 2, "candlestick": 1}.get(x.engine, 0))
        return finish("WAIT", "SHADOW_SIGNAL_ONLY", f"WAIT - {r.engine} has a {r.signal['side']} setup, but that strategy is "
                      "SHADOW_ONLY (not independently validated): recorded as a shadow signal, not a trade.",
                      wait=_wait_from(r, r.signal))
    pend = [r for r in results if r.pending]
    if pend:
        r = pend[0] if lean == "NEUTRAL" else next((x for x in pend if x.pending.get("direction") == lean), pend[0])
        return finish("WAIT", "DEVELOPING_SETUP", f"WAIT - developing setup ({r.engine}): {r.pending.get('condition')}. "
                      f"Evidence groups bullish {bull or '-'}, bearish {bear or '-'}, missing {missing or '-'}"
                      + ("; timeframes conflict" if tfv["conflict"] else "") + ".", wait=_wait_pending(r, lean))
    return finish("WAIT", "NO_SETUP", f"WAIT - no eligible strategy has an entry and no engine has a developing setup. "
                  f"Lean: {lean.lower()} (groups bullish {bull or '-'}, bearish {bear or '-'}, missing {missing or '-'}).",
                  wait={"preferred_direction": lean if lean != "NEUTRAL" else None,
                        "conditions": "a new daily setup from the validated strategy, or a developing setup in an engine",
                        "level": _levels(by), "timeframe": "1d / 1h / 15m", "expires": None,
                        "invalidation": "not applicable until a setup forms"})


def _levels(by) -> dict:
    ms = by["market_structure"].detail or {}
    h1 = ms.get("1h") or {}
    return {"support": h1.get("support"), "resistance": h1.get("resistance"), "last_swing_high": h1.get("last_swing_high"),
            "last_swing_low": h1.get("last_swing_low")}


def _wait_from(r: EngineResult, sig: dict) -> dict:
    pl = sig.get("plan") or {}
    return {"preferred_direction": "BULLISH" if sig.get("side") == "BUY" else "BEARISH", "strategy": sig.get("strategy"),
            "conditions": f"{sig.get('strategy')} must be independently validated (eligibility), or a validated "
                          "strategy must give its own entry",
            "level": {"entry": pl.get("entry_zone") or pl.get("entry"), "stop": pl.get("stop_loss"),
                      "targets": pl.get("take_profit")},
            "timeframe": r.timeframe, "expires": pl.get("expires_at"),
            "invalidation": (pl.get("invalidation") or [f"stop {pl.get('stop_loss')}"])}


def _wait_pending(r: EngineResult, lean: str) -> dict:
    p = r.pending
    return {"preferred_direction": p.get("direction") if p.get("direction") in ("BULLISH", "BEARISH") else
            (lean if lean != "NEUTRAL" else None), "engine": r.engine, "conditions": p.get("condition"),
            "confirmation": p.get("confirmation"), "level": p.get("level"), "timeframe": p.get("timeframe") or r.timeframe,
            "expires": p.get("expires_at") or (f"in {p.get('expires_in_candles')} candles" if p.get("expires_in_candles") else None),
            "invalidation": p.get("invalidation")}


def _pending_checks(auth: dict) -> str:
    return ", ".join(f"{c['check']} ({c['result'].lower()})" for c in auth["checks"] if c["result"] != "PASS")


def _plan(snap, sig, vs, by, auth) -> dict:
    pl = sig["plan"]
    q = snap.get("quote") or {}
    sup = list(vs.supporting)
    con = []
    for r in by.values():
        if r.engine == "validated_strategy" or r.direction not in ("BULLISH", "BEARISH"):
            continue
        ((sup if (r.direction == "BULLISH") == (sig["side"] == "BUY") else con)).append(f"{r.engine}: {r.direction.lower()}")
    entry = pl.get("entry")
    risk = abs(entry - pl["stop_loss"]) if entry and pl.get("stop_loss") else None
    tp2 = entry + (1 if sig["side"] == "BUY" else -1) * 3 * risk if risk else None
    return {"instrument": snap["instrument"], "direction": sig["side"], "bid": q.get("bid"), "ask": q.get("ask"),
            "entry_zone": [entry, entry], "entry_trigger": "the next daily session after the daily close that formed the "
            "setup, at or better than the planned entry (the daily robot's tested rule)", "stop_loss": pl.get("stop_loss"),
            "take_profit_1": (pl.get("take_profit") or [None])[0], "take_profit_2": tp2,
            "take_profit_2_basis": "3R extension (TP1 is the strategy's own tested target)",
            "risk_reward": pl.get("risk_reward"), "position_size": (auth.get("sizing") or {}).get("lots"),
            "sizing": auth.get("sizing"), "holding_horizon": "days (daily strategy)", "validity": "until the next daily close",
            "expiry": (pd.Timestamp(snap["created_utc"]).normalize() + pd.Timedelta(days=1)).isoformat(),
            "strategy": f"{sig['strategy']} / {pl.get('strategy_detector')}", "supporting": sup, "conflicting": con,
            "invalidation": vs.invalidation}


def scenarios(by: dict, groups: dict, qa: dict) -> dict:
    lv = _levels(by)
    sw = (qa.get("swings") or {})
    hi = lv.get("resistance") or (sw.get("last_high") or {}).get("price")
    lo = lv.get("support") or (sw.get("last_low") or {}).get("price")
    exp = (qa.get("volatility") or {}).get("expected_move_next_h")
    return {"bullish": f"a 1h close above {hi} would open the next move up (structure break); expected 8-hour range about "
                       f"+-{exp}" if hi else "needs a confirmed swing high to break",
            "bearish": f"a 1h close below {lo} would break the last support / swing low" if lo else
                       "needs a confirmed swing low to break",
            "neutral": f"price staying between {lo} and {hi}: ranging until one side breaks" if hi and lo else
                       "no clear range"}
