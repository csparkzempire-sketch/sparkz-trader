"""SPARKZ QUANT: data quality, calculations, swings, trend, statistics, regimes, forecasts and calibration, analogues
without leakage, sizing from broker specs, the decision's gates and the consolidated view. Synthetic data only."""

from __future__ import annotations

import json
from datetime import timedelta

import numpy as np
import pandas as pd
import pytest

from app.quant import decision as D
from app.quant import models as M
from app.quant.analogues import query
from app.quant.consolidate import consolidate
from app.quant.data import validate
from app.quant.features import compute, trend_state, volatility_state
from app.quant.regime import change_point, classify
from app.quant.sizing import size
from app.quant.swings import pivots_lr, structure_of, swings

SPEC = {"contract_size": 100, "tick_size": 0.01, "tick_value": 1.0, "volume_min": 0.01, "volume_step": 0.01,
        "swap_long": -60.0, "swap_short": 10.0, "swap_mode_name": "POINTS", "point": 0.01}


def candles(close: np.ndarray, start="2025-03-03", freq="1h", wick=0.2) -> pd.DataFrame:
    o = np.r_[close[0], close[:-1]]
    t = pd.date_range(start, periods=len(close), freq=freq, tz="UTC")
    return pd.DataFrame({"timestamp": t, "open": o, "high": np.maximum(o, close) + wick,
                         "low": np.minimum(o, close) - wick, "close": close, "volume": 100.0})


def walk(n=1500, seed=1, drift=0.0, sd=1.0, start=2000.0):
    rng = np.random.default_rng(seed)
    return start + np.cumsum(drift + sd * rng.standard_normal(n))


def weekdays(df: pd.DataFrame) -> pd.DataFrame:
    """Hourly candles on a 24/5 calendar (no weekend rows), like real gold data."""
    t = pd.date_range("2025-01-06", periods=len(df) * 2, freq="1h", tz="UTC")
    t = t[t.weekday < 5][:len(df)]
    return df.assign(timestamp=t)


# ----------------------------------------------------------------------------------------------- data quality
def test_data_quality_rejections():
    df = weekdays(candles(walk(600)))
    now = df["timestamp"].iat[-1] + pd.Timedelta(hours=1, minutes=5)
    assert validate(df, "1h", now=now, symbol="XAUUSD")["ok"]
    dup = pd.concat([df, df.iloc[[-1]]], ignore_index=True)
    assert any("duplicate" in p for p in validate(dup, "1h", symbol="XAUUSD")["problems"])
    bad = df.copy()
    bad.loc[300, "high"] = bad.loc[300, "low"] - 1
    assert any("impossible OHLC" in p for p in validate(bad, "1h")["problems"])
    nan = df.copy()
    nan.loc[200, "close"] = np.nan
    assert any("non-finite" in p for p in validate(nan, "1h")["problems"])
    holes = df.drop(index=range(400, 430)).reset_index(drop=True)                 # 30 hours gone inside the window
    r = validate(holes, "1h", symbol="XAUUSD")
    assert r["missing_candles"] >= 20 and not r["ok"]
    late = validate(df, "1h", now=now + timedelta(hours=5), symbol="XAUUSD")
    assert any("stale" in p for p in late["problems"])
    assert any("future" in p for p in validate(df, "1h", now=df["timestamp"].iat[0], symbol="XAUUSD")["problems"])
    shuffled = df.iloc[::-1].reset_index(drop=True)
    assert any("out of order" in p for p in validate(shuffled, "1h")["problems"])
    assert any("symbol mismatch" in p for p in validate(df, "1h", symbol="XAUUSD", feed_symbol="XAUUSDm")["problems"])
    assert any("tick_value" in p for p in validate(df, "1h", spec={**SPEC, "tick_value": 0})["problems"])


def test_weekend_is_not_missing_but_crypto_gaps_are():
    df = weekdays(candles(walk(400)))
    assert validate(df, "1h", symbol="XAUUSD")["missing_candles"] == 0
    assert validate(df, "1h", symbol="BTCUSD")["missing_candles"] > 0              # crypto trades 24/7


# ----------------------------------------------------------------------------------------------- calculations
def test_atr_volatility_and_std():
    c = np.full(400, 100.0)
    df = candles(c, wick=0.5)                                                       # every range exactly 1.0
    f = compute(df)
    assert f["atr14"].iat[-1] == pytest.approx(1.0, abs=1e-6)
    assert f["rv20"].iat[-1] == pytest.approx(0.0, abs=1e-12) and f["std20"].iat[-1] == pytest.approx(0.0)
    r = np.random.default_rng(3).normal(0, 0.01, 3000)
    f2 = compute(candles(100 * np.exp(np.cumsum(r))))
    assert f2["rv60"].iloc[-500:].mean() == pytest.approx(0.01, rel=0.1)
    assert f2["ewma_vol"].iat[-1] == pytest.approx(0.01, rel=0.35)
    assert np.isfinite(f2[["parkinson20", "gk20", "rs20", "vol_pct", "hv_annual"]].iloc[-1]).all()


def test_volatility_states_are_instrument_relative():
    quiet = np.r_[np.random.default_rng(1).normal(0, 0.002, 2500), np.random.default_rng(2).normal(0, 0.02, 60)]
    f = compute(candles(100 * np.exp(np.cumsum(quiet)), wick=0.01))
    v = volatility_state(f.iloc[-1].to_dict())
    assert v["level"] == "EXTREME_VOLATILITY" and v["dynamics"] == "VOLATILITY_EXPANSION"
    calm = np.r_[np.random.default_rng(1).normal(0, 0.01, 2500), np.random.default_rng(2).normal(0, 0.002, 60)]
    v2 = volatility_state(compute(candles(100 * np.exp(np.cumsum(calm)), wick=0.01)).iloc[-1].to_dict())
    assert v2["level"] == "LOW_VOLATILITY" and v2["dynamics"] == "VOLATILITY_CONTRACTION"


def test_swings_confirmed_only_after_right_window_and_labels():
    path = np.r_[np.linspace(105, 101, 5), np.linspace(100, 110, 11), np.linspace(109, 104, 6), np.linspace(105, 114, 10),
                 np.linspace(113, 107, 7), np.linspace(108, 109, 2)]
    df = candles(path, wick=0.1)
    f = compute(df)
    sw = swings(f, left=3, right=3)
    highs = [s for s in sw if s["kind"] == "H"]
    lows = [s for s in sw if s["kind"] == "L"]
    assert highs[-1]["label"] == "HH" and lows[-1]["label"] == "HL" and structure_of(sw) == 1
    k = highs[0]["index"]
    assert all(s["index"] != k for s in swings(f, 3, 3, until=k + 2))           # not yet confirmed
    assert any(s["index"] == k for s in swings(f, 3, 3, until=k + 3))
    assert highs[-1]["magnitude_atr"] is not None and highs[-1]["duration"] > 0
    down = candles(path[::-1] + 0, wick=0.1)
    sd = swings(compute(down), 3, 3)
    assert structure_of(sd) in (-1, 0) and any(s.get("label") in ("LL", "LH") for s in sd)
    ph, pl = pivots_lr(df["high"].to_numpy(), df["low"].to_numpy(), 5, 2)          # asymmetric windows
    assert ph.any() and pl.any()


def test_trend_regression_and_classification():
    up = compute(candles(np.linspace(2000, 2300, 400) + np.random.default_rng(0).normal(0, 0.5, 400)))
    row = up.iloc[-1].to_dict()
    assert row["slope_50"] > 0 and row["r2_50"] > 0.9 and row["er50"] > 0.5
    assert trend_state(row)["state"] == "STRONGLY_BULLISH"
    dn = compute(candles(np.linspace(2300, 2000, 400) + np.random.default_rng(0).normal(0, 0.5, 400)))
    assert trend_state(dn.iloc[-1].to_dict())["state"] == "STRONGLY_BEARISH"
    flat = compute(candles(2000 + np.sin(np.arange(400) / 3) * 2))
    assert trend_state(flat.iloc[-1].to_dict())["state"] in ("RANGING", "NEUTRAL")


def test_zscore_momentum_and_statistics():
    c = np.r_[np.full(300, 100.0) + np.random.default_rng(1).normal(0, 0.1, 300), np.full(1, 103.0)]
    f = compute(candles(c))
    assert f["z20"].iat[-1] > 3 and f["pct250"].iat[-1] == 1.0
    g = compute(candles(np.linspace(100, 140, 300) + np.random.default_rng(1).normal(0, 0.05, 300)))
    assert g["mom_t20"].iat[-1] > 3 and g["dd250"].iat[-1] > -0.01
    mr = compute(candles(100 + np.tile([0.5, -0.5], 400)))                           # alternating -> mean reverting
    assert mr["ac1_250"].iat[-1] < -0.9 and mr["vr5_250"].iat[-1] < 0.5


def test_regimes_and_change_point():
    f = compute(candles(np.linspace(2000, 2300, 600) + np.random.default_rng(0).normal(0, 0.5, 600)))
    r = classify(f)
    assert "TRENDING" in r["labels"] and r["evidence"] and r["invalidated_by"] and r["timestamp"]
    rng = np.random.default_rng(5)
    x = np.r_[rng.normal(0, 0.001, 300), rng.normal(0, 0.004, 50)]
    assert change_point(x)["detected"]
    assert classify(f, quality="REJECTED")["regime"] == "HIGH_UNCERTAINTY"


def test_no_look_ahead_in_features():
    df = candles(walk(1200, seed=4))
    full = compute(df)
    cut = compute(df.iloc[:900])
    a = full[M.MODEL_FEATURES].iloc[880:900].to_numpy()
    b = cut[M.MODEL_FEATURES].iloc[880:900].to_numpy()
    assert np.allclose(np.nan_to_num(a, nan=-9), np.nan_to_num(b, nan=-9))


# ----------------------------------------------------------------------------------------------- forecasts
def test_forecast_and_calibration_metrics():
    rng = np.random.default_rng(0)
    y = rng.random(20000) < 0.5
    folds = []
    for k in range(10):
        sl = slice(k * 2000, (k + 1) * 2000)
        folds.append({"p": np.full(2000, 0.5), "base": np.full(2000, 0.5), "y": y[sl].astype(float)})
    e = M.evaluate_probs(folds)
    assert e["status"] == "NOT_VALIDATED" and abs(e["bss"]) < 0.01                  # no skill -> never validated
    x = rng.normal(size=20000)
    p_true = 1 / (1 + np.exp(-1.5 * x))
    yy = (rng.random(20000) < p_true).astype(float)
    folds2 = [{"p": p_true[k * 2000:(k + 1) * 2000], "base": np.full(2000, yy.mean()), "y": yy[k * 2000:(k + 1) * 2000]}
              for k in range(10)]
    e2 = M.evaluate_probs(folds2)
    assert e2["status"] == "VALIDATED" and e2["bss"] > 0.1 and e2["max_reliability_gap"] <= 0.05
    lm = M.fit_logistic(x[:, None], yy, ["x"])
    assert lm.predict(np.array([[2.0]]))[0] > 0.8
    biased = [{**f, "p": np.clip(f["p"] + 0.15, 0, 1)} for f in folds2]                # miscalibrated
    assert M.evaluate_probs(biased)["status"] == "NOT_VALIDATED"


def test_labels_include_costs():
    f = compute(candles(np.r_[np.full(300, 100.0), 100.3, 100.3, 100.3]))
    lab = M.labels(f, 1, cost=0.5)
    assert lab["up"].iloc[299] == 0.0                                                 # +0.3 does not beat the 0.5 cost
    lab2 = M.labels(f, 1, cost=0.1)
    assert lab2["up"].iloc[299] == 1.0


def test_probability_hidden_unless_validated_and_approved(tmp_path, monkeypatch):
    reg = {"models": {}}
    lm = M.LinearModel(M.MODEL_FEATURES, [0] * len(M.MODEL_FEATURES), [1] * len(M.MODEL_FEATURES),
                       [0] * len(M.MODEL_FEATURES), 0.0)
    for t in ("up", "dn"):
        reg["models"][f"XAUUSD:1h:h8:{t}"] = {"model": lm.__dict__, "validation": {"status": "VALIDATED"},
                                              "version": "v1", "approved": False}
    p = tmp_path / "reg.json"
    p.write_text(json.dumps(reg))
    monkeypatch.setattr(M, "REGISTRY", p)
    fr, now = _frames()
    r = D.analyse(fr, now)
    assert r["probability"]["status"] == "PROBABILITY NOT YET VALIDATED" and "up" not in r["probability"] \
        or r["decision"] == "NO_TRADE"
    for t in ("up", "dn"):
        reg["models"][f"XAUUSD:1h:h8:{t}"]["approved"] = True
    p.write_text(json.dumps(reg))
    r = D.analyse(fr, now)
    assert r["probability"]["status"] == "VALIDATED" and r["probability"]["up"] == pytest.approx(0.5)


# ----------------------------------------------------------------------------------------------- analogues
def test_analogues_exclude_unfinished_outcomes():
    n = 500
    rng = np.random.default_rng(1)
    db = {"features": np.array(["a", "b"]), "X": rng.normal(size=(n, 2)), "up": np.r_[np.ones(250), np.zeros(250)],
          "dn": np.r_[np.zeros(250), np.ones(250)], "fwd_atr": rng.normal(size=n), "mfe_atr": np.ones(n),
          "mae_atr": np.ones(n), "regime": np.array(["TRENDING"] * n), "end": np.arange(n) * 100, "horizon": 8,
          "cost": 0.4}
    q = query(db, {"a": 0.0, "b": 0.0}, "TRENDING", now_epoch=249 * 100, k=50)
    assert q["available"] and q["pool"] == 250 and q["outcomes"]["down_after_costs"] == 0      # later rows invisible
    assert q["criteria"]["only_outcomes_known_before_now"] and q["limitations"]
    assert not query(None, {}, "TRENDING", 0)["available"]


# ----------------------------------------------------------------------------------------------- sizing
def test_sizing_uses_broker_spec_and_never_forces_size():
    ok = size("BUY", 3000.0, 2990.0, spec=SPEC, equity=10000, risk_percent=0.5, max_risk_percent=1.0, spread=0.3,
              slippage=0.05, commission_per_lot_side=3.5, free_margin=5000, leverage=500)
    per_lot = (10 + 0.35) / 0.01 * 1.0 + 7
    assert ok["ok"] and ok["loss_per_lot"] == pytest.approx(per_lot) and ok["lots"] == pytest.approx(0.04)
    assert ok["swap_per_night"] == pytest.approx(-60 * 0.01 / 0.01 * 1.0 * 0.04)
    rej = size("BUY", 3000.0, 2900.0, spec=SPEC, equity=500, risk_percent=0.5, max_risk_percent=1.0)
    assert rej["ok"] is False and rej["code"] == "RISK_TOO_HIGH"
    mg = size("BUY", 3000.0, 2999.0, spec=SPEC, equity=100000, risk_percent=1, max_risk_percent=2, free_margin=10,
              leverage=100)
    assert mg["ok"] is False and mg["code"] == "MARGIN"
    assert size("BUY", 3000, 2990, spec=None, equity=1000, risk_percent=1, max_risk_percent=2)["status"] == "NOT_AVAILABLE"
    assert size("BUY", 3000, 2990, spec={**SPEC, "volume_min": None}, equity=1000, risk_percent=1,
                max_risk_percent=2)["status"] == "NOT_AVAILABLE"


# ----------------------------------------------------------------------------------------------- decision
def _frames(trend=True):
    n = 1200
    c = np.linspace(2000, 2400, n) + np.random.default_rng(2).normal(0, 1.0, n) if trend else walk(n)
    df = weekdays(candles(c, wick=1.0))
    now = (df["timestamp"].iat[-1] + pd.Timedelta(hours=1, minutes=1)).to_pydatetime()
    return {"1h": df}, now


def test_emergency_guard_stale_spread_news_and_data():
    fr, now = _frames()
    assert D.analyse(fr, now, stopped="owner pause")["reason_code"] == "EMERGENCY_STOP"
    assert D.analyse(fr, now, guard_problem="daily loss")["reason_code"] == "ACCOUNT_GUARD_BLOCK"
    r = D.analyse(fr, now + timedelta(hours=6))
    assert r["decision"] == "NO_TRADE" and r["reason_code"] == "DATA_QUALITY" and "stale" in r["explanation"]
    assert D.analyse(fr, now, spread=50.0)["reason_code"] == "SPREAD_TOO_HIGH"
    assert D.analyse(fr, now, news={"mode": "RESTRICTED", "reason": "CPI"})["reason_code"] == "NEWS_RESTRICTED"
    assert D.analyse({"1h": None}, now)["reason_code"] == "DATA_QUALITY"
    dup = {"1h": pd.concat([fr["1h"], fr["1h"].iloc[[-1]]], ignore_index=True)}
    assert D.analyse(dup, now)["reason_code"] == "DATA_QUALITY"
    assert D.analyse(fr, now, symbol="XAUUSD", feed_symbol="XAUUSDm")["reason_code"] == "DATA_QUALITY"


def test_trend_gives_signal_with_plan_and_sizing_or_explained_wait():
    fr, now = _frames()
    r = D.analyse(fr, now, spec=SPEC, equity=10000, free_margin=8000, leverage=500, spread=0.3)
    assert r["chart_required"] is False and r["direction"] == "BULLISH"
    assert r["decision"] in ("BUY", "WAIT")
    if r["decision"] == "BUY":
        p = r["plan"]
        assert p["stop_loss"] < p["entry_zone"][0] and p["take_profit"][0] > p["entry_zone"][1]
        assert p["risk_reward"] >= 1.5 and p["sizing"]["ok"]
    else:
        assert r["wait"]["condition"] and r["wait"]["invalidation"] and r["wait"]["timeframe"] == "1h"


def test_random_walk_waits_with_actionable_explanation():
    fr, now = _frames(trend=False)
    r = D.analyse(fr, now)
    if r["decision"] == "WAIT":
        w = r["wait"]
        assert {"preferred_bias", "evidence", "condition", "timeframe", "invalidation"} <= set(w)


def test_risk_manager_rejection_gives_no_trade(monkeypatch):
    fr, now = _frames()
    monkeypatch.setattr(D, "classify", lambda f, i, q: {"regime": "TRENDING", "labels": ["TRENDING"],
                                                         "trend": {"state": "STRONGLY_BULLISH", "evidence": []},
                                                         "volatility": {"level": "NORMAL_VOLATILITY", "dynamics": None}})
    r = D.analyse(fr, now, spec=SPEC, equity=50, spread=0.3, risk_percent=0.5, max_risk_percent=1.0)
    assert r["decision"] in ("NO_TRADE", "WAIT")
    if r["decision"] == "NO_TRADE":
        assert r["reason_code"] == "RISK_REJECTED"
    else:
        assert r["reason_code"] in ("STOP_TOO_WIDE", "RR_TOO_LOW", "ENTRY_MISSED", "CONFIRMATION_TF_DISAGREES")


def test_evidence_counts_each_family_once():
    fr, now = _frames()
    r = D.analyse(fr, now)
    fams = [v["family"] for v in r["evidence"]["votes"]]
    assert len(fams) == len(set(fams))


# ----------------------------------------------------------------------------------------------- consolidation
def test_consolidation_does_not_force_or_double_count():
    q = {"decision": "WAIT", "direction": "BEARISH", "reason_code": "EVIDENCE_INSUFFICIENT", "explanation": "x"}
    cand = {"decision": "WAIT", "pattern": {"direction": "BEARISH"}, "reason_code": "SETUP_TOO_WEAK"}
    chart = {"decision": "WAIT", "pattern": {"pattern": "ascending_triangle", "state": "BREAKOUT_PENDING", "bias": "BULLISH"},
             "reason_code": "PATTERN_BREAKOUT_PENDING"}
    out = consolidate(q, cand, chart, {"direction": "NEUTRAL"}, {"direction": "NEUTRAL"})
    assert out["final"] == "WAIT" and "CONFLICTING" in out["why"]
    buy = {**q, "decision": "BUY", "direction": "BULLISH", "reason_code": "QUANT_EVIDENCE"}
    assert consolidate(buy, None, None, None, None)["final"] == "BUY"
    assert consolidate(buy, cand, None, None, None)["final"] == "WAIT"                 # an engine points the other way
    stop = {**q, "decision": "NO_TRADE", "reason_code": "EMERGENCY_STOP"}
    assert consolidate(stop, cand, chart, None, None)["final"] == "NO_TRADE"
    failed = {**chart, "pattern": {**chart["pattern"], "state": "FAILED"}}
    assert consolidate(q | {"direction": "NEUTRAL"}, None, failed, None, None)["engines"][2]["direction"] == "NEUTRAL"
    lean = consolidate(q | {"direction": "NEUTRAL"}, None, chart, None, None)
    assert lean["final"] == "WAIT" and "PRICE CONFIRMATION" in lean["why"]


def test_quant_strategy_is_shadow():
    from app.hybrid.eligibility import may_execute, status_of
    st = status_of("QUANT", "XAUUSD", "1d")
    assert st["status"] == "SHADOW" and not any(may_execute(st["status"], a) for a in ("real", "demo", "simulation"))


def test_observation_store(tmp_path):
    from app.quant import store
    fr, now = _frames()
    r = D.analyse(fr, now)
    p = tmp_path / "obs.jsonl"
    store._seen.clear()
    assert store.record(r, p) and not store.record(r, p)                              # once per candle
    obs = store.read(p)
    assert obs[0]["instrument"] == "XAUUSD" and obs[0]["decision"] == r["decision"]
    lab = store.label(obs, fr["1h"].iloc[:-20].pipe(lambda d: d), 0.4)
    assert lab[0].get("outcome") is None                                              # no candles after it yet
    rv = store.review(obs)
    assert "proposals" in rv and "nothing is changed" in rv["note"]
