"""News intelligence engine: indicator meaning, CPI scenarios, phases, market confirmation and the BUY / SELL / WAIT /
NO_TRADE decision, data sources (BLS, owner entry, calendar), discrepancies, stale feeds, spreads, safety."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from app.news.intel import bls as bls_mod
from app.news.intel import cpi
from app.news.intel.engine import Engine, Settings, decide, phase
from app.news.intel.indicators import CATALOG, indicator_for, rate_surprise, surprise, tilt

REL = datetime(2026, 12, 10, 13, 30, tzinfo=timezone.utc)          # 08:30 New York = 14:30 Lagos
S = Settings()


def figs(cm=None, cy=None, km=None, ky=None, f=(-0.1, 3.7, 0.2, 2.9)):
    return {"cpi_mm": {"actual": cm, "forecast": f[0]}, "cpi_yy": {"actual": cy, "forecast": f[1]},
            "core_cpi_mm": {"actual": km, "forecast": f[2]}, "core_cpi_yy": {"actual": ky, "forecast": f[3]}}


# ---------------------------------------------------------------- what an indicator means
def test_higher_is_not_always_positive():
    assert surprise(CATALOG["unemployment"], "4.6%", "4.4%")["policy"] == "dovish"     # more jobless = dovish
    assert surprise(CATALOG["claims"], "250K", "230K")["policy"] == "dovish"
    assert surprise(CATALOG["core_cpi_mm"], "0.4%", "0.2%")["policy"] == "hawkish"
    assert surprise(CATALOG["nfp"], "100K", "180K")["policy"] == "dovish"
    assert surprise(CATALOG["cpi_mm"], "0.2%", "0.2%")["status"] == "IN LINE"
    assert surprise(CATALOG["cpi_mm"], None, "0.2%")["status"] == "DATA UNAVAILABLE"
    assert tilt("USD", "hawkish")["XAUUSD"] == "DOWN" and tilt("USD", "hawkish")["USDJPY"] == "UP"
    assert tilt("USD", "dovish")["EURUSD"] == "UP"
    assert indicator_for("Core CPI m/m", "USD").key == "core_cpi_mm" and indicator_for("CPI m/m", "EUR") is None


def test_rate_decisions_are_read_against_expectations():
    r = rate_surprise(CATALOG["fomc"], "4.25%", "4.25%", "4.50%")
    assert r["status"] == "AS EXPECTED" and r["move"] == "CUT" and r["policy"] == "neutral"
    assert rate_surprise(CATALOG["ecb"], "2.25%", "2.00%", "2.00%")["policy"] == "hawkish"   # surprise hike
    assert rate_surprise(CATALOG["boe"], None, "4%", "4%")["status"] == "DATA UNAVAILABLE"


# ---------------------------------------------------------------- CPI as a whole
@pytest.mark.parametrize("vals, scenario, gold", [
    ((0.1, 3.9, 0.4, 3.1), "HOT", "DOWN"),          # A: headline and core above
    ((-0.3, 3.5, 0.1, 2.7), "COOL", "UP"),          # B: both below
    ((-0.3, 3.5, 0.4, 3.1), "MIXED", None),         # C: headline below, core above
    ((-0.1, 3.7, 0.2, 2.9), "IN_LINE", None),       # D: all in line
    ((0.1, 3.9, 0.2, 2.9), "MIXED", None),          # only the headline moved
    ((-0.1, 3.7, 0.3, 2.9), "HOT", "DOWN"),         # core hot, headline in line
])
def test_cpi_scenarios(vals, scenario, gold):
    a = cpi.analyse(figs(*vals))
    assert a["scenario"] == scenario and a["gold"] == gold
    if scenario == "HOT":
        assert a["usd"] == "UP" and a["eurusd"] == "DOWN"


def test_cpi_missing_core_is_incomplete_and_components_are_explained():
    assert cpi.analyse(figs(0.1, 3.9, None, None))["scenario"] == "INCOMPLETE"
    a = cpi.analyse(figs(0.1, 3.9, 0.4, 3.1), {"shelter_mm": 0.4, "energy_mm": -1.2, "services_less_energy_mm": 0.5},
                    {"was": 0.4, "now": 0.3, "changed": True})
    text = " ".join(a["details"])
    assert "shelter +0.4%" in text and "energy -1.2%" in text and "revised from 0.4 to 0.3" in text
    assert a["strength"] == "STRONG"                    # core 0.2 above


# ---------------------------------------------------------------- phases
def test_phases_move_through_the_event():
    at = lambda m: REL + timedelta(minutes=m)                     # noqa: E731
    assert phase(REL, at(-30), False, S) == "PRE_EVENT"
    assert phase(REL, at(-3), False, S) == "RELEASE_PENDING"
    assert phase(REL, at(2), False, S) == "RELEASE_PENDING"       # past the time, no figures yet
    assert phase(REL, at(0.5), True, S) == "ACTUAL_DATA_RECEIVED"
    assert phase(REL, at(3), True, S) == "INITIAL_REACTION"
    assert phase(REL, at(8), True, S) == "MARKET_CONFIRMATION"
    assert phase(REL, at(30), True, S) == "FINAL_ANALYSIS"
    assert phase(REL, at(61), True, S) == "EVENT_EXPIRED"


# ---------------------------------------------------------------- the decision (pure)
HOT = {**cpi.analyse(figs(0.1, 3.9, 0.4, 3.1)), "official": True}
COOL = {**cpi.analyse(figs(-0.3, 3.5, 0.1, 2.7)), "official": True}
MIXED = {**cpi.analyse(figs(-0.3, 3.5, 0.4, 3.1)), "official": True}
Q = {"bid": 4000.0, "ask": 4000.3, "mid": 4000.15, "spread": 0.3, "age_s": 1.0, "source": "MT5"}


def react(direction="DOWN", move_atr=-1.2, broke="DOWN", retr=0.2, closes=("DOWN", "DOWN", "UP"), ratio=1.2, vol=1.5):
    return {"available": True, "reference_price": 4010.0, "last_price": 4010.0 + move_atr * 4, "atr_m5": 4.0,
            "move": move_atr * 4, "move_atr": move_atr, "direction": direction, "broke_range": broke,
            "retracement": retr, "last_closes": list(closes), "pre_range_high": 4014.0, "pre_range_low": 4006.0,
            "post_high": 4012.0, "post_low": 4001.0, "spread": 0.3, "spread_ratio": ratio, "volatility": vol,
            "last_bar_age_s": 20.0}


def d(analysis=HOT, r=None, minutes=8, ph=None, q=Q, dxy=None, **kw):
    now = REL + timedelta(minutes=minutes)
    ph = ph or phase(REL, now, True, S)
    return decide(ph=ph, analysis=analysis, react=r or react(), quote=q, dxy=dxy, yields_available=False, now=now,
                  release=REL, s=S, **kw)


def test_hot_cpi_confirmed_by_the_market_gives_sell_gold():
    x = d(dxy={"status": "AVAILABLE", "direction": "UP"})
    assert x["decision"] == "SELL" and x["confidence"] == "MODERATE"           # yields unavailable: not HIGH
    assert any("DXY" in r for r in x["reasons"]) and any("yield" in a for a in x["against"])
    assert x["invalidation"] and x["plan"]["stop"] > x["technical"]["last_price"] and x["expires_at"]


def test_cool_cpi_confirmed_gives_buy_gold():
    up = react("UP", 1.1, "UP", 0.1, ("UP", "UP", "UP"))
    assert d(COOL, up)["decision"] == "BUY"


def test_mixed_and_in_line_never_force_a_trade():
    x = d(MIXED, react())
    assert x["decision"] == "WAIT" and any("without a clear news reason" in a for a in x["against"])
    inl = {**cpi.analyse(figs(-0.1, 3.7, 0.2, 2.9)), "official": True}
    assert d(inl)["decision"] == "WAIT"


def test_first_spike_is_not_confirmation():
    assert d(minutes=2)["decision"] == "WAIT" and "first spike" in d(minutes=2)["reasons"][-1]


def test_contradictory_price_action_gives_wait():
    up = react("UP", 1.4, "UP", 0.1, ("UP", "UP", "UP"))
    x = d(HOT, up)
    assert x["decision"] == "WAIT" and any("contradicts" in a for a in x["against"])


def test_small_reaction_fade_and_weak_candles_give_wait():
    assert d(r=react(move_atr=-0.2))["decision"] == "WAIT"
    assert d(r=react(broke=None))["decision"] == "WAIT"
    assert d(r=react(retr=0.8))["decision"] == "WAIT"
    assert d(r=react(closes=("DOWN", "UP", "UP")))["decision"] == "WAIT"


def test_abnormal_spread_and_volatility_spike():
    assert "spread" in d(r=react(ratio=4.0))["reasons"][-1]
    x = d(r=react(vol=5.0, retr=0.9))
    assert x["decision"] == "WAIT" and "whipsaw" in x["reasons"][-1]


def test_dollar_contradiction_lowers_confidence_to_wait():
    x = d(COOL, react("UP", 0.8, "UP", 0.1, ("UP", "UP", "DOWN")), dxy={"status": "AVAILABLE", "direction": "UP"})
    assert x["decision"] == "WAIT"                       # MODERATE -> LOW with the dollar against


def test_no_trade_cases():
    assert d(ph="EVENT_EXPIRED", minutes=70)["decision"] == "NO_TRADE"
    assert d(stopped="EMERGENCY by phone")["decision"] == "NO_TRADE"
    assert d(guard_problem="daily loss limit reached")["decision"] == "NO_TRADE"



def test_stale_or_missing_gold_data_gives_wait_never_buy_or_sell():
    for x in (d(q={**Q, "age_s": 90}), d(q={**Q, "age_s": None}),
              d(q={"unavailable": "no MT5 price"}, r={"available": False, "why": "no candles"}),
              d(r={**react(), "last_bar_age_s": 600}), d(r={**react(), "last_bar_age_s": None})):
        assert x["decision"] == "WAIT" and "live market confirmation unavailable" in x["reasons"][-1]
    x = d(ph="RELEASE_PENDING", minutes=35)                     # no actual figures 35 minutes after the release
    assert x["decision"] == "WAIT" and "DATA UNAVAILABLE" in x["reasons"][0]


def test_missing_actuals_and_pre_event_wait():
    assert d(ph="PRE_EVENT", minutes=-20)["decision"] == "WAIT"
    assert d(ph="RELEASE_PENDING", minutes=1)["decision"] == "WAIT"
    inc = {**cpi.analyse(figs(0.1, None, None, None)), "official": False}
    assert d(inc)["decision"] == "WAIT"


def test_conflicting_unofficial_sources_wait_and_reference_estimates_cap_confidence():
    x = d({**HOT, "official": False}, discrepancy="core_cpi_mm: FRED 0.3 vs calendar 0.4")
    assert x["decision"] == "WAIT" and "disagree" in x["reasons"][0]
    strong = d(dxy={"status": "AVAILABLE", "direction": "UP"}, consensus_verified=False)
    assert strong["confidence"] == "MODERATE"


# ---------------------------------------------------------------- BLS official figures
def bls_payload(nov=True):
    def s(sid, vals):
        return {"seriesID": sid, "data": [{"year": k[:4], "period": "M" + k[5:], "value": str(v)} for k, v in vals.items()]}
    months = ["2025-11", "2026-09", "2026-10"] + (["2026-11"] if nov else [])
    base = {"2025-11": 320.0, "2026-09": 330.0, "2026-10": 331.32, "2026-11": 331.0}
    core = {"2025-11": 330.0, "2026-09": 338.0, "2026-10": 339.0, "2026-11": 339.68}
    series = [s(bls_mod.SA["cpi"], {m: base[m] for m in months}), s(bls_mod.NSA["cpi"], {m: base[m] for m in months}),
              s(bls_mod.SA["core"], {m: core[m] for m in months}), s(bls_mod.NSA["core"], {m: core[m] for m in months}),
              s(bls_mod.SA["shelter"], {m: 100 + i for i, m in enumerate(months)})]
    return {"status": "REQUEST_SUCCEEDED", "Results": {"series": series}}


def test_bls_figures_only_for_the_reference_month():
    f = bls_mod.figures_from(bls_mod._series(bls_payload()), "2026-11")
    assert f["cpi_mm"] == -0.1 and f["core_cpi_mm"] == 0.2 and f["cpi_yy"] == 3.4 and f["core_cpi_yy"] == 2.9
    assert f["previous_cpi_mm_now"] == 0.4 and f["components"]["shelter_mm"] is not None
    assert bls_mod.figures_from(bls_mod._series(bls_payload(nov=False)), "2026-11") is None    # not out yet
    with pytest.raises(bls_mod.BlsError):
        bls_mod._series({"status": "REQUEST_NOT_PROCESSED", "message": ["daily threshold"]})


# ---------------------------------------------------------------- the engine end to end (fake MT5 feed)
class FakeFeed:
    def __init__(self, path, now_fn, spread=0.3, age=1.0, dxy=None):
        self.path, self.now_fn, self.spread, self.age, self.dxy = path, now_fn, spread, age, dxy

    def _df(self):
        now = self.now_fn()
        t0 = REL - timedelta(minutes=120)
        n = int((now - t0).total_seconds() // 60)
        ts = [t0 + timedelta(minutes=i) for i in range(n)]
        rng = np.random.default_rng(1)
        rows = []
        for t in ts:
            m = (t - REL).total_seconds() / 60
            base = 4010.0 + rng.normal(0, 0.6) + (self.path(m) if m >= 0 else 0.0)
            o = base + (0.6 if self.path(m + 1) < self.path(m) or m < 0 else -0.6) * (0 if m < 0 else 1)
            rows.append((t, o, max(o, base) + 1.2, min(o, base) - 1.2, base))
        return pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close"])

    def quote(self, sym):
        if sym == "DXY" and self.dxy is not None:
            m = (self.now_fn() - REL).total_seconds() / 60
            v = 99.0 + (self.dxy * 0.2 if m > 0 else 0)
            return {"bid": v, "ask": v, "mid": v, "spread": 0.01, "age_s": 1.0, "source": "fake"}
        if sym != "XAUUSD":
            return {"unavailable": "x"}
        df = self._df()
        c = float(df["close"].iloc[-1])
        return {"bid": c, "ask": c + self.spread, "mid": c + self.spread / 2, "spread": self.spread, "age_s": self.age,
                "source": "fake MT5"}

    def candles(self, sym, tf):
        return self._df() if sym == "XAUUSD" and tf == "1m" else None

    def recent_spreads(self, sym, a, b):
        return [0.3] * 50

    def symbol_for(self, role):
        return "DXY" if role == "DXY" and self.dxy is not None else None


class FakeBls:
    def __init__(self, figs):
        self.figs, self.calls = figs, 0

    def fetch(self, month):
        self.calls += 1
        return self.figs


def engine(tmp_path, clock, path=lambda m: 0.0, bls_figs=None, centre=None, **feed_kw):
    folder = tmp_path / "events"
    folder.mkdir(exist_ok=True)
    (folder / "cpi.yaml").write_text(
        "id: us_cpi_2026_11\ntitle: US NOVEMBER 2026 CPI\nkind: us_cpi\nreference_month: '2026-11'\n"
        "release_local: '2026-12-10 08:30'\nrelease_tz: America/New_York\ndisplay_tz: Africa/Lagos\n"
        "reference_estimates: {label: ref, cpi_mm: -0.1, cpi_yy: 3.7, core_cpi_mm: 0.2, core_cpi_yy: 2.9}\n"
        "previous_reference: {label: prev, cpi_mm: 0.4, core_cpi_mm: 0.3}\n")
    e = Engine(centre=centre, feed=FakeFeed(path, clock, **feed_kw), bls=FakeBls(bls_figs), clock=clock,
               env={}, folder=tmp_path / "data", events_dir=folder)
    e.schedule_fn = lambda month, rel: {"verified": False, "detail": "not checked in tests"}
    return e


HOT_BLS = {"cpi_mm": 0.1, "cpi_yy": 3.9, "core_cpi_mm": 0.4, "core_cpi_yy": 3.1, "previous_cpi_mm_now": 0.3,
           "components": {"shelter_mm": 0.4}, "source": "BLS test", "retrieved_at": "2026-12-10T13:30:20+00:00"}


def test_todays_cpi_session_end_to_end(tmp_path):
    t = [REL - timedelta(minutes=30)]
    clock = lambda: t[0]                                          # noqa: E731
    e = engine(tmp_path, clock, path=lambda m: -min(m, 10) * 0.9, bls_figs=HOT_BLS)   # gold falls after a hot print
    s = e.current()
    assert s["title"] == "US NOVEMBER 2026 CPI" and s["release_local"] == "Thu 10 Dec 2026 14:30"
    assert s["release_new_york"] == "08:30 ET" and s["phase"] == "PRE_EVENT" and s["decision"]["decision"] == "WAIT"
    assert s["figures"]["core_cpi_mm"]["actual"] is None and s["consensus_verified"] is False
    assert s["figures"]["core_cpi_mm"]["forecast"] == 0.2 and s["figures"]["core_cpi_mm"]["forecast_source"] == "ref"
    assert "T-30m" in s["snapshots"]
    for minute, want in ((-5, "WAIT"), (0.3, "WAIT"), (2, "WAIT"), (9, "SELL"), (75, "NO_TRADE")):
        t[0] = REL + timedelta(minutes=minute)
        s = e.evaluate("us_cpi_2026_11")
        assert s["decision"]["decision"] == want, (minute, s["decision"]["reasons"])
    assert s["figures"]["core_cpi_mm"]["actual"] == 0.4 and s["figures"]["core_cpi_mm"]["actual_source"] == "BLS test"
    assert s["meta"]["revision"] == {"was": 0.4, "now": 0.3, "changed": True}
    phases = [h["phase"] for h in s["history"]]
    assert phases[0] == "PRE_EVENT" and "MARKET_CONFIRMATION" in phases and phases[-1] == "EVENT_EXPIRED"
    assert any(h["decision"] == "SELL" for h in s["history"])
    assert e.history()[0]["scenario"] == "HOT" and e.history()[0]["final_decision"] == "NO_TRADE"


def test_bls_is_polled_on_a_schedule_not_continuously(tmp_path):
    t = [REL + timedelta(seconds=20)]
    e = engine(tmp_path, lambda: t[0], bls_figs=None)
    e.current()
    for sec in (25, 30, 50, 55, 100):
        t[0] = REL + timedelta(seconds=sec)
        e.evaluate("us_cpi_2026_11")
    assert e.bls.calls == 3                                        # slots at 15 s, 45 s, 90 s only


def test_owner_entered_figures_are_labelled_and_missing_actuals_never_use_forecasts(tmp_path):
    t = [REL + timedelta(minutes=8)]
    e = engine(tmp_path, lambda: t[0], bls_figs=None)
    s = e.current()
    assert s["phase"] == "RELEASE_PENDING" and all(f["actual"] is None for f in s["figures"].values())
    s = e.enter_actuals("us_cpi_2026_11", {"cpi_mm": -0.3, "cpi_yy": 3.5, "core_cpi_mm": 0.1, "core_cpi_yy": 2.7},
                        "bls.gov news release")
    assert s["figures"]["core_cpi_mm"]["actual_source"] == "entered by the owner from bls.gov news release"
    assert s["analysis"]["scenario"] == "COOL"


def test_calendar_consensus_is_preferred_and_discrepancies_flagged(tmp_path):
    t = [REL + timedelta(minutes=8)]

    class Centre:
        def events(self, a, b, impacts, ccy):
            return [{"title": "Core CPI m/m", "time": REL.isoformat(), "forecast": "0.3%", "previous": "0.3%",
                     "actual": "0.5%", "actual_source": "FRED", "source": "faireconomy"},
                    {"title": "CPI m/m", "time": REL.isoformat(), "forecast": "-0.1%", "previous": "0.4%",
                     "actual": None, "source": "faireconomy"}]

        def calendar_state(self):
            return {"source": "faireconomy", "stale": False}
    e = engine(tmp_path, lambda: t[0], bls_figs=HOT_BLS, centre=Centre())
    s = e.current()
    f = s["figures"]["core_cpi_mm"]
    assert f["forecast"] == "0.3%" and f["forecast_source"].startswith("calendar consensus")
    assert any("differs from the reference estimate" in n for n in s["decision"]["notes"])
    assert "BLS test says 0.4, calendar says 0.5%" in s["discrepancy"]


def test_stale_feed_and_missing_yields(tmp_path):
    t = [REL + timedelta(minutes=8)]
    e = engine(tmp_path, lambda: t[0], path=lambda m: -min(m, 10), bls_figs=HOT_BLS, age=120.0)
    s = e.current()
    assert s["decision"]["decision"] == "WAIT" and "stale" in s["decision"]["reasons"][-1]
    assert s["decision"]["yields"]["status"] == "DATA UNAVAILABLE"


def test_dxy_confirmation_when_a_feed_exists(tmp_path):
    t = [REL - timedelta(minutes=5)]
    e = engine(tmp_path, lambda: t[0], path=lambda m: -min(m, 10) * 0.9, bls_figs=HOT_BLS, dxy=1)
    e.current()
    t[0] = REL + timedelta(minutes=9)
    s = e.evaluate("us_cpi_2026_11")
    assert s["dxy"]["direction"] == "UP" and any("DXY" in r for r in s["decision"]["reasons"])


def test_emergency_stop_and_account_guard_give_no_trade(tmp_path):
    t = [REL + timedelta(minutes=9)]
    e = engine(tmp_path, lambda: t[0], path=lambda m: -min(m, 10) * 0.9, bls_figs=HOT_BLS)
    e.stopped_fn = lambda: "EMERGENCY by the phone app"
    assert e.current()["decision"]["decision"] == "NO_TRADE"
    e.stopped_fn, e.guard_fn = None, lambda: "account guard: daily loss limit"
    assert e.evaluate("us_cpi_2026_11")["decision"]["decision"] == "NO_TRADE"


def test_live_mode_is_refused(tmp_path):
    e = Engine(feed=SimpleNamespace(), bls=FakeBls(None), env={"NEWS_INTEL_MODE": "LIVE"}, folder=tmp_path,
               events_dir=tmp_path)
    assert e.mode == "MANUAL" and "refused" in e.mode_note


def test_api_routes_on_the_real_application(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    import app.main as m
    from app.api.state import STATE
    monkeypatch.delenv("SPARKZ_DASHBOARD_PASSWORD", raising=False)
    monkeypatch.delenv("SPARKZ_DASHBOARD_PASSWORD_HASH", raising=False)
    t = [REL - timedelta(minutes=10)]
    monkeypatch.setattr(STATE, "news_intel", engine(tmp_path, lambda: t[0], bls_figs=None))
    c = TestClient(m.app)
    s = c.get("/api/news/intel").json()["session"]
    assert s["id"] == "us_cpi_2026_11" and s["analysis"]["scenario"] == "PENDING" and s["decision"]["decision"] == "WAIT"
    assert c.post("/api/news/intel/us_cpi_2026_11/actuals", json={"source": "x"}).status_code == 422     # source too short
    assert c.post("/api/news/intel/us_cpi_2026_11/actuals", json={"source": "bls.gov"}).status_code == 422  # no figure
    assert c.post("/api/news/intel/nope/actuals", json={"source": "bls.gov", "cpi_mm": 0.1}).status_code == 404
    t[0] = REL + timedelta(minutes=2)
    r = c.post("/api/news/intel/us_cpi_2026_11/actuals", json={"source": "bls.gov release", "core_cpi_mm": 0.4,
                                                              "cpi_mm": 0.1}).json()["session"]
    assert r["figures"]["core_cpi_mm"]["actual"] == 0.4 and r["analysis"]["scenario"] == "HOT"
    assert c.get("/api/news/intel/history").json() == {"events": []}
    assert "/api/news/intel" in c.get("/openapi.json").json()["paths"]



# ---------------------------------------------------------------- operational readiness checks
def test_release_time_uses_iana_zones_in_winter_and_summer(tmp_path):
    from app.news.intel.engine import load_definitions
    for local, utc_hm, lagos_hm in (("2026-12-10 08:30", "13:30", "14:30"), ("2026-07-14 08:30", "12:30", "13:30")):
        (tmp_path / "e.yaml").write_text(f"id: x\ntitle: t\nrelease_local: '{local}'\nrelease_tz: America/New_York\n")
        d = load_definitions(tmp_path)[0]
        from zoneinfo import ZoneInfo
        assert d["release"].strftime("%H:%M") == utc_hm
        assert d["release"].astimezone(ZoneInfo("Africa/Lagos")).strftime("%H:%M") == lagos_hm


def test_schedule_check_against_the_bls_page_text():
    from app.news.intel.schedule import check
    page = ("<table><tr><th>Reference Month</th><th>Release Date</th><th>Release Time</th></tr>"
            "<tr><td>October 2026</td><td>Nov. 13, 2026</td><td>08:30 AM</td></tr>"
            "<tr><td>November 2026</td><td>Dec. 10, 2026</td><td>08:30 AM</td></tr></table>")
    assert check(page, "2026-11", REL)["verified"]
    assert not check(page, "2026-11", REL + timedelta(days=1))["verified"]          # a different date
    assert not check(page.replace("08:30 AM</td></tr></table>", "10:00 AM</td></tr></table>"), "2026-11", REL)["verified"]


@pytest.mark.parametrize("vals, scenario", [
    ((0.1, 3.9, 0.1, 2.7), "MIXED"),        # hot headline, cool core
    ((-0.3, 3.5, 0.4, 3.1), "MIXED"),       # cool headline, hot core
    ((None, None, None, None), "PENDING"),  # nothing released
])
def test_more_cpi_combinations(vals, scenario):
    assert cpi.analyse(figs(*vals))["scenario"] == scenario


def test_every_figure_is_labelled_with_its_kind_and_revisions_are_separate(tmp_path):
    t = [REL + timedelta(minutes=8)]
    e = engine(tmp_path, lambda: t[0], bls_figs={**HOT_BLS, "previous_core_cpi_mm_now": 0.3})
    f = e.current()["figures"]
    assert f["core_cpi_mm"]["actual_kind"] == "OFFICIAL_BLS_ACTUAL"
    assert f["core_cpi_mm"]["forecast_kind"] == "REFERENCE_ESTIMATE"
    assert "config/news_events/cpi.yaml" in f["core_cpi_mm"]["forecast_retrieved_at"]
    assert f["cpi_mm"]["previous_kind"] == "REFERENCE_ESTIMATE"
    rv = f["cpi_mm"]["previous_revised"]
    assert rv["kind"] == "PREVIOUS_REVISED" and rv["value"] == 0.3 and rv["changed"] is True        # 0.4 -> 0.3
    assert f["core_cpi_mm"]["previous_revised"]["changed"] is False


def test_each_piece_of_evidence_is_judged_separately():
    x = d(dxy={"status": "AVAILABLE", "direction": "UP", "symbol": "DXY", "move": 0.2})
    ev = x["evidence"]
    assert set(ev) == {"cpi_surprise", "gold_reaction", "market_structure", "momentum", "volatility", "spread", "dxy",
                       "us_yields"}
    assert ev["gold_reaction"]["status"] == "CONFIRMS" and ev["dxy"]["status"] == "CONFIRMS"
    assert ev["us_yields"]["status"] == "DATA UNAVAILABLE" and ev["spread"]["status"] == "NORMAL"
    nodxy = d()["evidence"]
    assert nodxy["dxy"]["status"] == "DATA UNAVAILABLE"
    gone = d(q={"unavailable": "no MT5 price"}, r={"available": False, "why": "x"})["evidence"]
    assert gone["gold_reaction"]["status"] == "DATA UNAVAILABLE" and gone["spread"]["status"] == "DATA UNAVAILABLE"


def test_gold_symbol_is_matched_exactly_never_substituted():
    from app.news.intel.market import Feed
    store = SimpleNamespace(symbol="XAUUSD", broker_symbol="XAUUSDm", tick=None, tick_received=None,
                            frame=lambda tf=None: pd.DataFrame(columns=["timestamp", "open", "high", "low", "close"]))
    watch = SimpleNamespace(has=lambda s: False)
    f = Feed(store=store, watch=watch, env={})
    assert f._robot("XAUUSD") and f._robot("XAUUSDm") and not f._robot("XAU") and not f._robot("XAUEUR")
    other = Feed(store=SimpleNamespace(**{**store.__dict__, "symbol": "GOLD", "broker_symbol": "XAUUSD.r"}),
                 watch=watch, env={})
    assert not other._robot("XAUUSD") and "unavailable" in other.quote("XAUUSD")
    st = other.status("XAUUSD")
    assert "no other instrument is substituted" in st["problem"] and st["broker_symbol"] == "XAUUSD.r"
    assert f.status("XAUUSD")["broker_symbol"] == "XAUUSDm" and f.status("XAUUSD")["live_ticks"] is False


def test_demo_auto_stays_disabled(tmp_path):
    e = Engine(feed=SimpleNamespace(), bls=FakeBls(None), env={"NEWS_INTEL_MODE": "DEMO_AUTO"}, folder=tmp_path,
               events_dir=tmp_path)
    assert e.mode == "MANUAL" and "not enabled" in e.mode_note and "45-minute" in e.mode_note


def test_event_log_records_snapshots_actuals_phases_and_every_decision(tmp_path):
    t = [REL - timedelta(minutes=30)]
    e = engine(tmp_path, lambda: t[0], path=lambda m: -min(m, 10) * 0.9, bls_figs=HOT_BLS)
    e.current()
    for minute in (-5, 0.3, 1.5, 3, 5.5, 9, 15.5, 30.2):
        t[0] = REL + timedelta(minutes=minute)
        s = e.evaluate("us_cpi_2026_11")
    kinds = [x["kind"] for x in s["log"]]
    text = " ".join(x["text"] for x in s["log"])
    assert {"snapshot", "actual", "phase", "decision", "schedule"} <= set(kinds)
    assert "T-30m market snapshot" in text and "T-5m market snapshot" in text and "official BLS figures received" in text
    decisions = [x for x in s["log"] if x["kind"] == "decision"]
    assert all(":" in x["text"] for x in decisions)                     # every decision with its reasons
    assert any(h["decision"] == "SELL" and h["reasons"] and "evidence" in h for h in s["history"])
