"""SPARKZ UNIFIED MARKET INTELLIGENCE: snapshot, engine contract, grouping, decisions, risk authorisation, memory,
replay and recovery. Synthetic candles only."""

from __future__ import annotations

from datetime import timedelta

import numpy as np
import pandas as pd
import pytest

from app.assistant.context import resample
from app.sumi import engines as E
from app.sumi import orchestrator as O
from app.sumi import snapshot as S
from app.sumi.contract import EngineResult, unavailable
from app.sumi.memory import Memory

SPEC = {"contract_size": 100, "tick_size": 0.01, "tick_value": 1.0, "volume_min": 0.01, "volume_step": 0.01,
        "swap_long": -60.0, "swap_short": 10.0, "swap_mode_name": "POINTS", "point": 0.01}


def base15(days=130, seed=3, drift=0.0):
    t = pd.date_range("2025-01-06", periods=days * 96, freq="15min", tz="UTC")
    t = t[t.weekday < 5]
    rng = np.random.default_rng(seed)
    c = 2000 + np.cumsum(drift + rng.normal(0, 0.8, len(t)))
    o = np.r_[c[0], c[:-1]]
    return pd.DataFrame({"timestamp": t, "open": o, "high": np.maximum(o, c) + 0.4, "low": np.minimum(o, c) - 0.4,
                         "close": c, "volume": 100.0})


def make_snap(drift=0.0, **kw):
    m15 = base15(drift=drift)
    now = m15["timestamp"].iat[-1] + pd.Timedelta(minutes=16)
    fr = {"15m": m15, "1h": resample(m15, "1h"), "4h": resample(m15, "4h"), "1d": resample(m15, "1d")}
    mid = float(m15["close"].iat[-1])
    args = dict(quote={"bid": mid - 0.1, "ask": mid + 0.1, "mid": mid, "age_s": 1.0}, spread=0.2, spec=SPEC,
                account={"demo": True, "equity": 10000, "margin_free": 9000, "leverage": 500},
                news={"mode": "NORMAL", "reason": "no event"})
    args.update(kw)
    return S.build("XAUUSD", fr, now, **args), fr, now


@pytest.fixture(scope="module")
def snap():
    return make_snap()[0]


def R(engine, group, direction, status="AVAILABLE", signal=None, pending=None, tf="15m"):
    return EngineResult(engine, group, "XAUUSD", "t", "v", status, direction, None, tf, "h", signal=signal, pending=pending)


def fake_engines(monkeypatch, **over):
    base = {"quant": R("quant", "C", "NEUTRAL", "SHADOW_ONLY", tf="1h"), "candlestick": R("candlestick", "A", "NEUTRAL"),
            "momentum": R("momentum", "A", "NEUTRAL"), "chart_pattern": R("chart_pattern", "B", "NEUTRAL"),
            "market_structure": R("market_structure", "B", "NEUTRAL", tf="1h + 15m"), "news": R("news", "D", "NEUTRAL"),
            "cross_market": unavailable("cross_market", "E", "XAUUSD", "t", "v", "INSUFFICIENT_DATA", "no feed"),
            "historical": R("historical", "F", "NEUTRAL", "SHADOW_ONLY", tf="1h"),
            "validated_strategy": R("validated_strategy", "S", "NEUTRAL", tf="1d")}
    base.update(over)
    monkeypatch.setattr(E, "quant", lambda *a: (base["quant"], {}))
    for k in ("candlestick", "momentum", "chart_pattern", "market_structure", "validated_strategy"):
        monkeypatch.setattr(E, k, (lambda v: (lambda *a: v))(base[k]))
    for k in ("news", "cross_market", "historical"):
        monkeypatch.setattr(E, k, (lambda v: (lambda *a: v))(base[k]))


SIG_BUY = {"side": "BUY", "strategy": "TREND_FOLLOWING", "eligibility": "PROVISIONALLY_VALIDATED", "selector_gate": None,
           "plan": {"entry": 2000.0, "stop_loss": 1980.0, "take_profit": [2040.0], "risk_reward": 2.0, "timeframe": "1d",
                    "strategy_detector": "trend_following"}}


# ----------------------------------------------------------------------------------------------- snapshot + contract
def test_snapshot_is_closed_candles_utc_and_hashed(snap):
    assert snap["instrument"] == "XAUUSD" and snap["display_tz"] == "Africa/Lagos"
    last = pd.Timestamp(snap["candles"]["15m"]["timestamp"][-1])
    assert last + pd.Timedelta(minutes=15) <= pd.Timestamp(snap["created_utc"])          # no forming candle
    assert snap["quality"]["15m"]["ok"] and snap["quality"]["1m"]["quality"] == "MISSING"
    assert snap["cross_market"]["dxy"]["status"] == "UNAVAILABLE"                         # never fabricated
    assert snap["volume"]["real_volume"] is False and snap["hash"] == S.digest(snap)
    assert snap["spec_status"] == "EXACT_BROKER_SPEC" and snap["atr"]["15m"] > 0


def test_engine_contract_rejects_bad_values_and_missing_is_unavailable():
    with pytest.raises(ValueError):
        EngineResult("x", "A", "XAUUSD", "t", "v", "AVAILABLE", "UP", None, None, None)
    r = EngineResult("x", "A", "XAUUSD", "t", "v", "STALE_DATA", "BULLISH", None, None, None)
    assert r.direction == "UNAVAILABLE"


def test_every_engine_runs_independently(snap):
    fr = S.frames_of(snap)
    now = pd.Timestamp(snap["created_utc"])
    q, qa = E.quant(snap, fr, now)
    out = [q, E.candlestick(snap, fr, now), E.chart_pattern(snap, fr, now), E.market_structure(snap, fr, now),
           E.momentum(snap, fr, now, qa), E.news(snap, now), E.cross_market(snap, now), E.historical(snap, now, qa),
           E.validated_strategy(snap, fr, now)]
    for r in out:
        assert isinstance(r, EngineResult) and r.model_version and r.to_dict()["direction"] in (
            "BULLISH", "BEARISH", "NEUTRAL", "MIXED", "UNAVAILABLE")
    assert out[6].status == "INSUFFICIENT_DATA" and out[6].direction == "UNAVAILABLE"
    assert "VALIDATED" in out[0].validation or out[0].status != "AVAILABLE"


def test_full_assessment_is_deterministic(snap):
    a, b = O.assess(snap), O.assess(snap)
    assert a["decision"] in ("BUY", "SELL", "WAIT", "NO_TRADE") and a["explanation"]
    assert (a["decision"], a["reason_code"], a["groups"]) == (b["decision"], b["reason_code"], b["groups"])
    assert a["evidence"]["method"] == "UNCALIBRATED" and "E" in a["evidence"]["missing_groups"]


# ----------------------------------------------------------------------------------------------- decisions
def test_eligible_strategy_buy_and_sell(monkeypatch, snap):
    fake_engines(monkeypatch, validated_strategy=R("validated_strategy", "S", "BULLISH", signal=SIG_BUY, tf="1d"))
    a = O.assess(snap)
    assert a["decision"] == "BUY" and a["reason_code"] == "VALIDATED_STRATEGY_SIGNAL"
    p = a["plan"]
    for k in ("instrument", "direction", "bid", "ask", "entry_zone", "entry_trigger", "stop_loss", "take_profit_1",
              "take_profit_2", "risk_reward", "position_size", "holding_horizon", "validity", "expiry", "strategy",
              "supporting", "conflicting", "invalidation"):
        assert k in p
    sell = {**SIG_BUY, "side": "SELL", "plan": {**SIG_BUY["plan"], "stop_loss": 2020.0, "take_profit": [1960.0]}}
    fake_engines(monkeypatch, validated_strategy=R("validated_strategy", "S", "BEARISH", signal=sell, tf="1d"))
    assert O.assess(snap)["decision"] == "SELL"


def test_shadow_strategy_never_trades(monkeypatch, snap):
    sig = {"side": "SELL", "strategy": "CHART_PATTERN", "plan": {"entry_zone": [1, 2], "stop_loss": 3, "take_profit": [0]}}
    fake_engines(monkeypatch, chart_pattern=R("chart_pattern", "B", "BEARISH", "SHADOW_ONLY", signal=sig))
    a = O.assess(snap)
    assert a["decision"] == "WAIT" and a["reason_code"] == "SHADOW_SIGNAL_ONLY" and a["shadow_signals"]
    w = a["wait"]
    assert w["preferred_direction"] == "BEARISH" and w["conditions"] and w["level"] and w["timeframe"] and w["invalidation"]


def test_wait_for_developing_setup(monkeypatch, snap):
    pend = {"direction": "BULLISH", "condition": "a 15m close above 2010", "timeframe": "15m",
            "expires_at": "2025-06-01T10:00:00+00:00", "invalidation": "a 15m close below 1990"}
    fake_engines(monkeypatch, candlestick=R("candlestick", "A", "BULLISH", "SHADOW_ONLY", pending=pend))
    a = O.assess(snap)
    assert a["decision"] == "WAIT" and a["reason_code"] == "DEVELOPING_SETUP"
    assert a["wait"]["expires"] and a["wait"]["conditions"] == "a 15m close above 2010"


def test_no_trade_safety_reasons(monkeypatch):
    fake_engines(monkeypatch)
    s, _, _ = make_snap(stopped="owner pause")
    assert O.assess(s)["reason_code"] == "EMERGENCY_STOP"
    s, _, _ = make_snap(guard_problem="daily loss limit")
    assert O.assess(s)["reason_code"] == "ACCOUNT_GUARD_BLOCK"
    s, _, _ = make_snap(spread=50.0)
    assert O.assess(s)["reason_code"] == "SPREAD_TOO_HIGH"
    s, _, _ = make_snap(news={"mode": "RESTRICTED", "reason": "US CPI in 10 min"})
    r = O.assess(s)
    assert r["decision"] == "NO_TRADE" and "CPI" in r["explanation"]


def test_stale_data_and_disconnection(monkeypatch):
    m15 = base15()
    fr = {"15m": m15, "1h": resample(m15, "1h"), "4h": resample(m15, "4h"), "1d": resample(m15, "1d")}
    late = m15["timestamp"].iat[-1] + pd.Timedelta(hours=6)
    s = S.build("XAUUSD", fr, late, spread=0.2)
    a = O.assess(s)
    assert a["decision"] == "NO_TRADE" and a["reason_code"] == "DATA_QUALITY" and "stale" in a["explanation"]
    assert any(e["status"] == "STALE_DATA" for e in a["engines"])
    s2, _, _ = make_snap(quote={"bid": 1, "ask": 1.2, "mid": 1.1, "age_s": 400})
    fake_engines(monkeypatch)
    assert O.assess(s2)["reason_code"] == "DATA_QUALITY"                                  # feed disconnected


def test_missing_engine_is_not_neutral(monkeypatch, snap):
    def boom(*a):
        raise RuntimeError("engine crashed")
    fake_engines(monkeypatch)
    monkeypatch.setattr(E, "chart_pattern", boom)
    monkeypatch.setattr(E, "market_structure", boom)
    a = O.assess(snap)
    assert a["groups"]["B"]["direction"] == "UNAVAILABLE" and "B" in a["evidence"]["missing_groups"]
    assert any(e["status"] == "ERROR" for e in a["engines"])


def test_contradictions_correlation_and_timeframes(monkeypatch, snap):
    fake_engines(monkeypatch, candlestick=R("candlestick", "A", "BULLISH"), momentum=R("momentum", "A", "BULLISH"),
                 chart_pattern=R("chart_pattern", "B", "BEARISH"), market_structure=R("market_structure", "B", "BULLISH", tf="1h + 15m"),
                 quant=R("quant", "C", "BEARISH", "SHADOW_ONLY", tf="1h"))
    a = O.assess(snap)
    assert a["groups"]["A"]["direction"] == "BULLISH" and a["groups"]["A"]["counted_once"] == ["candlestick", "momentum"]
    assert a["groups"]["B"]["direction"] == "MIXED"
    assert any("counted once" in w for w in a["evidence"]["correlation_warnings"])
    assert a["timeframes"]["conflict"] is True and a["decision"] == "WAIT"


def test_mixed_news_does_not_block_and_high_volatility_is_not_a_veto(monkeypatch, snap):
    fake_engines(monkeypatch, news=R("news", "D", "MIXED"),
                 validated_strategy=R("validated_strategy", "S", "BULLISH", signal=SIG_BUY, tf="1d"))
    monkeypatch.setattr(O, "condition", lambda qa: {"primary": "HIGH_VOLATILITY", "all": ["HIGH_VOLATILITY"]})
    a = O.assess(snap)
    assert a["decision"] == "BUY" and a["groups"]["D"]["direction"] == "MIXED"


def test_news_engine_expectation_vs_market():
    s, _, now = make_snap(news={"mode": "NORMAL"}, recent_events=[
        {"title": "CPI", "actual": "0.4%", "forecast": "0.2%", "previous": "0.1%",
         "comparison": {"reading": "Above expectations ... historically a headwind for gold."}}],
        intel={"reaction_direction": "UP"})
    r = E.news(s, pd.Timestamp(now))
    assert r.direction == "MIXED" and r.detail["economic_expectation"] == "BEARISH for gold"
    s2, _, _ = make_snap(recent_events=s["news"]["recent_events"], intel={"reaction_direction": "DOWN"})
    assert E.news(s2, pd.Timestamp(now)).direction == "BEARISH"


def test_regime_transition_label():
    c = O.condition({"regime": {"labels": ["STRUCTURAL_TRANSITION"], "trend": {"state": "CHANGING_REGIME"},
                                "volatility": {"level": "NORMAL_VOLATILITY"}}})
    assert "TRANSITIONING" in c["all"] and "no universal regime veto" in c["note"]


def test_historical_similarity_engine(snap):
    qa = {"analogues": {"available": True, "n": 50, "pool": 900, "horizon_candles": 8,
                        "outcomes": {"up_after_costs": 40, "down_after_costs": 8, "sideways": 2}, "limitations": ["x"]}}
    r = E.historical(snap, pd.Timestamp(snap["created_utc"]), qa)
    assert r.direction == "BULLISH" and r.status == "SHADOW_ONLY" and "NOT_VALIDATED" in r.validation
    qa["analogues"]["outcomes"] = {"up_after_costs": 26, "down_after_costs": 22, "sideways": 2}
    assert E.historical(snap, pd.Timestamp(snap["created_utc"]), qa).direction == "NEUTRAL"


# ----------------------------------------------------------------------------------------------- risk + eligibility
def test_risk_rejection_gives_no_trade(monkeypatch):
    fake_engines(monkeypatch, validated_strategy=R("validated_strategy", "S", "BULLISH", signal=SIG_BUY, tf="1d"))
    s, _, _ = make_snap(account={"demo": True, "equity": 100.0, "margin_free": 90, "leverage": 500})
    a = O.assess(s, risk_ctx={"risk_percent": 0.5, "max_risk_percent": 1.0})
    assert a["decision"] == "NO_TRADE" and a["reason_code"] == "RISK_REJECTED"
    assert a["risk_authorisation"]["first_failure"]["check"] == "sizing"


def test_authorisation_checks_and_eligibility():
    from app.risk.authorise import authorise
    p = {"strategy": "QUANT", "eligibility_status": "SHADOW", "side": "BUY", "entry": 2000, "stop": 1990, "symbol": "XAUUSD",
         "atr": 10}
    r = authorise(p, {"account": {"demo": True, "equity": 10000, "margin_free": 9000, "leverage": 500}, "spec": SPEC,
                      "spread": 0.3, "slippage": 0.05, "news_mode": "NORMAL"})
    assert not r["authorised"] and any(c["check"] == "eligibility" and c["result"] == "FAIL" for c in r["checks"])
    p["eligibility_status"] = "PROVISIONALLY_VALIDATED"
    r = authorise(p, {"account": {"demo": True, "equity": 10000, "margin_free": 9000, "leverage": 500}, "spec": SPEC,
                      "spread": 0.3, "slippage": 0.05, "news_mode": "NORMAL"})
    assert r["authorised"] and r["mode"].startswith("DRY_RUN")
    real = authorise(p, {"account": {"demo": False, "equity": 10000}, "spec": SPEC, "spread": 0.3, "news_mode": "NORMAL"})
    assert not real["authorised"] and "LIVE" in real["checks"][1]["detail"]
    st = authorise(p, {"account": {"demo": True, "equity": 1e4}, "spec": SPEC, "stopped": "emergency"})
    assert st["checks"][0]["result"] == "FAIL" and not st["authorised"]


def test_selector_hold_waits(monkeypatch, snap):
    held = {**SIG_BUY, "selector_gate": "regime HIGH_VOLATILITY for TREND_FOLLOWING"}
    fake_engines(monkeypatch, validated_strategy=R("validated_strategy", "S", "BULLISH", signal=held, tf="1d"))
    a = O.assess(snap)
    assert a["decision"] == "WAIT" and a["reason_code"] == "SELECTOR_HELD"


def test_signal_expiry_fields(monkeypatch, snap):
    fake_engines(monkeypatch, validated_strategy=R("validated_strategy", "S", "BULLISH", signal=SIG_BUY, tf="1d"))
    a = O.assess(snap)
    assert pd.Timestamp(a["plan"]["expiry"]) > pd.Timestamp(snap["created_utc"])


# ----------------------------------------------------------------------------------------------- memory
def test_memory_replay_shadow_and_restart(tmp_path, monkeypatch, snap):
    sig = {"side": "SELL", "strategy": "CHART_PATTERN", "plan": {"entry_zone": [1, 2], "stop_loss": 3, "take_profit": [0]}}
    fake_engines(monkeypatch, chart_pattern=R("chart_pattern", "B", "BEARISH", "SHADOW_ONLY", signal=sig))
    m = Memory(tmp_path)
    a = O.assess(snap)
    assert m.record(a, snap) and not m.record(a, snap)                                   # once per candle / decision
    assert m.read("shadow")[0]["engine"] == "chart_pattern"
    rid = m.read("decisions")[0]["id"]
    rep = m.replay(rid)
    assert rep["reproduced"] and rep["same_code_versions"]
    m2 = Memory(tmp_path)                                                                 # restart: state from disk
    assert not m2.record(a, snap) and m2.read("decisions")[0]["id"] == rid
    with (tmp_path / "decisions.jsonl").open("a") as fh:
        fh.write('{"half written')                                                       # crash mid-write
    assert len(Memory(tmp_path).read("decisions")) == 1


def test_snapshot_round_trip_preserves_candles(snap):
    fr = S.frames_of(snap)
    assert len(fr["15m"]) == len(snap["candles"]["15m"]["close"])
    assert fr["15m"]["timestamp"].dt.tz is not None
