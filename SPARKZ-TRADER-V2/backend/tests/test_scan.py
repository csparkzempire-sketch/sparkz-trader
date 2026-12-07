"""Chart scan: market state without look-ahead, history-measured track record, a plan with a stop on the right
side, and drawings that come from the candles."""

import numpy as np
import pandas as pd
import pytest

from app.assistant.chart import analyse_chart
from app.assistant.context import build, resample
from app.assistant.scan import scan, states
from app.market.providers.mock_provider import generate_candles


def _frames(seed=3, days=200):
    m5 = generate_candles("XAUUSD", "5m", 12 * 24 * days, "normal", seed=seed)
    return {tf: (m5 if tf == "5m" else resample(m5, tf)).iloc[:-1].reset_index(drop=True) for tf in ("5m", "1h", "4h", "1d")}


def _trend(n=900, drift=0.6, seed=1):
    rng = np.random.default_rng(seed)
    close = 2000 + np.cumsum(drift + rng.normal(0, 2, n))
    ts = pd.date_range("2024-01-01", periods=n, freq="1h", tz="UTC")
    op = np.r_[close[0], close[:-1]]
    hi, lo = np.maximum(op, close) + rng.uniform(0.2, 1.5, n), np.minimum(op, close) - rng.uniform(0.2, 1.5, n)
    return pd.DataFrame({"timestamp": ts, "open": op, "high": hi, "low": lo, "close": close})


def test_states_use_no_future_candles():
    df = _trend()
    full = states(build(df, "1h"))
    cut = states(build(df.iloc[:600], "1h"))
    assert (full[:600] == cut).all()


def test_scan_reads_a_rising_market_as_bullish_with_a_stop_below_price():
    df = _trend(drift=0.8)
    frames = {"1h": df}
    base = analyse_chart(frames, "1h", 0.3, 300, None, 2)
    out = scan(frames, "1h", 0.3, 2, base)
    assert out["state"] == "BULLISH"
    p = out["plan"]
    if p["action"] != "WAIT":
        assert p["action"] == "BUY" and p["stop"] < p["entry"] < p["target"]
        assert p["how"] and "stop" in p["how"][1]
    tr = out["track_record"]
    assert tr["samples"] > 30 and 0 <= tr["hit_rate_pct"] <= 100 and 0 <= tr["base_rate_pct"] <= 100
    assert out["draw"]["path"]["to_time"] > out["draw"]["path"]["from_time"]
    assert any("untested" in n for n in out["notes"])


def test_scan_falling_market_is_bearish_and_ranging_market_waits():
    out = scan({"1h": _trend(drift=-0.8, seed=4)}, "1h", 0.3, 2, analyse_chart({"1h": _trend(drift=-0.8, seed=4)}, "1h", 0.3))
    assert out["state"] == "BEARISH"
    if out["plan"]["action"] != "WAIT":
        assert out["plan"]["stop"] > out["plan"]["entry"] > out["plan"]["target"]
    flat = _trend(drift=0.0, seed=9)
    o2 = scan({"1h": flat}, "1h", 0.3, 2, analyse_chart({"1h": flat}, "1h", 0.3))
    if o2["state"] == "CONSOLIDATING":
        assert o2["plan"]["action"] == "WAIT" and o2["plan"]["breakout_above"] > o2["plan"]["breakout_below"]
        assert "range" in o2["draw"]


def test_scan_reads_higher_timeframes_and_needs_history():
    frames = _frames()
    out = scan(frames, "1h", 0.3, 2, analyse_chart(frames, "1h", 0.3))
    assert out["state"] in ("BULLISH", "BEARISH", "CONSOLIDATING")
    assert [h["timeframe"] for h in out["higher_timeframes"]] == ["4h"]            # 1d has too few candles here
    assert out["plan"]["verdict"]
    short = {"1h": frames["1h"].tail(100)}
    assert "error" in scan(short, "1h", 0.3, 2, {})


def test_setups_say_confirmed_waiting_or_none_with_a_valid_plan():
    df = _trend(drift=0.8)
    out = scan({"1h": df}, "1h", 0.3, 2, analyse_chart({"1h": df}, "1h", 0.3))
    rows = {r["strategy"]: r for r in out["setups"]}
    assert {"supply_demand", "market_structure", "support_resistance", "trend_following"} <= set(rows)
    for r in rows.values():
        assert r["status"] in ("CONFIRMED", "WAITING", "NONE")
        if r["status"] == "CONFIRMED":
            d = 1 if r["action"] == "BUY" else -1
            assert (r["entry"] - r["stop"]) * d > 0 and (r["target"] - r["entry"]) * d > 0 and r["candles_ago"] <= 2
        if r["status"] == "WAITING":
            assert r["wait_for"] and r["action"] in ("BUY", "SELL")
    dec = out["decision"]
    assert dec["status"] in ("CONFIRMED", "CAUTION", "WAIT", "NO_TRADE") and dec["say"]
    if dec["status"] == "CONFIRMED":                       # a confirmed answer goes with the market's direction
        assert dec["action"] == {"BULLISH": "BUY", "BEARISH": "SELL"}.get(out["state"], dec["action"])


def test_supply_demand_needs_a_closing_candle_in_the_zone_direction():
    from app.assistant.setups import _confirmed_sig
    from app.assistant.detectors import supply_demand
    df = _trend(drift=0.3, seed=5)
    ctx = build(df, "1h")
    for k in range(250, len(df)):
        raw = supply_demand(ctx, k, 0.3)
        conf = _confirmed_sig(ctx, "supply_demand", k, 0.3)
        if raw is None:
            assert conf is None
        elif conf is not None:
            assert (ctx.f["close"].iat[k] - ctx.f["open"].iat[k]) * conf.direction > 0
