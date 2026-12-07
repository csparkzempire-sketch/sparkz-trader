"""
Setup scanner: for every strategy, is there an entry on this chart right now?

  CONFIRMED   the strategy's entry rule fired on one of the last closed candles, price has not reached its stop
              or target since, and has not run more than half the risk past the entry (no chasing).
              -> the trade can be placed now: direction, entry, stop loss, take profit.
  WAITING     the setup is forming but not confirmed: price is near a fresh supply/demand zone, a support /
              resistance level, a trendline or the swing whose break would confirm a move. The scan says
              which candle would confirm it, and where the stop would go.
  NONE        nothing near.

Confirmation per strategy (all on CLOSED candles):
  supply & demand      price back in a fresh zone AND the candle closes in the zone's direction
                       (bullish close in demand, bearish close in supply)
  price action         a break of structure (BOS, continuation) or change of character (CHoCH, reversal):
                       a candle CLOSE beyond the last swing
  support/resistance   a rejection at a level touched 2+ times (wick or close away from it)
  S/R flip             a broken level retested from the other side and holding
  trendline break      a close through the trendline of the last two lower highs / higher lows
  liquidity sweep      a wick through a swing / Asia extreme with the close back inside
  trend following      EMA20 > 50 > 200 (or the reverse) with ADX >= 20 and price beyond EMA20
  range                ADX < 20, price at a Bollinger band with RSI stretched

Each strategy's record on this chart (the same confirmation, replayed on past candles, target / stop first,
after the spread) is shown with it, so a confirmed entry from a strategy that has lost here says so.
The overall answer prefers confirmed entries that go with the market's state (scan.py) and have not lost
on this chart.
"""

from __future__ import annotations

import numpy as np

from app.assistant.context import Context
from app.assistant.detectors import BY_NAME, levels, zones
from app.assistant.engine import resolve

LABEL = {"supply_demand": "Supply & demand", "market_structure": "Price action (BOS / CHoCH)",
         "support_resistance": "Support & resistance", "sr_flip": "S/R flip (retest)",
         "trendline_break": "Trendline break", "liquidity_sweep": "Liquidity sweep",
         "trend_following": "Trend following", "range_trading": "Range (band fade)",
         "scalping_momentum": "Scalping momentum"}
ORDER = ["supply_demand", "market_structure", "support_resistance", "sr_flip", "trendline_break",
         "liquidity_sweep", "trend_following", "range_trading", "scalping_momentum"]
FRESH = 2              # a confirmation on one of the last FRESH + 1 closed candles still counts
NEAR_ATR = 1.0         # "forming" when price is within this many ATR of the zone / level / trigger
TREND_ONLY = {"trend_following", "market_structure", "trendline_break", "scalping_momentum"}
RANGE_ONLY = {"range_trading"}
HIST = 1500            # candles of history replayed per strategy
HORIZON = 120


def _confirmed_sig(ctx: Context, name: str, k: int, spread: float):
    """The strategy's signal at row k with this module's confirmation rule, or None."""
    if name == "scalping_momentum" and ctx.minutes > 5:
        return None
    sig = BY_NAME[name].detect(ctx, k, spread)
    if sig is None:
        return None
    if name == "supply_demand":                         # the candle must close in the zone's direction
        o, c = float(ctx.f["open"].iat[k]), float(ctx.f["close"].iat[k])
        if (c - o) * sig.direction <= 0:
            return None
    return sig


def _record(ctx: Context, name: str, end: int, spread: float) -> dict:
    out, prev = [], None
    for k in range(max(220, end - HIST), end):
        sig = _confirmed_sig(ctx, name, k, spread)
        cur = sig.direction if sig else None
        if sig is None or cur == prev:
            prev = cur
            continue
        prev = cur
        res = resolve(ctx, sig, k, end - 1, HORIZON)
        if res is None:
            continue
        cost = spread / sig.risk if sig.risk > 0 else 0.0
        out.append((sig.rr if res[0] == "TARGET" else -1.0) - cost)
    if not out:
        return {"samples": 0}
    o = np.array(out)
    return {"samples": len(o), "hit_rate_pct": round(100 * float((o > 0).mean()), 1),
            "avg_r_net": round(float(o.mean()), 3)}


def _record_word(rec: dict) -> str:
    n, avg = rec.get("samples", 0), rec.get("avg_r_net")
    if n < 20 or avg is None:
        return "untested"
    return "made money" if avg > 0.05 else "lost money" if avg < -0.05 else "break-even"


def _fits(name: str, d: int, state: int) -> bool:
    """Does a setup in direction d suit the market's state? Trend: only with the trend; range: not the
    trend-only strategies."""
    if state == 0:
        return name not in TREND_ONLY
    return d == state and name not in RANGE_ONLY


def _ago(n: int) -> str:
    return "on the last closed candle" if n == 0 else f"{n} candle{'s' if n != 1 else ''} ago"


def _record_say(rec: dict) -> str:
    n, avg = rec.get("samples", 0), rec.get("avg_r_net")
    if n < 20 or avg is None:
        return f"Untested on this chart ({n} past trades)."
    word = {"made money": "made money", "lost money": "lost money", "break-even": "was about break-even"}[_record_word(rec)]
    return f"On this chart it {word}: {avg:+.2f}R per trade over {n} trades, target first {rec['hit_rate_pct']}%."


def _live_confirmed(ctx: Context, name: str, i: int, spread: float):
    """The newest confirmation within the last FRESH candles that is still tradeable now."""
    hi, lo, c = ctx.f["high"].to_numpy(float), ctx.f["low"].to_numpy(float), float(ctx.f["close"].iat[i])
    for k in range(i, max(-1, i - FRESH - 1), -1):
        sig = _confirmed_sig(ctx, name, k, spread)
        if sig is None:
            continue
        d = sig.direction
        if k < i:
            seg_hi, seg_lo = hi[k + 1:i + 1].max(), lo[k + 1:i + 1].min()
            if (d == 1 and (seg_lo <= sig.stop or seg_hi >= sig.target)) or \
               (d == -1 and (seg_hi >= sig.stop or seg_lo <= sig.target)):
                return None, k, "its stop or target was already reached"
            if (c - sig.entry) * d > 0.5 * sig.risk:
                return None, k, "price already ran more than half the risk past the entry - don't chase it"
        return sig, k, None
    return None, None, None


def _forming(ctx: Context, name: str, i: int, state: int, digits: int = 2) -> dict | None:
    """A setup that is near but not confirmed: what would confirm it, and where."""
    F = lambda x: f"{float(x):.{digits}f}"     # noqa: E731
    f = ctx.f
    r = f.iloc[i]
    atr, c = float(r.atr), float(r.close)
    if not np.isfinite(atr) or atr <= 0:
        return None
    near = NEAR_ATR * atr
    if name == "supply_demand":
        best = None
        for d, zl, zh, k in zones(ctx, i):
            dist = (c - zh) if d == 1 else (zl - c)            # distance down to demand / up to supply
            inside = zl <= c <= zh
            if (0 <= dist <= near * 1.5) or inside:
                cand = (abs(dist) if not inside else 0.0, d, zl, zh)
                if best is None or cand[0] < best[0]:
                    best = cand
        if best:
            _, d, zl, zh = best
            word = "demand" if d == 1 else "supply"
            stop = zl - 0.3 * atr if d == 1 else zh + 0.3 * atr
            return {"direction": d, "zone": [zl, zh], "stop": stop,
                    "wait_for": f"price to reach the fresh {word} zone {F(zl)}-{F(zh)} and a candle to CLOSE "
                                f"{'bullish (green)' if d == 1 else 'bearish (red)'} inside it",
                    "trigger": zh if d == 1 else zl}
    elif name == "market_structure":
        sh, sl = float(ctx.st["sh"].iat[i]), float(ctx.st["sl"].iat[i])
        tr = int(ctx.st["trend"].iat[i])
        opts = []
        if np.isfinite(sh) and 0 < sh - c <= 2 * near:
            opts.append((sh - c, 1, sh, sl))
        if np.isfinite(sl) and 0 < c - sl <= 2 * near:
            opts.append((c - sl, -1, sl, sh))
        if opts:
            _, d, lvl, other = min(opts)
            kind = "BOS (continuation)" if d == tr else "CHoCH (reversal)"
            stop = (other - 0.2 * atr * d) if np.isfinite(other) else None
            return {"direction": d, "level": lvl, "stop": stop,
                    "wait_for": f"a candle to CLOSE {'above' if d == 1 else 'below'} the last swing "
                                f"{'high' if d == 1 else 'low'} {F(lvl)}: a {kind}",
                    "trigger": lvl}
    elif name in ("support_resistance", "sr_flip"):
        lv = [(p, t) for p, t in levels(ctx, i) if t >= 2][:6]
        if lv:
            p, t = min(lv, key=lambda x: abs(x[0] - c))
            if abs(p - c) <= near:
                d = 1 if c >= p else -1
                word = "support" if d == 1 else "resistance"
                return {"direction": d, "level": p, "stop": p - d * 0.5 * atr,
                        "wait_for": f"a rejection at {word} {F(p)} ({t} touches): a candle that dips "
                                    f"{'into' if d == 1 else 'up to'} it and CLOSES back "
                                    f"{'above' if d == 1 else 'below'} with a long wick",
                        "trigger": p}
    elif name == "trendline_break":
        for d, pts in ((1, ctx.swing_highs(i, 120)), (-1, ctx.swing_lows(i, 120))):
            if len(pts) < 2 or (d == 1 and pts[-1][1] >= pts[-2][1]) or (d == -1 and pts[-1][1] <= pts[-2][1]):
                continue
            (x1, y1), (x2, y2) = pts[-2], pts[-1]
            if x2 == x1:
                continue
            now = y2 + (y2 - y1) / (x2 - x1) * (i - x2)
            if 0 < (now - c) * d <= near:
                return {"direction": d, "level": now, "stop": None,
                        "wait_for": f"a candle to CLOSE {'above the falling' if d == 1 else 'below the rising'} "
                                    f"trendline (now at {F(now)})", "trigger": now}
    elif name == "trend_following" and state != 0:
        e20 = float(r.ema_fast)
        if np.isfinite(e20) and (c - e20) * state > 1.5 * atr:
            return {"direction": state, "level": e20, "stop": None,
                    "wait_for": f"a pullback toward EMA20 ({F(e20)}): price is stretched "
                                f"{abs(c - e20) / atr:.1f} ATR from it", "trigger": e20}
    elif name == "range_trading" and state == 0:
        if np.isfinite(r.bb_upper) and np.isfinite(r.bb_lower):
            if c - r.bb_lower <= 0.5 * atr:
                return {"direction": 1, "level": float(r.bb_lower), "stop": None, "trigger": float(r.bb_lower),
                        "wait_for": f"RSI under 35 at the lower band ({F(r.bb_lower)})"}
            if r.bb_upper - c <= 0.5 * atr:
                return {"direction": -1, "level": float(r.bb_upper), "stop": None, "trigger": float(r.bb_upper),
                        "wait_for": f"RSI over 65 at the upper band ({F(r.bb_upper)})"}
    return None


def scan_setups(ctx: Context, state: int, spread: float, digits: int, fit: dict | None = None) -> dict:
    i = len(ctx.f) - 1
    r = lambda x: None if x is None or not np.isfinite(x) else round(float(x), digits)    # noqa: E731
    ts = ctx.f["timestamp"]
    rows = []
    for name in ORDER:
        if name == "scalping_momentum" and ctx.minutes > 5:
            continue
        rec = _record(ctx, name, i + 1, spread)
        row = {"strategy": name, "label": LABEL[name], "record": rec, "record_word": _record_word(rec),
               "fit_pct": (fit or {}).get(name)}
        sig, k, why_not = _live_confirmed(ctx, name, i, spread)
        if sig is not None:
            with_trend = _fits(name, sig.direction, state)
            row.update({"status": "CONFIRMED", "action": "BUY" if sig.direction == 1 else "SELL",
                        "entry": r(sig.entry), "stop": r(sig.stop), "target": r(sig.target),
                        "risk_reward": round(sig.rr, 2), "candles_ago": i - k, "at_time": int(ts.iat[k].timestamp()),
                        "with_trend": with_trend, "why": sig.reasons[:2]})
        else:
            fm = _forming(ctx, name, i, state, digits)
            if fm:
                row.update({"status": "WAITING", "action": "BUY" if fm["direction"] == 1 else "SELL",
                            "wait_for": fm["wait_for"], "trigger": r(fm.get("trigger")), "stop": r(fm.get("stop")),
                            "zone": [r(x) for x in fm["zone"]] if fm.get("zone") else None,
                            "with_trend": _fits(name, fm["direction"], state)})
            else:
                row.update({"status": "NONE"})
            if why_not:
                row["missed"] = f"confirmed {i - k} candle{'s' if i - k != 1 else ''} ago, but {why_not}"
        rows.append(row)

    def rank(x):
        rec = x["record"]
        avg = rec.get("avg_r_net") if rec.get("samples", 0) >= 20 else 0.0
        return (x["with_trend"], x["record_word"] != "lost money", avg or 0.0)

    conf = sorted((x for x in rows if x["status"] == "CONFIRMED"), key=rank, reverse=True)
    wait = sorted((x for x in rows if x["status"] == "WAITING"), key=rank, reverse=True)
    best = conf[0] if conf else None
    against = [x for x in conf if best and x["with_trend"] and x["action"] != best["action"]]
    if best and best["with_trend"] and best["record_word"] != "lost money" and not against:
        decision = {"status": "CONFIRMED", "action": best["action"], "strategy": best["strategy"],
                    "label": best["label"], "entry": best["entry"], "stop": best["stop"], "target": best["target"],
                    "risk_reward": best["risk_reward"],
                    "say": f"{best['action']} now: {best['label']} entry confirmed {_ago(best['candles_ago'])}, with "
                           f"the market's direction. Stop loss {best['stop']}, take profit {best['target']}. "
                           + _record_say(best["record"]),
                    "agree": [x["label"] for x in conf if x["action"] == best["action"] and x is not best]}
    elif best and not any(w["with_trend"] for w in wait):
        if against:
            caveat = f"{against[0]['label']} confirmed a {against[0]['action']} at the same time: the signals disagree"
        elif not best["with_trend"]:
            caveat = "it does not suit the market's state (against the trend, or a trend setup inside a range)"
        else:
            caveat = "this strategy lost money on this chart (" + _record_say(best["record"]).rstrip(".") + ")"
        decision = {"status": "CAUTION", "action": best["action"], "strategy": best["strategy"], "label": best["label"],
                    "entry": best["entry"], "stop": best["stop"], "target": best["target"],
                    "risk_reward": best["risk_reward"],
                    "say": f"{best['label']} confirmed a {best['action']} {_ago(best['candles_ago'])}, but {caveat}. "
                           "The safer choice is to wait."}
    elif wait:
        w = wait[0]
        decision = {"status": "WAIT", "action": w["action"], "strategy": w["strategy"], "label": w["label"],
                    "trigger": w["trigger"], "stop": w["stop"], "zone": w.get("zone"),
                    "say": f"No confirmed entry yet. {w['label']} is forming a {w['action']}: wait for {w['wait_for']}. "
                           f"Press {w['action']} only after that candle has CLOSED - press Scan again then for the "
                           "exact entry, stop and target."
                           + ("" if w["with_trend"] else " Careful: this one does not suit the market's state.")
                           + (f" (Also: {best['label']} confirmed a {best['action']}, but it is not a safe entry here.)"
                              if best else "")}
    else:
        decision = {"status": "NO_TRADE", "say": "No setup is confirmed or forming on this timeframe. Nothing to do: "
                                                 "check another timeframe or come back later."}
    return {"decision": decision, "setups": rows}
