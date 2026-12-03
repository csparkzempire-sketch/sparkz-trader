"""Price action map: zigzag labels, the two levels, the scenarios and their history-based likelihood."""

import math

import numpy as np
import pandas as pd

from app.assistant.pa_map import MIN_CASES, pa_map, zigzag


def candles(closes, wick=0.5):
    ts = pd.date_range("2026-01-01", periods=len(closes), freq="1h", tz="UTC")
    opens = [closes[0]] + list(closes[:-1])
    return pd.DataFrame({"timestamp": ts, "open": opens, "high": [max(o, c) + wick for o, c in zip(opens, closes)],
                         "low": [min(o, c) - wick for o, c in zip(opens, closes)], "close": closes})


def wave(n, drift):
    return [2000 + drift * i + 12 * math.sin(2 * math.pi * i / 16) for i in range(n)]


def test_uptrend_map():
    df = candles(wave(600, 0.4))
    m = pa_map(df, 3600, 2)
    assert m["trend"] == "UP" and m["summary"].startswith("Uptrend")
    labels = [p["label"] for p in m["zigzag"]]
    assert "HH" in labels and "HL" in labels and "LL" not in labels[-6:]
    a, b = m["scenarios"]
    assert (a["id"], a["direction"], b["direction"]) == ("A", "UP", "DOWN")
    assert m["levels"]["continue"] > m["price"] > m["levels"]["reverse"]
    assert a["target"] > a["level"] and b["target"] < b["level"]
    assert a["path"][0]["time"] == int(df["timestamp"].iloc[-1].timestamp()) and a["path"][-1]["time"] > a["path"][1]["time"]
    h = m["history"]
    assert h["cases"] >= MIN_CASES and a["pct"] is None and b["pct"] is None          # no per-scenario forecast
    assert h["base_rate_continue_pct"] > 50 and "Not a trade signal" in m["note"]


def test_zigzag_alternates_and_uses_only_confirmed_swings():
    df = candles(wave(300, 0.0))
    zz = zigzag(df)
    assert all(zz[i]["kind"] != zz[i + 1]["kind"] for i in range(len(zz) - 1))
    cut = zigzag(df.iloc[:250])
    assert [p["time"] for p in cut] == [p["time"] for p in zz if p["i"] < 250 - 3][: len(cut)]  # no look-ahead


def test_few_candles_or_cases():
    assert pa_map(candles(wave(40, 0.4)), 3600) is None
    m = pa_map(candles(wave(70, 0.4)), 3600)
    assert m["scenarios"] == [] or m["scenarios"][0]["pct"] is None or m["history"]["cases"] >= MIN_CASES
