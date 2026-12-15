"""
SPARKZ QUANT - one BUY / SELL / WAIT / NO_TRADE assessment from numbers only (no chart rendering is used anywhere).

Order of checks
  NO_TRADE  emergency stop / pause, account guard, data quality (missing, duplicate, invalid, non-finite, stale candles,
            symbol mismatch, invalid broker spec), spread > 20 % of ATR, high-impact news window (RESTRICTED)
  evidence  one vote per CORRELATED FAMILY of features (the families are measured: |Spearman rho| >= 0.7 on history,
            reports/quant/study.json), so a single price move is not counted several times:
              short trend (slope 20 family: slope 20, 20-candle return, z20, momentum t, EMA20 distance)   +-1
              medium trend (trend classification on slope 50 family)                                        +-1 / +-2
              long trend (slope 100 family)                                                                 +-1
              swing structure (HH + HL / LH + LL)                                                            +-1
              regime: TRENDING / MOMENTUM_DRIVEN supports the trend side (+1); RANGING / MEAN_REVERTING -1
              validated + approved probability model (only then): P(side) - P(other) >= 0.10               +1
            high volatility -1; EXTREME volatility or HIGH_UNCERTAINTY regime -> WAIT
  strength  |score| <= 2 WEAK, 3 MODERATE, 4 STRONG, >= 5 VERY_STRONG (labels, not probabilities)
  BUY/SELL  STRONG or better, the confirmation timeframe (15m) slope agrees, a structural plan with R:R >= 1.5, price
            inside the entry zone, and sizing from the broker spec passes. Otherwise WAIT, always with: the preferred
            bias, the evidence, the exact price condition, the timeframe watched and what invalidates the view.
SHADOW_MODE: shown and recorded only. The hybrid selector, eligibility, news protection, account guard and the risk
manager are unchanged and keep the final say.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

from app.config import REPORTS_DIR
from app.quant import analogues as AN
from app.quant import models as M
from app.quant.data import TF_MIN, validate
from app.quant.features import compute, trend_state, volatility_state
from app.quant.regime import classify
from app.quant.sizing import size
from app.quant.swings import structure_of, swings

STATUS = "SHADOW_MODE"
MAX_SPREAD_ATR = 0.20
HORIZON = {"1m": 15, "5m": 5, "15m": 3, "30m": 4, "1h": 8, "4h": 6, "1d": 5}


def settings(env=os.environ) -> dict:
    tf = env.get("QUANT_TIMEFRAME", "1h")
    cf = env.get("QUANT_CONFIRM_TIMEFRAME", "15m")
    return {"setup": tf if tf in TF_MIN else "1h", "confirmation": cf if cf in TF_MIN else "15m",
            "horizon": HORIZON.get(tf, 8), "min_rr": float(env.get("CANDLE_MIN_RR", 1.5) or 1.5)}


def study_summary() -> dict:
    try:
        s = json.loads((REPORTS_DIR / "quant" / "study.json").read_text())
    except (OSError, ValueError):
        return {}
    return {"families": s.get("feature_families"), "volatility_best": (s.get("volatility_models") or {}).get("best"),
            "analogues": (s.get("analogues") or {}).get("oos_probability_up", {}).get("status"),
            "engine_agreement": (s.get("comparison_XAUUSD_1h") or {}).get("engine_agreement")}


def _f(v, d=3):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return round(v, d) if np.isfinite(v) else None


def analyse(frames: dict, now: datetime, *, symbol: str = "XAUUSD", feed_symbol: str | None = None,
            quote: dict | None = None, spread: float = 0.0, stopped: str | None = None, guard_problem: str | None = None,
            news: dict | None = None, equity: float | None = None, free_margin: float | None = None,
            leverage: float | None = None, risk_percent: float = 0.25, max_risk_percent: float = 0.5,
            spec: dict | None = None, slippage: float = 0.0, commission: float = 0.0, min_lot: float | None = None,
            lot_step: float | None = None, env=os.environ) -> dict:
    cfg = settings(env)
    tf, cf, h = cfg["setup"], cfg["confirmation"], cfg["horizon"]
    out = {"instrument": symbol, "analysis_time": pd.Timestamp(now).isoformat(), "status": STATUS, "timeframe": tf,
           "confirmation_timeframe": cf, "horizon": f"{h} x {tf}", "decision": None,
           "chart_required": False, "model_version": None}

    def finish(decision, code, text, **kw):
        out.update(decision=decision, reason_code=code, explanation=text, **kw)
        return out
    df = frames.get(tf)
    dq = validate(df, tf, now=now, symbol=symbol, feed_symbol=feed_symbol or symbol, spec=spec)
    out["data_quality"] = dq
    if stopped:
        return finish("NO_TRADE", "EMERGENCY_STOP", f"NO_TRADE - trading is stopped ({stopped}).")
    if guard_problem:
        return finish("NO_TRADE", "ACCOUNT_GUARD_BLOCK", f"NO_TRADE - account protection is active: {guard_problem}.")
    if not dq["ok"]:
        return finish("NO_TRADE", "DATA_QUALITY", "NO_TRADE - market data rejected: " + "; ".join(dq["problems"]) + ".")
    f = compute(df)
    i = len(f) - 1
    row = f.iloc[i].to_dict()
    a = float(row["atr14"])
    price = (quote or {}).get("mid") or float(row["close"])
    out["price"] = _f(price, 5)
    if quote and quote.get("age_s") is not None and quote["age_s"] > 30:
        return finish("NO_TRADE", "DATA_QUALITY", f"NO_TRADE - the live price is {quote['age_s']:.0f} s old.")
    if a > 0 and spread > MAX_SPREAD_ATR * a:
        return finish("NO_TRADE", "SPREAD_TOO_HIGH", f"NO_TRADE - spread {spread:g} is {spread / a:.0%} of the {tf} ATR "
                      f"(limit {MAX_SPREAD_ATR:.0%}).")
    if (news or {}).get("mode") == "RESTRICTED":
        return finish("NO_TRADE", "NEWS_RESTRICTED", f"NO_TRADE - high-impact news window: {(news or {}).get('reason')}.")
    # ------------------------------------------------------------------ the numbers
    reg = classify(f, i, dq["quality"])
    sw = swings(f)
    struct = structure_of(sw)
    last_h = next((s for s in reversed(sw) if s["kind"] == "H"), None)
    last_l = next((s for s in reversed(sw) if s["kind"] == "L"), None)
    vol = reg["volatility"]
    tr = reg["trend"]
    exp_vol = row.get("rs20") if (study_summary().get("volatility_best") or "rogers_satchell") != "garch11" else row.get("ewma_vol")
    out["volatility"] = {**vol, "atr": _f(a), "realised_vol_20": _f(row.get("rv20"), 6), "ewma_vol": _f(row.get("ewma_vol"), 6),
                         "annualised": _f(row.get("hv_annual"), 4), "parkinson": _f(row.get("parkinson20"), 6),
                         "garman_klass": _f(row.get("gk20"), 6), "rogers_satchell": _f(row.get("rs20"), 6),
                         "expected_move_next_h": _f(price * exp_vol * np.sqrt(h), 3) if exp_vol else None}
    out["trend"] = {**tr, **{k: _f(row.get(k)) for k in ("tz20", "tz50", "tz100", "r2_50", "er20", "er50", "roc_20", "roc_50",
                                                          "persist20", "ma_fast_atr", "ma_stack_atr", "ma_slow_atr",
                                                          "dev_reg50")},
                    "slope_per_candle_50": _f(row.get("slope_50"), 7)}
    out["statistics"] = {k: _f(row.get(k)) for k in ("z20", "z100", "mom_t20", "skew250", "kurt250", "ac1_250", "vr5_250",
                                                      "pct250", "dd250", "semi_ratio60")}
    out["regime"] = reg
    out["swings"] = {"structure": {1: "BULLISH (HH + HL)", -1: "BEARISH (LH + LL)", 0: "MIXED"}[struct],
                     "last_high": last_h, "last_low": last_l, "recent": sw[-6:]}
    # probabilities: only validated AND approved models are shown
    prob = {"status": "PROBABILITY NOT YET VALIDATED"}
    pu = pdn = None
    X = np.array([[row.get(k, np.nan) for k in M.MODEL_FEATURES]], float)
    mu_, st_u = M.live_model(symbol, tf, h, "up")
    md_, st_d = M.live_model(symbol, tf, h, "dn")
    out["model_version"] = {"up": st_u.get("version"), "down": st_d.get("version")}
    if mu_ and md_ and st_u["status"] == st_d["status"] == "VALIDATED" and st_u["approved"] and st_d["approved"]:
        pu, pdn = float(mu_.predict(X)[0]), float(md_.predict(X)[0])
        prob = {"status": "VALIDATED", "up": round(pu, 3), "down": round(pdn, 3), "sideways": round(max(0.0, 1 - pu - pdn), 3),
                "horizon": st_u["horizon"], "outcome": "move beyond costs over the horizon", "versions": out["model_version"]}
    else:
        prob["why"] = {"up": f"{st_u['status']}{'' if st_u.get('approved') else ', not approved'}",
                       "down": f"{st_d['status']}{'' if st_d.get('approved') else ', not approved'}"}
    out["probability"] = prob
    db = AN.load(symbol, tf)
    out["analogues"] = AN.query(db, row, _display_regime(row), int(pd.Timestamp(now).timestamp()))
    # ------------------------------------------------------------------ evidence, one vote per family
    ev = []

    def vote(family, pts, why):
        ev.append({"family": family, "points": int(pts), "why": why})
    t20, t50, t100 = (row.get(k) for k in ("tz20", "tz50", "tz100"))
    if np.isfinite(t20) and abs(t20) >= 1:
        vote("short trend (slope 20 family)", np.sign(t20), f"normalised slope(20) {t20:+.2f}")
    st = tr["state"]
    vote("medium trend (slope 50 family)", 2 if st == "STRONGLY_BULLISH" else 1 if st == "WEAKLY_BULLISH" else
         -2 if st == "STRONGLY_BEARISH" else -1 if st == "WEAKLY_BEARISH" else 0, f"trend classification {st}")
    if np.isfinite(t100) and abs(t100) >= 1:
        vote("long trend (slope 100 family)", np.sign(t100), f"normalised slope(100) {t100:+.2f}")
    if struct:
        vote("swing structure", struct, out["swings"]["structure"])
    pre = sum(e["points"] for e in ev)
    side = int(np.sign(pre))
    labels = reg["labels"]
    if side and ("TRENDING" in labels or "MOMENTUM_DRIVEN" in labels):
        vote("regime", side, f"regime {', '.join(labels)} supports trend-following")
    elif side and ("RANGING" in labels or "MEAN_REVERTING" in labels):
        vote("regime", -side, f"regime {', '.join(labels)} works against trend-following")
    if pu is not None and side:
        diff = (pu - pdn) * side
        if diff >= 0.10:
            vote("validated probability model", side, f"P(side) - P(other) = {diff:+.2f}")
    if vol["level"] == "HIGH_VOLATILITY" and side:
        vote("volatility", -side, "high volatility (wider, noisier moves)")
    score = sum(e["points"] for e in ev)
    side = int(np.sign(score))
    mag = abs(score)
    strength = "WEAK" if mag <= 2 else "MODERATE" if mag == 3 else "STRONG" if mag == 4 else "VERY_STRONG"
    fam = (study_summary().get("families") or [])
    out["evidence"] = {"votes": ev, "score": score, "strength": strength,
                       "note": "one vote per correlated family; families measured on history: " +
                               ("; ".join("/".join(x) for x in fam if len(x) > 1) if fam else "study not run yet")}
    out["direction"] = "BULLISH" if score > 0 else "BEARISH" if score < 0 else "NEUTRAL"
    out["strength"] = strength
    # confirmation timeframe
    cdf = frames.get(cf)
    conf = None
    if cdf is not None and len(cdf) >= 120:
        cq = validate(cdf, cf, now=now, symbol=symbol, feed_symbol=feed_symbol or symbol)
        if cq["ok"]:
            cf_f = compute(cdf.tail(600))
            conf = _f(cf_f["tz20"].iat[-1])
    out["confirmation"] = {"timeframe": cf, "slope20": conf,
                           "agrees": None if conf is None or not side else bool(np.sign(conf) == side)}
    # ------------------------------------------------------------------ plan (when there is a side)
    if side:
        out["plan"] = _plan(side, price, a, last_h, last_l, cfg, tf, f["timestamp"].iat[i])
        sz = size("BUY" if side == 1 else "SELL", out["plan"]["entry_reference"], out["plan"]["stop_loss"], spec=spec,
                  equity=equity, risk_percent=risk_percent, max_risk_percent=max_risk_percent, spread=spread,
                  slippage=slippage, commission_per_lot_side=commission, free_margin=free_margin, leverage=leverage,
                  min_lot=min_lot, lot_step=lot_step)
        out["plan"]["sizing"] = sz
    wait = _wait(side, score, out, tf, last_h, last_l, row)
    if "HIGH_UNCERTAINTY" in labels or vol["level"] == "EXTREME_VOLATILITY":
        return finish("WAIT", "HIGH_UNCERTAINTY", f"WAIT - {tf} regime {', '.join(labels)}: uncertainty is too high for a "
                      "statistical entry.", wait=wait)
    if strength in ("WEAK", "MODERATE"):
        return finish("WAIT", "EVIDENCE_INSUFFICIENT", f"WAIT - quantitative evidence is {strength} (score {score:+d}). "
                      + wait["condition"], wait=wait)
    p = out["plan"]
    if out["confirmation"]["agrees"] is False:
        return finish("WAIT", "CONFIRMATION_TF_DISAGREES", f"WAIT - {tf} evidence is {out['direction'].lower()} ({strength}) but "
                      f"the {cf} slope points the other way ({conf:+.2f}).", wait=wait)
    if p["problems"]:
        return finish("WAIT", p["problems"][0], f"WAIT - {out['direction'].lower()} evidence {strength}, but the plan "
                      f"fails: {', '.join(p['problems'])} (R:R {p['risk_reward']}, minimum {cfg['min_rr']}).", wait=wait)
    zone = p["entry_zone"]
    if (side == 1 and price > zone[1] + 0.25 * a) or (side == -1 and price < zone[0] - 0.25 * a):
        return finish("WAIT", "ENTRY_MISSED", f"WAIT - price {price:.5g} is beyond the entry zone {zone}: no chasing.", wait=wait)
    sz = p["sizing"]
    if sz.get("ok") is False:
        return finish("NO_TRADE", "RISK_REJECTED", f"NO_TRADE - {sz['detail']}.")
    side_w = "BUY" if side == 1 else "SELL"
    return finish(side_w, "QUANT_EVIDENCE", f"{side_w} - quantitative evidence {strength} (score {score:+d}), regime "
                  f"{reg['regime']}, {vol['level'].lower().replace('_', ' ')}. Entry {zone}, stop {p['stop_loss']}, targets "
                  f"{p['take_profit']}, R:R {p['risk_reward']}, valid until {p['expires_at']}. Sizing: {sz['detail']}. "
                  "SHADOW MODE: research signal, not executed.", wait=None)


def _display_regime(row) -> str:
    tz, er, r2, vp = (row.get(k, np.nan) for k in ("tz50", "er50", "r2_50", "vol_pct"))
    if np.isfinite(vp) and vp >= 0.8:
        return "VOLATILE"
    if np.isfinite(tz) and abs(tz) >= 1.5 and er >= 0.3 and r2 >= 0.4:
        return "TRENDING"
    if np.isfinite(tz) and abs(tz) < 0.75 and er < 0.2:
        return "RANGING"
    return "UNCERTAIN"


def _plan(side: int, price: float, a: float, last_h, last_l, cfg, tf, ts) -> dict:
    """Structural stop beyond the last confirmed swing (floor 1 ATR, more than 3 ATR rejected), targets at the next
    swing on the other side if it gives >= the minimum R:R, else 2R / 3R projected from the stop distance."""
    buf = 0.25 * a
    piv = last_l if side == 1 else last_h
    entry_zone = sorted([price - side * 0.25 * a, price])
    ref = sum(entry_zone) / 2
    problems = []
    if piv is None:
        stop = ref - side * 1.5 * a
        basis = "no confirmed swing: 1.5 ATR"
    else:
        stop = piv["price"] - side * buf
        basis = f"last confirmed swing {'low' if side == 1 else 'high'} {piv['price']:.5g} + 0.25 ATR"
        if side * (ref - stop) < a:
            stop = ref - side * a
            basis += " (widened to the 1 ATR floor)"
        if side * (ref - stop) > 3 * a:
            problems.append("STOP_TOO_WIDE")
    risk = side * (ref - stop)
    other = last_h if side == 1 else last_l
    tp1 = None
    if other is not None and side * (other["price"] - ref) >= cfg["min_rr"] * risk:
        tp1, tb = other["price"], "the last confirmed swing on the other side"
    if tp1 is None:
        tp1, tb = ref + side * 2 * risk, "2R (no structural level far enough)"
    tp2 = ref + side * 3 * risk
    rr = round(side * (tp1 - ref) / risk, 2) if risk > 0 else None
    if rr is None or rr < cfg["min_rr"]:
        problems.append("RR_TOO_LOW")
    exp = pd.Timestamp(ts) + pd.Timedelta(minutes=TF_MIN[tf] * 3)
    return {"side": "BUY" if side == 1 else "SELL", "entry_zone": [round(x, 5) for x in entry_zone],
            "entry_reference": round(ref, 5), "entry_trigger": f"a {tf} candle closing inside the zone in the "
            f"{'up' if side == 1 else 'down'} direction, with the {cfg['confirmation']} slope agreeing",
            "structural_invalidation": basis, "stop_loss": round(stop, 5), "take_profit": [round(tp1, 5), round(tp2, 5)],
            "target_basis": tb, "risk_reward": rr, "holding_horizon": f"about {cfg['horizon']} x {tf} (the study horizon)",
            "expires_at": exp.isoformat(), "problems": problems}


def _wait(side: int, score: int, out: dict, tf: str, last_h, last_l, row) -> dict:
    bias = "BULLISH" if score >= 2 else "BEARISH" if score <= -2 else "NONE"
    lh = last_h["price"] if last_h else None
    ll = last_l["price"] if last_l else None
    ev = [f"{e['why']} ({e['points']:+d})" for e in out["evidence"]["votes"]] if out.get("evidence") else []
    if bias == "BULLISH":
        cond = (f"Bullish bias: a {tf} close above the last swing high {lh:.5g} (higher high) with normalised slope(50) "
                "staying above +0.75" if lh else f"a {tf} close that lifts the evidence score to +4")
        inv = f"a {tf} close below the last swing low {ll:.5g}" if ll else "normalised slope(50) turning negative"
    elif bias == "BEARISH":
        cond = (f"Bearish bias: a {tf} close below the last swing low {ll:.5g} (lower low) with normalised slope(50) "
                "staying below -0.75" if ll else f"a {tf} close that takes the evidence score to -4")
        inv = f"a {tf} close above the last swing high {lh:.5g}" if lh else "normalised slope(50) turning positive"
    else:
        cond = (f"No directional bias: either a {tf} close above {lh:.5g} or below {ll:.5g} with the slopes aligning"
                if lh and ll else "the slopes of 20, 50 and 100 candles aligning")
        inv = "not applicable until a bias forms"
    return {"preferred_bias": bias, "evidence": ev, "condition": cond, "timeframe": tf, "invalidation": inv}
