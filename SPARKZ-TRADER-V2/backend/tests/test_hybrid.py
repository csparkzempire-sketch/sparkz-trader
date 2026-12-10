"""Hybrid strategy selector: selection, rejection, news, high volatility, invalid data, scalping eligibility,
grid / martingale restrictions and the risk manager's final say."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from app.database.repository import Repository
from app.hybrid import eligibility as elig
from app.hybrid.regime import data_problem
from app.hybrid.selector import HybridSelector, account_mode

NOW = pd.Timestamp("2026-12-10 00:05", tz="UTC")


def candles(n=400, drift=0.8, seed=1, freq="1D", end=NOW, last_vol=1.0):
    rng = np.random.default_rng(seed)
    close = 2000 + np.cumsum(drift + rng.normal(0, 2, n))
    ts = pd.date_range(end=end.floor(freq) - pd.Timedelta(freq), periods=n, freq=freq)
    op = np.r_[close[0], close[:-1]]
    w = rng.uniform(0.5, 2.0, n)
    w[-15:] *= last_vol                                   # a volatility burst on the latest candles
    return pd.DataFrame({"timestamp": ts, "open": op, "high": np.maximum(op, close) + w,
                         "low": np.minimum(op, close) - w, "close": close})


class News:
    def __init__(self, mode="NORMAL"):
        self.m = mode

    def mode(self, symbol):
        return {"mode": self.m, "reason": f"{self.m} test", "event": {"title": "CPI m/m"} if self.m != "NORMAL" else None}


def selector(news="NORMAL", guard=None):
    return HybridSelector(Repository("sqlite://").Session, news=News(news), guard=guard, clock=lambda: NOW.to_pydatetime())


# ---------------------------------------------------------------- eligibility from the stored evidence
def test_registry_reads_the_evidence_and_never_assumes_scalping_works():
    reg = {x["strategy"]: x for x in elig.registry("XAUUSDm", "1d")}
    tf = reg["TREND_FOLLOWING"]["evidence"]
    # the history statistics pass, but swap / multiple testing / independent checks are open: provisional, not live
    assert reg["TREND_FOLLOWING"]["status"] == "PROVISIONALLY_VALIDATED" and tf["trades"] == 487 and tf["avg_r"] > 0
    assert reg["TREND_FOLLOWING"]["live_eligible"] is False
    assert all(c["passed"] for c in tf["checks"].values()) and any("swap" in c for c in tf["caveats"])
    blockers = " ".join(reg["TREND_FOLLOWING"]["promotion"]["blockers"])
    assert "swap" in blockers and "independent" in blockers and "multiple_testing" in blockers   # gold t 2.31 < 2.96
    assert not any(x["live_eligible"] for x in reg.values())
    assert reg["SCALPING"]["status"] == "DEMO_ONLY" and reg["SCALPING"]["evidence"]["avg_r"] < 0
    assert reg["RANGE_STRATEGY"]["status"] == "SHADOW" and reg["POSITION_INCREASING"]["status"] == "RESEARCH_ONLY"
    assert elig.registry("EURUSD", "1d")[0]["status"] == "SHADOW"          # summary only: no out-of-sample check
    assert elig.registry("XAUUSD", "15m")[0]["status"] == "SHADOW"         # the daily robot is only tested on 1d
    assert elig.may_execute("DEMO_ONLY", "demo") and not elig.may_execute("DEMO_ONLY", "real")
    assert elig.may_execute("PROVISIONALLY_VALIDATED", "demo") and not elig.may_execute("PROVISIONALLY_VALIDATED", "real")
    assert not elig.may_execute("SHADOW", "demo") and not elig.may_execute("RESEARCH_ONLY", "demo")
    assert not elig.may_execute("RESEARCH_ONLY", "real")


def test_validation_criteria_fail_on_weak_or_short_records():
    t = pd.Series(pd.date_range("2010-01-01", periods=150, freq="20D"))
    good = elig.evaluate_trades(np.tile([1.2, -1.0, 1.1, -0.9, 0.9], 30).astype(float), t)
    assert good["passed"]
    late_loss = np.r_[np.full(90, 0.5), np.full(60, -0.3)]
    assert not elig.evaluate_trades(late_loss, t)["checks"]["out_of_sample"]["passed"]
    assert not elig.evaluate_trades(np.full(50, 0.4) + np.r_[0.1, -0.1] .repeat(25), t[:50])["checks"]["trades"]["passed"]


# ---------------------------------------------------------------- selection and rejection
def test_selects_the_validated_daily_robot_and_records_why():
    s = selector()
    d = s.decide("XAUUSD", "1d", candles(drift=1.0), spread=0.3, account="demo", side="BUY",
                 plan={"entry": 2300, "stop": 2250}, now=NOW, source="test")
    assert d["selected"] == "TREND_FOLLOWING" and d["regime"] in ("STRONG_BULLISH", "WEAK_BULLISH")
    assert any("provisionally validated" in r and "487 trades" in r for r in d["reasons"])
    assert any("not yet VALIDATED" in r for r in d["reasons"]) and any("advisory" in r for r in d["reasons"])
    rej = {r["strategy"]: r["why"] for r in d["rejected"]}
    assert "DEMO_ONLY" not in rej.get("SCALPING", "") or "not the strategy" in rej["SCALPING"]
    assert "RESEARCH_ONLY" in str(d["rejected"]) and d["invalidation"] and d["news"]["mode"] == "NORMAL"
    assert s.history(5)[0]["selected"] == "TREND_FOLLOWING"               # stored in strategy_decisions


def test_unvalidated_strategies_are_rejected_everywhere_they_are_not_allowed():
    s = selector()
    up = candles(drift=1.0)
    assert s.decide("EURUSD", "1d", up, account="demo", side="BUY", now=NOW)["selected"] == "NO_TRADE"
    r = s.decide("XAUUSD", "1d", candles(drift=0.0, seed=7), account="demo", proposed="RANGE_STRATEGY", now=NOW)
    assert r["selected"] == "NO_TRADE" and "SHADOW" in r["reasons"][0]
    real = s.decide("XAUUSD", "5m", candles(freq="5min", end=NOW, drift=0.6), account="real", proposed="SCALPING",
                    side="BUY", now=NOW)
    assert real["selected"] == "NO_TRADE" and "DEMO_ONLY on a real account" in real["reasons"][0]
    why = s.gate("XAUUSD", "1d", up, account="real", side="BUY", now=NOW)                # provisional: never on real
    assert why and "PROVISIONALLY_VALIDATED on a real account" in why
    assert s.gate("XAUUSD", "1d", up, account="demo", side="BUY", now=NOW) is None


def test_news_restriction_gives_news_risk_and_no_trade():
    s = selector(news="RESTRICTED")
    d = s.decide("XAUUSD", "1d", candles(drift=1.0), account="demo", side="BUY", now=NOW)
    assert d["regime"] == "NEWS_RISK" and d["selected"] == "NO_TRADE" and "NEWS_RISK" in d["reasons"][0]
    assert d["news"]["event"] == "CPI m/m"


def test_high_volatility_blocks_short_term_strategies_but_not_the_validated_robot():
    s = selector()
    hot = candles(n=400, drift=1.0, last_vol=12.0)
    d = s.decide("XAUUSD", "1d", hot, account="demo", side="BUY", now=NOW)
    assert d["regime"] == "HIGH_VOLATILITY" and d["selected"] == "TREND_FOLLOWING"    # tested: never a veto here
    five = candles(n=400, drift=1.0, last_vol=12.0, freq="5min")
    sc = s.decide("XAUUSD", "5m", five, account="demo", proposed="SCALPING", side="BUY", now=NOW)
    assert sc["selected"] == "NO_TRADE" and "HIGH_VOLATILITY" in sc["reasons"][0]


@pytest.mark.parametrize("bad, why", [
    (lambda df: df.head(100), "only 100"),
    (lambda df: df.assign(close=df["close"].where(df.index != len(df) - 3, np.nan)), "missing or non-positive"),
    (lambda df: df.iloc[::-1].reset_index(drop=True), "out of order"),
    (lambda df: df.iloc[:-30], "stale"),
])
def test_invalid_market_data_means_no_trade(bad, why):
    df = bad(candles())
    assert why in data_problem(df, "1d", NOW)
    d = selector().decide("XAUUSD", "1d", df, account="demo", side="BUY", now=NOW)
    assert d["selected"] == "NO_TRADE" and d["regime"] == "UNCERTAIN" and "invalid market data" in d["reasons"][0]
    assert selector().decide("XAUUSD", "1d", None, account="demo", now=NOW)["selected"] == "NO_TRADE"


def test_scalping_only_on_demo_with_the_trend():
    s = selector()
    up5 = candles(n=400, drift=0.8, freq="5min")
    ok = s.decide("XAUUSD", "5m", up5, account="demo", proposed="SCALPING", side="BUY", now=NOW)
    assert ok["selected"] == "SCALPING" and "DEMO_ONLY" in ok["reasons"][0]
    against = s.decide("XAUUSD", "5m", up5, account="demo", proposed="SCALPING", side="SELL", now=NOW)
    assert against["selected"] == "NO_TRADE" and "against" in against["reasons"][0]


def test_spread_and_account_guard_reject():
    s = selector()
    up = candles(drift=1.0)
    wide = s.decide("XAUUSD", "1d", up, spread=8.0, account="demo", side="BUY", plan={"entry": 2300, "stop": 2250}, now=NOW)
    assert wide["selected"] == "NO_TRADE" and "spread is 16%" in wide["reasons"][0]
    g = SimpleNamespace(account=SimpleNamespace(problem=lambda: "account guard: daily loss limit"))
    d = selector(guard=g).decide("XAUUSD", "1d", up, account="demo", side="BUY", now=NOW)
    assert d["selected"] == "NO_TRADE" and "daily loss" in d["reasons"][0]


def test_off_mode_records_but_does_not_gate_demo_and_never_opens_real_money():
    s = selector()
    s.mode = "off"
    assert s.gate("EURUSD", "1d", candles(), account="demo", side="BUY", now=NOW) is None
    assert s.history(1)[0]["selected"] == "NO_TRADE"
    # off can never let a strategy that is not VALIDATED trade a real account
    up = candles(drift=1.0)
    assert "not live-eligible" in s.gate("XAUUSD", "1d", up, account="real", side="BUY", now=NOW)
    assert "not live-eligible" in s.gate("EURUSD", "1d", up, account="real", side="BUY", now=NOW)
    assert "not live-eligible" in s.gate("XAUUSD", "5m", candles(freq="5min", drift=0.6), account="real",
                                         proposed="SCALPING", side="BUY", now=NOW)


# ---------------------------------------------------------------- research modules, grids, martingale
def test_grids_multipliers_and_position_adding_are_refused_for_mt5():
    from app.config import load_settings
    for preset in ("fixed_grid", "atr_grid", "video_style", "signal_grid"):
        for mode in ("MT5_DEMO", "MT5_LIVE"):
            with pytest.raises(Exception, match="refuses grids"):
                load_settings(preset, overrides={"execution": {"mode": mode}, "market": {"provider": "BRIDGE"}})
    # the video-style flag alone is refused too, even with its grid and lot growth switched off
    with pytest.raises(Exception, match="VIDEO_STYLE_MODE"):
        load_settings("video_style", overrides={"execution": {"mode": "MT5_DEMO"}, "market": {"provider": "BRIDGE"},
                                                "grid": {"mode": "NONE"}, "sizing": {"mode": "FIXED"},
                                                "risk": {"max_positions": 1}})
    with pytest.raises(Exception, match="MULTIPLIER|refuses"):
        load_settings("multiplier_high_risk", overrides={"execution": {"mode": "MT5_DEMO"}, "market": {"provider": "BRIDGE"}})
    assert load_settings("video_style").grid.mode.value != "NONE"          # still runs as a backtest / simulation


def test_scalper_never_raises_lots_after_a_loss():
    from app.execution.mt5_executor import OrderBook
    from app.scalper.robot import ScalpConfig, ScalpRobot
    r = ScalpRobot(ScalpConfig(mode="ladder"), book=OrderBook(), path=None, store=SimpleNamespace())
    r.lot = 0.04
    r.cycle = {"id": 1, "t0": 0, "mode": "ladder", "side": "BUY"}
    r._finish(-3.0, "stop loss")
    assert r.lot == r.cfg.lot_start                                        # back to the smallest lot
    r.lot, r.cycle = 0.02, {"id": 2, "t0": 0, "mode": "press", "side": "SELL"}
    r._finish(-1.0, "stop loss")
    assert r.lot == r.cfg.lot_start


def test_the_risk_manager_still_decides_after_the_selector():
    from app.config import load_settings
    from app.execution.order_intent import IntentType, OrderIntent
    from app.market.instruments import get_instrument
    from app.risk.drawdown import DrawdownTracker
    from app.risk.risk_manager import RiskContext, RiskManager
    s = selector()
    assert s.gate("XAUUSD", "1d", candles(drift=1.0), account="demo", side="BUY", now=NOW) is None
    st = load_settings("assistant_daily")
    st.risk.risk_percent, st.risk.max_risk_percent = 0.5, 0.5
    rm = RiskManager(st, get_instrument("XAUUSD"), DrawdownTracker(1_000))
    it = OrderIntent(type=IntentType.OPEN_BASKET, symbol="XAUUSD", direction="BUY", lots=0.01, reason="t",
                     created_at=NOW.to_pydatetime(), meta={"exits": {"stop": 1800.0}})
    ctx = RiskContext(equity=1_000, price=2000.0, basket_positions=0, basket_lots=0, basket_floating_pnl=0, bar=0,
                      cooldown_until_bar=0, stopped=None, data_ok=True)
    d = rm.trade_rules(it, ctx)
    assert not d.allowed and d.code == "RISK_TOO_HIGH"                     # selected by the selector, refused by risk


def test_account_mode_from_the_bridge_report():
    from app.execution.mt5_executor import OrderBook
    b = OrderBook()
    assert account_mode(b) == "simulation"
    b.set_account({"demo": True})
    assert account_mode(b) == "demo"
    b.set_account({"demo": False})
    assert account_mode(b) == "real"
