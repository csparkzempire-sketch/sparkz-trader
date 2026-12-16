"""
ANALYSIS DESK - one market, analysed for a MANUAL trader. SPARKZ never places these trades: you do, in MT5.

For every market: the direction (H4 / H1 structure, the quant trend, the daily strategy's bias - each shown, never
blended into a fake percentage), the regime, the key levels (support, resistance, last swing high / low), and the
trade ideas from PROVEN and PROMISING strategies only (grades.py):
  ACTIVE      the strategy's entry condition is met now: side, entry, stop, TP1, TP2, R:R, expiry, invalidation and
              the lots to type into MT5 (from the broker's own spec and your risk settings)
  DEVELOPING  the setup is forming: the exact trigger (e.g. a 1h close above X = buy, below Y = sell) with the stop and
              target it would use - nothing to do until the trigger happens
Drawings (entry / stop / target lines, levels, pattern boundaries) are returned for the dashboard chart and for the
SPARKZ_Desk MT5 Expert Advisor (draws only; it contains no trading code).
"""

from __future__ import annotations

import os
from datetime import datetime

import numpy as np
import pandas as pd

from app.desk import grades as G

COLORS = {"entry": "#5fb3f6", "stop": "#e5484d", "tp": "#3fb27f", "level_s": "#8a8f98", "level_r": "#8a8f98",
          "pattern": "#e0b44c"}


def _f(v, d=5):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return round(v, d) if np.isfinite(v) else None


def _sizing(side, entry, stop, snap, risk_percent, max_risk_percent, slippage):
    from app.quant.sizing import size
    acc = snap.get("account") or {}
    sz = size(side, entry, stop, spec=snap.get("spec"), equity=acc.get("equity"), risk_percent=risk_percent,
              max_risk_percent=max_risk_percent, spread=snap.get("spread") or 0.0, slippage=slippage,
              free_margin=acc.get("margin_free"), leverage=acc.get("leverage"))
    spec = snap.get("spec") or {}
    if sz.get("code") == "RISK_TOO_HIGH" and spec.get("tick_size") and spec.get("tick_value") and spec.get("volume_min"):
        per_lot = (abs(entry - stop) + (snap.get("spread") or 0) + slippage) / spec["tick_size"] * spec["tick_value"]
        need = spec["volume_min"] * per_lot / (max_risk_percent / 100)
        sz["minimum_equity"] = round(need, 2)
        sz["detail"] += (f". This setup needs at least {need:,.0f} in the account at your {max_risk_percent:g}% maximum "
                         "risk - skip it, or trade it only if you accept that risk")
    return sz


def analyse(snap: dict, *, selector=None, account_mode: str = "simulation", risk_percent: float = 0.5,
            max_risk_percent: float = 1.0, slippage: float = 0.0) -> dict:
    from app.hybrid.eligibility import base_symbol
    from app.sumi import engines as E
    from app.sumi.snapshot import frames_of
    sym = snap["instrument"]
    base = base_symbol(sym)
    frames = frames_of(snap)
    now = pd.Timestamp(snap["created_utc"])
    q = snap.get("quote") or {}
    out = {"symbol": sym, "broker_symbol": snap.get("broker_symbol"), "base": base, "time": snap["created_utc"],
           "price": q.get("mid"), "bid": q.get("bid"), "ask": q.get("ask"), "spread": snap.get("spread"),
           "session": snap.get("session"), "quality": {tf: (v or {}).get("quality") for tf, v in snap["quality"].items()},
           "setups": [], "drawings": [], "news": snap.get("news", {}).get("mode"),
           "news_reason": snap.get("news", {}).get("reason")}
    usable = all((snap["quality"].get(tf) or {}).get("ok") for tf in ("1h",))
    if not usable:
        out["status"] = "DATA_PROBLEM"
        out["summary"] = "market data not usable now: " + "; ".join((snap["quality"].get("1h") or {}).get("problems") or [])
        return out
    # ------------------------------------------------------------------ context (direction, regime, levels)
    ms = E.market_structure(snap, frames, now) if (snap["quality"].get("15m") or {}).get("ok") else None
    qres, qa = E.quant(snap, frames, now)
    vs = E.validated_strategy(snap, frames, now, selector, account_mode) if (snap["quality"].get("1d") or {}).get("ok") else None
    views = {"H1 + M15 structure": ms.direction if ms else "UNAVAILABLE",
             "H1 quant trend": (qa.get("trend") or {}).get("state", "UNAVAILABLE") if qa else "UNAVAILABLE",
             "Daily strategy bias": vs.direction if vs else "UNAVAILABLE"}
    signs = []
    for v in views.values():
        signs.append(1 if "BULL" in str(v) else -1 if "BEAR" in str(v) else 0)
    b, s_ = signs.count(1), signs.count(-1)
    direction = ("BULLISH" if b >= 2 and s_ == 0 else "BEARISH" if s_ >= 2 and b == 0 else
                 "LEANING BULLISH" if b == 1 and s_ == 0 else "LEANING BEARISH" if s_ == 1 and b == 0 else
                 "MIXED" if b and s_ else "NEUTRAL")
    out["direction"] = direction
    out["views"] = views
    reg = (qa or {}).get("regime") or {}
    out["regime"] = {"labels": reg.get("labels"), "volatility": (reg.get("volatility") or {}).get("level")}
    lv = ((ms.detail or {}).get("1h") if ms else {}) or {}
    out["levels"] = {"support": _f(lv.get("support")), "resistance": _f(lv.get("resistance")),
                     "swing_high": _f(lv.get("last_swing_high")), "swing_low": _f(lv.get("last_swing_low"))}
    for k, lab, col in (("support", "support", "level_s"), ("resistance", "resistance", "level_r"),
                        ("swing_high", "last swing high", "level_r"), ("swing_low", "last swing low", "level_s")):
        if out["levels"][k] is not None:
            out["drawings"].append({"type": "hline", "name": f"lvl_{k}", "price": out["levels"][k], "color": COLORS[col],
                                    "label": f"{lab} {out['levels'][k]}", "style": "dot"})
    # ------------------------------------------------------------------ PROVEN: daily trend-following
    gt = G.trend_following(base)
    if gt["grade"] in G.SHOWN:
        if vs and vs.signal:
            sig = vs.signal
            pl = sig["plan"]
            side, entry, stop, tp1 = sig["side"], pl["entry"], pl["stop_loss"], (pl.get("take_profit") or [None])[0]
            d = 1 if side == "BUY" else -1
            risk = abs(entry - stop)
            setup = {**gt, "status": "ACTIVE", "side": side, "entry": _f(entry), "stop": _f(stop), "tp1": _f(tp1),
                     "tp2": _f(entry + d * 3 * risk), "rr": _f(abs(tp1 - entry) / risk, 2) if tp1 and risk else None,
                     "detector": pl.get("strategy_detector"),
                     "selector": sig.get("selector_gate") or "allowed by the hybrid selector",
                     "expires": (now.normalize() + pd.Timedelta(days=1)).isoformat(),
                     "how": f"{side} at market (or a limit near {entry:.5g}) after the daily close; stop {stop:.5g}, "
                            f"take profit {tp1:.5g}" if tp1 else "",
                     "invalidation": f"a daily close {'below' if d == 1 else 'above'} {stop:.5g}",
                     "sizing": _sizing(side, entry, stop, snap, risk_percent, max_risk_percent, slippage)}
            if sig.get("selector_gate"):
                setup["status"] = "HELD"
                setup["how"] = f"held by the hybrid selector: {sig['selector_gate']}"
            out["setups"].append(setup)
            out["drawings"] += _plan_lines("d1", side, entry, stop, tp1, setup["tp2"])
        else:
            out["setups"].append({**gt, "status": "NONE", "how": "no daily setup now; the daily strategy's bias is "
                                  f"{views['Daily strategy bias'].lower()}"})
    # ------------------------------------------------------------------ PROMISING: 1h symmetrical triangle (gold)
    gtri = G.triangle(base)
    if gtri["grade"] in G.SHOWN:
        out["setups"].append(_triangle(snap, frames, now, gtri, out, risk_percent, max_risk_percent, slippage))
    best = next((s for s in out["setups"] if s.get("status") == "ACTIVE"), None) or \
        next((s for s in out["setups"] if s.get("status") == "DEVELOPING"), None)
    out["status"] = best["status"] if best else "NO_SETUP"
    out["summary"] = (f"{best['side']} - {best['strategy']} ({best['grade']})" if best and best.get("side") else
                      f"watch - {best['strategy']} ({best['grade']}): {best['how']}" if best else
                      ("no proven or promising setup on this market" if not any(s["grade"] in G.SHOWN for s in
                                                                                 out["setups"]) and base not in ("XAUUSD", "BTCUSD", "ETHUSD")
                       else "no setup right now"))
    if snap.get("news", {}).get("mode") == "RESTRICTED":
        out["warning"] = f"news window: {snap['news'].get('reason')} - wait before entering"
    return out


def _plan_lines(tag, side, entry, stop, tp1, tp2) -> list[dict]:
    out = [{"type": "hline", "name": f"{tag}_entry", "price": _f(entry), "color": COLORS["entry"], "label": f"{side} entry {entry:.5g}"},
           {"type": "hline", "name": f"{tag}_sl", "price": _f(stop), "color": COLORS["stop"], "label": f"stop loss {stop:.5g}"}]
    if tp1:
        out.append({"type": "hline", "name": f"{tag}_tp1", "price": _f(tp1), "color": COLORS["tp"], "label": f"TP1 {tp1:.5g}"})
    if tp2:
        out.append({"type": "hline", "name": f"{tag}_tp2", "price": _f(tp2), "color": COLORS["tp"], "label": f"TP2 {tp2:.5g}", "style": "dash"})
    return out


def _triangle(snap, frames, now, g, out, risk_percent, max_risk_percent, slippage) -> dict:
    """The tested definition: chart-pattern engine on 1h candles, aggressive entry (close beyond the boundary)."""
    from app.market.chart_patterns.decision import analyse
    env = {**os.environ, "CHART_TIMEFRAMES": "1d,4h,1h,15m", "CHART_ENTRY_STYLE": "AGGRESSIVE"}
    a = analyse(frames, now.to_pydatetime(), symbol=snap["instrument"], quote=(
        {"mid": snap["quote"]["mid"], "age_s": snap["quote"].get("age_s")} if snap.get("quote") else None),
        spread=snap.get("spread") or 0.0, news={"mode": "NORMAL"}, env=env)
    forms = [f for f in (a.get("formations") or []) if f["pattern"] == "symmetrical_triangle"]
    if not forms:
        return {**g, "status": "NONE", "how": "no 1h symmetrical triangle forming now"}
    f = forms[0]
    for k in ("upper", "lower"):
        ln = (f.get("lines") or {}).get(k)
        if ln:
            out["drawings"].append({"type": "trend", "name": f"tri_{k}", "t1": ln["t0"], "p1": ln["y0"], "t2": ln["t1"],
                                    "p2": ln["y1"], "color": COLORS["pattern"], "label": f"triangle {k}"})
    st = f["state"]
    if a.get("decision") in ("BUY", "SELL") and a.get("pattern", {}).get("pattern") == "symmetrical_triangle":
        pl = a["plan"]
        side = a["decision"]
        entry = sum(pl["entry_zone"]) / 2
        out["drawings"] += _plan_lines("tri", side, entry, pl["stop_loss"], pl["take_profit"][0], pl["take_profit"][1])
        return {**g, "status": "ACTIVE", "side": side, "entry": _f(entry), "entry_zone": pl["entry_zone"], "stop": pl["stop_loss"],
                "tp1": pl["take_profit"][0], "tp2": pl["take_profit"][1], "rr": pl["risk_reward"], "expires": pl.get("expires_at"),
                "how": f"{side} now inside {pl['entry_zone']}: the 1h candle closed beyond the triangle",
                "invalidation": "; ".join(pl.get("invalidation") or []),
                "sizing": _sizing(side, entry, pl["stop_loss"], snap, risk_percent, max_risk_percent, slippage)}
    if st in ("DEVELOPING", "BREAKOUT_PENDING"):
        up, dn = f.get("up_trigger"), f.get("down_trigger")
        h = f.get("height") or 0
        lows = [p["price"] for p in f["pivots"] if p["kind"] == "L"]
        highs = [p["price"] for p in f["pivots"] if p["kind"] == "H"]
        atr = (snap.get("atr") or {}).get("1h") or 0
        buy = {"trigger": f"a 1h candle CLOSING above {up:.5g}", "stop": _f(lows[-1] - 0.25 * atr) if lows else None,
               "tp1": _f(up + h), "tp2": _f(up + 1.618 * h)}
        sell = {"trigger": f"a 1h candle CLOSING below {dn:.5g}", "stop": _f(highs[-1] + 0.25 * atr) if highs else None,
                "tp1": _f(dn - h), "tp2": _f(dn - 1.618 * h)}
        out["drawings"] += [{"type": "hline", "name": "tri_buy", "price": _f(up), "color": COLORS["entry"],
                             "label": f"BUY trigger: 1h close above {up:.5g}", "style": "dash"},
                            {"type": "hline", "name": "tri_sell", "price": _f(dn), "color": COLORS["stop"],
                             "label": f"SELL trigger: 1h close below {dn:.5g}", "style": "dash"}]
        return {**g, "status": "DEVELOPING", "state": st, "buy_if": buy, "sell_if": sell,
                "how": f"no direction yet: BUY on {buy['trigger']}, SELL on {sell['trigger']} - only after the candle closes",
                "invalidation": "the triangle expires at its apex or after 40 candles without a breakout",
                "expires": (f"in about {(a.get('wait') or {}).get('candles_before_expiry')} 1h candles"
                            if (a.get("wait") or {}).get("candles_before_expiry") is not None else None)}
    return {**g, "status": "NONE", "how": f"the last 1h triangle is {st.lower()} ({a.get('explanation', '')[:120]})"}
