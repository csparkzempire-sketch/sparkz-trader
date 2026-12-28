"""index_at must read the context's OWN candle close times. It used to cache them in a dict keyed by id(ctx); Python
reuses the id of a freed object, so a later study (a second backtest in the same server) could read another
context's closes and index rows that do not exist (IndexError in engine.analyze_at) or the wrong rows."""

import numpy as np
import pandas as pd

from app.assistant import study
from app.assistant.context import build
from app.market.providers.mock_provider import generate_candles


def test_index_at_ignores_a_stale_entry_left_under_the_same_id(monkeypatch):
    short = build(generate_candles("XAUUSD", "1h", 300, "normal", seed=1), "1h")
    long_ = build(generate_candles("XAUUSD", "1h", 3000, "normal", seed=2), "1h")
    t = long_.f["timestamp"].iloc[-1] + pd.Timedelta(hours=2)
    right = len(short) - 1                                       # every candle of `short` has closed by t
    # what a freed, longer context left behind under the id that `short` now has
    stale = long_.f["timestamp"].dt.tz_convert(None).to_numpy() + np.timedelta64(60, "m")
    monkeypatch.setattr(study, "_CLOSES", {id(short): stale}, raising=False)
    assert study.index_at(short, t) == right


def test_index_at_is_the_last_closed_candle():
    c = build(generate_candles("XAUUSD", "1h", 200, "normal", seed=3), "1h")
    t0 = c.f["timestamp"].iloc[50]
    assert study.index_at(c, t0) == 49                           # candle 50 opens at t0 and closes an hour later
    assert study.index_at(c, t0 + pd.Timedelta(hours=1)) == 50
    assert study.index_at(c, t0 - pd.Timedelta(days=365)) == -1
