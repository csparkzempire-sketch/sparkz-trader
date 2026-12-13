"""
Three separate ways a news event can justify a trade, and one selector. The news gives a hypothesis (PATH A); the
market's own structure can, separately and under stricter rules, justify a price-action signal (PATHS B and C).

PATH A  MACRO_NEWS_REACTION   the release's economic meaning (app/news/intel/cpi.py) confirmed by the market
        (the existing engine.decide). Bias: NEWS_BULLISH_GOLD, NEWS_BEARISH_GOLD, NEWS_MIXED, NEWS_IN_LINE,
        NEWS_INCOMPLETE.
PATH B  POST_NEWS_MOMENTUM    a confirmed directional move after the release, whatever the release said. Needs ALL
        of (configurable, NEWS_MOMENTUM_*): at least NEWS_CONFIRM_AFTER_MIN minutes after the release; displacement
        >= 1.0 x M5 ATR from the pre-release reference; the 30-minute pre-release range broken in that direction;
        retracement <= 50 %; 2 of the last 3 closed M1 candles and the last closed M5 candle agree; market structure
        agrees (break of structure, or lower highs + lower lows / higher highs + higher lows); no failed breakout;
        spread and volatility acceptable; the dollar not contradicting. Displacement under 1.5 x ATR without the
        dollar's confirmation stays LOW confidence = WAIT.
PATH C  REVERSAL              an initial impulse that the market has rejected by structure. Needs ALL of: an
        impulse of at least 0.5 x ATR in the first minutes; a liquidity sweep or a failed breakout on the impulse
        side; a change of character (close through the last swing point against the impulse); at least 75 % of the
        impulse retraced; a retest that held or two consecutive closes beyond the change-of-character level; 2 of 3
        M1 and the last M5 candle in the new direction. A fall alone never gives a BUY; a rise alone never a SELL.

Selector (never bypasses safety): EMERGENCY_STOP / ACCOUNT_GUARD_BLOCK / EVENT_EXPIRED -> NO_TRADE; data missing or
stale, before the release or the first minutes -> WAIT. Then PATH A if it confirms; otherwise, when the release has
no directional bias (IN_LINE / MIXED), PATH B or PATH C may give a PRICE-ACTION signal, never labelled as a news
surprise. A price-action signal against a directional news bias is not taken (WAIT, conflict). B and C pointing
opposite ways -> WAIT. Confidence for price-action signals is at most MODERATE. Every WAIT / NO_TRADE carries one
reason code; every decision lists supporting and conflicting evidence, entry conditions, invalidation and expiry.
Signals are advisory (MANUAL) and recorded as hypothetical signals; nothing here places an order.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

from app.news.intel import market as mk
from app.news.intel.engine import Settings, decide

REASON_CODES = {
    "IN_LINE_NO_MACRO_BIAS": "the release was in line: no macro direction (price action checked separately)",
    "MIXED_NEWS": "headline and core disagree: no macro direction (price action checked separately)",
    "NEWS_INCOMPLETE": "release figures incomplete", "NEWS_DATA_UNAVAILABLE": "actual figures not available",
    "DATA_DISCREPANCY": "data sources disagree", "WAITING_FOR_RELEASE": "before the release",
    "WAITING_FOR_CONFIRMATION": "the first minutes after the release: no direction is confirmed yet",
    "INSUFFICIENT_PRICE_MOVEMENT": "the move is too small", "RANGE_NOT_BROKEN": "the pre-release range is not broken",
    "RETRACEMENT_TOO_LARGE": "too much of the move given back", "MOMENTUM_NOT_CONFIRMED": "candles / structure do not agree",
    "STRUCTURE_NOT_CONFIRMED": "no break of structure in the direction", "FAILED_BREAKOUT": "the breakout failed",
    "REVERSAL_NOT_CONFIRMED": "a possible reversal lacks confirmation", "PATHWAY_CONFLICT": "pathways disagree",
    "PRICE_CONTRADICTS_NEWS": "price moves against the news bias", "SPREAD_TOO_HIGH": "spread too wide",
    "VOLATILITY_WHIPSAW": "whipsaw volatility", "DATA_STALE": "market data missing or stale",
    "DXY_CONTRADICTION": "the dollar does not confirm", "LOW_CONFIDENCE": "evidence too weak",
    "ACCOUNT_GUARD_BLOCK": "account protection active", "EMERGENCY_STOP": "trading stopped",
    "EVENT_EXPIRED": "trading window over", "MACRO_NEWS_CONFIRMED": "news bias confirmed by the market",
    "MOMENTUM_CONFIRMED": "confirmed post-news momentum (price action)",
    "REVERSAL_CONFIRMED": "confirmed reversal (price action)",
}
BLOCKING = {"EVENT_EXPIRED", "EMERGENCY_STOP", "ACCOUNT_GUARD_BLOCK", "WAITING_FOR_RELEASE", "NEWS_DATA_UNAVAILABLE",
            "DATA_DISCREPANCY", "NEWS_INCOMPLETE", "DATA_STALE", "WAITING_FOR_CONFIRMATION", "SPREAD_TOO_HIGH",
            "VOLATILITY_WHIPSAW"}


@dataclass
class PathSettings:
    momentum_min_atr: float = 1.0
    momentum_strong_atr: float = 1.5
    momentum_max_retrace: float = 0.5
    impulse_min_atr: float = 0.5
    reversal_min_retrace: float = 0.75
    pivot_k: int = 2

    @classmethod
    def from_env(cls, env=os.environ) -> PathSettings:
        def f(k, d):
            try:
                return type(d)(env.get(k, "") or d)
            except ValueError:
                return d
        return cls(f("NEWS_MOMENTUM_MIN_ATR", 1.0), f("NEWS_MOMENTUM_STRONG_ATR", 1.5),
                   f("NEWS_MOMENTUM_MAX_RETRACE", 0.5), f("NEWS_IMPULSE_MIN_ATR", 0.5),
                   f("NEWS_REVERSAL_MIN_RETRACE", 0.75), f("NEWS_PIVOT_K", 2))


def macro_bias(analysis: dict) -> str:
    return {"HOT": "NEWS_BEARISH_GOLD", "COOL": "NEWS_BULLISH_GOLD", "MIXED": "NEWS_MIXED", "IN_LINE": "NEWS_IN_LINE"}.get(
        analysis.get("scenario"), "NEWS_INCOMPLETE")


# ======================================================================================== market structure
def _closed(df: pd.DataFrame | None, now: datetime) -> pd.DataFrame:
    if df is None or not len(df):
        return pd.DataFrame(columns=["timestamp", "open", "high", "low", "close"])
    ts = pd.to_datetime(df["timestamp"], utc=True)
    out = df[(ts + pd.Timedelta(minutes=1)) <= pd.Timestamp(now)].copy()
    out["timestamp"] = pd.to_datetime(out["timestamp"], utc=True)
    return out.reset_index(drop=True)


def pivots(df: pd.DataFrame, k: int) -> tuple[list[tuple[int, float]], list[tuple[int, float]]]:
    """Swing highs / lows confirmed by k candles on each side (only closed candles: no look-ahead)."""
    h, l = df["high"].to_numpy(float), df["low"].to_numpy(float)
    hi, lo = [], []
    for i in range(k, len(df) - k):
        if h[i] >= h[i - k:i].max() and h[i] >= h[i + 1:i + k + 1].max():
            hi.append((i, float(h[i])))
        if l[i] <= l[i - k:i].min() and l[i] <= l[i + 1:i + k + 1].min():
            lo.append((i, float(l[i])))
    return hi, lo


def rsi(c: np.ndarray, n: int = 14) -> np.ndarray:
    d = np.diff(c)
    up, dn = np.where(d > 0, d, 0.0), np.where(d < 0, -d, 0.0)
    out = np.full(len(c), np.nan)
    if len(d) < n:
        return out
    au, ad = up[:n].mean(), dn[:n].mean()
    for i in range(n, len(d) + 1):
        if i > n:
            au, ad = (au * (n - 1) + up[i - 1]) / n, (ad * (n - 1) + dn[i - 1]) / n
        out[i] = 100.0 if ad == 0 else 100 - 100 / (1 + au / ad)
    return out


def structure(df1: pd.DataFrame | None, release: datetime, now: datetime, react: dict, ps: PathSettings) -> dict:
    """Post-release structure from closed 1-minute candles."""
    d = _closed(df1, now)
    rel = pd.Timestamp(release)
    post = d[d["timestamp"] >= rel].reset_index(drop=True)
    out = {"available": False, "post_candles": len(post)}
    a5, ref = react.get("atr_m5"), react.get("reference_price")
    hi_r, lo_r = react.get("pre_range_high"), react.get("pre_range_low")
    if len(post) < 3 or not a5 or ref is None or hi_r is None:
        out["why"] = "too few closed candles after the release"
        return out
    out["available"] = True
    buf = 0.25 * a5
    c = post["close"].to_numpy(float)
    # initial impulse: the first 5 closed minutes
    first = post.iloc[: min(5, len(post))]
    up, dn = float(first["high"].max()) - ref, ref - float(first["low"].min())
    imp_dir = "UP" if up > dn else "DOWN"
    imp_size = max(up, dn)
    out["impulse"] = {"direction": imp_dir, "size": round(imp_size, 3), "size_atr": round(imp_size / a5, 2),
                      "extreme": float(first["high"].max()) if imp_dir == "UP" else float(first["low"].min())}
    # excursions from the reference
    out["max_up"] = round(float(post["high"].max()) - ref, 3)
    out["max_down"] = round(ref - float(post["low"].min()), 3)
    # swings over the last 30 pre-release + post-release candles
    w = d[d["timestamp"] >= rel - pd.Timedelta(minutes=30)].reset_index(drop=True)
    ph, pl = pivots(w, ps.pivot_k)
    seq_hi = "HH" if len(ph) >= 2 and ph[-1][1] > ph[-2][1] else "LH" if len(ph) >= 2 else None
    seq_lo = "HL" if len(pl) >= 2 and pl[-1][1] > pl[-2][1] else "LL" if len(pl) >= 2 else None
    out["swings"] = {"highs": [round(x[1], 3) for x in ph[-3:]], "lows": [round(x[1], 3) for x in pl[-3:]],
                     "sequence": f"{seq_hi or '?'}/{seq_lo or '?'}"}
    out["trend"] = "UP" if (seq_hi, seq_lo) == ("HH", "HL") else "DOWN" if (seq_hi, seq_lo) == ("LH", "LL") else "MIXED"
    last = c[-1]
    bos_dn = pl and last < pl[-1][1]
    bos_up = ph and last > ph[-1][1]
    out["bos"] = "DOWN" if bos_dn else "UP" if bos_up else None
    out["bos_level"] = (pl[-1][1] if bos_dn else ph[-1][1] if bos_up else None)
    # change of character: a break of structure against the impulse
    against = "UP" if imp_dir == "DOWN" else "DOWN"
    out["choch"] = against if out["bos"] == against else None
    # liquidity sweep / failed breakout on the impulse side
    hi_post, lo_post = post["high"].to_numpy(float), post["low"].to_numpy(float)
    if imp_dir == "DOWN":
        swept = bool((lo_post < lo_r - buf).any()) and last > lo_r
        broke_close = bool((c < lo_r - buf).any())
        failed = broke_close and last > lo_r
    else:
        swept = bool((hi_post > hi_r + buf).any()) and last < hi_r
        broke_close = bool((c > hi_r + buf).any())
        failed = broke_close and last < hi_r
    out["liquidity_sweep"] = bool(swept and not broke_close)
    out["failed_breakout"] = bool(failed)
    # retest of the change-of-character level (touched within 0.25 ATR and held), or two closes beyond it
    lvl = out["bos_level"]
    retest = two_closes = False
    if lvl is not None and len(post) >= 3:
        s = 1 if out["bos"] == "UP" else -1
        two_closes = bool(((c[-2:] - lvl) * s > 0).all())
        brk = next((i for i in range(len(c)) if (c[i] - lvl) * s > 0), None)
        if brk is not None and brk + 1 < len(c):
            after = post.iloc[brk + 1:]
            touch = (after["low"] <= lvl + buf) if s == 1 else (after["high"] >= lvl - buf)
            retest = bool(touch.any()) and (c[-1] - lvl) * s > 0
    out["retest_held"] = bool(retest)
    out["two_closes_beyond"] = bool(two_closes)
    # retracement of the impulse and phase of the move
    ext = out["impulse"]["extreme"]
    span = abs(ext - ref)
    back = (last - ext) if imp_dir == "DOWN" else (ext - last)     # only a move back toward the reference counts
    out["impulse_retraced"] = round(max(0.0, back) / span, 2) if span > 0 else 0.0
    if (last - ref) * (1 if imp_dir == "UP" else -1) < 0:
        out["impulse_retraced"] = max(out["impulse_retraced"], 1.0)
    tail = post.iloc[-10:]
    rng10 = float(tail["high"].max() - tail["low"].min())
    minutes = (pd.Timestamp(now) - rel).total_seconds() / 60
    if minutes < 5:
        phase = "INITIAL_IMPULSE"
    elif out["choch"] and out["impulse_retraced"] >= ps.reversal_min_retrace:
        phase = "CONFIRMED_REVERSAL" if (retest or two_closes) else "POSSIBLE_REVERSAL"
    elif rng10 < 0.6 * a5 and len(tail) >= 8:
        phase = "CONSOLIDATION"
    elif out["impulse_retraced"] > 0.5 or (react.get("retracement") or 0) > 0.5:
        phase = "RETRACEMENT"
    else:
        phase = "CONTINUATION"
    out["phase"] = phase
    # M5 agreement: the last fully closed 5-minute candle after the release
    m5 = post.set_index("timestamp").resample("5min", label="left", closed="left").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    m5 = m5[m5.index + pd.Timedelta(minutes=5) <= pd.Timestamp(now)]
    out["m5_last"] = (None if not len(m5) else "UP" if m5["close"].iloc[-1] > m5["open"].iloc[-1]
                      else "DOWN" if m5["close"].iloc[-1] < m5["open"].iloc[-1] else "FLAT")
    o = post["open"].to_numpy(float)[-3:]
    out["m1_last3"] = ["UP" if x > y else "DOWN" if x < y else "FLAT" for x, y in zip(c[-3:], o)]
    # momentum divergence: only with enough candles; supporting evidence, never required
    allc = w["close"].to_numpy(float)
    r = rsi(allc)
    out["divergence"] = None
    if len(allc) >= 30 and np.isfinite(r[-1]):
        i_ext = len(w) - len(post) + int(np.argmin(lo_post) if imp_dir == "DOWN" else np.argmax(hi_post))
        if 0 < i_ext < len(r) and np.isfinite(r[i_ext]):
            if imp_dir == "DOWN" and last <= allc[i_ext] * 1.0005 and r[-1] > r[i_ext] + 5:
                out["divergence"] = "BULLISH"
            if imp_dir == "UP" and last >= allc[i_ext] * 0.9995 and r[-1] < r[i_ext] - 5:
                out["divergence"] = "BEARISH"
    out["volatility_state"] = ("EXPANSION" if (react.get("volatility") or 0) > 1.5 else
                               "CONTRACTION" if rng10 < 0.6 * a5 else "NORMAL")
    return out


# ======================================================================================== pathways
def momentum_path(react: dict, st: dict, dxy: dict | None, s: Settings, ps: PathSettings, minutes: float) -> dict:
    """PATH B: a confirmed post-news move, whatever the release said."""
    out = {"pathway": "POST_NEWS_MOMENTUM", "direction": None, "status": "NOT_CONFIRMED", "code": None,
           "supporting": [], "conflicting": [], "confidence": None}

    def no(code, why):
        out.update(code=code)
        out["conflicting"].append(why)
        return out
    if not st.get("available") or not react.get("available"):
        return no("DATA_STALE", st.get("why") or react.get("why") or "no structure")
    if minutes < s.confirm_after:
        return no("WAITING_FOR_CONFIRMATION", f"{minutes:.1f} min after the release: the initial impulse is not a trend")
    mv, d = react.get("move_atr"), react.get("direction")
    if mv is None or d not in ("UP", "DOWN") or abs(mv) < ps.momentum_min_atr:
        return no("INSUFFICIENT_PRICE_MOVEMENT", f"displacement {mv} x ATR (need {ps.momentum_min_atr:g})")
    out["direction"] = d
    out["supporting"].append(f"displacement {mv:+.2f} x M5 ATR from the pre-release reference {react.get('reference_price')}")
    if react.get("broke_range") != d:
        return no("RANGE_NOT_BROKEN", "the 30-minute pre-release range is not broken in that direction")
    out["supporting"].append(f"broke the pre-release range ({react.get('pre_range_low')} - {react.get('pre_range_high')})")
    if st.get("failed_breakout") and st["impulse"]["direction"] == d:      # the breakout in THIS direction failed
        return no("FAILED_BREAKOUT", "price closed back inside the pre-release range")
    if (react.get("retracement") or 0) > ps.momentum_max_retrace:
        return no("RETRACEMENT_TOO_LARGE", f"{react['retracement']:.0%} of the move given back (limit {ps.momentum_max_retrace:.0%})")
    m1 = sum(x == d for x in st.get("m1_last3") or [])
    if m1 < 2 or st.get("m5_last") != d:
        return no("MOMENTUM_NOT_CONFIRMED", f"{m1}/3 closed M1 candles and the last M5 candle ({st.get('m5_last')}) "
                                            f"must agree with {d}")
    out["supporting"].append(f"{m1}/3 closed M1 candles and the last closed M5 candle agree")
    if not (st.get("bos") == d or st.get("trend") == d):
        return no("STRUCTURE_NOT_CONFIRMED", f"no break of structure {d} and swings {st['swings']['sequence']}")
    out["supporting"].append(f"structure: {'break of structure ' + d if st.get('bos') == d else 'swings ' + st['swings']['sequence']}")
    dd = (dxy or {}).get("direction")
    if dd in ("UP", "DOWN") and (dd == "UP") == (d == "UP"):
        return no("DXY_CONTRADICTION", f"the dollar moved {dd} together with gold")
    conf = "MODERATE" if abs(mv) >= ps.momentum_strong_atr or dd in ("UP", "DOWN") else "LOW"
    if dd in ("UP", "DOWN"):
        out["supporting"].append(f"the dollar moved {dd}: confirms")
    else:
        out["conflicting"].append("dollar confirmation unavailable")
    if conf == "LOW":
        return no("LOW_CONFIDENCE", f"displacement under {ps.momentum_strong_atr:g} x ATR without the dollar's confirmation")
    out.update(status="CONFIRMED", code="MOMENTUM_CONFIRMED", confidence=conf)
    return out


def reversal_path(react: dict, st: dict, dxy: dict | None, s: Settings, ps: PathSettings, minutes: float) -> dict:
    """PATH C: an initial impulse rejected by structure (never just 'it fell, so buy')."""
    out = {"pathway": "REVERSAL", "direction": None, "status": "NOT_CONFIRMED", "code": "REVERSAL_NOT_CONFIRMED",
           "supporting": [], "conflicting": [], "confidence": None, "checks": {}}
    if not st.get("available"):
        out.update(code="DATA_STALE")
        out["conflicting"].append(st.get("why") or "no structure")
        return out
    imp = st["impulse"]
    new = "UP" if imp["direction"] == "DOWN" else "DOWN"
    out["direction"] = new
    checks = {
        "impulse": (imp["size_atr"] >= ps.impulse_min_atr and minutes >= s.confirm_after,
                    f"initial {imp['direction']} impulse {imp['size_atr']} x ATR"),
        "sweep_or_failed_breakout": (bool(st.get("liquidity_sweep") or st.get("failed_breakout")),
                                     "liquidity sweep" if st.get("liquidity_sweep") else
                                     "failed breakout" if st.get("failed_breakout") else "no sweep / failed breakout"),
        "change_of_character": (st.get("choch") == new, f"change of character {st.get('choch') or 'none'}"),
        "retraced": (st.get("impulse_retraced", 0) >= ps.reversal_min_retrace,
                     f"{st.get('impulse_retraced', 0):.0%} of the impulse retraced (need {ps.reversal_min_retrace:.0%})"),
        "retest_or_two_closes": (bool(st.get("retest_held") or st.get("two_closes_beyond")),
                                 "retest held" if st.get("retest_held") else
                                 "two closes beyond the level" if st.get("two_closes_beyond") else "no retest yet"),
        "candles": (sum(x == new for x in st.get("m1_last3") or []) >= 2 and st.get("m5_last") == new,
                    f"M1 {st.get('m1_last3')}, last M5 {st.get('m5_last')}"),
    }
    out["checks"] = {k: {"ok": v[0], "detail": v[1]} for k, v in checks.items()}
    for ok, txt in checks.values():
        (out["supporting"] if ok else out["conflicting"]).append(txt)
    if st.get("divergence") == ("BULLISH" if new == "UP" else "BEARISH"):
        out["supporting"].append(f"{st['divergence'].lower()} RSI divergence (supporting only)")
    if not all(v[0] for v in checks.values()):
        return out
    dd = (dxy or {}).get("direction")
    if dd in ("UP", "DOWN") and (dd == "UP") == (new == "UP"):
        out.update(code="DXY_CONTRADICTION")
        out["conflicting"].append(f"the dollar moved {dd} together with gold")
        return out
    out.update(status="CONFIRMED", code="REVERSAL_CONFIRMED", confidence="MODERATE")
    return out


# ======================================================================================== selector
def market_guard(ph: str, quote: dict, react: dict, s: Settings, minutes: float) -> tuple[str, str] | None:
    """The same market protections the macro path applies, for price-action signals: (code, why) or None."""
    if "unavailable" in quote or not react.get("available"):
        return "DATA_STALE", f"live market data unavailable: {quote.get('unavailable') or react.get('why')}"
    if quote.get("age_s") is None or quote["age_s"] > mk.TICK_MAX_AGE:
        return "DATA_STALE", f"the MT5 gold quote is {quote.get('age_s')} s old"
    tta = quote.get("tick_time_age_s")
    if "tick_time_age_s" in quote and (tta is None or tta > mk.TICK_TIME_MAX_AGE or tta < -120):
        return "DATA_STALE", f"the broker's last tick is {tta} s old"
    if react.get("last_bar_age_s") is None or react["last_bar_age_s"] > mk.BAR_MAX_AGE:
        return "DATA_STALE", f"the latest closed M1 candle is {react.get('last_bar_age_s')} s old"
    if ph in ("ACTUAL_DATA_RECEIVED", "INITIAL_REACTION") or minutes < s.confirm_after:
        return "WAITING_FOR_CONFIRMATION", f"{minutes:.1f} min after the release: the first spike is not a direction"
    r = react.get("spread_ratio")
    if r is not None and r > s.max_spread_ratio:
        return "SPREAD_TOO_HIGH", f"spread {react.get('spread')} is {r:.1f}x its pre-release normal"
    if (react.get("volatility") or 0) > s.spike_atr and (react.get("retracement") or 0) > s.max_retrace:
        return "VOLATILITY_WHIPSAW", "a volatility spike that already reversed"
    return None



def regime_of(st: dict, react: dict) -> str:
    if not st.get("available"):
        return "UNKNOWN"
    if (react.get("volatility") or 0) > 3 and (react.get("retracement") or 0) > 0.6:
        return "POST_NEWS_WHIPSAW"
    return {"CONTINUATION": f"POST_NEWS_TREND_{react.get('direction')}", "CONSOLIDATION": "POST_NEWS_CONSOLIDATION",
            "RETRACEMENT": "POST_NEWS_RETRACEMENT", "CONFIRMED_REVERSAL": "POST_NEWS_REVERSAL",
            "POSSIBLE_REVERSAL": "POST_NEWS_POSSIBLE_REVERSAL", "INITIAL_IMPULSE": "POST_NEWS_IMPULSE"}.get(st["phase"], "UNKNOWN")


def select(*, ph: str, analysis: dict, react: dict, quote: dict, dxy: dict | None, yields_available: bool,
           now: datetime, release: datetime, s: Settings, df1: pd.DataFrame | None, guard_problem=None, stopped=None,
           data_notes=None, consensus_verified=True, discrepancy=None, ps: PathSettings | None = None) -> dict:
    """The decision from all three pathways (MANUAL advice; nothing is executed here)."""
    ps = ps or PathSettings()
    macro = decide(ph=ph, analysis=analysis, react=react, quote=quote, dxy=dxy, yields_available=yields_available,
                   now=now, release=release, s=s, guard_problem=guard_problem, stopped=stopped, data_notes=data_notes,
                   consensus_verified=consensus_verified, discrepancy=discrepancy)
    minutes = (now - release).total_seconds() / 60
    st = structure(df1, release, now, react, ps)
    mom = momentum_path(react, st, dxy, s, ps, minutes)
    rev = reversal_path(react, st, dxy, s, ps, minutes)
    bias = macro_bias(analysis)
    hyp = analysis.get("gold")
    out = {**macro, "macro_bias": bias, "structure": st, "regime": regime_of(st, react),
           "paths": {"macro": {"pathway": "MACRO_NEWS_REACTION", "bias": bias, "decision": macro["decision"],
                               "code": macro.get("reason_code"), "confidence": macro.get("confidence")},
                     "momentum": mom, "reversal": rev},
           "data_quality": {"gold_feed": "FRESH" if macro.get("reason_code") != "DATA_STALE" else "STALE / MISSING",
                            "dxy": (dxy or {}).get("status", "DATA UNAVAILABLE"),
                            "yields": "AVAILABLE" if yields_available else "DATA UNAVAILABLE",
                            "forecasts": "verified consensus" if consensus_verified else "reference estimates"},
           "pathway": "MACRO_NEWS_REACTION", "signal_type": None}
    code = macro.get("reason_code")
    if macro["decision"] in ("BUY", "SELL"):
        out["signal_type"] = "NEWS_REACTION"
        out["supporting"] = list(macro["reasons"])
        out["conflicting"] = list(macro.get("against") or [])
        return _finish(out, release, s, now)
    if code in BLOCKING or macro["decision"] == "NO_TRADE":
        out["pathway"] = None
        out["supporting"], out["conflicting"] = [], list(macro.get("against") or [])
        return _finish(out, release, s, now)
    # the macro path gave WAIT for a non-blocking reason: price-action pathways may act, after the market guard
    g = market_guard(ph, quote, react, s, minutes)
    if g is not None:
        lead = [REASON_CODES[code]] if code in ("IN_LINE_NO_MACRO_BIAS", "MIXED_NEWS") else list(macro["reasons"])
        return _finish({**out, "decision": "WAIT", "confidence": None, "reason_code": g[0], "pathway": None,
                        "reasons": lead + [g[1]], "supporting": [], "conflicting": list(macro.get("against") or [])},
                       release, s, now)
    cands = [p for p in (rev, mom) if p["status"] == "CONFIRMED"]          # the more specific pathway first
    if hyp:
        cands = [p for p in cands if p["direction"] == hyp]          # never against a directional news bias
        conflict = [p for p in (mom, rev) if p["status"] == "CONFIRMED" and p["direction"] != hyp]
        if conflict:
            return _finish({**out, "decision": "WAIT", "confidence": None, "reason_code": "PATHWAY_CONFLICT",
                            "pathway": None, "reasons": [f"{conflict[0]['pathway']} points {conflict[0]['direction']} "
                                                         f"against the news bias (gold {hyp})"],
                            "supporting": [], "conflicting": conflict[0]["supporting"]}, release, s, now)
        if not cands:
            out["supporting"], out["conflicting"] = [], list(macro.get("against") or [])
            return _finish(out, release, s, now)
    if len({p["direction"] for p in cands}) > 1:
        return _finish({**out, "decision": "WAIT", "confidence": None, "reason_code": "PATHWAY_CONFLICT",
                        "pathway": None, "reasons": ["momentum and reversal pathways point opposite ways"],
                        "supporting": [], "conflicting": mom["supporting"] + rev["supporting"]}, release, s, now)
    if not cands:
        best = rev if rev["checks"] and sum(v["ok"] for v in rev["checks"].values()) >= 4 else mom
        lead = f"{REASON_CODES.get(code, code)}" if code in ("IN_LINE_NO_MACRO_BIAS", "MIXED_NEWS") else None
        reasons = ([lead] if lead else []) + [f"{best['pathway']}: {REASON_CODES.get(best['code'], best['code'])}"]
        return _finish({**out, "decision": "WAIT", "confidence": None, "reason_code": best["code"] or code,
                        "pathway": None, "reasons": reasons, "supporting": best["supporting"],
                        "conflicting": best["conflicting"]}, release, s, now)
    p = cands[0]
    side = "BUY" if p["direction"] == "UP" else "SELL"
    news = {"NEWS_IN_LINE": "CPI was IN LINE", "NEWS_MIXED": "CPI was MIXED"}.get(bias, f"news bias {bias}")
    label = ("price-action signal (post-news momentum), NOT a CPI surprise" if p["pathway"] == "POST_NEWS_MOMENTUM"
             else "price-action signal (confirmed reversal), NOT a CPI surprise")
    out.update(decision=side, confidence=p["confidence"], reason_code=p["code"], pathway=p["pathway"],
               signal_type="PRICE_ACTION", label=label,
               reasons=[f"{news}, but gold shows a {label.split('(')[1].split(')')[0]}: " + "; ".join(p["supporting"])],
               supporting=p["supporting"], conflicting=p["conflicting"])
    a5 = react.get("atr_m5") or 0
    last = react.get("last_price")
    want = 1 if side == "BUY" else -1
    if p["pathway"] == "REVERSAL":
        level = st.get("bos_level")
        stop = st["impulse"]["extreme"] - want * 0.25 * a5
        out["entry_conditions"] = [f"close beyond the change-of-character level {level}", "spread within limit"]
        out["invalidation"] = [f"price back beyond the impulse extreme {st['impulse']['extreme']}",
                               f"a close back through {level}", "spread or volatility spike"]
    else:
        ext = react.get("post_low") if want == -1 else react.get("post_high")
        stop = (react.get("post_high") if want == -1 else react.get("post_low"))
        stop = (stop + (-want) * 0.25 * a5) if stop is not None else last - want * 1.5 * a5
        out["entry_conditions"] = [f"price holds beyond the pre-release range ({react.get('pre_range_low')} - "
                                   f"{react.get('pre_range_high')})", f"post-news extreme {ext}", "spread within limit"]
        out["invalidation"] = [f"price back inside the pre-release range", f"price back through the reference "
                               f"{react.get('reference_price')}", "a break of structure the other way"]
    out["plan"] = {"entry": last, "stop": round(stop, 2), "risk": round(abs((last or 0) - stop), 2),
                   "note": "illustrative levels for a manual decision; any order still goes through the risk manager"}
    return _finish(out, release, s, now)


def _finish(out: dict, release: datetime, s: Settings, now: datetime) -> dict:
    out.setdefault("entry_conditions", [])
    out.setdefault("supporting", [])
    out.setdefault("conflicting", [])
    if out["decision"] in ("BUY", "SELL"):
        end = release + timedelta(minutes=s.window)
        out["expires_at"] = min(now + timedelta(minutes=s.decision_ttl), end).isoformat(timespec="seconds")
    out["reason_text"] = REASON_CODES.get(out.get("reason_code"), out.get("reason_code"))
    return out
