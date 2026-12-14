"""
One structured decision per analysis cycle: BUY, SELL, WAIT or NO_TRADE - never a bare "no trade".

Timeframes (configurable CANDLE_TIMEFRAMES): H4 direction, H1 structure, M15 setup, M5 confirmation, M1 optional.
Only CLOSED candles give confirmed patterns; the forming candle is analysed separately and labelled PROVISIONAL.

Score (deterministic points, shown with the breakdown):
  geometry      +2 clean shape (quality >= 0.75), +1 acceptable (>= 0.5)
  location      +2 bullish at support / bearish at resistance; -2 the opposite; continuation patterns +1 with room
  setup trend   continuation: +1 with the trend, -2 against;  reversal: +1 when it reverses a move into the level
  higher TFs    +1 for each of H1 / H4 agreeing, -2 when both oppose
  momentum      +1 RSI agrees, -1 RSI disagrees
  confirmation  +2 a later closed candle closed beyond the pattern in its direction; 0 while unconfirmed
  confluence    +1 for each agreeing price-action event (sweep, CHoCH, BOS, FVG, rejection), at most +2
  volatility    -1 HIGH or LOW volatility
  history       +1 comparable history positive and reliable (>= 30 cases, 95 % interval above 0); -2 reliably negative
  -> WEAK <= 2, MODERATE 3-4, STRONG 5-6, VERY_STRONG >= 7 (labels, not probabilities)

BUY / SELL only when ALL hold: strength STRONG or better; confirmed; the last closed M5 candle agrees (when M5 is
available); H1 and H4 not both against; a plan with R:R >= CANDLE_MIN_RR and a structural target; the price still
inside (or within 0.25 ATR of) the entry zone and the signal not expired; the risk rule passes. Otherwise WAIT
with the preferred direction and the exact condition still missing. NO_TRADE when the market is unsafe: stale
data, spread above 20 % of the setup ATR, a news restriction, the account guard or the emergency stop.
Status SHADOW_MODE: decisions are shown (MANUAL) and recorded; nothing is executed.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

from app.assistant.context import build
from app.market.candlestick_intelligence import memory as mem
from app.market.candlestick_intelligence.context import closed_frame, context_at, direction_of
from app.market.candlestick_intelligence.geometry import geometry
from app.market.candlestick_intelligence.patterns import INFO, detect, hits_at
from app.market.candlestick_intelligence.plan import TF_MIN, build_plan, risk_check
from app.market.candlestick_intelligence.price_action import events

SETUP, CONFIRM, H1, H4, ENTRY = "15m", "5m", "1h", "4h", "1m"
LOOKBACK = 3                    # patterns completed on the last 3 closed setup candles are considered
MAX_SPREAD_ATR = 0.20
STATUS = "SHADOW_MODE"


def timeframes(env=os.environ) -> dict:
    raw = (env.get("CANDLE_TIMEFRAMES") or "").replace(" ", "")
    keys = ["direction", "structure", "setup", "confirmation"]
    vals = raw.split(",") if raw else [H4, H1, SETUP, CONFIRM]
    tfs = dict(zip(keys, vals)) if len(vals) == 4 and all(v in TF_MIN for v in vals) else dict(zip(keys, [H4, H1, SETUP, CONFIRM]))
    tfs["entry"] = ENTRY
    return tfs


def category(points: int) -> str:
    return "WEAK" if points <= 2 else "MODERATE" if points <= 4 else "STRONG" if points <= 6 else "VERY_STRONG"


def _sign(d: str) -> int:
    return 1 if d in ("BULLISH", "UP") else -1 if d in ("BEARISH", "DOWN") else 0


def score(hit, cx: dict, htf: dict, confirmed: bool, pa: list[dict], hist: dict | None) -> tuple[int, list[str]]:
    s = _sign(hit.direction)
    pts, why = 0, []

    def add(p, txt):
        nonlocal pts
        pts += p
        why.append(f"{p:+d} {txt}")
    add(2 if hit.geometry >= 0.75 else 1 if hit.geometry >= 0.5 else 0, f"shape quality {hit.geometry:.2f}")
    loc = cx["location"]
    if hit.kind == "CONTINUATION":
        blocked = (s == 1 and loc.startswith("AT_RESISTANCE")) or (s == -1 and loc == "AT_SUPPORT")
        add(-1 if blocked else 1, "continuation " + ("into the next level" if blocked else "with room to move"))
    elif (s == 1 and loc in ("AT_SUPPORT", "AT_SUPPORT_AND_RESISTANCE")) or (s == -1 and loc in ("AT_RESISTANCE", "AT_SUPPORT_AND_RESISTANCE")):
        add(2, f"at {'support' if s == 1 else 'resistance'}")
    elif (s == 1 and loc == "AT_RESISTANCE") or (s == -1 and loc == "AT_SUPPORT"):
        add(-2, f"at {'resistance' if s == 1 else 'support'} (wrong location)")
    else:
        add(0, "mid-range (no level)")
    tr = _sign(cx["trend"])
    if hit.kind == "CONTINUATION":
        add(1 if tr == s else -2 if tr == -s else 0, f"setup trend {cx['trend']}")
    else:
        add(1 if tr == -s else 0, f"reverses a {cx['trend'].lower()} move" if tr == -s else f"setup trend {cx['trend']}")
    agree = [k for k in ("structure", "direction") if _sign((htf.get(k) or {}).get("direction")) == s]
    oppose = [k for k in ("structure", "direction") if _sign((htf.get(k) or {}).get("direction")) == -s]
    if len(oppose) == 2:
        add(-2, "H1 and H4 both against")
    else:
        add(len(agree), f"higher timeframes agreeing: {len(agree)}")
    m = _sign(cx.get("momentum") or "")
    add(1 if m == s else -1 if m == -s else 0, f"momentum {cx.get('momentum')}")
    add(2 if confirmed else 0, "confirmed by a later close" if confirmed else "not confirmed yet")
    conf = [e for e in pa if _sign(e["direction"]) == s and any(k in e["name"] for k in
                                                                   ("sweep", "choch", "bos", "fvg", "rejection"))]
    add(min(2, len(conf)), "confluence: " + (", ".join(sorted({e["name"] for e in conf})) or "none"))
    if cx.get("volatility") in ("HIGH", "LOW"):
        add(-1, f"{cx['volatility'].lower()} volatility")
    if hist and hist.get("reliable"):
        ci = (hist.get("expectancy_r") or {}).get("ci95") or [0, 0]
        add(1 if ci[0] > 0 else -2 if ci[1] < 0 else 0, f"comparable history ({hist['n']} cases)")
    else:
        add(0, "comparable history not reliable (sample too small or none)")
    return pts, why


def analyse(frames: dict[str, pd.DataFrame | None], now: datetime, *, symbol: str = "XAUUSD",
            quote: dict | None = None, spread: float = 0.0, stopped: str | None = None,
            guard_problem: str | None = None, news: dict | None = None, equity: float | None = None,
            instrument=None, risk_percent: float = 0.5, max_risk_percent: float = 1.0,
            memory_events: list[dict] | None = None, register=None, env=os.environ) -> dict:
    """frames: timeframe -> candles (may include a forming candle; it is separated here)."""
    tfs = timeframes(env)
    st_tf, cf_tf = tfs["setup"], tfs["confirmation"]
    out = {"instrument": symbol, "analysis_time": now.isoformat(timespec="seconds"), "status": STATUS,
           "timeframes": tfs, "decision": None}
    setup = closed_frame(frames.get(st_tf), TF_MIN[st_tf], now)
    price = (quote or {}).get("mid") if quote else (float(setup["close"].iat[-1]) if setup is not None else None)
    out["price"] = price
    # ---------------------------------------------------------------- multi-timeframe
    mtf = {k: direction_of(closed_frame(frames.get(tfs[k]), TF_MIN[tfs[k]], now), tfs[k])
           for k in ("direction", "structure")}
    conf_df = closed_frame(frames.get(cf_tf), TF_MIN[cf_tf], now)
    if conf_df is not None and len(conf_df):
        last = conf_df.iloc[-1]
        mtf["confirmation"] = {"direction": "UP" if last["close"] > last["open"] else "DOWN" if last["close"] < last["open"] else "FLAT",
                               "close": float(last["close"]), "candle": str(last["timestamp"])}
    else:
        mtf["confirmation"] = {"direction": "UNKNOWN", "why": f"no closed {cf_tf} candles"}
    ent = closed_frame(frames.get("1m"), 1, now)
    mtf["entry"] = ({"direction": "UP" if ent["close"].iat[-1] > ent["open"].iat[-1] else "DOWN", "candle": str(ent["timestamp"].iat[-1])}
                    if ent is not None and len(ent) else {"direction": "UNKNOWN", "why": "no 1-minute candles (optional)"})
    out["multi_timeframe"] = mtf

    def finish(decision, code, explanation, **kw):
        out.update(decision=decision, reason_code=code, explanation=explanation, **kw)
        out["signal"] = _signal(out, now)
        if decision == "WAIT":
            out["wait"] = _wait(out, st_tf, cf_tf)
        return out
    # ---------------------------------------------------------------- safety
    if stopped:
        return finish("NO_TRADE", "EMERGENCY_STOP", f"NO_TRADE - trading is stopped ({stopped}).")
    if guard_problem:
        return finish("NO_TRADE", "ACCOUNT_GUARD_BLOCK", f"NO_TRADE - account protection is active: {guard_problem}.")
    if setup is None or len(setup) < 120:
        return finish("NO_TRADE", "DATA_STALE", f"NO_TRADE - fewer than 120 closed {st_tf} candles: no reliable analysis.")
    last_close = pd.Timestamp(setup["timestamp"].iat[-1]) + pd.Timedelta(minutes=TF_MIN[st_tf])
    age = (pd.Timestamp(now) - last_close).total_seconds()
    if age > 2 * TF_MIN[st_tf] * 60 + 60:
        return finish("NO_TRADE", "DATA_STALE", f"NO_TRADE - the last closed {st_tf} candle ended {age / 60:.0f} min ago: "
                                                "market data is stale.")
    if quote and quote.get("age_s") is not None and quote["age_s"] > 30:
        return finish("NO_TRADE", "DATA_STALE", f"NO_TRADE - the live price is {quote['age_s']:.0f} s old.")
    ctx = build(setup, st_tf)
    g = geometry(ctx.f)
    i = len(ctx.f) - 1
    cx = context_at(ctx, g, i, (news or {}).get("mode", "NORMAL"))
    out["market"] = cx
    if cx["atr"] and spread > MAX_SPREAD_ATR * cx["atr"]:
        return finish("NO_TRADE", "SPREAD_TOO_HIGH", f"NO_TRADE - the spread {spread:.2f} is {spread / cx['atr']:.0%} of "
                                                     f"the {st_tf} ATR (limit {MAX_SPREAD_ATR:.0%}).")
    if (news or {}).get("mode") == "RESTRICTED":
        return finish("NO_TRADE", "NEWS_RESTRICTED", f"NO_TRADE - high-impact news window: {(news or {}).get('reason')}.")
    # ---------------------------------------------------------------- patterns and events
    found = detect(g)
    a = cx["atr"] or 0
    cands = []
    for j in range(max(0, i - LOOKBACK + 1), i + 1):
        for h in hits_at(found, g, j):
            if h.direction == "NEUTRAL":
                continue
            first = j - h.candles + 1
            lo_, hi_ = float(g.l[first:j + 1].min()), float(g.h[first:j + 1].max())
            later = range(j + 1, i + 1)
            confirmed = (not h.needs_confirmation) or any(
                (g.c[k] > hi_ if h.direction == "BULLISH" else g.c[k] < lo_) for k in later)
            pa = [e for k in range(first, i + 1) for e in events(g, ctx, k, cx["support"], cx["resistance"])]
            cxj = context_at(ctx, g, j, (news or {}).get("mode", "NORMAL"))
            htf_lab = _htf_label(h.direction, mtf)
            hist = mem.comparable(memory_events or [], h.name, st_tf, cxj["location"].replace("AT_SUPPORT_AND_RESISTANCE", "BOTH"),
                                  htf_lab, before=_utc(now).isoformat())
            pts, why = score(h, cxj, mtf, confirmed, pa, hist)
            cands.append({"hit": h, "pattern_low": lo_, "pattern_high": hi_, "confirmed": confirmed, "points": pts,
                          "breakdown": why, "strength": category(pts), "events": pa, "history": hist,
                          "close_time": (pd.Timestamp(ctx.f["timestamp"].iat[j]) + pd.Timedelta(minutes=TF_MIN[st_tf])).to_pydatetime(),
                          "context": cxj})
    pa_now = events(g, ctx, i, cx["support"], cx["resistance"])
    out["price_action"] = [{k: v for k, v in e.items() if k != "index"} for e in pa_now]
    out["detected"] = [{"pattern": c["hit"].name, "category": c["hit"].category, "direction": c["hit"].direction,
                        "kind": c["hit"].kind, "strength": c["strength"], "points": c["points"],
                        "candle_close": c["close_time"].isoformat(), "timeframe": st_tf,
                        "status": "CONFIRMED" if c["confirmed"] else "AWAITING_CONFIRMATION",
                        "score_breakdown": c["breakdown"]} for c in cands]
    out["indecision"] = [h.name for h in hits_at(found, g, i) if h.direction == "NEUTRAL"]
    out["provisional"] = _provisional(frames.get(st_tf), setup, st_tf, now)
    if not cands:
        s1, r1 = cx["support"], cx["resistance"]
        return finish("WAIT", "NO_PATTERN", f"WAIT - no directional pattern on the last {LOOKBACK} closed {st_tf} "
                      f"candles. {st_tf} trend {cx['trend'].lower()}, regime {cx['regime']}. Watching support "
                      f"{s1} and resistance {r1}: a bullish rejection at {s1} or a bearish rejection at {r1} would "
                      "form a setup.", preferred_direction=None)
    best = max(cands, key=lambda c: (c["points"], c["hit"].index))
    h = best["hit"]
    d = h.direction
    side = "BUY" if d == "BULLISH" else "SELL"
    hs, hr = _htf_levels(closed_frame(frames.get(tfs["structure"]), TF_MIN[tfs["structure"]], now), tfs["structure"])
    plan = build_plan(d, best["pattern_low"], best["pattern_high"], float(g.c[i]), a, spread, cx["supports"],
                      cx["resistances"], hs, hr, confirmed=best["confirmed"], tf=st_tf, pattern_close_time=best["close_time"],
                      env=env)
    plan["estimated_holding"] = _holding(best["history"], st_tf)
    rc = risk_check(plan, equity, instrument, risk_percent, max_risk_percent) if instrument else {
        "ok": None, "detail": "not checked: no instrument specification"}
    out.update(pattern={"name": h.name, "category": h.category, "kind": h.kind, "direction": d, "timeframe": st_tf,
                        "candle_close": best["close_time"].isoformat(), "strength": best["strength"],
                        "points": best["points"], "score_breakdown": best["breakdown"],
                        "confirmed": best["confirmed"], "range": [best["pattern_low"], best["pattern_high"]]},
               plan=plan, risk=rc, history=best["history"],
               supporting=[w for w in best["breakdown"] if w.startswith("+") and not w.startswith("+0")],
               conflicting=[w for w in best["breakdown"] if w.startswith("-")])
    name = h.name.replace("_", " ").upper()
    lvl = best["pattern_high"] if side == "BUY" else best["pattern_low"]
    exp = datetime.fromisoformat(plan["expires_at"]) if plan.get("expires_at") else None
    # ---------------------------------------------------------------- the gates, in the order a trader would ask
    if exp is not None and now >= exp:
        return finish("WAIT", "SIGNAL_EXPIRED", f"WAIT - the {name} on {st_tf} expired at {exp:%H:%M} UTC "
                      f"({plan['validity_candles']} candles): the opportunity is over; a new pattern is needed.",
                      preferred_direction=None)
    if best["strength"] in ("WEAK", "MODERATE"):
        return finish("WAIT", "SETUP_TOO_WEAK", f"WAIT - {name} on {st_tf} scores {best['strength']} "
                      f"({best['points']} points): {'; '.join(out['conflicting'][:2]) or 'not enough confluence'}. "
                      f"A {side} needs STRONG or better.", preferred_direction=side if best["points"] >= 3 else None)
    if not best["confirmed"]:
        return finish("WAIT", "AWAITING_CONFIRMATION", f"WAIT - {name} on {st_tf} needs confirmation: {side} requires "
                      f"a completed {st_tf} candle closing {'above' if side == 'BUY' else 'below'} {lvl:.2f}"
                      + (f" before {exp:%H:%M} UTC" if exp else "") + ".", preferred_direction=side,
                      required_condition=f"{st_tf} close {'above' if side == 'BUY' else 'below'} {lvl:.2f}")
    m5 = mtf["confirmation"].get("direction")
    if m5 not in ("UNKNOWN",) and m5 != ("UP" if side == "BUY" else "DOWN"):
        return finish("WAIT", "CONFIRMATION_TF_DISAGREES", f"WAIT - {name} is confirmed on {st_tf}, but the last {cf_tf} "
                      f"candle closed {m5.lower()}. {side} confirmation requires a completed {cf_tf} candle closing "
                      f"{'up' if side == 'BUY' else 'down'}" + (f" inside the entry zone {plan['entry_zone']}" if plan else "") + ".",
                      preferred_direction=side, required_condition=f"{cf_tf} candle closing {'up' if side == 'BUY' else 'down'}")
    s = _sign(d)
    if all(_sign((mtf.get(k) or {}).get("direction")) == -s for k in ("structure", "direction")):
        return finish("WAIT", "MTF_DISAGREEMENT", f"WAIT - {name} on {st_tf} points {d.lower()}, but H1 and H4 both point "
                      "the other way: counter-trend setups are not taken.", preferred_direction=None)
    if "NO_STRUCTURAL_TARGET" in plan["problems"]:
        return finish("WAIT", "NO_STRUCTURAL_TARGET", f"WAIT - {name}: no {'resistance' if side == 'BUY' else 'support'} "
                      "level gives a target; a trade without a structural target is not proposed.", preferred_direction=side)
    if "RR_TOO_LOW" in plan["problems"]:
        return finish("WAIT", "RR_TOO_LOW", f"WAIT - {name}: the first target {plan['take_profit'][0]} gives only "
                      f"{plan['risk_reward']}:1 from the entry zone (minimum {plan['min_risk_reward']}:1). A better entry "
                      f"{'lower' if side == 'BUY' else 'higher'} in the zone, or a farther target, is needed.",
                      preferred_direction=side)
    zone = plan["entry_zone"]
    px = price if price is not None else float(g.c[i])
    beyond = (px - zone[1]) if side == "BUY" else (zone[0] - px)
    if beyond > 0.25 * a or (plan["take_profit"] and ((px >= plan["take_profit"][0]) if side == "BUY" else (px <= plan["take_profit"][0]))):
        return finish("WAIT", "ENTRY_MISSED", f"WAIT - the {name} entry zone {zone} has been left behind (price {px:.2f}): "
                      "entering now would be chasing. Wait for a return to the zone before the signal expires.",
                      preferred_direction=side, required_condition=f"price back inside {zone}")
    if (side == "BUY" and px <= plan["stop_loss"]) or (side == "SELL" and px >= plan["stop_loss"]):
        return finish("WAIT", "SETUP_INVALIDATED", f"WAIT - price {px:.2f} is through the invalidation level "
                      f"{plan['stop_loss']}: the {name} setup failed.", preferred_direction=None)
    if rc.get("ok") is False:
        return finish("NO_TRADE", "RISK_REJECTED", f"NO_TRADE - {rc['detail']}.")
    if register is not None:
        sig = register.offer(symbol, st_tf, h.name, side, best["close_time"].isoformat(), plan, now)
        if sig["status"] != "ACTIVE":
            return finish("WAIT", sig["status"], f"WAIT - the {name} signal is {sig['status'].lower()}: "
                          f"{sig.get('reason')}. It is not re-offered.", preferred_direction=None)
    return finish(side, "SETUP_CONFIRMED", f"{side} - {name} on {st_tf}, {best['strength']} ({best['points']} points), "
                  f"{cx['location'].replace('_', ' ').lower()}, {st_tf} trend {cx['trend'].lower()}. Entry zone {zone}, "
                  f"stop {plan['stop_loss']}, targets {plan['take_profit']}, R:R {plan['risk_reward']}:1, valid until "
                  f"{exp:%H:%M} UTC ({plan['validity_candles']} {st_tf} candles). SHADOW MODE: shown, not executed.",
                  preferred_direction=side)


def _htf_levels(df, tf) -> tuple[list[float], list[float]]:
    if df is None or len(df) < 60:
        return [], []
    from app.market.candlestick_intelligence.context import levels_at
    c = build(df.reset_index(drop=True), tf)
    return levels_at(c, len(c.f) - 1)


def _signal(o: dict, now) -> dict:
    """The structured decision record (the same fields for every outcome; empty where not applicable)."""
    p, pl = o.get("pattern") or {}, o.get("plan") or {}
    m = o.get("market") or {}
    return {"instrument": o["instrument"], "current_price": o.get("price"), "decision": o["decision"],
            "direction": {"BUY": "BUY", "SELL": "SELL"}.get(o["decision"], o.get("preferred_direction") or "NONE"),
            "pattern": p.get("name"), "timeframe": p.get("timeframe") or o["timeframes"]["setup"],
            "market_context": {k: m.get(k) for k in ("trend", "regime", "location", "volatility", "momentum")} if m else None,
            "entry_zone": pl.get("entry_zone"), "entry_confirmation": pl.get("trigger"),
            "stop_loss": pl.get("stop_loss"), "take_profit": pl.get("take_profit"),
            "risk_reward": pl.get("risk_reward"),
            "validity": {"candles": pl.get("validity_candles"), "expires_at": pl.get("expires_at")} if pl else None,
            "estimated_holding": pl.get("estimated_holding"), "invalidation": pl.get("invalidation"),
            "supporting_evidence": o.get("supporting", []), "conflicting_evidence": o.get("conflicting", []),
            "strength": p.get("strength"), "reason_code": o.get("reason_code"),
            "timestamp": pd.Timestamp(now).isoformat(), "mode": STATUS}


def _wait(o: dict, st_tf: str, cf_tf: str) -> dict:
    """A WAIT always names: preferred direction, exact price condition, confirmation candle, timeframe, invalidation."""
    side = o.get("preferred_direction")
    pl, p, m = o.get("plan") or {}, o.get("pattern") or {}, o.get("market") or {}
    if side and pl:
        lo, hi = (p.get("range") or [None, None])
        lvl = hi if side == "BUY" else lo
        cond = o.get("required_condition") or (f"price inside the entry zone {pl['entry_zone']}, "
                                               f"{st_tf} close {'above' if side == 'BUY' else 'below'} {lvl:.2f}")
        return {"preferred_direction": side, "price_condition": cond,
                "confirmation_candle": f"a completed {st_tf} candle closing {'above' if side == 'BUY' else 'below'} "
                                       f"{lvl:.2f}, then a {cf_tf} candle closing {'up' if side == 'BUY' else 'down'}",
                "timeframe": st_tf, "invalidation": (pl.get("invalidation") or [None])[0],
                "expires_at": pl.get("expires_at")}
    s1, r1 = m.get("support"), m.get("resistance")
    return {"preferred_direction": "NONE",
            "price_condition": (f"a bullish rejection pattern at support {s1} or a bearish one at resistance {r1}"
                                if s1 or r1 else "a new directional pattern"),
            "confirmation_candle": f"a completed {st_tf} candle confirming that pattern, then a {cf_tf} candle agreeing",
            "timeframe": st_tf,
            "invalidation": "not applicable until a setup forms", "expires_at": None}


def _utc(t) -> pd.Timestamp:
    t = pd.Timestamp(t)
    return t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")


def _htf_label(direction: str, mtf: dict) -> str:
    s = _sign(direction)
    signs = [_sign((mtf.get(k) or {}).get("direction")) for k in ("structure", "direction")]
    agree, oppose = sum(x == s for x in signs if x), sum(x == -s for x in signs if x)
    return "AGREE" if agree and not oppose else "OPPOSE" if oppose and not agree else "MIXED"


def _holding(hist: dict | None, tf: str) -> str:
    if hist and hist.get("reliable"):
        return f"comparable cases resolved within about {mem.HORIZON} {tf} candles; not guaranteed"
    return f"strategy-dependent; the history scan follows each case for up to {mem.HORIZON} {tf} candles; not guaranteed"


def _provisional(raw: pd.DataFrame | None, closed: pd.DataFrame | None, tf: str, now: datetime) -> dict | None:
    """The forming candle (if present), analysed with the closed ones - PROVISIONAL, never a signal."""
    if raw is None or closed is None or len(raw) <= len(closed):
        return None
    df = pd.concat([closed, raw.iloc[[len(closed)]]]).reset_index(drop=True)
    g = geometry(df)
    i = len(df) - 1
    names = [h.name for h in hits_at(detect(g), g, i)]
    return {"status": "PROVISIONAL", "timeframe": tf, "candle_open": str(df["timestamp"].iat[i]),
            "shape": g.row(i), "patterns_if_it_closed_now": names,
            "note": "the candle is still forming: nothing here is a signal"}
