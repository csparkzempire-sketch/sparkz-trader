"""
How the market reacted to an event, and whether a decision was right - kept apart:

  DIRECTION   did the price move the way the decision said (mid prices, at a horizon)?
  EXECUTABLE  could the move be captured after costs? Long: enter at the ASK, exit at the BID; short: the reverse,
              plus slippage. Only from real bid / ask (or MT5 bid + recorded spread); never from mid candles.

Reaction horizons after the release: 1, 3, 5, 15, 30, 60 minutes and 4 hours. Price at a horizon = the close of the
last 1-minute candle that ENDED at or before that time; missing when no candle exists within 5 minutes before it.
Excursions (MFE / MAE) use mid highs and lows from the reference to the horizon.

Decision assessment (instrument XAUUSD, primary horizon 60 minutes after the decision):
  BUY / SELL   CORRECT_DIRECTION or WRONG_DIRECTION; executable net after costs when bid / ask exist;
               whether the adverse move came before the favourable one.
  WAIT         AVOIDED (the move was smaller than the round-trip cost, or it reversed), MISSED (a persistent move
               larger than 3 x the cost), or NEUTRAL; and whether a later recorded decision turned into BUY / SELL.
  NO_TRADE     the stated reason classified (data unavailable, spread, news protection, window over, stopped,
               account protection); JUSTIFIED when the reason is one of these.
  INCOMPLETE   whenever the decision or the prices needed are missing: never a guessed result.
Statistics carry their sample size; proportions a Wilson 95 % interval; means a t-interval. With fewer than 30
trades a strategy result is labelled INSUFFICIENT SAMPLE and must not be called profitable.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

HORIZONS = (1, 3, 5, 15, 30, 60, 240)
PRIMARY = 60
MIN_TRADES = 30
SLIPPAGE = 0.10                    # USD per ounce each way, on top of the recorded spread (configurable per call)


def _ts(df):
    return pd.to_datetime(df["timestamp"], utc=True)


def at(df: pd.DataFrame, t: datetime, col: str = "mid_close", tolerance_min: int = 5) -> float | None:
    """Close of the last candle that ended at or before t (no look-ahead); None if the gap exceeds the tolerance."""
    if df is None or col not in df:
        return None
    end = _ts(df) + pd.Timedelta(minutes=1)
    ok = df[end <= pd.Timestamp(t)]
    if not len(ok):
        return None
    last_end = _ts(ok).iloc[-1] + pd.Timedelta(minutes=1)
    if pd.Timestamp(t) - last_end > pd.Timedelta(minutes=tolerance_min):
        return None
    v = ok[col].iloc[-1]
    return None if pd.isna(v) else float(v)


def _hi_lo(df, a, b):
    ts = _ts(df)
    w = df[(ts >= pd.Timestamp(a)) & (ts + pd.Timedelta(minutes=1) <= pd.Timestamp(b))]
    if not len(w):
        return None, None, w
    if "mid_high" in w:
        return float(w["mid_high"].max()), float(w["mid_low"].min()), w
    hi = (w["bid_high"] + (w["ask_high"] if "ask_high" in w else w["ask_close"] - w["bid_close"] + w["bid_high"])) / 2
    lo = (w["bid_low"] + (w["ask_low"] if "ask_low" in w else w["ask_close"] - w["bid_close"] + w["bid_low"])) / 2
    return float(hi.max()), float(lo.min()), w


def reaction(df: pd.DataFrame | None, info: dict, release: datetime) -> dict:
    """The market's reaction to the release, measured from the last price before it."""
    out = {"quality": info.get("quality", "NONE"), "source": info.get("source"), "horizons": {}}
    ref = at(df, release) if df is not None else None
    if ref is None:
        out.update(status="INCOMPLETE", why=info.get("why") or "no price just before the release")
        return out
    out["reference"] = {"time": release.isoformat(), "mid": ref, "bid": at(df, release, "bid_close"),
                        "ask": at(df, release, "ask_close")}
    if out["reference"]["bid"] is not None and out["reference"]["ask"] is not None:
        out["reference"]["spread"] = round(out["reference"]["ask"] - out["reference"]["bid"], 4)
    dirs = {}
    for h in HORIZONS:
        t = release + timedelta(minutes=h)
        p = at(df, t)
        if p is None:
            out["horizons"][str(h)] = {"status": "MISSING"}
            continue
        hi, lo, _ = _hi_lo(df, release, t)
        ch = p - ref
        d = "UP" if ch > 0 else "DOWN" if ch < 0 else "FLAT"
        dirs[h] = d
        out["horizons"][str(h)] = {"price": round(p, 3), "change": round(ch, 3), "pct": round(100 * ch / ref, 4),
                                   "direction": d,
                                   "mfe_up": None if hi is None else round(hi - ref, 3),
                                   "mae_up": None if lo is None else round(ref - lo, 3)}
    pre = df[(_ts(df) < pd.Timestamp(release)) & (_ts(df) >= pd.Timestamp(release - timedelta(minutes=60)))]
    _, _, post = _hi_lo(df, release, release + timedelta(minutes=15))
    rng = (lambda w: (w["mid_high"] - w["mid_low"]) if "mid_high" in w else (w["bid_high"] - w["bid_low"]))
    if len(pre) >= 10 and len(post):
        base = float(np.median(rng(pre)))
        out["volatility_ratio"] = round(float(rng(post).max()) / base, 2) if base > 0 else None
    if "ask_close" in df and len(post):
        sp = (post["ask_close"] - post["bid_close"])
        out["max_spread_15m"] = round(float(sp.max()), 4)
    if 1 in dirs and 60 in dirs:
        out["reversal"] = dirs[1] != dirs[60] and "FLAT" not in (dirs[1], dirs[60])
    if 15 in dirs:
        later = [dirs[h] for h in (15, 30, 60, 240) if h in dirs]
        out["persistence"] = round(sum(x == dirs[15] for x in later) / len(later), 2)
    out["status"] = "COMPLETE" if all(str(h) in out["horizons"] and "price" in out["horizons"][str(h)]
                                       for h in (1, 5, 15, 60)) else "PARTIAL"
    return out


NO_TRADE_REASONS = (("data unavailable", "DATA UNAVAILABLE"), ("unavailable", "DATA UNAVAILABLE"),
                    ("spread", "SPREAD"), ("news", "NEWS PROTECTION"), ("window", "WINDOW OVER"),
                    ("stopped", "TRADING STOPPED"), ("emergency", "TRADING STOPPED"),
                    ("account protection", "ACCOUNT PROTECTION"), ("expired", "WINDOW OVER"))


def assess(decision: dict | None, df: pd.DataFrame | None, info: dict, later: list[dict] | None = None,
           slippage: float = SLIPPAGE, horizon: int = PRIMARY) -> dict:
    """One decision {decision, time, reasons} judged against what the market did AFTER it."""
    if not decision or not decision.get("decision"):
        return {"status": "INCOMPLETE", "why": "no recorded decision"}
    d = decision["decision"]
    t0 = datetime.fromisoformat(decision["time"])
    out = {"decision": d, "time": decision["time"], "horizon_min": horizon, "quality": info.get("quality", "NONE")}
    if d == "NO_TRADE":
        text = " ".join(decision.get("reasons") or [decision.get("why") or ""]).lower()
        reason = next((lab for key, lab in NO_TRADE_REASONS if key in text), None)
        out.update(status="ASSESSED", result="JUSTIFIED" if reason else "UNEXPLAINED", reason=reason or "not stated")
        return out
    p0, p1 = at(df, t0), at(df, t0 + timedelta(minutes=horizon))
    if p0 is None or p1 is None:
        out.update(status="INCOMPLETE", why=info.get("why") or "no price at the decision time or at the horizon")
        return out
    move = p1 - p0
    hi, lo, w = _hi_lo(df, t0, t0 + timedelta(minutes=horizon))
    executable = info.get("quality") in ("BID_ASK", "BID_PLUS_MT5_SPREAD")
    b0, a0 = at(df, t0, "bid_close"), at(df, t0, "ask_close")
    b1, a1 = at(df, t0 + timedelta(minutes=horizon), "bid_close"), at(df, t0 + timedelta(minutes=horizon), "ask_close")
    cost = (a0 - b0) + 2 * slippage if executable and None not in (a0, b0) else None
    out.update(price_at_decision=round(p0, 3), price_at_horizon=round(p1, 3), move=round(move, 3),
               round_trip_cost=None if cost is None else round(cost, 3))
    if d in ("BUY", "SELL"):
        s = 1 if d == "BUY" else -1
        out["direction"] = "CORRECT_DIRECTION" if move * s > 0 else "WRONG_DIRECTION"
        if hi is not None:
            out["mfe"] = round((hi - p0) if s == 1 else (p0 - lo), 3)
            out["mae"] = round((p0 - lo) if s == 1 else (hi - p0), 3)
            mid_hi = w["mid_high"] if "mid_high" in w else w["bid_high"]
            mid_lo = w["mid_low"] if "mid_low" in w else w["bid_low"]
            t_hi, t_lo = _ts(w).iloc[int(np.argmax(mid_hi.to_numpy()))], _ts(w).iloc[int(np.argmin(mid_lo.to_numpy()))]
            out["adverse_first"] = bool((t_lo < t_hi) if s == 1 else (t_hi < t_lo))
        if executable and None not in (a0, b0, a1, b1):
            net = (b1 - a0 - 2 * slippage) if s == 1 else (b0 - a1 - 2 * slippage)
            out["executable_net"] = round(net, 3)
            out["beats_costs"] = net > 0
        else:
            out["executable_net"] = None
            out["executable_note"] = "no bid / ask for this window: direction only, no trading result"
        out.update(status="ASSESSED", result=out["direction"])
        return out
    # WAIT
    ref_cost = cost if cost is not None else (info.get("assumed_cost") or None)
    big = ref_cost is not None and abs(move) > 3 * ref_cost
    small = ref_cost is not None and abs(move) <= ref_cost
    reversed_ = hi is not None and lo is not None and (hi - p0) > 0 and (p0 - lo) > 0 and \
        min(hi - p0, p0 - lo) > 0.5 * abs(move) if abs(move) > 0 else False
    if ref_cost is None:
        result = "NEUTRAL"
        note = "no bid / ask: cannot say whether the move would have beaten costs"
    elif small or reversed_:
        result, note = "AVOIDED", ("move smaller than the round-trip cost" if small else "the move whipsawed both ways")
    elif big:
        result, note = "MISSED", f"a {abs(move):.2f} move ({'up' if move > 0 else 'down'}) larger than 3 x costs"
    else:
        result, note = "NEUTRAL", "a moderate move"
    turned = [x for x in (later or []) if x.get("decision") in ("BUY", "SELL")
              and datetime.fromisoformat(x["time"]) > t0]
    out.update(status="ASSESSED", result=result, note=note,
               later_signal=(f"{turned[0]['decision']} at {turned[0]['time']}" if turned else None))
    return out


# ======================================================================================== statistics
def wilson(k: int, n: int, z: float = 1.96) -> list[float] | None:
    if n == 0:
        return None
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return [round(c - h, 3), round(c + h, 3)]


def mean_ci(x: list[float]) -> dict:
    n = len(x)
    if n == 0:
        return {"n": 0, "mean": None, "ci95": None}
    m = float(np.mean(x))
    if n < 2:
        return {"n": n, "mean": round(m, 3), "ci95": None}
    from scipy.stats import t as tdist
    se = float(np.std(x, ddof=1)) / math.sqrt(n)
    q = float(tdist.ppf(0.975, n - 1))
    return {"n": n, "mean": round(m, 3), "ci95": [round(m - q * se, 3), round(m + q * se, 3)]}


def summary(items: list[dict]) -> dict:
    """items: {event, category, instrument, assessment}. Every number with its sample size."""
    done = [x for x in items if x["assessment"].get("status") == "ASSESSED"]
    by = {k: [x for x in done if x["assessment"]["decision"] == k] for k in ("BUY", "SELL", "WAIT", "NO_TRADE")}
    trades = by["BUY"] + by["SELL"]
    correct = [x for x in trades if x["assessment"].get("direction") == "CORRECT_DIRECTION"]
    out = {"events_total": len({x["event"] for x in items}), "decisions_total": len(items),
           "assessed": len(done), "incomplete": len(items) - len(done),
           "counts": {k: len(v) for k, v in by.items()},
           "coverage": {"value": round(len(trades) / len(done), 3) if done else None, "n": len(done),
                        "meaning": "share of assessed decisions that were BUY or SELL"},
           "directional_accuracy": {"value": round(len(correct) / len(trades), 3) if trades else None,
                                    "n": len(trades), "ci95": wilson(len(correct), len(trades))},
           "false_buy_rate": _rate(by["BUY"]), "false_sell_rate": _rate(by["SELL"]),
           "avg_favourable": mean_ci([x["assessment"]["mfe"] for x in trades if x["assessment"].get("mfe") is not None]),
           "avg_adverse": mean_ci([x["assessment"]["mae"] for x in trades if x["assessment"].get("mae") is not None]),
           "avg_net_after_costs": mean_ci([x["assessment"]["executable_net"] for x in trades
                                          if x["assessment"].get("executable_net") is not None]),
           "wait_results": {r: sum(x["assessment"].get("result") == r for x in by["WAIT"])
                            for r in ("AVOIDED", "MISSED", "NEUTRAL")},
           "no_trade_reasons": {}}
    for x in by["NO_TRADE"]:
        r = x["assessment"].get("reason")
        out["no_trade_reasons"][r] = out["no_trade_reasons"].get(r, 0) + 1
    out["by_category"] = _group(done, "category")
    out["by_instrument"] = _group(done, "instrument")
    out["by_event"] = {x["event"]: {"decision": x["assessment"]["decision"], "result": x["assessment"].get("result")}
                       for x in done}
    out["strategy"] = strategy([x["assessment"].get("executable_net") for x in trades
                                if x["assessment"].get("executable_net") is not None])
    return out


def _rate(xs):
    wrong = sum(x["assessment"].get("direction") == "WRONG_DIRECTION" for x in xs)
    return {"value": round(wrong / len(xs), 3) if xs else None, "n": len(xs), "ci95": wilson(wrong, len(xs))}


def _group(done, key):
    g = {}
    for x in done:
        g.setdefault(x.get(key) or "other", []).append(x)
    res = {}
    for k, xs in g.items():
        tr = [x for x in xs if x["assessment"]["decision"] in ("BUY", "SELL")]
        ok = sum(x["assessment"].get("direction") == "CORRECT_DIRECTION" for x in tr)
        res[k] = {"decisions": len(xs), "trades": len(tr), "directional_accuracy": round(ok / len(tr), 3) if tr else None,
                  "ci95": wilson(ok, len(tr))}
    return res


def strategy(nets: list[float]) -> dict:
    """A simulated strategy's results from executable nets (price units per unit size)."""
    n = len(nets)
    out = {"trades": n, "sample": "INSUFFICIENT SAMPLE" if n < MIN_TRADES else "ADEQUATE",
           "note": f"fewer than {MIN_TRADES} trades: no conclusion about profitability" if n < MIN_TRADES else None}
    if not n:
        return out
    a = np.array(nets, float)
    wins, losses = a[a > 0], a[a <= 0]
    eq = np.cumsum(a)
    dd = float((np.maximum.accumulate(np.r_[0, eq])[1:] - eq).max())
    out.update(win_rate={"value": round(len(wins) / n, 3), "n": n, "ci95": wilson(len(wins), n)},
               profit_factor=round(float(wins.sum() / -losses.sum()), 3) if losses.sum() < 0 else None,
               expectancy=mean_ci(list(a)), max_drawdown=round(dd, 3),
               avg_win=round(float(wins.mean()), 3) if len(wins) else None,
               avg_loss=round(float(losses.mean()), 3) if len(losses) else None)
    return out
