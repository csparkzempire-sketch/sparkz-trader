"""
A trade plan from market structure (never from fixed offsets), and the checks that reject it.

BUY (SELL mirrored), with P = the pattern's candles (its low PL and high PH), A = ATR, S = spread:
  entry zone   from the pattern's midpoint (PL + 50 % of PL..PH) up to the last close: a pullback into the upper
               half of the pattern; if a support level lies inside the pattern, the zone's floor is that support
  trigger      confirmed pattern: price inside the zone and a confirmation candle closing back up;
               unconfirmed: a completed candle closing above PH
  stop loss    below the structural invalidation: the lower of PL and a support within 1 A under it, minus a
               volatility buffer max(0.25 A, 2 S)
  targets      TP1 = the first resistance at least 0.25 A above the zone, TP2 = the next resistance at least 0.5 A
               beyond TP1 (from the setup timeframe, then the higher timeframes); no level -> no target, no trade
  R:R          (TP1 - zone middle) / (zone middle - stop); rejected below CANDLE_MIN_RR (default 1.5)
  validity     CANDLE_VALID_CANDLES (default 3) completed candles of the setup timeframe after the pattern
  risk check   the existing risk rule: at the planned stop, the smallest lot must not lose more than
               max_risk_percent of equity (RISK_TOO_HIGH otherwise); position size = risk % / loss per lot
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta

TF_MIN = {"1m": 1, "5m": 5, "15m": 15, "30m": 30, "1h": 60, "4h": 240, "1d": 1440}


def min_rr(env=os.environ) -> float:
    try:
        return float(env.get("CANDLE_MIN_RR", "") or 1.5)
    except ValueError:
        return 1.5


def valid_candles(env=os.environ) -> int:
    try:
        return int(env.get("CANDLE_VALID_CANDLES", "") or 3)
    except ValueError:
        return 3


def build_plan(direction: str, pat_low: float, pat_high: float, last_close: float, atr: float, spread: float,
               supports: list[float], resistances: list[float], htf_supports: list[float] | None = None,
               htf_resistances: list[float] | None = None, confirmed: bool = True, tf: str = "15m",
               pattern_close_time: datetime | None = None, env=os.environ) -> dict:
    up = direction == "BULLISH"
    buf = max(0.25 * atr, 2 * spread)
    mid = pat_low + 0.5 * (pat_high - pat_low)
    if up:
        floor = mid
        inside = [s for s in supports if pat_low <= s <= pat_high]
        if inside:
            floor = max(min(inside[0], last_close), pat_low)
        zone = sorted([min(floor, last_close), last_close])
        below = [s for s in supports if pat_low - atr <= s < pat_low]
        stop = min([pat_low] + below) - buf
        cands = sorted(set(resistances + (htf_resistances or [])))
        tp1 = next((r for r in cands if r >= zone[1] + 0.25 * atr), None)
        tp2 = next((r for r in cands if tp1 is not None and r >= tp1 + 0.5 * atr), None)
        trigger = ("price trades in the entry zone, then a candle closes back above its floor"
                   if confirmed else f"a completed {tf} candle closing above {pat_high:.2f}")
        invalid = [f"a {tf} close below {stop:.2f}", f"price falls below the pattern low {pat_low:.2f} before entry",
                   "a bearish break of structure on the setup timeframe"]
    else:
        ceil = mid
        inside = [r for r in resistances if pat_low <= r <= pat_high]
        if inside:
            ceil = min(max(inside[0], last_close), pat_high)
        zone = sorted([last_close, max(ceil, last_close)])
        above = [r for r in resistances if pat_high < r <= pat_high + atr]
        stop = max([pat_high] + above) + buf
        cands = sorted(set(supports + (htf_supports or [])), reverse=True)
        tp1 = next((s for s in cands if s <= zone[0] - 0.25 * atr), None)
        tp2 = next((s for s in cands if tp1 is not None and s <= tp1 - 0.5 * atr), None)
        trigger = ("price trades in the entry zone, then a candle closes back below its ceiling"
                   if confirmed else f"a completed {tf} candle closing below {pat_low:.2f}")
        invalid = [f"a {tf} close above {stop:.2f}", f"price rises above the pattern high {pat_high:.2f} before entry",
                   "a bullish break of structure on the setup timeframe"]
    entry = (zone[0] + zone[1]) / 2
    risk = abs(entry - stop)
    rr = round(abs(tp1 - entry) / risk, 2) if tp1 is not None and risk > 0 else None
    n = valid_candles(env)
    expiry = (pattern_close_time + timedelta(minutes=n * TF_MIN.get(tf, 15))) if pattern_close_time else None
    problems = []
    if tp1 is None:
        problems.append("NO_STRUCTURAL_TARGET")
    elif rr is not None and rr < min_rr(env):
        problems.append("RR_TOO_LOW")
    return {"direction": direction, "entry_zone": [round(zone[0], 3), round(zone[1], 3)], "entry_reference": round(entry, 3),
            "trigger": trigger, "stop_loss": round(stop, 3), "stop_basis": f"pattern {'low' if up else 'high'} "
            f"{pat_low if up else pat_high:.2f} and nearby {'support' if up else 'resistance'}, buffer {buf:.2f} "
            f"(max of 0.25 ATR and 2 x spread)",
            "take_profit": [round(x, 3) for x in (tp1, tp2) if x is not None],
            "target_basis": "next structural levels in the trade direction (setup timeframe, then higher timeframes)",
            "risk_reward": rr, "min_risk_reward": min_rr(env), "validity_candles": n, "timeframe": tf,
            "expires_at": expiry.isoformat(timespec="seconds") if expiry else None, "invalidation": invalid,
            "problems": problems}


def risk_check(plan: dict, equity: float | None, instrument, risk_percent: float, max_risk_percent: float) -> dict:
    """The existing risk rule applied to the plan (the risk manager still decides any real order)."""
    if equity is None or equity <= 0:
        return {"ok": None, "detail": "not checked: no account equity reported by MT5"}
    ref = plan.get("entry_reference") or sum(plan["entry_zone"]) / 2
    dist = abs(ref - plan["stop_loss"])
    per_lot = dist * instrument.usd_per_price_unit(1.0, ref)
    min_loss = per_lot * instrument.min_lot
    cap = equity * max_risk_percent / 100
    if min_loss > cap:
        return {"ok": False, "code": "RISK_TOO_HIGH",
                "detail": f"{instrument.min_lot:g} lot would lose {min_loss:,.2f} at the stop, more than {max_risk_percent:g}% "
                          f"of equity ({cap:,.2f}): rejected by the risk rule"}
    lots = max(instrument.min_lot, (equity * risk_percent / 100) / per_lot // instrument.lot_step * instrument.lot_step)
    return {"ok": True, "lots": round(lots, 2), "loss_at_stop": round(lots * per_lot, 2),
            "detail": f"{lots:.2f} lot risks {lots * per_lot:,.2f} ({100 * lots * per_lot / equity:.2f}% of equity)"}
