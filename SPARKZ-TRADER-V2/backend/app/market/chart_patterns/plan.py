"""
Trade plan for a confirmed formation (A = ATR at the entry candle, buffer = max(0.25 A, 2 x spread)).

Entry
  AGGRESSIVE     after the qualifying breakout candle closes: zone = broken level .. breakout close
  CONSERVATIVE   after the breakout AND a held retest: zone = broken level .. retest close
Stop (structural invalidation + buffer)
  double top / bottom          the pattern's midpoint (halfway between neckline and the tops / bottoms): a move
                               back there means the neckline break failed
  head and shoulders (inv.)    the right shoulder; if it is more than 75 % of the height away, the midpoint
  triangles, wedges, flags,    the last pivot on the other side of the formation (the last swing inside it)
  pennants
  rectangles, channels         the middle of the range / channel
Measured objectives (candidates, not guarantees), projected from the broken level
  double top / bottom, H&S     TP1 = 1 x height (extreme to neckline), TP2 = 1.618 x height
  flags, pennants              TP1 = 0.5 x pole, TP2 = 1 x pole
  rectangles, channels         TP1 = 1 x range height / channel width, TP2 = 2 x
  triangles, wedges            TP1 = 1 x widest height, TP2 = 1.618 x
R:R uses TP1 from the middle of the entry zone. Rejected: R:R < CANDLE_MIN_RR (1.5), or a stop not beyond entry.
Validity: CHART_VALID_CANDLES (4) candles after the entry candle.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta

from app.market.candlestick_intelligence.plan import TF_MIN, min_rr
from app.market.chart_patterns.breakout import triggers
from app.market.chart_patterns.geometry import Formation


def build(f: Formation, st: dict, ctx, spread: float, style: str, a: float, tf: str = "15m",
          close_time: datetime | None = None, validity: int = 4, env=os.environ) -> dict | None:
    bo = st.get("breakout")
    if st.get("state") != "CONFIRMED" or not bo:
        return None
    d = 1 if st["direction"] == "UP" else -1
    rt = st.get("retest")
    if style == "CONSERVATIVE" and not rt:
        return None
    ent = rt if style == "CONSERVATIVE" else bo
    lvl = ent["level"]
    zone = sorted([float(lvl), float(ent["close"])])
    ref = (zone[0] + zone[1]) / 2
    buf = max(0.25 * a, 2 * spread)
    name = f.name
    if f.neckline is not None and name.startswith("double_"):
        neck = f.neckline.at(ent["index"])
        stop = neck - d * 0.5 * f.height - d * buf
        m, k1, k2 = f.height, 1.0, 1.618
    elif f.neckline is not None:
        rs = f.pivots[-1].y
        neck = f.neckline.at(ent["index"])
        stop = rs if abs(rs - neck) <= 0.75 * f.height else neck - d * 0.5 * f.height
        stop -= d * buf
        m, k1, k2 = f.height, 1.0, 1.618
    elif f.family in ("CHANNEL", "RANGE") or name.endswith("rectangle"):
        up, dn = triggers(f, ent["index"])
        stop = (up + dn) / 2 - d * buf
        m, k1, k2 = abs(up - dn), 1.0, 2.0
    else:
        opp = [p for p in f.pivots if p.kind == ("L" if d == 1 else "H")]
        stop = (opp[-1].y if opp else lvl - d * f.height * 0.5) - d * buf
        if name.endswith(("_flag", "_pennant")):
            m, k1, k2 = abs(f.pole) or f.height, 0.5, 1.0
        else:
            m, k1, k2 = f.height, 1.0, 1.618
    tp1, tp2 = float(lvl + d * k1 * m), float(lvl + d * k2 * m)
    stop = float(stop)
    risk = d * (ref - stop)
    rr = round(d * (tp1 - ref) / risk, 2) if risk > 0 else None
    problems = []
    if risk <= 0:
        problems.append("STOP_NOT_BEYOND_ENTRY")
    elif rr is None or rr < min_rr(env):
        problems.append("RR_TOO_LOW")
    exp = close_time + timedelta(minutes=validity * TF_MIN.get(tf, 15)) if close_time else None
    side = "BUY" if d == 1 else "SELL"
    return {"side": side, "style": style, "entry_zone": [round(zone[0], 3), round(zone[1], 3)], "entry_reference": round(ref, 3),
            "trigger": (f"{'retest of' if style == 'CONSERVATIVE' else 'close beyond'} {lvl:.2f} held; enter inside the zone "
                        f"on a {tf} candle closing {'up' if d == 1 else 'down'}"),
            "stop_loss": round(stop, 3), "stop_basis": _stop_basis(f, d), "take_profit": [round(tp1, 3), round(tp2, 3)],
            "target_basis": f"measured move: {k1:g} / {k2:g} x {'pole' if name.endswith(('_flag', '_pennant')) else 'height'} "
                            f"{m:.2f} from the broken level {lvl:.2f} (candidate objectives, not guaranteed)",
            "risk_reward": rr, "min_risk_reward": min_rr(env), "validity_candles": validity, "timeframe": tf,
            "expires_at": exp.isoformat(timespec="seconds") if exp else None, "entry_index": ent["index"],
            "invalidation": [f"a {tf} close {'below' if d == 1 else 'above'} {stop:.2f}",
                             f"a close back {'below' if d == 1 else 'above'} the broken level {lvl:.2f} by {0.2:g} ATR "
                             "(failed breakout)"],
            "problems": problems}


def _stop_basis(f: Formation, d: int) -> str:
    if f.name.startswith("double_"):
        return "pattern midpoint (half-way back to the tops / bottoms) + buffer"
    if f.neckline is not None:
        return "right shoulder (or midpoint if the shoulder is far) + buffer"
    if f.family in ("CHANNEL", "RANGE") or f.name.endswith("rectangle"):
        return "middle of the range + buffer"
    return f"last swing {'low' if d == 1 else 'high'} inside the formation + buffer"
