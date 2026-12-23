"""
Chart scan: one press reads the whole chart and says what the market is doing now, which strategy fits,
where an entry and a stop would go, and how often the same reading was right on THIS chart's own history.

Nothing here is a fixed drawing. Every number comes from the candles:

  state      BULLISH when the swing structure is up (last break was upward), EMA20 > EMA50, the close is above
             EMA50 and ADX >= 20; BEARISH the mirror; otherwise CONSOLIDATING. The same rule is applied to
             every past candle with only the candles known then (no look-ahead).
  track      For every past candle with the same state: how often price moved 1 ATR in the called direction
             before 1 ATR against it within `horizon` candles (for CONSOLIDATING: how often the close
             `horizon` candles later was still inside the 20-candle range). Compared with all candles
             (the base rate), so you can see whether the call adds anything on this market.
  path       Where price actually went `horizon` candles after past candles in the same state, in ATR
             units, scaled to today's ATR: the 25th / 50th / 75th percentile. That is the drawn cone.
  plan       Trend: entry at the close, stop beyond the last confirmed swing (0.2 ATR of room), target 2R
             capped at the next level. The same plan replayed on every past candle of the same state gives
             its hit rate and average R after the spread. Range: WAIT for a close outside the 20-candle range;
             the record shown is fading the range edges (stop 1 ATR outside, target the middle), which lost
             money on gold, BTC, ETH and EURUSD at 1h / 4h / 1d when this was written - the reason to wait.

The output is a reading, not a promise: a market can do the opposite of its own history.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from app.assistant.context import Context, build

ADX_MIN = 20.0
HORIZON = 10          # candles ahead for the track record and the path
MAX_HOLD = 50         # candles a replayed plan may stay open
RR = 2.0


def _t(ts) -> int:
    return int(pd.Timestamp(ts).timestamp())


def states(ctx: Context) -> np.ndarray:
    """+1 bullish, -1 bearish, 0 consolidating, per candle, from data known at that candle."""
    f = ctx.f
    trend = ctx.st["trend"].to_numpy()
    c, e20, e50 = f["close"].to_numpy(float), f["ema_fast"].to_numpy(float), f["ema_slow"].to_numpy(float)
    adx = np.nan_to_num(f["adx"].to_numpy(float), nan=0.0)
    bull = (trend == 1) & (e20 > e50) & (c > e50) & (adx >= ADX_MIN)
    bear = (trend == -1) & (e20 < e50) & (c < e50) & (adx >= ADX_MIN)
    return np.where(bull, 1, np.where(bear, -1, 0)).astype(int)


def _first_touch(hi, lo, i, h, up_px, dn_px) -> int:
    """+1 if `up_px` is reached before `dn_px` within h candles after i, -1 the other way, 0 neither (or both in
    the same candle, counted as a loss for the caller to decide)."""
    for k in range(i + 1, min(len(hi), i + 1 + h)):
        u, d = hi[k] >= up_px, lo[k] <= dn_px
        if u and d:
            return 2                      # same candle: unknown order
        if u:
            return 1
        if d:
            return -1
    return 0


def _swing_stop(ctx: Context, i: int, d: int) -> float | None:
    pts = ctx.swing_lows(i, 200) if d == 1 else ctx.swing_highs(i, 200)
    if not pts:
        return None
    atr = float(ctx.f["atr"].iat[i])
    px = float(ctx.f["close"].iat[i])
    for _, p in reversed(pts):            # the nearest swing on the right side of price
        if (d == 1 and p < px) or (d == -1 and p > px):
            return p - d * 0.2 * atr
    return None


def _trend_plan(ctx: Context, i: int, d: int, levels_px: list[float]) -> dict | None:
    entry = float(ctx.f["close"].iat[i])
    stop = _swing_stop(ctx, i, d)
    if stop is None:
        return None
    risk = abs(entry - stop)
    atr = float(ctx.f["atr"].iat[i])
    if risk <= 0 or not np.isfinite(atr) or risk > 4 * atr:
        return None
    target = entry + d * RR * risk
    capped = None
    ahead = [p for p in levels_px if (p - entry) * d > 0.5 * risk]
    if ahead:
        nxt = min(ahead, key=lambda p: abs(p - entry))
        if abs(nxt - entry) < abs(target - entry):
            target, capped = nxt, nxt
    return {"direction": d, "entry": entry, "stop": stop, "target": target, "capped_at_level": capped}


def _range_plan(ctx: Context, i: int) -> dict | None:
    f = ctx.f
    hi, lo, atr = float(f["hi20"].iat[i]), float(f["lo20"].iat[i]), float(f["atr"].iat[i])
    px = float(f["close"].iat[i])
    if not all(np.isfinite([hi, lo, atr])) or hi <= lo:
        return None
    mid = (hi + lo) / 2
    if px <= mid:                         # nearer the floor: buy the floor
        return {"direction": 1, "entry": lo, "stop": lo - 1.0 * atr, "target": mid, "range": (lo, hi)}
    return {"direction": -1, "entry": hi, "stop": hi + 1.0 * atr, "target": mid, "range": (lo, hi)}


def _replay(ctx: Context, st: np.ndarray, state: int, spread: float, end: int) -> dict:
    """The plan of `state`, replayed on every past candle with that state (one trade at a time)."""
    f = ctx.f
    hi, lo = f["high"].to_numpy(float), f["low"].to_numpy(float)
    out, i = [], 210
    stop_at = end - 1
    while i < stop_at:
        if st[i] != state:
            i += 1
            continue
        if state == 0:
            p = _range_plan(ctx, i)
            if p is None:
                i += 1
                continue
            d = p["direction"]
            # the limit order has to fill first, within the hold window
            fill = next((k for k in range(i + 1, min(end, i + 1 + MAX_HOLD))
                         if (lo[k] <= p["entry"] if d == 1 else hi[k] >= p["entry"])), None)
            if fill is None:
                i += 1
                continue
            start = fill
        else:
            p = _trend_plan(ctx, i, state, [])
            if p is None:
                i += 1
                continue
            d, start = state, i
        risk = abs(p["entry"] - p["stop"])
        up_px, dn_px = (p["target"], p["stop"]) if d == 1 else (p["stop"], p["target"])
        if start != i and ((d == 1 and lo[start] <= p["stop"]) or (d == -1 and hi[start] >= p["stop"])):
            res, k_end = -1, start
        else:
            res, k_end = 0, start
            for k in range(start + 1, min(end, start + 1 + MAX_HOLD)):
                u, dn = hi[k] >= up_px, lo[k] <= dn_px
                if u or dn:
                    win = (u and not dn and d == 1) or (dn and not u and d == -1)
                    res, k_end = (1 if win else -1), k
                    break
            else:
                i += 1
                continue                  # not resolved in time: left out
        reward = abs(p["target"] - p["entry"]) / risk if risk > 0 else 0.0
        cost = spread / risk if risk > 0 else 0.0
        out.append((reward if res == 1 else -1.0) - cost)
        i = k_end + 1
    if not out:
        return {"samples": 0}
    o = np.array(out)
    return {"samples": len(o), "hit_rate_pct": round(100 * float((o > 0).mean()), 1),
            "avg_r_net": round(float(o.mean()), 3), "total_r_net": round(float(o.sum()), 1)}


def _track(ctx: Context, st: np.ndarray, state: int, h: int) -> dict:
    f = ctx.f
    c, hi, lo, atr = (f[k].to_numpy(float) for k in ("close", "high", "low", "atr"))
    m = len(c)
    hi20, lo20 = f["hi20"].to_numpy(float), f["lo20"].to_numpy(float)
    rows = [i for i in range(210, m - h) if np.isfinite(atr[i]) and atr[i] > 0]
    if state == 0:
        def ok(i):
            return lo20[i] <= c[i + h] <= hi20[i] if np.isfinite(hi20[i]) else False
        what = f"the close {h} candles later was still inside the 20-candle range"
    else:
        def ok(i):
            r = _first_touch(hi, lo, i, h, c[i] + atr[i], c[i] - atr[i])
            return r == state
        what = (f"price went 1 ATR {'up' if state == 1 else 'down'} before 1 ATR "
                f"{'down' if state == 1 else 'up'} within {h} candles")
    same = [i for i in rows if st[i] == state]
    hits = [ok(i) for i in same]
    base = [ok(i) for i in rows]
    moves = np.array([(c[i + h] - c[i]) / atr[i] for i in same]) if same else np.array([])
    out = {"measure": what, "horizon_candles": h, "samples": len(same),
           "hit_rate_pct": round(100 * float(np.mean(hits)), 1) if hits else None,
           "base_rate_pct": round(100 * float(np.mean(base)), 1) if base else None,
           "candles_tested": len(rows)}
    if len(moves) >= 10:
        out["move_atr"] = {"p25": round(float(np.percentile(moves, 25)), 2),
                           "p50": round(float(np.percentile(moves, 50)), 2),
                           "p75": round(float(np.percentile(moves, 75)), 2)}
    if out["hit_rate_pct"] is not None and out["base_rate_pct"] is not None:
        edge = out["hit_rate_pct"] - out["base_rate_pct"]
        out["edge_pts"] = round(edge, 1)
        if len(same) < 30:
            out["verdict"] = "too few past cases to judge"
        elif edge >= 5:
            out["verdict"] = "this reading has been useful on this chart"
        elif edge <= -5:
            out["verdict"] = "this reading has been WRONG more than chance on this chart"
        else:
            out["verdict"] = "this reading has been no better than chance on this chart"
    return out


def _evidence(ctx: Context, i: int, state: int) -> list[str]:
    f = ctx.f
    c, e20, e50, e200 = (float(f[k].iat[i]) for k in ("close", "ema_fast", "ema_slow", "ema_trend"))
    adx = float(f["adx"].iat[i]) if np.isfinite(f["adx"].iat[i]) else 0.0
    tr = int(ctx.st["trend"].iat[i])
    ev = [
        "swing structure " + {1: "UP (last break was upward)", -1: "DOWN (last break was downward)",
                              0: "undecided"}[tr],
        f"EMA20 {'above' if e20 > e50 else 'below'} EMA50; close {'above' if c > e50 else 'below'} EMA50",
        f"close {'above' if c > e200 else 'below'} EMA200 (long-term {'up' if c > e200 else 'down'})"
        if np.isfinite(e200) else "EMA200 not ready",
        f"ADX {adx:.0f} ({'trending' if adx >= ADX_MIN else 'weak / ranging'}, threshold {ADX_MIN:.0f})",
    ]
    last_ev = next((str(ctx.st["event"].iat[k]) for k in range(i, max(-1, i - 300), -1) if ctx.st["event"].iat[k]), "")
    if last_ev:
        k = next(k for k in range(i, -1, -1) if ctx.st["event"].iat[k] == last_ev)
        kind = "CHoCH" if last_ev.startswith("CHOCH") else "BOS"
        ev.append(f"last structure break: {kind} {'up' if last_ev.endswith('_UP') else 'down'}, {i - k} candles ago")
    if state == 0:
        why = []
        if adx < ADX_MIN:
            why.append("ADX is weak")
        if (tr == 1) != (e20 > e50) or tr == 0:
            why.append("structure and EMAs disagree")
        if why:
            ev.append("consolidating because " + " and ".join(why))
    return ev


def _judge(record: dict, what: str) -> dict:
    n, avg = record.get("samples", 0), record.get("avg_r_net")
    if n < 30 or avg is None:
        return {"verdict": f"{what}: too few past cases on this chart to judge ({n})", "tested_ok": None}
    if avg > 0.05:
        return {"verdict": f"{what} made money on this chart: {avg:+.2f}R per trade over {n} trades", "tested_ok": True}
    if avg < -0.05:
        return {"verdict": f"{what} LOST money on this chart: {avg:+.2f}R per trade over {n} trades - skip it",
                "tested_ok": False}
    return {"verdict": f"{what} was about break-even on this chart ({avg:+.2f}R over {n} trades)", "tested_ok": False}


def scan(frames: dict[str, pd.DataFrame], tf: str, spread: float, digits: int, chart: dict,
         horizon: int = HORIZON) -> dict:
    """`chart` is analyse_chart's output for the same candles (levels, zones, trendlines, swings, analysis)."""
    closed = frames.get(tf)
    if closed is None or len(closed) < 260:
        n = 0 if closed is None else len(closed)
        return {"error": f"not enough {tf} history to scan ({n} candles, need 260)"}
    ctx = build(closed, tf)
    st = states(ctx)
    i = len(ctx.f) - 1
    f = ctx.f
    state = int(st[i])
    name = {1: "BULLISH", -1: "BEARISH", 0: "CONSOLIDATING"}[state]
    r = lambda x: None if x is None else round(float(x), digits)     # noqa: E731
    atr, close = float(f["atr"].iat[i]), float(f["close"].iat[i])

    # how long the state has held
    run = 1
    while run < i and st[i - run] == state:
        run += 1

    # higher timeframes, read with the same rule
    order = ["1m", "5m", "15m", "1h", "4h", "1d"]
    htf = []
    for t in order[order.index(tf) + 1:] if tf in order else []:
        df = frames.get(t)
        if df is None or len(df) < 220:
            continue
        s = int(states(build(df, t))[-1])
        htf.append({"timeframe": t, "state": {1: "BULLISH", -1: "BEARISH", 0: "CONSOLIDATING"}[s]})

    levels_px = [float(l["price"]) for l in chart.get("levels", [])]
    track = _track(ctx, st, state, horizon)
    record = _replay(ctx, st, state, spread, len(f))

    # ---- the plan for now
    plan, how = None, []
    if state != 0:
        p = _trend_plan(ctx, i, state, levels_px)
        if p:
            word = "low" if state == 1 else "high"
            plan = p
            how = [f"entry: the last close ({r(p['entry'])}), in the direction of the {name.lower()} trend",
                   f"stop: beyond the last confirmed swing {word} with 0.2 ATR of room ({r(p['stop'])}); "
                   "if price gets there the trend reading is wrong",
                   f"target: 2x the risk ({r(p['target'])})" + (" - capped at the next support/resistance level"
                                                                if p["capped_at_level"] else "")]
    plan_out = None
    if plan:
        risk = abs(plan["entry"] - plan["stop"])
        plan_out = {"action": "BUY" if plan["direction"] == 1 else "SELL", "order": "market",
                    "entry": r(plan["entry"]), "stop": r(plan["stop"]), "target": r(plan["target"]),
                    "risk_reward": round(abs(plan["target"] - plan["entry"]) / risk, 2) if risk > 0 else None,
                    "risk_distance": r(risk), "risk_atr": round(risk / atr, 2) if atr > 0 else None,
                    "how": how, "record": record, **_judge(record, "this plan")}
    elif state != 0:
        plan_out = {"action": "WAIT", "how": ["no confirmed swing on the right side of price within 4 ATR to put "
                                              "a stop behind; wait for the next swing"], "record": record,
                    **_judge(record, "this plan")}
    else:
        lo, hi = float(f["lo20"].iat[i]), float(f["hi20"].iat[i])
        plan_out = {"action": "WAIT", "breakout_above": r(hi), "breakout_below": r(lo),
                    "how": [f"the market is ranging between {r(lo)} and {r(hi)} (last 20 candles)",
                            f"a candle CLOSE above {r(hi)} or below {r(lo)} is the first sign of a new trend - "
                            "press Scan again then for the direction, entry and stop",
                            "trading inside the range is shown below for reference: fading the edges (stop 1 ATR "
                            "outside, target the middle)"],
                    "record": record, **_judge(record, "fading the range edges")}

    # ---- the strategy that fits (the assistant's reading of all its detectors on every timeframe)
    an = chart.get("analysis") or {}
    fit = an.get("strategy_fit_pct") or {}
    ranked = sorted(((k, v) for k, v in fit.items() if v is not None), key=lambda kv: -kv[1])
    ap = an.get("plan") or None
    assistant = None
    if an and not an.get("error"):
        assistant = {"action": an.get("action"), "confidence_pct": an.get("confidence_pct"),
                     "higher_timeframe_bias": an.get("higher_timeframe_bias"),
                     "strategy": (ap or {}).get("strategy"), "timeframe": (ap or {}).get("tf"),
                     "entry": (ap or {}).get("entry"), "stop": (ap or {}).get("stop"),
                     "target": (ap or {}).get("target"), "history": (ap or {}).get("history"),
                     "reasons": (an.get("reasons") or [])[:4]}
    fits_state = {1: {"trend_following", "market_structure", "trendline_break", "sr_flip", "supply_demand",
                      "liquidity_sweep"},
                  -1: {"trend_following", "market_structure", "trendline_break", "sr_flip", "supply_demand",
                       "liquidity_sweep"},
                  0: {"range_trading", "support_resistance", "supply_demand", "liquidity_sweep"}}[state]
    best = next((k for k, _ in ranked if k in fits_state), None)
    strategy = {"for_this_state": {1: "trend following (buy pullbacks, stop under the last swing low)",
                                   -1: "trend following (sell rallies, stop above the last swing high)",
                                   0: "range trading (buy the floor, sell the ceiling) or wait for a breakout"}[state],
                "best_fit": best, "best_fit_pct": dict(ranked).get(best) if best else None,
                "ranking": [{"strategy": k, "fit_pct": v} for k, v in ranked[:5]]}

    # ---- drawings
    ts = f["timestamp"]
    step = int(pd.Timedelta(minutes=ctx.minutes).total_seconds())
    t_last = _t(ts.iat[i])
    draw: dict = {"trendlines": chart.get("trendlines", []), "levels": chart.get("levels", [])[:5],
                  "zones": chart.get("zones", [])[-3:],
                  "swings": [s for s in chart.get("swings", []) if s["time"] >= _t(ts.iat[max(0, i - 120)])][-12:],
                  "structure": (chart.get("structure") or [])[-4:]}
    if state == 0 and np.isfinite(f["hi20"].iat[i]):
        draw["range"] = {"from_time": _t(ts.iat[max(0, i - 20)]), "to_time": t_last + horizon * step,
                         "low": r(f["lo20"].iat[i]), "high": r(f["hi20"].iat[i])}
    mv = track.get("move_atr")
    if mv:
        draw["path"] = {"from_time": t_last, "from_price": r(close), "to_time": t_last + horizon * step,
                        "p25": r(close + mv["p25"] * atr), "p50": r(close + mv["p50"] * atr),
                        "p75": r(close + mv["p75"] * atr)}

    # ---- the pullback map: trend phase, where pullbacks on this chart usually stopped, and when (pullback.py)
    from app.assistant.pullback import analyse as pullback_map
    try:
        pullback = pullback_map(closed, step, digits)
    except Exception as e:                                   # never let the extra map break the scan
        pullback = {"error": f"pullback map unavailable ({type(e).__name__})"}

    agree = [h for h in htf if h["state"] == name]
    from app.assistant.setups import scan_setups
    su = scan_setups(ctx, state, spread, digits, fit)
    return {
        "decision": su["decision"], "setups": su["setups"],
        "symbol_timeframe": tf, "scanned_at": t_last, "candles_scanned": len(f), "price": r(close),
        "atr": r(atr), "state": name, "state_for_candles": run, "evidence": _evidence(ctx, i, state),
        "higher_timeframes": htf,
        "higher_timeframes_agree": f"{len(agree)} of {len(htf)}" if htf else "no higher timeframe loaded",
        "track_record": track, "strategy": strategy, "plan": plan_out, "assistant": assistant, "draw": draw,
        "pullback": pullback,
        "notes": [
            "Every number is measured on this chart's own candles, with only the candles known at the time.",
            "The track record is the past, not a promise: markets change, and a 60% reading still loses 4 times in 10.",
            "Size each trade so the stop costs at most 0.5-1% of the account.",
            "Tested to make money after costs: only the gold, BTC and ETH daily robots. Anything else here is untested.",
        ],
    }
