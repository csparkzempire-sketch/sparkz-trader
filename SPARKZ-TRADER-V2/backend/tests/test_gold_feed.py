"""The gold price feed for the news engine: the read-only MT5 check (bridge/check_mt5_feed.py), freshness rules in
app/news/intel/market.Feed, and the engine's WAIT whenever the live feed is missing or stale."""

import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from app.market.providers.base import Tick
from app.market.providers.bridge_provider import BridgeStore
from app.news.intel import market as mk
from app.news.intel.engine import Settings, decide
from tests.test_news_intel import HOT, REL, react

BRIDGE = Path(__file__).resolve().parents[2] / "bridge"
SPEC = importlib.util.spec_from_file_location("check_mt5_feed", BRIDGE / "check_mt5_feed.py")
cf = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(cf)
NOW = REL + timedelta(minutes=9)
OFFSET = 2                                                   # broker clock UTC+2 in winter


# ---------------------------------------------------------------- the read-only MT5 check
class FakeMT5:
    ACCOUNT_TRADE_MODE_DEMO, TIMEFRAME_M1 = 0, 1

    def __init__(self, names=("XAUUSDm", "XAUEURm"), connected=True, tick_age=2.0, rates=True):
        self.names, self.connected, self.tick_age, self.rates, self.trading = set(names), connected, tick_age, rates, []
        for f in ("order_send", "order_check", "positions_get", "orders_get", "history_deals_get", "login"):
            setattr(self, f, lambda *a, _f=f, **k: self.trading.append(_f))

    def initialize(self, **k): return True
    def shutdown(self): pass
    def last_error(self): return (1, "ok")
    def terminal_info(self): return SimpleNamespace(connected=self.connected)
    def account_info(self): return SimpleNamespace(trade_mode=0, server="Exness-MT5Trial10", login=123, password="x")
    def symbols_get(self, group="*"): return [SimpleNamespace(name=n) for n in self.names if "XAU" in n]
    def symbol_select(self, s, on): return s in self.names
    def symbol_info(self, s): return SimpleNamespace(digits=3, point=0.001, spread=200) if s in self.names else None

    def symbol_info_tick(self, s):
        broker = NOW.timestamp() - self.tick_age + OFFSET * 3600
        return SimpleNamespace(bid=4010.0, ask=4010.2, time_msc=int(broker * 1000))

    def copy_rates_from_pos(self, s, tf, start, n):
        if not self.rates:
            return None
        last = (NOW - timedelta(minutes=2)).replace(second=0).timestamp() + OFFSET * 3600
        return np.array([(last - 60 * i,) for i in range(n)][::-1], dtype=[("time", "f8")])


def server_status(broker="XAUUSDm", age=1.5, bars=300):
    return lambda url: {"symbol": "XAUUSD", "broker_symbol": broker, "last_tick": "x", "tick_age_seconds": age,
                        "bars_1m": bars, "last_bar": "2026-12-10T13:37:00+00:00", "account": {"balance": 1}}


def run(mt5=None, symbol="XAUUSDm", get=None, env=None):
    lines = []
    code = cf.main(["--symbol", symbol, "--server", "http://s"], environ={**(env or {})}, mt5_module=mt5 or FakeMT5(),
                   out=lines.append, get=get or server_status())
    return code, lines


def test_feed_check_passes_on_a_live_terminal_and_never_trades(monkeypatch):
    monkeypatch.setattr(cf.time, "time", lambda: NOW.timestamp())
    mt5 = FakeMT5()
    code, lines = run(mt5)
    text = "\n".join(lines)
    assert code == 0 and "RESULT: the news engine receives live gold data" in text and not mt5.trading
    assert "broker clock = UTC+2 h" in text and "bid 4010.0  ask 4010.2" in text and "XAUUSDm, XAUEURm" not in text
    assert "XAUEURm, XAUUSDm" in text                         # the real names are listed


def test_wrong_symbol_is_reported_never_substituted(monkeypatch):
    monkeypatch.setattr(cf.time, "time", lambda: NOW.timestamp())
    code, lines = run(symbol="XAUUSD")
    text = "\n".join(lines)
    assert code == 1 and "XAUUSD is NOT in this terminal; real names: XAUEURm, XAUUSDm" in text
    assert "bid" not in text                                  # nothing read from another symbol


@pytest.mark.parametrize("mt5, get, want", [
    (FakeMT5(connected=False), None, "terminal not connected"),
    (FakeMT5(rates=False), None, "no 1-minute candles"),
    (FakeMT5(), server_status(broker="EURUSDm"), "the bridge pushes EURUSDm"),
    (FakeMT5(), server_status(age=95), "last quote received 95 s ago"),
    (FakeMT5(), server_status(bars=0), "0 candles"),
])
def test_feed_check_failures(monkeypatch, mt5, get, want):
    monkeypatch.setattr(cf.time, "time", lambda: NOW.timestamp())
    code, lines = run(mt5, get=get)
    assert code == 1 and want in "\n".join(lines)


def test_feed_check_reports_a_server_that_is_down_and_a_wrong_offset(monkeypatch):
    monkeypatch.setattr(cf.time, "time", lambda: NOW.timestamp())

    def down(url):
        raise OSError("connection refused")
    code, lines = run(get=down, env={"BRIDGE_UTC_OFFSET": "3"})
    text = "\n".join(lines)
    assert code == 1 and "start START_SPARKZ.bat" in text and ".env says +3, the broker clock says +2" in text


def test_feed_check_is_read_only_by_construction():
    ro = cf.ReadOnlyMT5(FakeMT5())
    for f in ("order_send", "order_check", "positions_get", "history_deals_get", "login"):
        with pytest.raises(PermissionError):
            getattr(ro, f)
    import ast
    tree = ast.parse((BRIDGE / "check_mt5_feed.py").read_text())
    names = {a.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
    assert "Trader" not in names and not any(n.module == "mt5_trader" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom))


# ---------------------------------------------------------------- the server-side feed (the real BridgeStore)
def store_with(tick_age=2.0, received_ago=1.0, bars=120, last_bar_ago_min=2, symbol="XAUUSD", broker="XAUUSDm"):
    now = NOW.timestamp()
    st = BridgeStore(clock=lambda: now - received_ago)
    t = Tick(symbol, NOW - timedelta(seconds=tick_age), 4010.0, 4010.3) if tick_age is not None else None
    end = NOW.replace(second=0) - timedelta(minutes=last_bar_ago_min)
    rows = [{"time": (end - timedelta(minutes=bars - 1 - i)).isoformat(), "open": 4010, "high": 4011, "low": 4009,
             "close": 4010, "volume": 1} for i in range(bars)]
    st.push(symbol, broker, t, rows)
    st.clock = lambda: now
    return st


def feed(store):
    return mk.Feed(store=store, watch=SimpleNamespace(has=lambda s: False), clock=lambda: NOW.timestamp(), env={})


def test_live_feed_is_connected_and_fresh():
    s = feed(store_with()).status("XAUUSD")
    assert s["connection"] == "CONNECTED" and s["fresh"] and s["broker_symbol"] == "XAUUSDm"
    assert s["bid"] == 4010.0 and s["ask"] == 4010.3 and s["tick_time_age_s"] == 2.0 and s["m1_candles"] == 120
    assert s["last_m1_candle"] and s["m1_age_s"] < 180


@pytest.mark.parametrize("kw, want", [
    ({"tick_age": None}, "no quote"),                                       # missing tick
    ({"received_ago": 60}, "bridge stopped"),                               # bridge silent
    ({"tick_age": 400}, "MT5 lost the broker"),                             # frozen quote, bridge still pushing
    ({"tick_age": -3 * 3600}, "in the future"),                             # wrong --utc-offset
    ({"bars": 0}, "1-minute candle None"),                                  # no M1 candles
    ({"last_bar_ago_min": 15}, "1-minute candle"),                          # old M1 candles
])
def test_stale_and_missing_feeds_are_not_fresh(kw, want):
    s = feed(store_with(**kw)).status("XAUUSD")
    assert not s["fresh"] and want in s["why"]


def test_invalid_symbol_and_disconnected_terminal():
    s = feed(store_with(symbol="GOLD", broker="XAUUSD.r")).status("XAUUSD")
    assert s["connection"] == "DISCONNECTED" or "problem" in s
    assert "no other instrument is substituted" in s["problem"]
    empty = feed(BridgeStore()).status("XAUUSD")
    assert empty.get("problem") and not empty.get("live_ticks")


# ---------------------------------------------------------------- the engine always WAITs without a fresh feed
def quote_of(store):
    return feed(store).quote("XAUUSD")


def decision(q, r=None):
    return decide(ph="MARKET_CONFIRMATION", analysis=HOT, react=r or react(), quote=q, dxy=None, yields_available=False,
                  now=NOW, release=REL, s=Settings())


def test_engine_waits_on_every_feed_problem_and_resumes_when_reconnected():
    good = quote_of(store_with())
    assert decision(good)["decision"] == "SELL"
    for q in (quote_of(store_with(tick_age=None)), quote_of(store_with(received_ago=60)),
              quote_of(store_with(tick_age=400)), quote_of(store_with(tick_age=-3 * 3600)),
              quote_of(BridgeStore()), quote_of(store_with(symbol="GOLD", broker="XAUUSD.r"))):
        x = decision(q)
        assert x["decision"] == "WAIT" and "live market confirmation unavailable" in x["reasons"][-1], q
    x = decision(good, {**react(), "last_bar_age_s": None})                 # missing M1 candles
    assert x["decision"] == "WAIT"
    assert decision(quote_of(store_with()))["decision"] == "SELL"            # reconnected: fresh again


def test_engine_reads_the_same_data_as_the_bridge_store():
    st = store_with()
    q = quote_of(st)
    assert (q["bid"], q["ask"]) == (st.tick.bid, st.tick.ask) and q["source"] == "MT5 bridge (XAUUSDm)"
    df = feed(st).candles("XAUUSD", "1m")
    assert len(df) == 120 and pd.Timestamp(df["timestamp"].iloc[-1]) == max(st.bars)
    assert json.dumps(feed(st).status("XAUUSD"), default=str)                # serialisable for the API
