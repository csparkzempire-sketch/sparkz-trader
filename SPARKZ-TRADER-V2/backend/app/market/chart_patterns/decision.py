"""
Chart-pattern intelligence: one BUY / SELL / WAIT / NO_TRADE per cycle, combining
  chart formations (formations.py + breakout.py) on H4 (major), H1 (context) and M15 (setup, CHART_TIMEFRAMES),
  the candlestick engine's patterns on the breakout / retest candles, market structure (BOS / CHoCH), the
  higher-timeframe trend, the M5 confirmation candle, history (memory.py) and the existing safety checks.

Evidence is grouped by the candles it comes from, and each group counts ONCE (its strongest item): a breakout candle
that is also a bearish engulfing and also a CHoCH is one piece of evidence, not three.
  geometry          +2 clean formation (quality >= 0.75), +1 acceptable (>= 0.5)
  breakout candle   +2 qualifying breakout, +3 with displacement (body >= 1 ATR); a candlestick pattern or a
                    BOS / CHoCH on the same candle is the same evidence (group max)
  retest candle     +2 held retest (CONSERVATIVE) - same grouping
  later candles     +1 each further candle with an agreeing structure break (max +1)
  higher TFs        H1 trend +1 / -1; H4 trend or H4 formation +1 / -1 (one group); both against -> WAIT
  prior trend       +1 continuation with the trend or reversal after a trend; -1 continuation against it
  volatility        -1 HIGH
  history           +1 reliable and positive (30+ comparable, 95 % CI above 0); -2 reliably negative
-> WEAK <= 2, MODERATE 3-4, STRONG 5-6, VERY_STRONG >= 7 (labels, not probabilities). BUY / SELL needs STRONG+.
SHADOW_MODE: decisions are shown and recorded only; the selector, eligibility, news protection, approvals and the
risk manager are unchanged and keep the final say.
"""

from __future__ import annotations

import os
from datetime import datetime

import numpy as np
import pandas as pd

from app.assistant.context import build
from app.market.candlestick_intelligence.context import closed_frame, context_at, direction_of
from app.market.candlestick_intelligence.decision import category
from app.market.candlestick_intelligence.geometry import geometry
from app.market.candlestick_intelligence.patterns import detect as candle_detect, hits_at
from app.market.candlestick_intelligence.plan import TF_MIN, risk_check
from app.market.chart_patterns import memory as mem
from app.market.chart_patterns.breakout import triggers, walk
from app.market.chart_patterns.formations import detect, prior_trend
from app.market.chart_patterns.geometry import Cfg, atr_at
from app.market.chart_patterns.plan import build as build_plan

STATUS = "SHADOW_MODE"
MAX_SPREAD_ATR = 0.20
RANK = {"CONFIRMED": 5, "BREAKOUT_PENDING": 4, "DEVELOPING": 3, "PROVISIONAL": 2, "FAILED": 1, "EXPIRED": 0}
RETEST_WINDOW = 10


def timeframes(env=os.environ) -> dict:
    raw = (env.get("CHART_TIMEFRAMES") or "").replace(" ", "")
    keys = ["direction", "structure", "setup", "confirmation"]
    vals = raw.split(",") if raw else []
    if len(vals) != 4 or not all(v in TF_MIN for v in vals):
        vals = ["4h", "1h", "15m", "5m"]
    out = dict(zip(keys, vals))
    out["entry"] = "1m"
    return out


def _s(d: str | None) -> int:
    return 1 if d in ("BULLISH", "UP", "BUY") else -1 if d in ("BEARISH", "DOWN", "SELL") else 0


def _ts(ctx, k: int) -> datetime:
    return (pd.Timestamp(ctx.f["timestamp"].iat[k]) + pd.Timedelta(minutes=ctx.minutes)).to_pydatetime()


def scan(df: pd.DataFrame | None, tf: str, cfg: Cfg) -> tuple[object, list[dict]]:
    """(context, formations with their state) at the last closed candle of df."""
    if df is None or len(df) < 60:
        return None, []
    ctx = build(df.reset_index(drop=True), tf)
    i = len(ctx.f) - 1
    out = []
    for f in detect(ctx, i, cfg):
        st = walk(ctx, f, i, cfg)
        out.append({"f": f, "st": st, "tf": tf})
    out.sort(key=lambda x: (RANK[x["st"]["state"]], x["f"].quality), reverse=True)
    return ctx, out


def describe(x: dict, ctx) -> dict:
    f, st = x["f"], x["st"]
    ts = ctx.f["timestamp"].astype(str).to_list()
    d = {"pattern": f.name, "family": f.family, "bias": f.bias, "timeframe": x["tf"], "state": st["state"],
         "direction": st["direction"], "quality": f.quality, "height": round(f.height, 3),
         "start": ts[f.start], "last_pivot": ts[f.end], "pivots": [{"time": ts[p.x], "price": round(p.y, 3), "kind": p.kind,
                                                                    "provisional": p.provisional} for p in f.pivots],
         "lines": {k: getattr(f, k).to_dict(ts) for k in ("upper", "lower", "neckline") if getattr(f, k) is not None},
         "up_trigger": st["up_trigger"], "down_trigger": st["down_trigger"], "events": [
             {**e, "time": ts[e["index"]]} for e in st["events"]], "detail": f.detail}
    for k in ("breakout", "retest"):
        if st.get(k):
            d[k] = {**st[k], "time": ts[st[k]["index"]]}
    return d


def _candles_on(g, found, k: int, s: int) -> list[str]:
    return [h.name for h in hits_at(found, g, k) if _s(h.direction) == s]


def analyse(frames: dict, now: datetime, *, symbol: str = "XAUUSD", quote: dict | None = None, spread: float = 0.0,
            stopped: str | None = None, guard_problem: str | None = None, news: dict | None = None,
            equity: float | None = None, instrument=None, risk_percent: float = 0.5, max_risk_percent: float = 1.0,
            memory_events: list[dict] | None = None, register=None, env=os.environ) -> dict:
    cfg = Cfg.from_env(env)
    tfs = timeframes(env)
    st_tf, cf_tf = tfs["setup"], tfs["confirmation"]
    out = {"instrument": symbol, "analysis_time": now.isoformat(timespec="seconds"), "status": STATUS,
           "timeframes": tfs, "entry_style": cfg.style, "decision": None}
    setup = closed_frame(frames.get(st_tf), TF_MIN[st_tf], now)
    price = (quote or {}).get("mid") if quote else (float(setup["close"].iat[-1]) if setup is not None and len(setup) else None)
    out["price"] = price
    fresh = {"setup_timeframe": st_tf, "last_closed_candle": None, "age_seconds": None,
             "quote_age_seconds": (quote or {}).get("age_s")}
    if setup is not None and len(setup):
        end = pd.Timestamp(setup["timestamp"].iat[-1]) + pd.Timedelta(minutes=TF_MIN[st_tf])
        fresh["last_closed_candle"] = end.isoformat()
        fresh["age_seconds"] = round((pd.Timestamp(now) - end).total_seconds())
    out["data_freshness"] = fresh

    def finish(decision, code, explanation, **kw):
        out.update(decision=decision, reason_code=code, explanation=explanation, **kw)
        out["signal"] = _signal(out, now)
        return out

    if stopped:
        return finish("NO_TRADE", "EMERGENCY_STOP", f"NO_TRADE - trading is stopped ({stopped}).")
    if guard_problem:
        return finish("NO_TRADE", "ACCOUNT_GUARD_BLOCK", f"NO_TRADE - account protection is active: {guard_problem}.")
    if setup is None or len(setup) < 120:
        return finish("NO_TRADE", "DATA_MISSING", f"NO_TRADE - fewer than 120 closed {st_tf} candles: chart formations "
                      "cannot be measured.")
    if fresh["age_seconds"] > 2 * TF_MIN[st_tf] * 60 + 60:
        return finish("NO_TRADE", "DATA_STALE", f"NO_TRADE - the last closed {st_tf} candle ended "
                      f"{fresh['age_seconds'] / 60:.0f} min ago: candles are stale.")
    if quote and quote.get("age_s") is not None and quote["age_s"] > 30:
        return finish("NO_TRADE", "DATA_STALE", f"NO_TRADE - the live price is {quote['age_s']:.0f} s old.")
    # ------------------------------------------------------------------ formations on every timeframe
    ctx, forms = scan(setup, st_tf, cfg)
    i = len(ctx.f) - 1
    a = atr_at(ctx, i)
    cx = context_at(ctx, geometry(ctx.f), i, (news or {}).get("mode", "NORMAL"))
    out["market"] = {k: cx.get(k) for k in ("trend", "regime", "support", "resistance", "location", "atr", "volatility",
                                             "momentum", "rsi", "structure_event")}
    if a and spread > MAX_SPREAD_ATR * a:
        return finish("NO_TRADE", "SPREAD_TOO_HIGH", f"NO_TRADE - the spread {spread:.2f} is {spread / a:.0%} of the "
                      f"{st_tf} ATR (limit {MAX_SPREAD_ATR:.0%}): a breakout entry would start too far behind.")
    if (news or {}).get("mode") == "RESTRICTED":
        return finish("NO_TRADE", "NEWS_RESTRICTED", f"NO_TRADE - high-impact news window: {(news or {}).get('reason')}.")
    htf = {}
    for role in ("direction", "structure"):
        tf = tfs[role]
        df = closed_frame(frames.get(tf), TF_MIN[tf], now)
        c2, f2 = scan(df, tf, cfg)
        htf[role] = {"timeframe": tf, "trend": direction_of(df, tf).get("direction", "UNKNOWN"),
                     "formations": [describe(x, c2) for x in f2[:3]] if c2 is not None else []}
    conf = closed_frame(frames.get(cf_tf), TF_MIN[cf_tf], now)
    m5 = "UNKNOWN"
    if conf is not None and len(conf):
        m5 = "UP" if conf["close"].iat[-1] > conf["open"].iat[-1] else "DOWN" if conf["close"].iat[-1] < conf["open"].iat[-1] else "FLAT"
    htf["confirmation"] = {"timeframe": cf_tf, "last_candle": m5}
    out["multi_timeframe"] = htf
    out["formations"] = [describe(x, ctx) for x in forms]
    out["chart"] = _chart(ctx, forms[:3])
    h1s, h4s = _s(htf["structure"]["trend"]), _s(htf["direction"]["trend"])
    h4f = next((x for x in htf["direction"]["formations"] if x["state"] in ("CONFIRMED", "DEVELOPING", "BREAKOUT_PENDING")), None)
    if not forms:
        s1, r1 = cx.get("support"), cx.get("resistance")
        out["market_direction"] = _direction(0, h1s, h4s)
        return finish("WAIT", "NO_FORMATION", f"WAIT - no chart formation on the {st_tf} chart right now. Support "
                      f"{s1}, resistance {r1}; H1 {htf['structure']['trend'].lower()}, H4 {htf['direction']['trend'].lower()}.",
                      wait={"developing_pattern": None, "resistance": r1, "support": s1, "preferred_bias": "NONE",
                            "confirmation_required": "a formation (two or more touches of each boundary) and a "
                                                     f"completed {st_tf} candle closing beyond one of its boundaries",
                            "invalidation": "not applicable until a formation exists", "timeframe": st_tf})
    best = forms[0]
    f, st = best["f"], best["st"]
    out["pattern"] = describe(best, ctx)
    d = _s(st["direction"]) or _s(f.bias)
    out["market_direction"] = _direction(d, h1s, h4s)
    up, dn = triggers(f, i)
    name = f.name.replace("_", " ").upper()
    # ------------------------------------------------------------------ not (yet) a breakout
    if st["state"] in ("PROVISIONAL", "DEVELOPING", "BREAKOUT_PENDING", "EXPIRED", "FAILED"):
        return finish("WAIT", f"PATTERN_{st['state']}", _wait_text(f, st, up, dn, st_tf, name),
                      wait=_wait(f, st, up, dn, st_tf, cfg))
    # ------------------------------------------------------------------ confirmed: evidence (grouped, once each)
    s = d
    g = geometry(ctx.f)
    found = candle_detect(g)
    bo, rt = st["breakout"], st.get("retest")
    groups: dict[str, list[tuple[int, str]]] = {}

    def add(group, pts, txt):
        groups.setdefault(group, []).append((pts, txt))
    add("geometry", 2 if f.quality >= 0.75 else 1 if f.quality >= 0.5 else 0, f"{name} geometry quality {f.quality}")
    k = bo["index"]
    add(f"candle {k}", 3 if bo.get("displacement") else 2, f"breakout candle {bo['distance_atr']} ATR beyond, body "
        f"{bo['body_atr']} ATR")
    cand_bo = _candles_on(g, found, k, s)
    for c in cand_bo:
        add(f"candle {k}", 2, f"candlestick {c.replace('_', ' ')} on the breakout candle")
    ev = str(ctx.st["event"].iat[k] or "")
    if ev and _s(ev.split("_")[-1]) == s:
        add(f"candle {k}", 2, f"{ev.replace('_', ' ')} on the breakout candle")
    cand_rt = []
    if rt:
        add(f"candle {rt['index']}", 2, f"retest of {rt['level']} held")
        cand_rt = _candles_on(g, found, rt["index"], s)
        for c in cand_rt:
            add(f"candle {rt['index']}", 2, f"candlestick {c.replace('_', ' ')} on the retest")
    later = [j for j in range(k + 1, i + 1) if (str(ctx.st["event"].iat[j] or "")) and
             _s(str(ctx.st["event"].iat[j]).split("_")[-1]) == s and (not rt or j != rt["index"])]
    if later:
        add("later structure", 1, f"{str(ctx.st['event'].iat[later[-1]]).replace('_', ' ')} after the breakout")
    add("h1", s * h1s, f"H1 trend {htf['structure']['trend'].lower()}")
    h4pts = s * h4s
    if h4f and _s(h4f["direction"] or h4f["bias"]):
        h4pts = max(h4pts, s * _s(h4f["direction"] or h4f["bias"])) if s * _s(h4f["direction"] or h4f["bias"]) > 0 else min(h4pts, -1)
    add("h4", h4pts, f"H4 trend {htf['direction']['trend'].lower()}" + (f", H4 {h4f['pattern'].replace('_', ' ')} "
                                                                        f"({h4f['state'].lower()})" if h4f else ""))
    pt = prior_trend(ctx, f.start, a)
    if f.family in ("CONTINUATION", "CHANNEL"):
        add("prior trend", 1 if pt == s else -1 if pt == -s else 0, f"prior trend {({1: 'up', -1: 'down', 0: 'none'})[pt]}")
    elif f.family == "REVERSAL":
        add("prior trend", 1 if pt == -s else 0, f"reverses a prior {({1: 'up', -1: 'down', 0: 'flat'})[pt]} move")
    if cx.get("volatility") == "HIGH":
        add("volatility", -1, "high volatility")
    hist = mem.comparable(memory_events or [], f.name, st_tf, st["direction"], pt * s, before=_utc(now).isoformat(),
                          style=cfg.style)
    if hist.get("reliable"):
        ci = (hist.get("expectancy_r") or {}).get("ci95") or [0, 0]
        add("history", 1 if ci[0] > 0 else -2 if ci[1] < 0 else 0, f"comparable history ({hist['n']} cases)")
    if bo.get("tick_volume_ratio") is not None:
        add("tick volume", 0, f"MT5 tick volume {bo['tick_volume_ratio']}x its median (activity, not exchange volume)")
    pts, supporting, conflicting, breakdown = 0, [], [], []
    for gname, items in groups.items():
        pos = max((x for x in items if x[0] > 0), default=None)
        neg = min((x for x in items if x[0] < 0), default=None)
        best_item = pos if pos and (not neg or pos[0] >= -neg[0]) else neg
        if best_item is None:
            breakdown.append(f"+0 {items[0][1]}")
            continue
        pts += best_item[0]
        breakdown.append(f"{best_item[0]:+d} {best_item[1]}" + (f" (+ {len(items) - 1} more on the same candles, counted once)"
                                                                   if len(items) > 1 else ""))
        (supporting if best_item[0] > 0 else conflicting).append(best_item[1])
    strength = category(pts)
    out["evidence"] = {"points": pts, "strength": strength, "breakdown": breakdown,
                       "candlestick_confirmation": {"breakout_candle": cand_bo, "retest_candle": cand_rt},
                       "market_structure": {"breakout_candle": ev or None, "later": [str(ctx.st['event'].iat[j]) for j in later]}}
    out["history"] = hist
    side = "BUY" if s == 1 else "SELL"
    plan = build_plan(f, st, ctx, spread, cfg.style, atr_at(ctx, (rt or bo)["index"]), st_tf,
                      _ts(ctx, (rt or bo)["index"]), cfg.validity, env)
    out.update(supporting=supporting, conflicting=conflicting, strength=strength)
    if plan:
        plan["estimated_holding"] = (f"measured-move trades usually need several {st_tf} candles; the history scan "
                                     f"follows each case for up to {mem.HORIZON} candles; not guaranteed")
        out["plan"] = plan
    lvl = (rt or bo)["level"]
    if cfg.style == "CONSERVATIVE" and not rt:
        left = RETEST_WINDOW - (i - bo["index"])
        if left <= 0:
            return finish("WAIT", "SIGNAL_EXPIRED", f"WAIT - {name} broke {st['direction'].lower()} at {bo['level']} but "
                          f"no retest came within {RETEST_WINDOW} candles: the conservative entry has expired.",
                          wait=_wait(f, st, up, dn, st_tf, cfg))
        return finish("WAIT", "AWAITING_RETEST", f"WAIT - {name} {'broke out above' if s == 1 else 'broke down below'} "
                      f"{bo['level']} ({strength}). CONSERVATIVE entry: wait for price to come back to {bo['level']} "
                      f"(within {cfg.retest_atr:g} ATR) and a {st_tf} candle closing {'above' if s == 1 else 'below'} it, "
                      f"within {left} candles.", preferred_direction=side,
                      wait={"developing_pattern": f.name, "resistance": up, "support": dn, "preferred_bias": f.bias if f.bias in ("BULLISH", "BEARISH") else ("BULLISH" if s == 1 else "BEARISH"),
                            "confirmation_required": f"a retest of {bo['level']} that holds, then a {cf_tf} candle closing "
                                                     f"{'up' if s == 1 else 'down'}",
                            "invalidation": f"a {st_tf} close back {'below' if s == 1 else 'above'} {bo['level']} (failed breakout)",
                            "timeframe": st_tf, "candles_left": left})
    exp = datetime.fromisoformat(plan["expires_at"]) if plan and plan.get("expires_at") else None
    if exp is not None and now >= exp:
        return finish("WAIT", "SIGNAL_EXPIRED", f"WAIT - the {name} {side} signal expired at {exp:%H:%M} UTC "
                      f"({cfg.validity} candles after the entry candle): not recommended any more.")
    if strength in ("WEAK", "MODERATE"):
        return finish("WAIT", "SETUP_TOO_WEAK", f"WAIT - {name} is confirmed {st['direction'].lower()} but scores "
                      f"{strength} ({pts} points): {'; '.join(conflicting[:2]) or 'not enough independent evidence'}. "
                      f"A {side} needs STRONG or better.", preferred_direction=side)
    if h1s == -s and h4s == -s:
        return finish("WAIT", "MTF_CONFLICT", f"WAIT - {name} points {'up' if s == 1 else 'down'} on {st_tf}, but H1 and "
                      "H4 both trend the other way: conflicting timeframes.", preferred_direction=None)
    if m5 not in ("UNKNOWN",) and m5 != ("UP" if s == 1 else "DOWN"):
        return finish("WAIT", "CONFIRMATION_TF_DISAGREES", f"WAIT - {name} {side} setup, but the last {cf_tf} candle "
                      f"closed {m5.lower()}: {side} needs a {cf_tf} candle closing {'up' if s == 1 else 'down'} inside "
                      f"{plan['entry_zone'] if plan else 'the entry zone'}.", preferred_direction=side)
    if not plan:
        return finish("WAIT", "NO_PLAN", f"WAIT - {name}: no valid entry could be built.", preferred_direction=side)
    if plan["problems"]:
        return finish("WAIT", plan["problems"][0], f"WAIT - {name}: target {plan['take_profit'][0]} from the entry zone "
                      f"{plan['entry_zone']} with stop {plan['stop_loss']} gives R:R {plan['risk_reward']} (minimum "
                      f"{plan['min_risk_reward']}): economically unattractive, rejected.", preferred_direction=side)
    px = price if price is not None else float(ctx.f["close"].iat[i])
    zone = plan["entry_zone"]
    beyond = (px - zone[1]) if s == 1 else (zone[0] - px)
    if beyond > 0.5 * a or s * (px - plan["take_profit"][0]) >= 0:
        return finish("WAIT", "ENTRY_MISSED", f"WAIT - price {px:.2f} has left the {name} entry zone {zone}: entering "
                      "now would be chasing. Only a return to the zone before expiry would qualify.", preferred_direction=side)
    if s * (px - plan["stop_loss"]) <= 0:
        return finish("WAIT", "PATTERN_INVALIDATED", f"WAIT - price {px:.2f} is through the {name} invalidation level "
                      f"{plan['stop_loss']}.", preferred_direction=None)
    rc = risk_check(plan, equity, instrument, risk_percent, max_risk_percent) if instrument else {
        "ok": None, "detail": "not checked: no instrument specification"}
    out["risk"] = rc
    if rc.get("ok") is False:
        return finish("NO_TRADE", "RISK_REJECTED", f"NO_TRADE - {rc['detail']}.")
    if register is not None:
        sig = register.offer(symbol, st_tf, f.name, side, str(ctx.f["timestamp"].iat[plan["entry_index"]]), plan, now)
        if sig["status"] != "ACTIVE":
            return finish("WAIT", sig["status"], f"WAIT - the {name} signal is {sig['status'].lower()}: {sig.get('reason')}. "
                          "It is not re-offered.")
    return finish(side, "PATTERN_CONFIRMED", f"{side} - {name} on {st_tf} {'broke out' if s == 1 else 'broke down'} at "
                  f"{lvl} ({cfg.style.lower()} entry), {strength} ({pts} points). Entry {zone}, stop {plan['stop_loss']}, "
                  f"targets {plan['take_profit']}, R:R {plan['risk_reward']}:1, valid until {exp:%H:%M} UTC. "
                  "SHADOW MODE: shown, not executed.", preferred_direction=side)


def _utc(t) -> pd.Timestamp:
    t = pd.Timestamp(t)
    return t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")


def _direction(d: int, h1: int, h4: int) -> str:
    sig = [x for x in (d, h1, h4) if x]
    if not sig:
        return "NEUTRAL"
    if all(x == sig[0] for x in sig):
        return "BULLISH" if sig[0] == 1 else "BEARISH"
    return "CONFLICTING"


def _wait(f, st, up, dn, tf, cfg) -> dict:
    s = _s(f.bias)
    r = lambda v: None if v is None else round(float(v), 3)          # noqa: E731
    if st["state"] in ("FAILED", "EXPIRED"):
        return {"developing_pattern": f.name, "state": st["state"], "resistance": r(up), "support": r(dn),
                "preferred_bias": "NONE", "confirmation_required": "a new formation", "timeframe": tf,
                "invalidation": "already invalidated" if st["state"] == "FAILED" else "expired"}
    if s == 0:
        need = f"BUY: a completed {tf} candle closing above {r(up)}; SELL: a completed {tf} candle closing below {r(dn)}"
        inv = "a breakout that closes back inside the formation (failed breakout)"
    else:
        lvl = up if s == 1 else dn
        need = (f"a completed {tf} candle closing {'above' if s == 1 else 'below'} {r(lvl)} by {cfg.break_atr:g} ATR"
                + (", then a retest that holds" if cfg.style == "CONSERVATIVE" else ""))
        inv = f"a completed {tf} candle closing {'below' if s == 1 else 'above'} {r(dn if s == 1 else up)}"
    return {"developing_pattern": f.name, "state": st["state"], "resistance": r(up), "support": r(dn),
            "preferred_bias": f.bias, "confirmation_required": need, "invalidation": inv, "timeframe": tf,
            "candles_before_expiry": max(0, cfg.expiry - st["candles_since_last_pivot"])}


def _wait_text(f, st, up, dn, tf, name) -> str:
    stt = st["state"]
    if stt == "PROVISIONAL":
        return (f"WAIT - a possible {name} is forming on {tf}, but its last swing is not confirmed yet (PROVISIONAL): "
                "nothing is tradable until the swing is confirmed and price breaks a boundary.")
    if stt == "FAILED":
        e = (st["events"] or [{}])[-1]
        return f"WAIT - the {name} on {tf} FAILED ({e.get('name', '').replace('_', ' ')}: {e.get('detail', '')})."
    if stt == "EXPIRED":
        return f"WAIT - the {name} on {tf} EXPIRED without a breakout."
    lead = "close to a breakout" if stt == "BREAKOUT_PENDING" else "developing"
    if f.bias in ("BILATERAL", "NEUTRAL"):
        return (f"WAIT - {name} on {tf} is {lead} (bilateral): BUY only on a completed candle close above {up:.2f}, "
                f"SELL only on a close below {dn:.2f}. No direction is forced before confirmation.")
    s = _s(f.bias)
    lvl = up if s == 1 else dn
    return (f"WAIT - {name} on {tf} is {lead}, {f.bias.lower()} bias. Confirmation: a completed {tf} candle closing "
            f"{'above' if s == 1 else 'below'} {lvl:.2f}. Invalidation: a close {'below' if s == 1 else 'above'} "
            f"{(dn if s == 1 else up):.2f}.")


def _chart(ctx, forms: list[dict], n: int = 160) -> dict:
    i = len(ctx.f) - 1
    lo = max(0, i - n + 1)
    df = ctx.f.iloc[lo:]
    candles = [{"t": str(t), "o": round(float(o), 3), "h": round(float(h), 3), "l": round(float(l), 3), "c": round(float(c), 3)}
               for t, o, h, l, c in zip(df["timestamp"], df["open"], df["high"], df["low"], df["close"])]
    lines = []
    for x in forms:
        f = x["f"]
        for k in ("upper", "lower", "neckline"):
            ln = getattr(f, k)
            if ln is None:
                continue
            x0 = max(ln.x0, lo)
            x1 = i if f.detail.get("apex_row") is None else max(x0, min(i, f.detail["apex_row"]))
            lines.append({"pattern": f.name, "kind": k, "i0": x0 - lo, "i1": x1 - lo, "y0": round(ln.at(x0), 3),
                          "y1": round(ln.at(x1), 3)})
    marks = []
    for x in forms[:1]:
        for p in x["f"].pivots:
            if p.x >= lo:
                marks.append({"i": p.x - lo, "y": round(p.y, 3), "kind": p.kind, "provisional": p.provisional})
        for k in ("breakout", "retest"):
            b = x["st"].get(k)
            if b and b["index"] >= lo:
                marks.append({"i": b["index"] - lo, "y": b["close"], "kind": k})
    return {"candles": candles, "lines": lines, "marks": marks}


def _signal(o: dict, now) -> dict:
    p, pl, ev = o.get("pattern") or {}, o.get("plan") or {}, o.get("evidence") or {}
    mtf = o.get("multi_timeframe") or {}
    return {"instrument": o["instrument"], "current_price": o.get("price"), "decision": o["decision"],
            "chart_pattern": p.get("pattern"), "pattern_state": p.get("state"),
            "candlestick_confirmation": ev.get("candlestick_confirmation"), "market_structure": ev.get("market_structure"),
            "higher_timeframe_direction": {k: (mtf.get(k) or {}).get("trend") for k in ("direction", "structure")},
            "market_direction": o.get("market_direction"),
            "breakout_status": (p.get("direction") and f"{p['state']} {p['direction']}") or p.get("state"),
            "entry_zone": pl.get("entry_zone"), "entry_trigger": pl.get("trigger"), "stop_loss": pl.get("stop_loss"),
            "take_profit": pl.get("take_profit"), "risk_reward": pl.get("risk_reward"),
            "validity": {"candles": pl.get("validity_candles"), "expires_at": pl.get("expires_at")} if pl else None,
            "estimated_holding": pl.get("estimated_holding"), "invalidation": pl.get("invalidation") or
            (o.get("wait") or {}).get("invalidation"), "supporting_evidence": o.get("supporting", []),
            "conflicting_evidence": o.get("conflicting", []), "data_freshness": o.get("data_freshness"),
            "strength": o.get("strength"), "reason_code": o.get("reason_code"), "timestamp": pd.Timestamp(now).isoformat(),
            "mode": STATUS}
