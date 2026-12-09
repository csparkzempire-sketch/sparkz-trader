"""News centre: providers (recorded samples in each source's format), storage, dedupe, history, actual-vs-forecast,
stale and failing sources, alerts, AI (fake client), the news risk monitor and its link to the risk engine."""

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from app.database.repository import Repository
from app.news.centre import NewsCentre, compare, parse_value, validate_prefs
from app.news.providers import (CalEvent, FairEconomyCalendar, FMPCalendar, FredActuals, ProviderError, RssFeed,
                                classify, family_of, parse_feed)
from app.news.risk import NewsRiskMonitor

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)        # 2.5 h before a 13:30 UTC release

FF_SAMPLE = [   # Forex Factory weekly export format: New York local time with offset; no actual field
    {"title": "CPI m/m", "country": "USD", "date": "2026-12-10T08:30:00-05:00", "impact": "High",
     "forecast": "0.3%", "previous": "0.2%"},
    {"title": "Core CPI m/m", "country": "USD", "date": "2026-12-10T08:30:00-05:00", "impact": "High",
     "forecast": "0.3%", "previous": "0.3%"},
    {"title": "Federal Funds Rate", "country": "USD", "date": "2026-12-16T14:00:00-05:00", "impact": "High",
     "forecast": "3.50%", "previous": "3.75%"},
    {"title": "Main Refinancing Rate", "country": "EUR", "date": "2026-12-17T08:15:00-05:00", "impact": "High",
     "forecast": "", "previous": "2.15%"},
    {"title": "Bank Holiday", "country": "GBP", "date": "2026-12-25T00:00:00-05:00", "impact": "Holiday",
     "forecast": "", "previous": ""},
    {"title": "broken row"},
]


class FakeResp:
    def __init__(self, data=None, status=200, content=None):
        self.data, self.status_code = data, status
        self.content = content if content is not None else json.dumps(data).encode()

    def json(self):
        return self.data


class FakeHttp:
    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def get(self, url, params=None, **kw):
        self.calls.append((url, params))
        r = self.routes(url, params or {})
        if isinstance(r, Exception):
            raise r
        return r


class FakeAI:
    def __init__(self, ok=True):
        self.ok, self.calls, self.model, self.has_key = ok, [], "fake-model", ok

    def available(self):
        return (True, "ready") if self.ok else (False, "no Anthropic credentials")

    def analyse_event(self, ev, note, heads):
        self.calls.append(ev)
        return {"event": ev["title"], "importance": "x", "market_expectation": ev.get("forecast") or "none",
                "result_vs_expectation": "not released yet", "bullish_gold_scenario": "b", "bearish_gold_scenario": "s",
                "volatility_expectation": "high", "market_variables": [], "ai_interpretation": "i",
                "facts_used": [], "_model": "fake-model"}

    def sentiment(self, heads):
        return {"sentiment": "mixed", "score": 0, "reasons": ["[1] x"], "headlines_used": [1], "_model": "fake-model"}


def make_centre(clock=lambda: NOW, calendar=None, actuals=None, feeds=(), ai=None, env=None):
    repo = Repository("sqlite://")
    cal = calendar or SimpleNamespace(name="faireconomy", url="u", needs_key=False, configured=lambda: True,
                                      fetch=lambda: FairEconomyCalendar.parse(FF_SAMPLE))
    act = actuals or SimpleNamespace(name="fred", url="f", configured=lambda: False, actual=lambda t, w: None)
    return NewsCentre(repo.Session, env=env or {}, calendar=cal, actuals=act, feeds=list(feeds),
                      ai=ai or FakeAI(False), clock=clock)


# ---------------------------------------------------------------- providers
def test_faireconomy_parse_converts_new_york_time_to_utc_and_wat():
    evs = FairEconomyCalendar.parse(FF_SAMPLE)
    assert len(evs) == 5                                               # the broken row is skipped, not guessed
    cpi = evs[0]
    assert cpi.time == datetime(2026, 12, 10, 13, 30, tzinfo=timezone.utc)
    assert cpi.time.astimezone(ZoneInfo("Africa/Lagos")).strftime("%H:%M") == "14:30"
    assert cpi.actual is None and cpi.forecast == "0.3%"
    hol = evs[-1]
    assert hol.all_day and hol.impact == "Holiday" and hol.forecast is None
    assert family_of("CPI m/m", "USD") == "cpi" and family_of("Core CPI m/m", "USD") == "core_cpi"
    assert family_of("Federal Funds Rate", "USD") == "fomc_rate" and family_of("Main Refinancing Rate", "EUR") == "ecb"
    assert family_of("CPI m/m", "EUR") is None                         # a euro-area CPI is not the US gold driver


def test_fmp_parse_and_missing_key():
    rows = [{"date": "2026-12-10 13:30:00", "country": "US", "event": "CPI MoM", "currency": "USD", "previous": 0.2,
             "estimate": 0.3, "actual": None, "impact": "High", "unit": "%"}]
    ev = FMPCalendar.parse(rows)[0]
    assert ev.time.hour == 13 and ev.forecast == "0.3%" and ev.previous == "0.2%" and ev.actual is None
    with pytest.raises(ProviderError):
        FMPCalendar({}).fetch()


def test_fred_actual_only_when_a_new_observation_is_published_that_day():
    def routes(url, p):
        rows = {"2026-12-10": [("2026-11-01", 330.0), ("2026-10-01", 329.01)],
                "2026-12-09": [("2026-10-01", 329.01)]}[p["realtime_start"]]
        return FakeResp({"observations": [{"date": d, "value": str(v)} for d, v in rows]})
    f = FredActuals({"FRED_API_KEY": "k"}, http=FakeHttp(routes))
    val, src = f.actual("CPI m/m", datetime(2026, 12, 10, 13, 30, tzinfo=timezone.utc))
    assert val == "0.3%" and "CPIAUCSL" in src                         # 330 / 329.01 - 1 = 0.30 %

    def stale(url, p):
        return FakeResp({"observations": [{"date": "2026-10-01", "value": "329.01"}, {"date": "2026-09-01", "value": "328"}]})
    assert FredActuals({"FRED_API_KEY": "k"}, http=FakeHttp(stale)).actual(
        "CPI m/m", datetime(2026, 12, 10, 13, 30, tzinfo=timezone.utc)) is None   # last month's value is never reused
    assert FredActuals({}).actual("CPI m/m", NOW) is None and not FredActuals({}).configured()
    assert FredActuals({"FRED_API_KEY": "k"}).actual("Some Unknown Index", NOW) is None


RSS = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>Fed</title>
<item><title>Federal Reserve issues FOMC statement</title><link>https://www.federalreserve.gov/a.htm</link>
<pubDate>Wed, 10 Dec 2026 19:00:00 GMT</pubDate><description>&lt;p&gt;The Committee decided...&lt;/p&gt;</description></item>
<item><title>No link item</title></item>
<item><title>Gold climbs as dollar slips</title><link>https://example.com/gold</link></item>
</channel></rss>"""
ATOM = b"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><entry><title>ECB decision</title>
<link href="https://www.ecb.europa.eu/x"/><updated>2026-12-10T12:45:00Z</updated><summary>Rates unchanged</summary></entry></feed>"""


def test_feeds_parse_rss_and_atom_and_never_invent_dates():
    items = parse_feed(RSS, "Federal Reserve", True)
    assert [i.title for i in items] == ["Federal Reserve issues FOMC statement", "Gold climbs as dollar slips"]
    assert items[0].published == datetime(2026, 12, 10, 19, 0, tzinfo=timezone.utc)
    assert items[0].summary == "The Committee decided..." and items[1].published is None
    a = parse_feed(ATOM, "ECB", True)[0]
    assert a.url == "https://www.ecb.europa.eu/x" and a.published.minute == 45
    assert classify("Gold climbs as dollar slips")[0] == "gold" and "XAUUSD" in classify("Fed cuts rates")[1]
    bad = RssFeed("x", "u", False, http=FakeHttp(lambda u, p: FakeResp(content=b"<html>not xml")))
    with pytest.raises(ProviderError):
        bad.fetch()


# ---------------------------------------------------------------- storage, history, stale
def test_events_are_stored_once_changes_are_kept_and_reschedules_follow_the_event():
    c = make_centre()
    assert c.refresh_calendar() == 5
    assert c.refresh_calendar() == 0                                   # same data: nothing new, no duplicates
    ev = c.events(NOW, NOW + timedelta(days=1))[0]
    assert ev["title"] == "CPI m/m" and ev["status"] == "upcoming" and ev["seconds_to"] == 5400
    moved = FairEconomyCalendar.parse(FF_SAMPLE)
    moved[0] = CalEvent(**{**moved[0].__dict__, "forecast": "0.4%",
                           "time": moved[0].time + timedelta(hours=1)})
    c.store_events(moved)
    d = c.event_detail(ev["id"])
    assert d["forecast"] == "0.4%" and d["time"].startswith("2026-12-10T14:30")
    assert [h["field"] for h in d["history"]] == ["time", "forecast"] and d["notes"]["name"].startswith("US Consumer")
    assert len(c.events(NOW, NOW + timedelta(days=2))) == 2            # still one CPI row (plus core CPI)


def test_failing_and_stale_sources_are_reported_and_no_data_is_made_up():
    def boom():
        raise ProviderError("HTTP 503")
    c = make_centre(calendar=SimpleNamespace(name="faireconomy", url="u", needs_key=False, configured=lambda: True,
                                             fetch=boom))
    c.refresh_calendar()
    st = c.calendar_state()
    assert st["stale"] and st["state"] == "failing" and "503" in st["error"]
    assert c.events(NOW - timedelta(days=9), NOW + timedelta(days=9)) == []
    t = [NOW]
    c2 = make_centre(clock=lambda: t[0])
    c2.refresh_calendar()
    assert not c2.calendar_state()["stale"]
    t[0] = NOW + timedelta(hours=4)
    assert c2.calendar_state()["stale"]                                # 3 h without an update = stale


def test_compare_actual_with_forecast_and_previous():
    assert parse_value("0.3%") == (0.3, "%") and parse_value("143K") == (143000.0, "K") and parse_value("n/a") is None
    r = compare("0.1%", "0.3%", "0.2%", "cpi")
    assert r["vs_forecast"] == "below" and r["vs_previous"] == "lower" and r["surprise"]
    assert "SOFTER dollar" in r["reading"]                               # lower inflation: has tended to support gold
    assert compare("0.3%", "0.3%", "0.2%", "cpi")["vs_forecast"] == "in line"
    up = compare("250K", "150K", "120K", "nfp")
    assert up["vs_forecast"] == "above" and "FIRMER dollar" in up["reading"]
    assert compare("4.5%", "4.3%", None, "unemployment")["reading"].count("SOFTER")   # higher unemployment: dovish
    assert compare(None, "0.3%", "0.2%", "cpi")["vs_forecast"] is None


def test_headlines_are_deduplicated_and_future_dates_are_not_trusted():
    feed = SimpleNamespace(name="Federal Reserve", url="u", needs_key=False, configured=lambda: True,
                           fetch=lambda: parse_feed(RSS, "Federal Reserve", True))
    c = make_centre(feeds=[feed], clock=lambda: datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc))
    assert c.refresh_news() == 2 and c.refresh_news() == 0
    h = c.headlines()
    fed = next(x for x in h if "FOMC" in x["title"])
    assert fed["published_at"] is None and fed["time_known"] is False   # dated 19:00, 7 h after 'now': not trusted
    assert fed["kind"] == "official release" and fed["category"] == "fed"


# ---------------------------------------------------------------- alerts
def test_alerts_fire_once_per_timing_and_after_the_release():
    t = [datetime(2026, 12, 10, 13, 0, 30, tzinfo=timezone.utc)]          # 29.5 min before CPI
    told = []
    c = make_centre(clock=lambda: t[0])
    c.notify = told.append
    c.refresh_calendar()
    assert c.run_alerts() == 2                                          # CPI and core CPI: the 30-min alert
    assert c.run_alerts() == 0                                          # never twice
    c.set_prefs("alerts", {"telegram": True})
    t[0] = datetime(2026, 12, 10, 13, 31, tzinfo=timezone.utc)
    assert c.run_alerts() == 2 and "released" in told[-1]               # 'at release': actual not available yet
    ev = c.events(t[0] - timedelta(hours=1), t[0])[0]
    c.store_events([CalEvent(**{**FairEconomyCalendar.parse(FF_SAMPLE)[0].__dict__, "actual": "0.6%",
                                "source": "fmp"})])
    n = c.run_alerts()
    kinds = {a["kind"] for a in c.alerts()}
    assert n == 2 and {"before", "released", "actual", "surprise"} <= kinds
    assert c.overview()["unread_alerts"] == len(c.alerts())
    c.mark_read()
    assert c.overview()["unread_alerts"] == 0 and ev["title"]


def test_prefs_are_validated():
    with pytest.raises(ValueError, match="timezone"):
        validate_prefs("display", {"timezone": "Mars/Base"})
    with pytest.raises(ValueError, match="timings"):
        validate_prefs("alerts", {"offsets": [45]})
    with pytest.raises(ValueError, match="only lower"):
        validate_prefs("policy", {"caution_risk_scale": 1.5})
    assert validate_prefs("display", {"timezone": "Europe/London", "junk": 1}) == {"timezone": "Europe/London"}


# ---------------------------------------------------------------- AI
def test_ai_analysis_is_stored_labelled_and_reused_until_the_values_change():
    ai = FakeAI(True)
    c = make_centre(ai=ai)
    c.refresh_calendar()
    eid = c.events(NOW, NOW + timedelta(days=1))[0]["id"]
    a = c.analyse(eid)
    assert a["engine"] == "fake-model" and a["stage"] == "pre" and a["content"]["market_expectation"] == "0.3%"
    c.analyse(eid)
    assert len(ai.calls) == 1                                           # same values: not paid for twice
    assert make_centre(ai=FakeAI(False)).sentiment()["available"] is False


def test_ai_module_without_credentials_and_with_a_fake_client():
    from app.news.ai import NewsAI
    assert NewsAI({"HOME": "/nonexistent", "XDG_CONFIG_HOME": "/nonexistent"}).available()[0] is False
    out = {"event": "e", "importance": "i", "market_expectation": "m", "result_vs_expectation": "r",
           "bullish_gold_scenario": "b", "bearish_gold_scenario": "s", "volatility_expectation": "high",
           "market_variables": [], "ai_interpretation": "x", "facts_used": []}
    sent = {}

    def create(**kw):
        sent.update(kw)
        return SimpleNamespace(stop_reason="end_turn", model="claude-opus-5-5",
                               content=[SimpleNamespace(type="text", text=json.dumps(out))])
    client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create)))
    ai = NewsAI({}, client=client)
    r = ai.analyse_event({"title": "CPI m/m", "currency": "USD", "time": "t", "impact": "High", "forecast": "0.3%",
                          "previous": None, "actual": None, "source": "faireconomy"}, None, [])
    assert r["_model"] == "claude-opus-5-5" and sent["model"] == "claude-opus-5-5"
    assert sent["output_config"]["format"]["type"] == "json_schema" and sent["fallbacks"] == "default"
    assert "Previous: not available" in sent["messages"][0]["content"]     # missing values are said, not guessed

    def refuse(**kw):
        return SimpleNamespace(stop_reason="refusal", content=[])
    ai2 = NewsAI({}, client=SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=refuse))))
    with pytest.raises(RuntimeError, match="declined"):
        ai2.sentiment([{"title": "x", "source": "y", "published": None}])


# ---------------------------------------------------------------- news risk monitor
def test_risk_modes_restricted_caution_normal_and_per_event_windows():
    t = [NOW]
    c = make_centre(clock=lambda: t[0])
    c.refresh_calendar()
    m = NewsRiskMonitor(c, clock=lambda: t[0])
    assert m.mode("XAUUSD")["mode"] == "CAUTION"                         # CPI in 90 min (caution 120)
    assert m.check("XAUUSD") is None and "news caution" in m.check_scalper("XAUUSD")
    assert m.risk_scale("XAUUSD")[0] == 0.5
    t[0] = datetime(2026, 12, 10, 12, 50, tzinfo=timezone.utc)           # 40 min before: CPI window is 45
    assert m.mode("XAUUSD")["mode"] == "RESTRICTED" and "CPI" in m.check("XAUUSD")
    assert m.mode("EURGBP")["mode"] == "NORMAL"                          # not a USD market
    c.set_prefs("policy", {"disabled": ["cpi"]})
    assert m.mode("XAUUSD")["mode"] == "CAUTION"                         # CPI restriction switched off: caution only
    t[0] = datetime(2026, 12, 16, 18, 5, tzinfo=timezone.utc)            # FOMC 19:00 UTC, window 60 before
    c.refresh_calendar()                                                 # (a 6-day-old calendar would be stale)
    assert m.mode("XAUUSD")["mode"] == "RESTRICTED"
    t[0] = datetime(2026, 12, 16, 20, 25, tzinfo=timezone.utc)           # 85 min after: still inside FOMC's 90
    c.refresh_calendar()
    assert m.mode("XAUUSD")["mode"] == "RESTRICTED"
    c.set_prefs("policy", {"enabled": False})
    assert m.mode("XAUUSD")["mode"] == "NORMAL" and m.upcoming(["XAUUSD"]) == []


def test_calendar_failure_policy_allow_caution_restrict():
    def boom():
        raise ProviderError("down")
    c = make_centre(calendar=SimpleNamespace(name="faireconomy", url="u", needs_key=False, configured=lambda: True,
                                             fetch=boom))
    c.refresh_calendar()
    m = NewsRiskMonitor(c, clock=lambda: NOW)
    r = m.mode("XAUUSD")
    assert r["mode"] == "NORMAL" and "NOT active" in r["reason"] and "NOT active" in m.status()["error"]
    c.set_prefs("policy", {"if_calendar_unavailable": "restrict"})
    assert m.mode("XAUUSD")["mode"] == "RESTRICTED"
    c.set_prefs("policy", {"if_calendar_unavailable": "caution"})
    assert m.risk_scale("XAUUSD")[0] == 0.5


def test_caution_makes_the_gold_robots_trade_smaller_never_larger():
    from app.config import load_settings
    from app.execution.order_intent import IntentType, OrderIntent
    from app.market.instruments import get_instrument
    from app.risk.drawdown import DrawdownTracker
    from app.risk.risk_manager import RiskContext, RiskManager
    s = load_settings("assistant_daily")
    s.risk.risk_percent, s.risk.max_risk_percent = 1.0, 2.0
    rm = RiskManager(s, get_instrument("XAUUSD"), DrawdownTracker(10_000))
    it = OrderIntent(type=IntentType.OPEN_BASKET, symbol="XAUUSD", direction="BUY", lots=0.01, reason="t",
                     created_at=NOW, meta={"exits": {"stop": 1990.0}})
    ctx = RiskContext(equity=10_000, price=2000.0, basket_positions=0, basket_lots=0, basket_floating_pnl=0, bar=0,
                      cooldown_until_bar=0, stopped=None, data_ok=True)
    full = rm.trade_rules(it, ctx)
    rm.risk_scale_fn = lambda sym: (0.5, "news caution: CPI in 60 min")
    half = rm.trade_rules(it, ctx)
    assert full.lots == pytest.approx(0.1) and half.lots == pytest.approx(0.05) and "news caution" in half.detail
    rm.risk_scale_fn = lambda sym: (3.0, "never")                          # a scale above 1 is ignored
    assert rm.trade_rules(it, ctx).lots == pytest.approx(0.1)
    rm.risk_scale_fn = lambda sym: (0.001, "news caution")
    d = rm.trade_rules(it, ctx)
    assert not d.allowed and d.code == "NEWS_CAUTION"                     # never rounded UP to the smallest lot
