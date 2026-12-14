"""Candlestick intelligence: pattern and price-action definitions on hand-built candles, the trade plan, the
decision gates (WAIT / NO_TRADE explanations, SHADOW mode) and signal expiry. Synthetic candles only."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from app.assistant.context import build
from app.market.candlestick_intelligence import decision as D
from app.market.candlestick_intelligence.geometry import geometry
from app.market.candlestick_intelligence.patterns import Hit, detect, hits_at
from app.market.candlestick_intelligence.plan import build_plan, risk_check
from app.market.candlestick_intelligence.price_action import events
from app.market.candlestick_intelligence.signals import Register


# ----------------------------------------------------------------------------------------------- candle builders
def run(n: int, step: float, start: float = 100.0, rng: float = 1.0) -> list[tuple]:
    out, p = [], start
    for _ in range(n):
        o, c = p, p + step
        pad = max(0.0, rng - abs(step)) / 2
        out.append((o, max(o, c) + pad, min(o, c) - pad, c))
        p = c
    return out


def zigzag(n: int, start: float = 100.0, amp: float = 1.2, period: int = 8) -> list[tuple]:
    """Gentle oscillation (range about 1) so the ATR is stable and swings exist."""
    out, p = [], start
    for k in range(n):
        step = amp / (period / 2) * (1 if (k // (period // 2)) % 2 == 0 else -1)
        o, c = p, p + step
        out.append((o, max(o, c) + 0.35, min(o, c) - 0.35, c))
        p = c
    return out


def frame(rows: list[tuple], start: str = "2025-03-03 00:00", freq: str = "15min") -> pd.DataFrame:
    t = pd.date_range(start, periods=len(rows), freq=freq, tz="UTC")
    return pd.DataFrame({"timestamp": t, "open": [r[0] for r in rows], "high": [r[1] for r in rows],
                         "low": [r[2] for r in rows], "close": [r[3] for r in rows], "volume": 100.0})


def last(rows: list[tuple], support=None, resistance=None) -> tuple[list[str], list[str]]:
    ctx = build(frame(rows), "15m")
    g = geometry(ctx.f)
    i = len(ctx.f) - 1
    return [h.name for h in hits_at(detect(g), g, i)], [e["name"] for e in events(g, ctx, i, support, resistance)]


BASE = run(60, 0.0)
DOWN = BASE + run(8, -0.6, 100.0)
UP = BASE + run(8, 0.6, 100.0)
PD, PU = DOWN[-1][3], UP[-1][3]


# ----------------------------------------------------------------------------------------------- single candles
def test_hammer_after_decline():
    pats, pa = last(DOWN + [(PD, PD + 0.3, PD - 2.0, PD + 0.25)])
    assert "hammer" in pats and "pin_bar_bullish" in pa


def test_same_shape_without_decline_is_not_a_hammer():
    """False-pattern rejection: the hammer shape after a RISE is a hanging man, after a flat market nothing."""
    pats, _ = last(UP + [(PU, PU + 0.3, PU - 2.0, PU + 0.25)])
    assert "hammer" not in pats and "hanging_man" in pats
    pats, _ = last(BASE + [(100, 100.3, 98.0, 100.25)])
    assert "hammer" not in pats and "hanging_man" not in pats


def test_shooting_star_after_rise():
    pats, pa = last(UP + [(PU, PU + 2.0, PU - 0.3, PU - 0.25)])
    assert "shooting_star" in pats and "pin_bar_bearish" in pa


def test_doji_and_marubozu():
    pats, _ = last(BASE + [(100, 100.6, 99.4, 100.02)])
    assert any("doji" in p for p in pats)
    pats, _ = last(BASE + [(100, 101.2, 99.98, 101.18)])
    assert "bullish_marubozu" in pats
    pats, _ = last(BASE + [(100, 100.02, 98.8, 98.82)])
    assert "bearish_marubozu" in pats


def test_tiny_candle_is_not_a_doji_pattern():
    pats, _ = last(BASE + [(100, 100.05, 99.95, 100.0)])           # range 0.1 ATR: noise, not a doji
    assert not any(p in pats for p in ("doji", "long_legged_doji", "dragonfly_doji", "gravestone_doji"))


# ----------------------------------------------------------------------------------------------- two candles
def test_engulfing():
    rows = DOWN[:-1] + [(PD + 0.6, PD + 0.75, PD - 0.15, PD)]       # bearish candle, body 0.6
    pats, _ = last(rows + [(PD - 0.1, PD + 1.0, PD - 0.2, PD + 0.9)])
    assert "bullish_engulfing" in pats
    rows = UP[:-1] + [(PU - 0.6, PU + 0.15, PU - 0.75, PU)]
    pats, _ = last(rows + [(PU + 0.1, PU + 0.2, PU - 1.0, PU - 0.9)])
    assert "bearish_engulfing" in pats


def test_small_engulfing_is_rejected():
    """A tiny candle engulfing a tinier one is noise: bodies must be meaningful against the ATR."""
    rows = DOWN[:-1] + [(PD + 0.05, PD + 0.3, PD - 0.3, PD)]
    pats, _ = last(rows + [(PD - 0.01, PD + 0.3, PD - 0.3, PD + 0.1)])
    assert "bullish_engulfing" not in pats


def test_harami():
    mother = (PD + 1.2, PD + 1.3, PD - 0.1, PD)                     # big bearish candle
    pats, _ = last(DOWN[:-1] + [mother, (PD + 0.3, PD + 0.75, PD + 0.2, PD + 0.6)])
    assert "bullish_harami" in pats


# ----------------------------------------------------------------------------------------------- three candles
def test_morning_and_evening_star():
    first = (PD + 1.5, PD + 1.6, PD - 0.1, PD)
    star = (PD - 0.1, PD + 0.2, PD - 0.6, PD - 0.35)
    third = (PD, PD + 1.4, PD - 0.1, PD + 1.3)
    pats, _ = last(DOWN[:-1] + [first, star, third])
    assert "morning_star" in pats
    first = (PU - 1.5, PU + 0.1, PU - 1.6, PU)
    star = (PU + 0.1, PU + 0.6, PU - 0.2, PU + 0.35)
    third = (PU, PU + 0.1, PU - 1.4, PU - 1.3)
    pats, _ = last(UP[:-1] + [first, star, third])
    assert "evening_star" in pats


def test_three_white_soldiers_and_black_crows():
    p = 100.0
    rows = BASE + [(p, p + 0.85, p - 0.05, p + 0.8), (p + 0.6, p + 1.65, p + 0.55, p + 1.6),
                   (p + 1.4, p + 2.45, p + 1.35, p + 2.4)]
    assert "three_white_soldiers" in last(rows)[0]
    rows = BASE + [(p, p + 0.05, p - 0.85, p - 0.8), (p - 0.6, p - 0.55, p - 1.65, p - 1.6),
                   (p - 1.4, p - 1.35, p - 2.45, p - 2.4)]
    assert "three_black_crows" in last(rows)[0]


# ----------------------------------------------------------------------------------------------- price action
def test_inside_outside_and_fakey():
    mother = (100, 101.0, 99.0, 100.5)
    inside = (100.4, 100.6, 99.6, 100.2)
    assert "inside_bar" in last(BASE + [mother, inside])[1]
    assert "outside_bar_bullish" in last(BASE + [(100, 100.4, 99.6, 99.8), (99.7, 100.8, 99.3, 100.7)])[1]
    fake = (100.2, 100.9, 99.8, 100.1)                              # breaks the inside high only, closes back in
    pa = last(BASE + [mother, inside, fake])[1]
    assert "fakey_bearish" in pa and "fakey_bullish" not in pa


def test_liquidity_sweep_needs_a_rejection():
    rows = zigzag(80)
    ctx = build(frame(rows), "15m")
    sl = float(ctx.st["sl"].iat[-1])
    p = rows[-1][3]
    top = max(p, sl) + 1.0
    sweep = (p, top, sl - 0.6, top - 0.2)                          # takes the low, closes back above, upper half
    assert "sell_side_sweep" in last(rows + [sweep])[1]
    no_reject = (p, top, sl - 0.6, sl + 0.02)                      # closes back above but in the LOWER half
    assert "sell_side_sweep" not in last(rows + [no_reject])[1]


def test_bos_and_choch():
    rows = zigzag(80)
    ctx = build(frame(rows), "15m")
    sh, sl = float(ctx.st["sh"].iat[-1]), float(ctx.st["sl"].iat[-1])
    p = rows[-1][3]
    up = last(rows + [(p, sh + 1.2, p - 0.1, sh + 1.0)])[1]
    down = last(rows + [(p, p + 0.1, sl - 1.2, sl - 1.0)])[1]
    assert any(e in up for e in ("bos_up", "choch_up"))
    assert any(e in down for e in ("bos_down", "choch_down"))
    # after a break down, a later break up is a change of character
    seq = rows + [(p, p + 0.1, sl - 1.2, sl - 1.0)] + run(6, 0.05, sl - 1.0)
    ctx2 = build(frame(seq), "15m")
    sh2 = float(ctx2.st["sh"].iat[-1])
    q = seq[-1][3]
    assert "choch_up" in last(seq + [(q, max(sh2, q) + 2.2, q - 0.1, max(sh2, q) + 2.0)])[1]


def test_fvg_and_displacement():
    p = 100.0
    rows = BASE + [(p, p + 0.3, p - 0.2, p + 0.2), (p + 0.2, p + 2.1, p + 0.15, p + 2.0),
                   (p + 2.0, p + 2.4, p + 1.6, p + 2.3)]
    pa = last(rows)[1]
    assert "fvg_bullish" in pa
    assert "displacement_up" in last(rows[:-1])[1]
    small = BASE + [(p, p + 0.3, p - 0.2, p + 0.2), (p + 0.2, p + 0.75, p + 0.15, p + 0.7),
                    (p + 0.7, p + 0.9, p + 0.35, p + 0.8)]
    assert "fvg_bullish" not in last(small)[1]                    # no displacement: not a meaningful gap


# ----------------------------------------------------------------------------------------------- plan
def test_plan_entry_stop_targets_are_structural():
    p = build_plan("BULLISH", 99.0, 100.5, 100.4, 1.0, 0.1, supports=[99.2], resistances=[103.0, 105.0],
                   tf="15m", pattern_close_time=datetime(2025, 3, 3, 10, 0, tzinfo=timezone.utc))
    lo, hi = p["entry_zone"]
    assert lo <= hi == 100.4 and lo >= 99.0
    assert p["stop_loss"] == pytest.approx(99.0 - 0.25)              # pattern low - max(0.25 ATR, 2 x spread)
    assert p["take_profit"] == [103.0, 105.0]
    assert p["risk_reward"] >= 1.5 and not p["problems"]
    assert p["expires_at"] == "2025-03-03T10:45:00+00:00"           # 3 x 15m candles
    s = build_plan("BEARISH", 99.5, 101.0, 99.6, 1.0, 0.1, supports=[97.0], resistances=[], tf="15m")
    assert s["stop_loss"] == pytest.approx(101.25) and s["take_profit"] == [97.0]


def test_plan_without_target_or_with_poor_rr_is_rejected():
    assert "NO_STRUCTURAL_TARGET" in build_plan("BULLISH", 99, 100.5, 100.4, 1.0, 0.1, [], [])["problems"]
    assert "RR_TOO_LOW" in build_plan("BULLISH", 99, 100.5, 100.4, 1.0, 0.1, [], [100.9])["problems"]


def test_risk_manager_rejection():
    from app.market.instruments import get_instrument
    Inst = lambda: get_instrument("XAUUSD")                                   # noqa: E731
    p = build_plan("BULLISH", 90.0, 100.5, 100.4, 1.0, 0.1, [], [130.0])
    r = risk_check(p, equity=100.0, instrument=Inst(), risk_percent=0.5, max_risk_percent=1.0)
    assert r["ok"] is False and r["code"] == "RISK_TOO_HIGH"
    assert risk_check(p, None, Inst(), 0.5, 1.0)["ok"] is None        # no equity: not checked, never assumed ok


# ----------------------------------------------------------------------------------------------- decision gates
NOW = datetime(2025, 3, 4, 12, 0, tzinfo=timezone.utc)


def market(n=300, end=NOW, step=0.0):
    rows = zigzag(n)
    df = frame(rows, start=(pd.Timestamp(end) - pd.Timedelta(minutes=15 * n)).isoformat())
    return df


def frames(end=NOW):
    m15 = market(300, end)
    return {"15m": m15, "1h": market(200, end), "4h": market(120, end), "5m": market(60, end)}


def test_emergency_stop_account_guard_stale_spread_news():
    f = frames()
    assert D.analyse(f, NOW, stopped="emergency stop: owner")["reason_code"] == "EMERGENCY_STOP"
    assert D.analyse(f, NOW, guard_problem="daily loss limit")["reason_code"] == "ACCOUNT_GUARD_BLOCK"
    late = NOW + timedelta(hours=3)
    r = D.analyse(f, late)
    assert r["decision"] == "NO_TRADE" and r["reason_code"] == "DATA_STALE"
    r = D.analyse(f, NOW, spread=5.0)
    assert r["decision"] == "NO_TRADE" and r["reason_code"] == "SPREAD_TOO_HIGH" and "%" in r["explanation"]
    r = D.analyse(f, NOW, news={"mode": "RESTRICTED", "reason": "CPI in 10 min"})
    assert r["decision"] == "NO_TRADE" and r["reason_code"] == "NEWS_RESTRICTED"
    for r in (D.analyse(f, NOW, stopped="x"), D.analyse(f, late)):
        assert r["status"] == "SHADOW_MODE" and r["signal"]["mode"] == "SHADOW_MODE"


def _inject(monkeypatch, hit: Hit, points: int, *, confirmed_by_close: bool = True, lo=None, hi=None):
    """Force one pattern at a chosen candle and a chosen score, to test the gates deterministically."""
    def fake_hits(found, g, i):
        return [hit] if i == hit.index else []
    monkeypatch.setattr(D, "hits_at", fake_hits)
    monkeypatch.setattr(D, "score", lambda *a, **k: (points, [f"+{points} test score"]))
    monkeypatch.setattr(D, "_provisional", lambda *a, **k: None)


def _hit(i, direction="BULLISH", conf=True, kind="REVERSAL"):
    return Hit("bullish_engulfing" if direction == "BULLISH" else "bearish_engulfing", i, "double", direction,
               kind, conf, 2, 0.9)


def test_unconfirmed_pattern_waits_with_exact_condition(monkeypatch):
    f = frames()
    i = len(f["15m"]) - 1
    _inject(monkeypatch, _hit(i, conf=True), 6)
    r = D.analyse(f, NOW)
    assert r["decision"] == "WAIT" and r["reason_code"] == "AWAITING_CONFIRMATION"
    w = r["wait"]
    assert w["preferred_direction"] == "BUY" and "15m" in w["confirmation_candle"] and w["invalidation"]
    assert "closing above" in r["explanation"] and w["timeframe"] == "15m"


def test_weak_setup_waits(monkeypatch):
    f = frames()
    i = len(f["15m"]) - 1
    _inject(monkeypatch, _hit(i, conf=False), 3)
    r = D.analyse(f, NOW)
    assert r["decision"] == "WAIT" and r["reason_code"] == "SETUP_TOO_WEAK" and r["pattern"]["strength"] == "MODERATE"


def _confirming(f, up=True):
    """Make the last 15m candle close beyond the previous 6 candles' range (a confirmation) and the last 5m agree."""
    m = f["15m"].copy()
    k = len(m) - 1
    prev_hi, prev_lo = m["high"].iloc[k - 6:k].max(), m["low"].iloc[k - 6:k].min()
    o = m["close"].iat[k - 1]
    c = prev_hi + 0.3 if up else prev_lo - 0.3
    m.loc[k, ["open", "high", "low", "close"]] = [o, max(o, c) + 0.1, min(o, c) - 0.1, c]
    f["15m"] = m
    five = f["5m"].copy()
    j = len(five) - 1
    a, b = five["close"].iat[j - 1], five["close"].iat[j - 1] + (0.3 if up else -0.3)
    five.loc[j, ["open", "high", "low", "close"]] = [a, max(a, b) + 0.05, min(a, b) - 0.05, b]
    f["5m"] = five
    return f


def test_reversal_confirmation_and_signal_generation(monkeypatch, tmp_path):
    f = _confirming(frames(), up=True)
    i = len(f["15m"]) - 2
    _inject(monkeypatch, _hit(i, conf=True), 7)
    monkeypatch.setattr(D, "build_plan", lambda *a, **k: {
        "direction": "BULLISH", "entry_zone": [float(f["15m"]["close"].iat[-1]) - 0.3, float(f["15m"]["close"].iat[-1])],
        "trigger": "t", "stop_loss": float(f["15m"]["low"].iat[-2]) - 0.5, "take_profit": [float(f["15m"]["close"].iat[-1]) + 3.0],
        "risk_reward": 2.0, "min_risk_reward": 1.5, "validity_candles": 3, "timeframe": "15m",
        "expires_at": (NOW + timedelta(minutes=30)).isoformat(), "invalidation": ["x"], "problems": []})
    reg = Register(tmp_path / "s.json")
    r = D.analyse(f, NOW, register=reg)
    assert r["decision"] == "BUY" and r["reason_code"] == "SETUP_CONFIRMED", r["explanation"]
    assert r["pattern"]["confirmed"] and "SHADOW MODE" in r["explanation"]
    s = r["signal"]
    for k in ("instrument", "current_price", "direction", "pattern", "timeframe", "market_context", "entry_zone",
              "entry_confirmation", "stop_loss", "take_profit", "risk_reward", "validity", "estimated_holding",
              "invalidation", "supporting_evidence", "conflicting_evidence", "strength", "timestamp"):
        assert k in s
    assert reg.recent()[0]["status"] == "ACTIVE"


def test_continuation_confirmation(monkeypatch):
    f = _confirming(frames(), up=False)
    i = len(f["15m"]) - 2
    h = Hit("falling_three_methods", i, "continuation", "BEARISH", "CONTINUATION", True, 5, 0.8)
    _inject(monkeypatch, h, 6)
    r = D.analyse(f, NOW)
    assert r["pattern"]["confirmed"] and r["pattern"]["kind"] == "CONTINUATION"
    assert r["decision"] in ("SELL", "WAIT") and r["reason_code"] != "AWAITING_CONFIRMATION"


def test_mtf_disagreement_waits(monkeypatch):
    f = _confirming(frames(), up=True)
    i = len(f["15m"]) - 2
    _inject(monkeypatch, _hit(i), 7)
    monkeypatch.setattr(D, "direction_of", lambda df, tf: {"direction": "DOWN"})
    r = D.analyse(f, NOW)
    assert r["decision"] == "WAIT" and r["reason_code"] == "MTF_DISAGREEMENT"


def test_confirmation_timeframe_disagreement_waits(monkeypatch):
    f = _confirming(frames(), up=True)
    five = f["5m"].copy()
    j = len(five) - 1
    a = five["close"].iat[j - 1]
    five.loc[j, ["open", "high", "low", "close"]] = [a, a + 0.05, a - 0.35, a - 0.3]
    f["5m"] = five
    _inject(monkeypatch, _hit(len(f["15m"]) - 2), 7)
    r = D.analyse(f, NOW)
    assert r["decision"] == "WAIT" and r["reason_code"] == "CONFIRMATION_TF_DISAGREES"


def test_expired_signal_is_never_recommended(monkeypatch):
    f = _confirming(frames(), up=True)
    _inject(monkeypatch, _hit(len(f["15m"]) - 2), 7)
    monkeypatch.setattr(D, "build_plan", lambda *a, **k: {
        "direction": "BULLISH", "entry_zone": [1, 2], "trigger": "t", "stop_loss": 0.5, "take_profit": [9.0],
        "risk_reward": 2.0, "min_risk_reward": 1.5, "validity_candles": 3, "timeframe": "15m",
        "expires_at": (NOW - timedelta(minutes=1)).isoformat(), "invalidation": ["x"], "problems": []})
    r = D.analyse(f, NOW)
    assert r["decision"] == "WAIT" and r["reason_code"] == "SIGNAL_EXPIRED"


def test_risk_rejection_gives_no_trade(monkeypatch):
    f = _confirming(frames(), up=True)
    _inject(monkeypatch, _hit(len(f["15m"]) - 2), 7)
    c = float(f["15m"]["close"].iat[-1])
    monkeypatch.setattr(D, "build_plan", lambda *a, **k: {
        "direction": "BULLISH", "entry_zone": [c - 0.2, c], "trigger": "t", "stop_loss": c - 50, "take_profit": [c + 100],
        "risk_reward": 2.0, "min_risk_reward": 1.5, "validity_candles": 3, "timeframe": "15m",
        "expires_at": (NOW + timedelta(minutes=30)).isoformat(), "invalidation": ["x"], "problems": []})
    from app.market.instruments import get_instrument
    r = D.analyse(f, NOW, equity=100.0, instrument=get_instrument("XAUUSD"), risk_percent=0.5, max_risk_percent=1.0)
    assert r["decision"] == "NO_TRADE" and r["reason_code"] == "RISK_REJECTED"


def test_signal_expiry_reasons(tmp_path):
    reg = Register(tmp_path / "s.json")
    plan = {"entry_zone": [100.0, 100.5], "stop_loss": 99.0, "take_profit": [103.0], "expires_at": "2025-03-03T10:45:00+00:00"}
    t0 = datetime(2025, 3, 3, 10, 0, tzinfo=timezone.utc)
    reg.offer("XAUUSD", "15m", "hammer", "BUY", "c1", plan, t0)
    assert reg.update("XAUUSD", 100.2, t0 + timedelta(minutes=10)) == []
    assert reg.update("XAUUSD", 98.9, t0 + timedelta(minutes=11))[0]["status"] == "INVALIDATED"
    reg.offer("XAUUSD", "15m", "hammer", "BUY", "c2", plan, t0)
    assert reg.update("XAUUSD", 103.1, t0 + timedelta(minutes=5))[0]["status"] == "ENTRY_MISSED"
    reg.offer("XAUUSD", "15m", "hammer", "BUY", "c3", plan, t0)
    assert reg.update("XAUUSD", 100.2, t0 + timedelta(minutes=46))[0]["status"] == "EXPIRED"
    reg.offer("XAUUSD", "15m", "hammer", "BUY", "c4", plan, t0)
    assert reg.update("XAUUSD", 100.2, t0, structure_event="BOS_DOWN")[0]["status"] == "STRUCTURE_CHANGED"
    # an ended signal is not re-offered as new
    assert reg.offer("XAUUSD", "15m", "hammer", "BUY", "c1", plan, t0)["status"] == "INVALIDATED"
    assert Register(tmp_path / "s.json").recent()[0]["key"].endswith("c4")      # persisted


def test_forming_candle_is_provisional_only():
    f = frames()
    m = f["15m"]
    extra = m.iloc[[-1]].copy()
    extra["timestamp"] = m["timestamp"].iat[-1] + pd.Timedelta(minutes=15)       # opened at NOW, not closed yet
    f["15m"] = pd.concat([m, extra], ignore_index=True)
    r = D.analyse(f, NOW + timedelta(minutes=5))
    assert r["provisional"]["status"] == "PROVISIONAL"
    assert all(d["candle_close"] <= (NOW + timedelta(minutes=5)).isoformat() for d in r["detected"])


def test_candlestick_strategy_is_shadow_and_never_executes():
    from app.hybrid.eligibility import may_execute, status_of
    st = status_of("CANDLESTICK", "XAUUSD", "1d")
    assert st["status"] == "SHADOW" and not st["live_eligible"]
    assert not any(may_execute(st["status"], a) for a in ("real", "demo", "simulation"))
