"""
Data providers for the news centre, behind three small interfaces so a source can be swapped without touching the
rest (NEWS_CALENDAR_PROVIDER, FRED_API_KEY, FINNHUB_API_KEY, NEWS_FEEDS):

  CalendarProvider.fetch()  -> scheduled releases: title, currency, UTC time, impact, forecast, previous, actual
  ActualsProvider.actual()  -> the released value of one event, from an official series, or None
  NewsProvider.fetch()      -> headlines: title, url, source, published time, the source's own summary

What each needs (checked against the providers' public pages; plans change, so the README says to check):
  faireconomy   Forex Factory's weekly calendar export, no key. Forecast and previous; actual values are usually not
                in this export, so the actual comes from FRED (below) or stays "not released / not available".
  fmp           Financial Modeling Prep economic calendar (FMP_API_KEY). Has actual / estimate / previous; the
                calendar is not in FMP's free tier according to third-party comparisons: check your plan.
  fred          St. Louis Fed FRED API (FRED_API_KEY, free). Actual values of US releases (CPI, NFP, claims, PCE, ...)
                computed from the official series, only when FRED published a NEW observation on the release day.
  rss           Official RSS feeds (Federal Reserve, BLS, BEA, US Treasury, ECB, Bank of England) and public market
                feeds (CNBC, MarketWatch), no key.
  finnhub       Finnhub market news (FINNHUB_API_KEY, free tier includes general/forex news). Its economic
                calendar is a premium endpoint and is not used.
Reuters, Bloomberg and the Financial Times have no free public feed; they are not integrated (licensed data).

Nothing here makes up a value: a field a source does not give stays None and is shown as "not available".
"""

from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

UA = {"User-Agent": "Mozilla/5.0 (SPARKZ trading dashboard)"}
NY = ZoneInfo("America/New_York")
TIMEOUT = 20


class ProviderError(RuntimeError):
    pass


def _get(url: str, params: dict | None = None, http=None):
    import httpx

    r = (http or httpx).get(url, params=params, headers=UA, timeout=TIMEOUT, follow_redirects=True)
    if r.status_code == 429:
        raise ProviderError("rate limited by the provider (HTTP 429)")
    if r.status_code in (401, 403):
        raise ProviderError(f"refused by the provider (HTTP {r.status_code}): check the API key / plan")
    if r.status_code >= 400:
        raise ProviderError(f"HTTP {r.status_code}")
    return r


def blank(v) -> str | None:
    v = None if v is None else str(v).strip()
    return v or None


# ======================================================================================== event families
# title patterns -> family; the family selects the gold notes, the FRED series and the alert category
FAMILIES = [
    ("fomc_rate", r"federal funds rate|fomc.*(rate|statement)|interest rate decision.*(fed|us)"),
    ("fomc_press", r"fomc press conference"),
    ("fomc_minutes", r"fomc (meeting )?minutes"),
    ("fed_speech", r"(fed|federal reserve).*(chair|governor|president).*(speaks|testifies|speech)|^(fomc member|fed) .* speaks"),
    ("core_cpi", r"^core cpi"),
    ("cpi", r"^cpi\b|consumer price index"),
    ("core_pce", r"core pce"),
    ("pce", r"^pce price|personal consumption"),
    ("ppi", r"^(core )?ppi\b|producer price"),
    ("nfp", r"non-?farm (employment|payrolls)"),
    ("unemployment", r"^unemployment rate"),
    ("claims", r"unemployment claims|jobless claims"),
    ("earnings", r"average hourly earnings"),
    ("gdp", r"\bgdp\b"),
    ("retail", r"retail sales"),
    ("ism_mfg", r"ism manufacturing"),
    ("ism_svc", r"ism (services|non-manufacturing)"),
    ("confidence", r"consumer confidence|consumer sentiment"),
    ("ecb", r"main refinancing rate|ecb (press conference|monetary policy)|deposit facility rate"),
    ("boe", r"official bank rate|boe (monetary|gov)"),
    ("boj", r"boj (policy rate|press|outlook)|monetary policy statement.*boj"),
    ("pboc", r"loan prime rate|pboc|rrr"),
]
_FAM = [(name, re.compile(rx, re.I)) for name, rx in FAMILIES]
CENTRAL_BANK_CCY = {"ecb": "EUR", "boe": "GBP", "boj": "JPY", "pboc": "CNY"}


def family_of(title: str, currency: str) -> str | None:
    t = title.strip()
    for name, rx in _FAM:
        if rx.search(t):
            want = CENTRAL_BANK_CCY.get(name)
            if want and currency != want:
                continue
            if name in ("fomc_rate", "fomc_press", "fomc_minutes", "fed_speech", "core_cpi", "cpi", "core_pce",
                        "pce", "ppi", "nfp", "unemployment", "claims", "earnings", "ism_mfg", "ism_svc") \
                    and currency != "USD":
                continue
            return name
    return None


def event_key(t: datetime, currency: str, title: str) -> str:
    norm = re.sub(r"[^a-z0-9]+", "", title.lower())[:100]
    return f"{t.astimezone(timezone.utc):%Y-%m-%dT%H:%M}|{currency}|{norm}"


@dataclass
class CalEvent:
    title: str
    currency: str
    time: datetime                     # UTC, aware
    impact: str                        # High / Medium / Low / Holiday
    country: str = ""
    forecast: str | None = None
    previous: str | None = None
    actual: str | None = None
    all_day: bool = False
    source: str = ""

    @property
    def key(self) -> str:
        return event_key(self.time, self.currency, self.title)


# ======================================================================================== calendars
class CalendarProvider:
    name = "calendar"
    needs_key = False
    url = ""

    def configured(self) -> bool:
        return True

    def fetch(self) -> list[CalEvent]:
        raise NotImplementedError


def _impact(v) -> str:
    v = (str(v or "")).strip().title()
    return {"Non-Economic": "Low", "None": "Low", "": "Low"}.get(v, v if v in ("High", "Medium", "Low", "Holiday") else "Low")


class FairEconomyCalendar(CalendarProvider):
    """Forex Factory weekly export (this week + next week). Keyless; read at most every 15 minutes."""
    name = "faireconomy"
    url = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
    NEXT = "https://nfs.faireconomy.media/ff_calendar_nextweek.json"

    def __init__(self, env=os.environ, http=None):
        self.urls = [env.get("NEWS_CALENDAR_URL", self.url).strip() or self.url]
        if env.get("NEWS_CALENDAR_NEXT_WEEK", "on").strip().lower() not in ("off", "0", "false"):
            self.urls.append(self.NEXT)
        self.http = http

    def fetch(self) -> list[CalEvent]:
        out, errors = [], []
        for i, u in enumerate(self.urls):
            try:
                out += self.parse(_get(u, http=self.http).json())
            except Exception as e:                    # next week's file is often missing early in the week
                if i == 0:
                    raise ProviderError(f"{type(e).__name__}: {e}"[:200])
                errors.append(str(e))
        return out

    @staticmethod
    def parse(rows) -> list[CalEvent]:
        out = []
        for e in rows or []:
            try:
                t = datetime.fromisoformat(str(e["date"]).replace("Z", "+00:00"))
                if t.tzinfo is None:
                    t = t.replace(tzinfo=timezone.utc)
                cur = str(e.get("country", "")).upper()[:8]
                imp = _impact(e.get("impact"))
                out.append(CalEvent(title=str(e.get("title", "")).strip()[:150], currency=cur, country=cur,
                                    time=t.astimezone(timezone.utc), impact=imp, forecast=blank(e.get("forecast")),
                                    previous=blank(e.get("previous")), actual=blank(e.get("actual")),
                                    all_day=imp == "Holiday", source="faireconomy"))
            except Exception:
                continue
        return out


class FMPCalendar(CalendarProvider):
    """Financial Modeling Prep `stable/economic-calendar` (FMP_API_KEY; a paid plan per third-party comparisons)."""
    name = "fmp"
    needs_key = True
    url = "https://financialmodelingprep.com/stable/economic-calendar"
    COUNTRY_CCY = {"US": "USD", "EU": "EUR", "EMU": "EUR", "DE": "EUR", "FR": "EUR", "IT": "EUR", "GB": "GBP",
                   "UK": "GBP", "JP": "JPY", "CN": "CNY", "CH": "CHF", "CA": "CAD", "AU": "AUD", "NZ": "NZD"}

    def __init__(self, env=os.environ, http=None, clock=lambda: datetime.now(timezone.utc)):
        self.key = env.get("FMP_API_KEY", "").strip()
        self.http, self.clock = http, clock

    def configured(self) -> bool:
        return bool(self.key)

    def fetch(self) -> list[CalEvent]:
        if not self.key:
            raise ProviderError("FMP_API_KEY is not set")
        now = self.clock()
        rows = _get(self.url, {"from": (now - timedelta(days=2)).date().isoformat(),
                               "to": (now + timedelta(days=12)).date().isoformat(), "apikey": self.key},
                    http=self.http).json()
        if isinstance(rows, dict):                     # FMP answers errors as {"Error Message": ...}
            raise ProviderError(str(rows.get("Error Message") or rows)[:200])
        return self.parse(rows)

    @classmethod
    def parse(cls, rows) -> list[CalEvent]:
        out = []
        for e in rows or []:
            try:
                t = datetime.fromisoformat(str(e["date"]).replace("Z", "+00:00").replace(" ", "T"))
                if t.tzinfo is None:
                    t = t.replace(tzinfo=timezone.utc)          # FMP dates are UTC
                ctry = str(e.get("country", "")).upper()
                cur = (str(e.get("currency") or "") or cls.COUNTRY_CCY.get(ctry, ctry)).upper()[:8]

                def num(k):
                    v = e.get(k)
                    if v is None or v == "":
                        return None
                    unit = str(e.get("unit") or "")
                    return f"{v}{unit}" if unit and unit not in str(v) else str(v)
                out.append(CalEvent(title=str(e.get("event", "")).strip()[:150], currency=cur, country=ctry,
                                    time=t.astimezone(timezone.utc), impact=_impact(e.get("impact")),
                                    forecast=num("estimate"), previous=num("previous"), actual=num("actual"),
                                    source="fmp"))
            except Exception:
                continue
        return out


def calendar_from_env(env=os.environ, http=None) -> CalendarProvider:
    want = env.get("NEWS_CALENDAR_PROVIDER", "faireconomy").strip().lower()
    if want == "fmp":
        p = FMPCalendar(env, http)
        if p.configured():
            return p
    return FairEconomyCalendar(env, http)


# ======================================================================================== actual values (FRED)
@dataclass(frozen=True)
class Series:
    id: str
    how: str           # mom (% change), yoy (% change), level_pct, diff_k (change, thousands), level_k (thousands)
    decimals: int = 1


# title (exact, lower-case, as the calendar names it) -> the official series and how the calendar shows it
FRED_SERIES = {
    "cpi m/m": Series("CPIAUCSL", "mom"), "cpi y/y": Series("CPIAUCNS", "yoy"),
    "core cpi m/m": Series("CPILFESL", "mom"), "core cpi y/y": Series("CPILFENS", "yoy"),
    "ppi m/m": Series("PPIFIS", "mom"), "core pce price index m/m": Series("PCEPILFE", "mom"),
    "core pce price index y/y": Series("PCEPILFE", "yoy"), "pce price index m/m": Series("PCEPI", "mom"),
    "pce price index y/y": Series("PCEPI", "yoy"), "unemployment rate": Series("UNRATE", "level_pct"),
    "non-farm employment change": Series("PAYEMS", "diff_k", 0), "unemployment claims": Series("ICSA", "level_k", 0),
    "retail sales m/m": Series("RSAFS", "mom"), "advance gdp q/q": Series("A191RL1Q225SBEA", "level_pct"),
    "average hourly earnings m/m": Series("CES0500000003", "mom"),
}


class ActualsProvider:
    name = "actuals"
    needs_key = True

    def configured(self) -> bool:
        return False

    def actual(self, title: str, released_at: datetime) -> tuple[str, str] | None:
        """(value as the calendar shows it, where it came from), or None while not available."""
        return None


class FredActuals(ActualsProvider):
    """The released value of a US release, computed from the official FRED series. Only used when FRED shows a NEW
    observation first published on the release day (ET), so last month's number is never shown as this month's."""
    name = "fred"
    url = "https://api.stlouisfed.org/fred/series/observations"

    def __init__(self, env=os.environ, http=None):
        self.key = env.get("FRED_API_KEY", "").strip()
        self.http = http

    def configured(self) -> bool:
        return bool(self.key)

    def _obs(self, sid: str, vintage: date, n: int = 15) -> list[tuple[str, float]]:
        js = _get(self.url, {"series_id": sid, "api_key": self.key, "file_type": "json", "sort_order": "desc",
                             "limit": n, "realtime_start": vintage.isoformat(), "realtime_end": vintage.isoformat()},
                  http=self.http).json()
        if "error_message" in js:
            raise ProviderError(js["error_message"][:200])
        out = []
        for o in js.get("observations", []):
            try:
                out.append((o["date"], float(o["value"])))
            except (KeyError, ValueError):
                continue                                # "." = missing
        return out

    def actual(self, title: str, released_at: datetime) -> tuple[str, str] | None:
        s = FRED_SERIES.get(title.strip().lower())
        if s is None or not self.key:
            return None
        day = released_at.astimezone(NY).date()
        now = self._obs(s.id, day)
        before = self._obs(s.id, day - timedelta(days=1), 2)
        if not now or (before and now[0][0] <= before[0][0]):
            return None                                 # nothing new published that day (yet)
        v = [x[1] for x in now]
        if s.how == "mom" and len(v) >= 2:
            val, unit = 100 * (v[0] / v[1] - 1), "%"
        elif s.how == "yoy" and len(v) >= 13:
            val, unit = 100 * (v[0] / v[12] - 1), "%"
        elif s.how == "level_pct":
            val, unit = v[0], "%"
        elif s.how == "diff_k" and len(v) >= 2:
            val, unit = v[0] - v[1], "K"
        elif s.how == "level_k":
            val, unit = v[0] / 1000, "K"
        else:
            return None
        txt = f"{val:.{s.decimals}f}{unit}"
        return txt, f"FRED {s.id} (observation {now[0][0]}, computed)"


# ======================================================================================== headlines
@dataclass
class Headline:
    title: str
    url: str
    source: str
    published: datetime | None
    summary: str | None = None
    official: bool = False
    meta: dict = field(default_factory=dict)


DEFAULT_FEEDS = [
    ("Federal Reserve", "https://www.federalreserve.gov/feeds/press_all.xml", True),
    ("Federal Reserve speeches", "https://www.federalreserve.gov/feeds/speeches.xml", True),
    ("US BLS", "https://www.bls.gov/feed/bls_latest.rss", True),
    ("US BEA", "https://apps.bea.gov/rss/rss.xml", True),
    ("US Treasury", "https://home.treasury.gov/news/press-releases/feed", True),
    ("ECB", "https://www.ecb.europa.eu/rss/press.html", True),
    ("Bank of England", "https://www.bankofengland.co.uk/rss/news", True),
    ("CNBC Economy", "https://www.cnbc.com/id/20910258/device/rss/rss.html", False),
    ("CNBC Finance", "https://www.cnbc.com/id/10000664/device/rss/rss.html", False),
    ("MarketWatch", "https://feeds.content.dowjones.io/public/rss/mw_topstories", False),
]


def _strip_html(s: str | None) -> str | None:
    if not s:
        return None
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:600] or None


def _when(txt: str | None) -> datetime | None:
    if not txt:
        return None
    txt = txt.strip()
    try:
        d = parsedate_to_datetime(txt)
    except (TypeError, ValueError):
        try:
            d = datetime.fromisoformat(txt.replace("Z", "+00:00"))
        except ValueError:
            return None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def parse_feed(xml: bytes | str, source: str, official: bool) -> list[Headline]:
    """RSS 2.0, RSS 1.0 (RDF) and Atom. Items without a title or link are skipped; a missing date stays None."""
    root = ET.fromstring(xml)
    out = []
    for it in root.iter():
        tag = it.tag.rsplit("}", 1)[-1]
        if tag not in ("item", "entry"):
            continue
        kid = {c.tag.rsplit("}", 1)[-1]: c for c in it}
        title = (kid.get("title").text or "").strip() if kid.get("title") is not None else ""
        link = ""
        if kid.get("link") is not None:
            link = (kid["link"].text or kid["link"].get("href") or "").strip()
        if not link and it.get("{http://www.w3.org/1999/02/22-rdf-syntax-ns#}about"):
            link = it.get("{http://www.w3.org/1999/02/22-rdf-syntax-ns#}about")
        if not title or not link.startswith("http"):
            continue
        when = None
        for k in ("pubDate", "published", "updated", "date"):
            if kid.get(k) is not None and kid[k].text:
                when = _when(kid[k].text)
                if when:
                    break
        desc = None
        for k in ("description", "summary", "content"):
            if kid.get(k) is not None and kid[k].text:
                desc = _strip_html(kid[k].text)
                break
        out.append(Headline(title=re.sub(r"\s+", " ", title)[:390], url=link[:590], source=source, published=when,
                            summary=desc, official=official))
    return out


class NewsProvider:
    name = "news"
    needs_key = False
    url = ""

    def configured(self) -> bool:
        return True

    def fetch(self) -> list[Headline]:
        raise NotImplementedError


class RssFeed(NewsProvider):
    def __init__(self, name: str, url: str, official: bool, http=None):
        self.name, self.url, self.official, self.http = name, url, official, http

    def fetch(self) -> list[Headline]:
        try:
            return parse_feed(_get(self.url, http=self.http).content, self.name, self.official)
        except ET.ParseError as e:
            raise ProviderError(f"not a readable feed ({e})")


class FinnhubNews(NewsProvider):
    name = "Finnhub"
    needs_key = True
    url = "https://finnhub.io/api/v1/news"

    def __init__(self, env=os.environ, http=None):
        self.key, self.http = env.get("FINNHUB_API_KEY", "").strip(), http

    def configured(self) -> bool:
        return bool(self.key)

    def fetch(self) -> list[Headline]:
        out = []
        for cat in ("forex", "general"):
            rows = _get(self.url, {"category": cat, "token": self.key}, http=self.http).json()
            if isinstance(rows, dict):
                raise ProviderError(str(rows.get("error") or rows)[:200])
            for r in rows or []:
                if not r.get("headline") or not str(r.get("url", "")).startswith("http"):
                    continue
                ts = r.get("datetime")
                out.append(Headline(title=r["headline"][:390], url=r["url"][:590],
                                    source=f"{r.get('source') or 'Finnhub'} (via Finnhub)",
                                    published=datetime.fromtimestamp(ts, timezone.utc) if ts else None,
                                    summary=_strip_html(r.get("summary"))))
        return out


def feeds_from_env(env=os.environ, http=None) -> list[NewsProvider]:
    """NEWS_FEEDS=default, or 'off', or name|url|official;... to replace the list."""
    raw = env.get("NEWS_FEEDS", "default").strip()
    feeds: list[NewsProvider] = []
    if raw.lower() not in ("off", "none"):
        rows = DEFAULT_FEEDS if raw.lower() in ("", "default") else [
            (p.split("|")[0], p.split("|")[1], len(p.split("|")) > 2 and p.split("|")[2].strip().lower() in ("1", "true", "official"))
            for p in raw.split(";") if p.count("|") >= 1]
        feeds += [RssFeed(n.strip(), u.strip(), o, http) for n, u, o in rows]
    fh = FinnhubNews(env, http)
    if fh.configured():
        feeds.append(fh)
    return feeds


# ======================================================================================== classifying headlines
TOPICS = [
    ("gold", r"\bgold\b|bullion|xau|precious metal", ["XAUUSD"]),
    ("fed", r"\bfed\b|federal reserve|fomc|powell|rate (cut|hike)|interest rate", ["USD", "XAUUSD"]),
    ("inflation", r"inflation|\bcpi\b|\bpce\b|consumer prices|producer prices", ["USD", "XAUUSD"]),
    ("jobs", r"payroll|jobs report|unemployment|jobless|labor market|labour market", ["USD", "XAUUSD"]),
    ("dollar", r"\bdollar\b|treasur(y|ies)|yields?\b|\bbonds?\b", ["USD", "XAUUSD"]),
    ("central banks", r"\becb\b|bank of england|\bboe\b|bank of japan|\bboj\b|pboc|people's bank", ["EUR", "GBP", "JPY", "CNY"]),
    ("geopolitics", r"\bwar\b|sanction|missile|conflict|invasion|ceasefire|tariff|trade war|attack|nuclear", ["XAUUSD", "USD"]),
    ("growth", r"\bgdp\b|recession|retail sales|\bpmi\b|manufacturing|consumer confidence", ["USD"]),
]
_TOP = [(n, re.compile(rx, re.I), ins) for n, rx, ins in TOPICS]


def classify(title: str, summary: str | None = None, official_source: str = "") -> tuple[str, list[str]]:
    text = f"{title} {summary or ''}"
    cats, ins = [], []
    for n, rx, i in _TOP:
        if rx.search(text):
            cats.append(n)
            ins += [x for x in i if x not in ins]
    if not cats and official_source:
        cats = ["official"]
    return (cats[0] if cats else "markets"), ins
