"""Independent market-reaction intelligence: macro (PATH A), post-news momentum (PATH B) and reversal (PATH C), the
selector, reason codes, safety blocks, transitions and hypothetical signals. All candles here are SYNTHETIC test
data built for each scenario; none of them is presented as historical market data."""

from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from app.news.intel import cpi
from app.news.intel import market as mk
from app.news.intel.engine import Engine, Settings, phase
from app.news.intel.pathways import REASON_CODES, PathSettings, select, structure

REL = datetime(2026, 12, 10, 13, 30, tzinfo=timezone.utc)
S, PS = Settings(), PathSettings()


def figs(cm, cy, km, ky, f=(-0.1, 3.7, 0.2, 2.9)):
    return {"cpi_mm": {"actual": cm, "forecast": f[0]}, "cpi_yy": {"actual": cy, "forecast": f[1]},
            "core_cpi_mm": {"actual": km, "forecast": f[2]}, "core_cpi_yy": {"actual": ky, "forecast": f[3]}}


AN = {name: {**cpi.analyse(figs(*v)), "official": True} for name, v in {
    "HOT": (0.1, 3.9, 0.4, 3.1), "COOL": (-0.3, 3.5, 0.1, 2.7), "MIXED": (-0.3, 3.5, 0.4, 3.1),
    "IN_LINE": (-0.1, 3.7, 0.2, 2.9)}.items()}


def candles(path, until_min, wicks=None):
    """Synthetic 1-minute candles: 120 calm minutes before the release, then `path(minute)` offsets."""
    rows, prev = [], None
    for i in range(-120, int(until_min)):
        t = REL + timedelta(minutes=i)
        c = 4000.0 + 0.3 * np.sin(i * 1.7) + (path(i) if i >= 0 else 0.0)
        o = c if prev is None else prev
        prev = c
        h, lo = max(o, c) + 0.4, min(o, c) - 0.4
        if wicks and i in wicks:
            h, lo = wicks[i]
        rows.append((t, o, h, lo, c))
    return pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close"])


def run(analysis, path, minute, *, spread=0.3, age=1.0, dxy=None, wicks=None, stopped=None, guard=None, ph=None,
        df=None):
    now = REL + timedelta(minutes=minute)
    df = df if df is not None else candles(path, minute, wicks)
    c = float(df["close"].iloc[-1])
    q = {"bid": c - spread / 2, "ask": c + spread / 2, "mid": c, "spread": spread, "age_s": age, "tick_time_age_s": age}
    react = mk.reaction(df, REL, now, q, [0.3] * 60, None)
    return select(ph=ph or phase(REL, now, True, S), analysis=analysis, react=react, quote=q, dxy=dxy,
                  yields_available=False, now=now, release=REL, s=S, df1=df, stopped=stopped, guard_problem=guard)


DOWN = lambda m: -0.6 * m                                    # noqa: E731  steady sell-off after the release
UP = lambda m: 0.6 * m                                       # noqa: E731
FLAT = lambda m: 0.0                                         # noqa: E731


# ---------------------------------------------------------------- PATH A (unchanged behaviour)
def test_hot_and_cool_cpi_use_the_macro_pathway():
    x = run(AN["HOT"], DOWN, 11)
    assert x["decision"] == "SELL" and x["pathway"] == "MACRO_NEWS_REACTION" and x["signal_type"] == "NEWS_REACTION"
    assert x["macro_bias"] == "NEWS_BEARISH_GOLD" and x["reason_code"] == "MACRO_NEWS_CONFIRMED"
    y = run(AN["COOL"], UP, 11)
    assert y["decision"] == "BUY" and y["macro_bias"] == "NEWS_BULLISH_GOLD"


def test_mixed_and_in_line_without_a_move_wait_with_a_precise_code():
    for name, lead in (("MIXED", "headline and core disagree"), ("IN_LINE", "the release was in line")):
        x = run(AN[name], FLAT, 11)
        assert x["decision"] == "WAIT" and x["reason_code"] == "INSUFFICIENT_PRICE_MOVEMENT"
        assert x["reasons"][0].startswith(lead) and x["pathway"] is None


# ---------------------------------------------------------------- PATH B: post-news momentum
def test_in_line_cpi_with_confirmed_bearish_price_action_gives_a_price_action_sell():
    x = run(AN["IN_LINE"], DOWN, 11)
    assert x["decision"] == "SELL" and x["pathway"] == "POST_NEWS_MOMENTUM" and x["signal_type"] == "PRICE_ACTION"
    assert "NOT a CPI surprise" in x["label"] and x["reasons"][0].startswith("CPI was IN LINE, but gold shows")
    assert x["reason_code"] == "MOMENTUM_CONFIRMED" and x["confidence"] == "MODERATE"
    assert x["macro_bias"] == "NEWS_IN_LINE" and x["paths"]["macro"]["code"] == "IN_LINE_NO_MACRO_BIAS"
    assert x["entry_conditions"] and x["invalidation"] and x["plan"]["stop"] > x["plan"]["entry"] and x["expires_at"]
    assert "dollar confirmation unavailable" in x["conflicting"] and x["data_quality"]["yields"] == "DATA UNAVAILABLE"


def test_in_line_cpi_with_confirmed_bullish_price_action_gives_a_price_action_buy():
    x = run(AN["IN_LINE"], UP, 11)
    assert x["decision"] == "BUY" and x["pathway"] == "POST_NEWS_MOMENTUM"


def test_price_alone_is_not_enough_small_moves_and_the_first_minutes():
    small = run(AN["IN_LINE"], lambda m: -0.15 * m, 11)                     # about 1 ATR, not strong
    assert small["decision"] == "WAIT" and small["reason_code"] in ("LOW_CONFIDENCE", "INSUFFICIENT_PRICE_MOVEMENT",
                                                                    "RANGE_NOT_BROKEN", "REVERSAL_NOT_CONFIRMED")
    early = run(AN["IN_LINE"], DOWN, 3)
    assert early["decision"] == "WAIT" and early["reason_code"] == "WAITING_FOR_CONFIRMATION"


def test_large_retracement_is_rejected():
    path = lambda m: -0.8 * m if m <= 8 else -6.4 + 0.65 * (m - 8)          # noqa: E731
    x = run(AN["IN_LINE"], path, 14)
    assert x["decision"] == "WAIT" and x["reason_code"] in ("RETRACEMENT_TOO_LARGE", "MOMENTUM_NOT_CONFIRMED",
                                                            "REVERSAL_NOT_CONFIRMED")
    assert x["structure"]["phase"] in ("RETRACEMENT", "POSSIBLE_REVERSAL", "CONSOLIDATION")


def test_false_breakout_never_signals():
    path = lambda m: -0.9 * m if m <= 4 else min(-3.6 + 1.0 * (m - 4), -0.1)    # noqa: E731  back inside, stalls
    x = run(AN["IN_LINE"], path, 14)
    assert x["decision"] == "WAIT" and x["structure"]["failed_breakout"] is True


# ---------------------------------------------------------------- PATH C: reversals
def test_bearish_impulse_then_confirmed_bullish_reversal():
    path = lambda m: -1.0 * m if m <= 6 else -6 + 1.4 * (m - 6)              # noqa: E731  swept below, recovers above
    x = run(AN["IN_LINE"], path, 13)
    st = x["structure"]
    assert st["impulse"]["direction"] == "DOWN" and st["failed_breakout"] and st["choch"] == "UP"
    assert x["decision"] == "BUY" and x["pathway"] == "REVERSAL" and "NOT a CPI surprise" in x["label"]
    assert all(c["ok"] for c in x["paths"]["reversal"]["checks"].values())


def test_bullish_impulse_then_confirmed_bearish_reversal():
    path = lambda m: 1.0 * m if m <= 6 else 6 - 1.4 * (m - 6)                # noqa: E731
    x = run(AN["IN_LINE"], path, 13)
    assert x["decision"] == "SELL" and x["pathway"] == "REVERSAL" and x["structure"]["choch"] == "DOWN"


def test_a_fall_alone_is_never_a_buy():
    x = run(AN["IN_LINE"], lambda m: -0.6 * min(m, 8), 14)                   # fell, then stalls: no structure shift
    assert x["decision"] != "BUY" and x["paths"]["reversal"]["status"] == "NOT_CONFIRMED"


def test_reversal_against_a_directional_news_bias_is_not_taken():
    path = lambda m: -1.0 * m if m <= 6 else -6 + 1.2 * (m - 6)              # noqa: E731  reversal UP
    x = run(AN["HOT"], path, 15)                                             # HOT = gold DOWN bias
    assert x["decision"] == "WAIT" and x["reason_code"] in ("PATHWAY_CONFLICT", "PRICE_CONTRADICTS_NEWS")


# ---------------------------------------------------------------- confirmations and safety
def test_dxy_confirmation_and_contradiction():
    ok = run(AN["IN_LINE"], DOWN, 11, dxy={"status": "AVAILABLE", "direction": "UP"})
    assert ok["decision"] == "SELL" and any("dollar moved UP" in s for s in ok["supporting"])
    bad = run(AN["IN_LINE"], DOWN, 11, dxy={"status": "AVAILABLE", "direction": "DOWN"})
    assert bad["decision"] == "WAIT" and bad["reason_code"] == "DXY_CONTRADICTION"


def test_high_spread_and_stale_feed_block_price_action_signals():
    x = run(AN["IN_LINE"], DOWN, 11, spread=3.0)
    assert x["decision"] == "WAIT" and x["reason_code"] == "SPREAD_TOO_HIGH"
    y = run(AN["IN_LINE"], DOWN, 11, age=90.0)
    assert y["decision"] == "WAIT" and y["reason_code"] == "DATA_STALE"
    df = candles(DOWN, 11).iloc[:-5]                                         # the last candles never arrived
    z = run(AN["IN_LINE"], DOWN, 11, df=df)
    assert z["decision"] == "WAIT" and z["reason_code"] == "DATA_STALE"


def test_emergency_stop_account_guard_and_expiry_give_no_trade():
    assert run(AN["IN_LINE"], DOWN, 11, stopped="EMERGENCY")["reason_code"] == "EMERGENCY_STOP"
    g = run(AN["IN_LINE"], DOWN, 11, guard="daily loss limit")
    assert g["decision"] == "NO_TRADE" and g["reason_code"] == "ACCOUNT_GUARD_BLOCK"
    e = run(AN["IN_LINE"], DOWN, 61)
    assert e["decision"] == "NO_TRADE" and e["reason_code"] == "EVENT_EXPIRED"


def test_signal_expires_within_the_ttl_and_the_window():
    x = run(AN["IN_LINE"], DOWN, 58)
    exp = datetime.fromisoformat(x["expires_at"])
    assert exp <= REL + timedelta(minutes=S.window) and exp <= REL + timedelta(minutes=58 + S.decision_ttl)


def test_every_reason_code_is_explained():
    for code in ("IN_LINE_NO_MACRO_BIAS", "MIXED_NEWS", "WAITING_FOR_CONFIRMATION", "INSUFFICIENT_PRICE_MOVEMENT",
                 "RANGE_NOT_BROKEN", "RETRACEMENT_TOO_LARGE", "MOMENTUM_NOT_CONFIRMED", "SPREAD_TOO_HIGH",
                 "DATA_STALE", "DXY_CONTRADICTION", "NEWS_DATA_UNAVAILABLE", "ACCOUNT_GUARD_BLOCK", "EMERGENCY_STOP",
                 "EVENT_EXPIRED"):
        assert REASON_CODES[code]


def test_no_look_ahead_in_structure_or_selection():
    df = candles(DOWN, 30)
    cut = REL + timedelta(minutes=11)
    a = structure(df, REL, cut, mk.reaction(df, REL, cut, {"mid": 3993.4, "spread": 0.3}, [0.3] * 60, None), PS)
    later = df.copy()
    mask = pd.to_datetime(later["timestamp"], utc=True) >= pd.Timestamp(cut)
    later.loc[mask, ["open", "high", "low", "close"]] += 40.0                # the future changes completely
    b = structure(later, REL, cut, mk.reaction(later, REL, cut, {"mid": 3993.4, "spread": 0.3}, [0.3] * 60, None), PS)
    assert a == b


# ---------------------------------------------------------------- the engine: transitions and hypothetical signals
class Feed:
    def __init__(self, path, now_fn):
        self.path, self.now_fn = path, now_fn

    def _df(self):
        return candles(self.path, (self.now_fn() - REL).total_seconds() / 60)

    def quote(self, sym):
        if sym != "XAUUSD":
            return {"unavailable": "x"}
        c = float(self._df()["close"].iloc[-1])
        return {"bid": c - .15, "ask": c + .15, "mid": c, "spread": .3, "age_s": 1.0, "tick_time_age_s": 1.0,
                "source": "synthetic"}

    def candles(self, sym, tf):
        return self._df() if sym == "XAUUSD" and tf == "1m" else None

    def recent_spreads(self, *a):
        return [0.3] * 60

    def symbol_for(self, role):
        return None


class Bls:
    def fetch(self, month):
        return {"cpi_mm": -0.1, "cpi_yy": 3.7, "core_cpi_mm": 0.2, "core_cpi_yy": 2.9, "source": "test",
                "retrieved_at": REL.isoformat()}


def engine(tmp_path, clock, path):
    ev = tmp_path / "ev"
    ev.mkdir(exist_ok=True)
    (ev / "cpi.yaml").write_text("id: us_cpi_2026_11\ntitle: US NOVEMBER 2026 CPI\nkind: us_cpi\nreference_month: '2026-11'\n"
                                 "release_local: '2026-12-10 08:30'\nrelease_tz: America/New_York\n"
                                 "reference_estimates: {label: ref, cpi_mm: -0.1, cpi_yy: 3.7, core_cpi_mm: 0.2, core_cpi_yy: 2.9}\n")
    e = Engine(feed=Feed(path, clock), bls=Bls(), clock=clock, env={}, folder=tmp_path / "d", events_dir=ev)
    e.schedule_fn = lambda *a: {"verified": False, "detail": "test"}
    return e


def test_engine_records_transitions_and_hypothetical_signals_without_orders(tmp_path):
    t = [REL - timedelta(minutes=10)]
    path = lambda m: -0.6 * m if m <= 20 else -12 + 1.5 * (m - 20)           # noqa: E731  sells off, then rips back up
    e = engine(tmp_path, lambda: t[0], path)
    e.current()
    for minute in range(0, 40):
        t[0] = REL + timedelta(minutes=minute, seconds=5)
        s = e.evaluate("us_cpi_2026_11")
    trans = [h["transition"] for h in s["history"] if h.get("transition")]
    assert "WAIT -> SELL" in trans
    sell = next(h for h in s["history"] if h["decision"] == "SELL")
    assert sell["pathway"] == "POST_NEWS_MOMENTUM" and sell["signal_type"] == "PRICE_ACTION" and sell["reason_code"]
    sh = s["shadow"]
    assert sh and sh[0]["decision"] == "SELL" and sh[0]["note"].startswith("hypothetical")
    assert sh[0]["status"] in ("INVALIDATED", "SUPERSEDED") and sh[0]["best"] > 0          # the rally invalidated it
    assert s["mode"] == "MANUAL"
