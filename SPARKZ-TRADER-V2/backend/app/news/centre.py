"""
The news centre: keeps the economic calendar, released values, headlines, analyses and alerts in the database,
refreshes them in the background, says when a source is failing or its data is stale, and feeds the news risk
monitor (app/news/risk.py) that the robots consult. It never places, changes or closes a trade.

Refresh (seconds, configurable): calendar 900, released values 120 (only for events whose time has passed and that
have no actual yet, up to 2 days), headlines 300, alerts 20. Stale: calendar older than 3 h, headlines older than
1 h (or never loaded) - shown on the page, and the risk monitor says so.
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.news import gold_notes
from app.news.models import (EconomicEvent, EventHistory, FinancialNews, NewsAlert, NewsAnalysis, NewsPreference,
                             NewsSource)
from app.news.providers import (CalEvent, FredActuals, calendar_from_env, classify, family_of, feeds_from_env)

log = logging.getLogger(__name__)

CAL_STALE = timedelta(hours=3)
NEWS_STALE = timedelta(hours=1)
GOLD_FAMILIES = set(gold_notes.NOTES)
FAMILY_GROUPS = {"fomc": {"fomc_rate", "fomc_press"}, "fomc_minutes": {"fomc_minutes"}, "fed_speech": {"fed_speech"},
                 "cpi": {"cpi", "core_cpi"}, "nfp": {"nfp", "unemployment", "earnings"}, "pce": {"pce", "core_pce"},
                 "ppi": {"ppi"}, "claims": {"claims"}, "gdp": {"gdp"}, "retail": {"retail"},
                 "ism": {"ism_mfg", "ism_svc"}, "ecb": {"ecb"}, "boe": {"boe"}, "boj": {"boj"}, "pboc": {"pboc"}}


def utc(d: datetime | None) -> datetime | None:
    if d is None:
        return None
    return d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d.astimezone(timezone.utc)


def iso(d: datetime | None) -> str | None:
    d = utc(d)
    return d.isoformat() if d else None


def group_of(family: str | None) -> str | None:
    return next((g for g, fams in FAMILY_GROUPS.items() if family in fams), None)


# ======================================================================================== numbers
_NUM = re.compile(r"^\s*([<>]?)(-?\d+(?:[.,]\d+)?)\s*([%KMBT]?)\s*$", re.I)
_SCALE = {"": 1, "%": 1, "K": 1e3, "M": 1e6, "B": 1e9, "T": 1e12}


def parse_value(v: str | None) -> tuple[float, str] | None:
    """'0.3%' -> (0.3, '%'); '143K' -> (143000, 'K'); anything else -> None (never guessed)."""
    if not v:
        return None
    m = _NUM.match(str(v))
    if not m:
        return None
    unit = m.group(3).upper()
    return float(m.group(2).replace(",", ".")) * _SCALE[unit], unit


def compare(actual: str | None, forecast: str | None, previous: str | None, family: str | None) -> dict:
    """Actual vs forecast and previous, and what that has TENDED to mean for the dollar and gold (rule-based)."""
    a, f, p = parse_value(actual), parse_value(forecast), parse_value(previous)
    out: dict = {"actual": actual, "forecast": forecast, "previous": previous, "vs_forecast": None,
                 "vs_previous": None, "surprise": False, "reading": None}
    if a is None:
        out["reading"] = "Not released yet, or the actual value is not available from SPARKZ's sources."
        return out
    if f is not None and a[1] == f[1]:
        d = a[0] - f[0]
        tol = 1e-9 if a[1] in ("%", "") else 0.5 * _SCALE.get(a[1], 1)
        out["vs_forecast"] = "in line" if abs(d) <= tol else ("above" if d > 0 else "below")
        out["diff_vs_forecast"] = round(d / _SCALE.get(a[1], 1), 4)
        big = max(abs(f[0]) * 0.15, (0.15 if a[1] == "%" else 0.0) * _SCALE.get(a[1], 1))
        out["surprise"] = abs(d) >= big and abs(d) > tol
    if p is not None and a[1] == p[1]:
        d = a[0] - p[0]
        out["vs_previous"] = "unchanged" if abs(d) < 1e-9 else ("higher" if d > 0 else "lower")
    note = gold_notes.note_for(family)
    if out["vs_forecast"] in ("above", "below") and note and note.get("higher_is"):
        hawkish = (out["vs_forecast"] == "above") == (note["higher_is"] == "hawkish")
        if family in ("ecb", "boe", "boj", "pboc"):
            out["reading"] = (f"{'Above' if out['vs_forecast'] == 'above' else 'Below'} expectations for "
                              f"{note['name']}: see the notes below for how this has tended to move the dollar.")
        else:
            out["reading"] = (f"{out['vs_forecast'].capitalize()} expectations. For this release that has tended to "
                              + ("point to a FIRMER dollar and higher yields - historically a headwind for gold."
                                 if hawkish else
                                 "point to a SOFTER dollar and lower yields - historically supportive for gold.")
                              + " Confirm with price: details, revisions and what was already priced in can change "
                                "the reaction.")
    elif out["vs_forecast"] == "in line":
        out["reading"] = ("In line with expectations: the headline itself is not a surprise; details, revisions and "
                          "other releases at the same time can still move the market.")
    else:
        out["reading"] = "Released. No comparable forecast is available, so it cannot be called above or below expectations."
    return out


# ======================================================================================== preferences
DEFAULT_PREFS = {
    "display": {"timezone": "Africa/Lagos"},
    "alerts": {"enabled": True, "offsets": [60, 30, 15, 5, 0], "high_impact": True, "fomc": True, "cpi": True,
               "nfp": True, "pce": True, "surprises": True, "geopolitics": False, "breaking": False,
               "currencies": ["USD"], "telegram": False},
    "policy": {"enabled": True, "restrict_impacts": ["High"], "before": 30, "after": 30, "caution": True,
               "caution_before": 120, "caution_after": 60, "caution_risk_scale": 0.5, "scalper_waits_in_caution": True,
               "if_calendar_unavailable": "allow",
               "events": {"fomc": {"before": 60, "after": 90}, "cpi": {"before": 45, "after": 45},
                          "nfp": {"before": 45, "after": 45}, "pce": {"before": 30, "after": 30}},
               "disabled": []},
}


def _policy_from_env(env) -> dict:
    p = {k: (dict(v) if isinstance(v, dict) else list(v) if isinstance(v, list) else v)
         for k, v in DEFAULT_PREFS["policy"].items()}
    p["events"] = {k: dict(v) for k, v in DEFAULT_PREFS["policy"]["events"].items()}
    p["enabled"] = env.get("NEWS_FILTER", "on").strip().lower() not in ("off", "0", "false", "no")
    for key, field in (("NEWS_MINUTES_BEFORE", "before"), ("NEWS_MINUTES_AFTER", "after"),
                       ("NEWS_CAUTION_BEFORE", "caution_before"), ("NEWS_CAUTION_AFTER", "caution_after")):
        try:
            if env.get(key):
                p[field] = max(0, min(720, int(env[key])))
        except ValueError:
            pass
    if env.get("NEWS_IMPACT"):
        p["restrict_impacts"] = [x.strip().title() for x in env["NEWS_IMPACT"].split(",") if x.strip()] or ["High"]
    try:
        if env.get("NEWS_CAUTION_RISK_SCALE"):
            p["caution_risk_scale"] = max(0.0, min(1.0, float(env["NEWS_CAUTION_RISK_SCALE"])))
    except ValueError:
        pass
    if env.get("NEWS_CAUTION", "").strip().lower() in ("off", "0", "false", "no"):
        p["caution"] = False
    return p


def validate_prefs(name: str, value: dict) -> dict:
    """Checked before saving; raises ValueError with a readable reason."""
    from zoneinfo import ZoneInfo
    base = DEFAULT_PREFS.get(name)
    if base is None:
        raise ValueError(f"unknown preference group {name!r}")
    if not isinstance(value, dict):
        raise ValueError("expected an object")
    v = {k: value[k] for k in value if k in base}
    if name == "display" and "timezone" in v:
        try:
            ZoneInfo(str(v["timezone"]))
        except Exception:
            raise ValueError(f"unknown timezone {v['timezone']!r} (use a name like Africa/Lagos)")
    if name == "alerts":
        if "offsets" in v:
            offs = sorted({int(x) for x in v["offsets"]}, reverse=True)
            if any(x not in (60, 30, 15, 5, 0) for x in offs):
                raise ValueError("alert timings are 60, 30, 15, 5 minutes before and 0 (at the release)")
            v["offsets"] = offs
        if "currencies" in v:
            v["currencies"] = [c.upper() for c in v["currencies"] if re.fullmatch(r"[A-Za-z]{3}", str(c))]
        for k in ("enabled", "high_impact", "fomc", "cpi", "nfp", "pce", "surprises", "geopolitics", "breaking", "telegram"):
            if k in v:
                v[k] = bool(v[k])
    if name == "policy":
        for k in ("before", "after", "caution_before", "caution_after"):
            if k in v:
                v[k] = int(v[k])
                if not 0 <= v[k] <= 720:
                    raise ValueError(f"{k}: 0 to 720 minutes")
        if "caution_risk_scale" in v:
            v["caution_risk_scale"] = float(v["caution_risk_scale"])
            if not 0 <= v["caution_risk_scale"] <= 1:
                raise ValueError("caution risk scale: 0 to 1 (0.5 = half the normal risk); it can only lower risk")
        if "restrict_impacts" in v:
            v["restrict_impacts"] = [x for x in (str(i).title() for i in v["restrict_impacts"]) if x in ("High", "Medium", "Low")]
        if "events" in v:
            ev = {}
            for g, w in (v["events"] or {}).items():
                if g not in FAMILY_GROUPS:
                    raise ValueError(f"unknown event group {g!r}")
                ev[g] = {k: int(w[k]) for k in ("before", "after") if k in w and 0 <= int(w[k]) <= 720}
            v["events"] = ev
        if "disabled" in v:
            v["disabled"] = [g for g in v["disabled"] if g in FAMILY_GROUPS]
        if "if_calendar_unavailable" in v and v["if_calendar_unavailable"] not in ("allow", "caution", "restrict"):
            raise ValueError("if_calendar_unavailable: allow, caution or restrict")
        for k in ("enabled", "caution", "scalper_waits_in_caution"):
            if k in v:
                v[k] = bool(v[k])
    return v


# ======================================================================================== the centre
class NewsCentre:
    def __init__(self, Session, env=os.environ, calendar=None, actuals=None, feeds=None, ai=None,
                 clock=lambda: datetime.now(timezone.utc), volatility_fn=None):
        self.Session, self.env, self.clock = Session, env, clock
        self.calendar = calendar if calendar is not None else calendar_from_env(env)
        self.actuals = actuals if actuals is not None else FredActuals(env)
        self.feeds = feeds if feeds is not None else feeds_from_env(env)
        if ai is None:
            from app.news.ai import NewsAI
            ai = NewsAI(env)
        self.ai = ai
        self.volatility_fn = volatility_fn
        self.notify = None                       # (text) -> None: Telegram, when the alert preference asks
        self.lock = threading.RLock()
        self._last: dict[str, float] = {}
        self._vol: tuple[float, dict | None] = (0.0, None)
        self._sentiment: dict | None = None
        self.every = {"calendar": 900, "actuals": 120, "news": 300, "alerts": 20, "ai": 300, "sentiment": 3600}
        self._env_policy = _policy_from_env(env)
        self._thread = None
        self._stop = False
        self._register_sources()

    # ------------------------------------------------------------------ sources
    def _register_sources(self) -> None:
        rows = [(self.calendar.name, "calendar", self.calendar.url, self.calendar.needs_key, self.calendar.configured()),
                (self.actuals.name, "actuals", getattr(self.actuals, "url", ""), True, self.actuals.configured()),
                ("anthropic", "ai", "https://api.anthropic.com", True, self.ai.available()[0] or self.ai.has_key)]
        rows += [(f.name, "news", f.url, f.needs_key, f.configured()) for f in self.feeds]
        with self.Session() as s:
            for name, kind, url, needs, conf in rows:
                src = s.scalar(select(NewsSource).where(NewsSource.name == name))
                if src is None:
                    src = NewsSource(name=name, kind=kind)
                    s.add(src)
                src.url, src.needs_key, src.configured = url, needs, conf
            s.commit()

    def _mark(self, name: str, ok: bool, items: int = 0, error: str | None = None) -> None:
        with self.Session() as s:
            src = s.scalar(select(NewsSource).where(NewsSource.name == name))
            if src is None:
                return
            now = self.clock()
            if ok:
                src.last_success, src.items_last = now, items
            else:
                src.last_error, src.last_error_at = (error or "failed")[:500], now
            s.commit()

    def sources(self) -> list[dict]:
        now = self.clock()
        with self.Session() as s:
            out = []
            for x in s.scalars(select(NewsSource).order_by(NewsSource.kind, NewsSource.name)):
                ok_at, err_at = utc(x.last_success), utc(x.last_error_at)
                limit = CAL_STALE if x.kind == "calendar" else NEWS_STALE
                state = ("not configured" if x.needs_key and not x.configured else
                         "never loaded" if ok_at is None and err_at is None else
                         "failing" if err_at and (ok_at is None or err_at > ok_at) else
                         "stale" if ok_at and now - ok_at > limit and x.kind in ("calendar", "news") else "ok")
                out.append({"name": x.name, "kind": x.kind, "url": x.url, "needs_key": x.needs_key,
                            "configured": x.configured, "last_success": iso(ok_at), "last_error": x.last_error,
                            "last_error_at": iso(err_at), "items_last": x.items_last, "state": state})
            return out

    def calendar_state(self) -> dict:
        src = next((x for x in self.sources() if x["kind"] == "calendar"), None)
        ok = src and src["last_success"]
        stale = not ok or self.clock() - datetime.fromisoformat(src["last_success"]) > CAL_STALE
        return {"source": src["name"] if src else None, "last_success": src["last_success"] if src else None,
                "stale": bool(stale), "error": src["last_error"] if src and src["state"] == "failing" else None,
                "state": src["state"] if src else "missing"}

    # ------------------------------------------------------------------ preferences
    def prefs(self) -> dict:
        out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in DEFAULT_PREFS.items()}
        out["policy"] = dict(self._env_policy)
        with self.Session() as s:
            for p in s.scalars(select(NewsPreference)):
                if p.name in out:
                    out[p.name] = {**out[p.name], **(p.value or {})}
        return out

    def set_prefs(self, name: str, value: dict) -> dict:
        v = validate_prefs(name, value)
        with self.Session() as s:
            row = s.scalar(select(NewsPreference).where(NewsPreference.name == name))
            if row is None:
                row = NewsPreference(name=name, value={}, updated_at=self.clock())
                s.add(row)
            row.value, row.updated_at = {**(row.value or {}), **v}, self.clock()
            s.commit()
        return self.prefs()[name]

    # ------------------------------------------------------------------ calendar
    def refresh_calendar(self) -> int:
        try:
            evs = self.calendar.fetch()
        except Exception as e:
            self._mark(self.calendar.name, False, error=f"{type(e).__name__}: {e}"[:300])
            return 0
        n = self.store_events(evs)
        self._mark(self.calendar.name, True, items=len(evs))
        return n

    def store_events(self, evs: list[CalEvent]) -> int:
        """Insert new events, update changed ones (every change kept in news_event_history). Returns rows changed."""
        now, changed = self.clock(), 0
        seen: set[str] = set()
        with self.lock, self.Session() as s:
            for ev in evs:
                if not ev.title or not ev.currency or ev.key in seen:
                    continue
                seen.add(ev.key)
                row = s.scalar(select(EconomicEvent).where(EconomicEvent.key == ev.key))
                if row is None:                     # rescheduled? the same release within 36 h under a new time
                    norm = ev.key.split("|", 2)[2]
                    cands = s.scalars(select(EconomicEvent).where(
                        EconomicEvent.currency == ev.currency,
                        EconomicEvent.time.between(ev.time - timedelta(hours=36), ev.time + timedelta(hours=36))))
                    row = next((c for c in cands if c.key.split("|", 2)[2] == norm), None)
                    if row is not None:
                        s.add(EventHistory(event_id=row.id, field="time", old=iso(row.time), new=iso(ev.time),
                                           source=ev.source, at=now))
                        row.time, row.key = ev.time, ev.key
                        changed += 1
                if row is None:
                    row = EconomicEvent(key=ev.key, title=ev.title, country=ev.country, currency=ev.currency,
                                        time=ev.time, all_day=ev.all_day, impact=ev.impact, forecast=ev.forecast,
                                        previous=ev.previous, actual=ev.actual,
                                        actual_source=ev.source if ev.actual else None,
                                        family=family_of(ev.title, ev.currency), source=ev.source, first_seen=now,
                                        updated_at=now)
                    s.add(row)
                    changed += 1
                    continue
                for f in ("forecast", "previous", "actual", "impact"):
                    new = getattr(ev, f)
                    if new is not None and new != getattr(row, f):
                        s.flush()
                        s.add(EventHistory(event_id=row.id, field=f, old=getattr(row, f), new=new, source=ev.source,
                                           at=now))
                        setattr(row, f, new)
                        if f == "actual":
                            row.actual_source = ev.source
                        row.updated_at = now
                        changed += 1
            s.commit()
        return changed

    def refresh_actuals(self) -> int:
        if not self.actuals.configured():
            return 0
        now, got = self.clock(), 0
        with self.Session() as s:
            due = list(s.scalars(select(EconomicEvent).where(
                EconomicEvent.actual.is_(None), EconomicEvent.currency == "USD",
                EconomicEvent.time <= now, EconomicEvent.time >= now - timedelta(days=2))))
        for ev in due:
            try:
                res = self.actuals.actual(ev.title, utc(ev.time))
            except Exception as e:
                self._mark(self.actuals.name, False, error=f"{type(e).__name__}: {e}"[:300])
                return got
            if res is None:
                continue
            val, src = res
            with self.lock, self.Session() as s:
                row = s.get(EconomicEvent, ev.id)
                if row.actual is None:
                    s.add(EventHistory(event_id=row.id, field="actual", old=None, new=val, source=src, at=now))
                    row.actual, row.actual_source, row.updated_at = val, src, now
                    s.commit()
                    got += 1
        self._mark(self.actuals.name, True, items=got)
        return got

    # ------------------------------------------------------------------ headlines
    def refresh_news(self) -> int:
        added = 0
        for f in self.feeds:
            try:
                items = f.fetch()
            except Exception as e:
                self._mark(f.name, False, error=f"{type(e).__name__}: {e}"[:300])
                continue
            added += self.store_headlines(items)
            self._mark(f.name, True, items=len(items))
        return added

    def store_headlines(self, items) -> int:
        now, added = self.clock(), 0
        with self.lock, self.Session() as s:
            known = set(s.scalars(select(FinancialNews.url).where(FinancialNews.url.in_([h.url for h in items]))))
            for h in items:
                if h.url in known:
                    continue
                known.add(h.url)
                if h.published and h.published > now + timedelta(hours=1):
                    h.published = None              # a date in the future is not trusted
                cat, ins = classify(h.title, h.summary, h.source if h.official else "")
                s.add(FinancialNews(url=h.url, title=h.title, source=h.source, official=h.official,
                                    published_at=h.published, fetched_at=now, summary=h.summary, category=cat,
                                    instruments=ins))
                added += 1
            s.commit()
        return added

    # ------------------------------------------------------------------ reading
    def event_dict(self, e: EconomicEvent, with_notes: bool = False) -> dict:
        now = self.clock()
        t = utc(e.time)
        d = {"id": e.id, "key": e.key, "title": e.title, "country": e.country, "currency": e.currency,
             "time": iso(t), "all_day": e.all_day, "impact": e.impact, "forecast": e.forecast,
             "previous": e.previous, "actual": e.actual, "actual_source": e.actual_source, "family": e.family,
             "group": group_of(e.family), "source": e.source, "gold_relevant": e.family in GOLD_FAMILIES
             or (e.currency == "USD" and e.impact == "High"),
             "status": "released" if e.actual else ("due" if t <= now else "upcoming"),
             "seconds_to": int((t - now).total_seconds())}
        if d["status"] == "due":
            d["status_text"] = ("released - actual not available from SPARKZ's sources" if not self.actuals.configured()
                                or e.family is None else "released - waiting for the actual value")
        d["comparison"] = compare(e.actual, e.forecast, e.previous, e.family) if t <= now else None
        if with_notes:
            d["notes"] = gold_notes.note_for(e.family)
        return d

    def events(self, start: datetime, end: datetime, impacts: list[str] | None = None,
               currencies: list[str] | None = None, limit: int = 400) -> list[dict]:
        with self.Session() as s:
            q = select(EconomicEvent).where(EconomicEvent.time >= start, EconomicEvent.time < end)
            if impacts:
                q = q.where(EconomicEvent.impact.in_(impacts))
            if currencies:
                q = q.where(EconomicEvent.currency.in_(currencies))
            return [self.event_dict(e) for e in s.scalars(q.order_by(EconomicEvent.time).limit(limit))]

    def event_detail(self, event_id: int) -> dict | None:
        with self.Session() as s:
            e = s.get(EconomicEvent, event_id)
            if e is None:
                return None
            d = self.event_dict(e, with_notes=True)
            d["history"] = [{"field": h.field, "old": h.old, "new": h.new, "source": h.source, "at": iso(h.at)}
                            for h in s.scalars(select(EventHistory).where(EventHistory.event_id == e.id)
                                               .order_by(EventHistory.at))]
            a = s.scalars(select(NewsAnalysis).where(NewsAnalysis.event_id == e.id)
                          .order_by(NewsAnalysis.created_at.desc())).first()
            d["analysis"] = None if a is None else {"stage": a.stage, "engine": a.engine, "basis": a.basis,
                                                    "content": a.content, "created_at": iso(a.created_at)}
            return d

    def headlines(self, limit: int = 60, category: str | None = None, instrument: str | None = None) -> list[dict]:
        with self.Session() as s:
            q = select(FinancialNews)
            if category:
                q = q.where(FinancialNews.category == category)
            rows = s.scalars(q.order_by(FinancialNews.published_at.desc().nulls_last(),
                                        FinancialNews.fetched_at.desc()).limit(limit * 3 if instrument else limit))
            out = []
            for n in rows:
                if instrument and instrument not in (n.instruments or []):
                    continue
                out.append({"id": n.id, "title": n.title, "url": n.url, "source": n.source, "official": n.official,
                            "published_at": iso(n.published_at), "fetched_at": iso(n.fetched_at),
                            "time_known": n.published_at is not None, "summary": n.summary, "category": n.category,
                            "instruments": n.instruments or [],
                            "kind": "official release" if n.official else "news report"})
                if len(out) >= limit:
                    break
            return out

    # ------------------------------------------------------------------ AI
    def analyse(self, event_id: int, force: bool = False) -> dict:
        d = self.event_detail(event_id)
        if d is None:
            raise LookupError("no such event")
        stage = "post" if d["actual"] else "pre"
        basis = f"forecast={d['forecast']}|previous={d['previous']}|actual={d['actual']}"
        a = d.get("analysis")
        if a and a["basis"] == basis and a["engine"] != "rules" and not force:
            return a
        heads = self.headlines(15, instrument="XAUUSD")
        content = self.ai.analyse_event(d, d.get("notes"), heads)
        engine = content.pop("_model", self.ai.model)
        with self.Session() as s:
            s.add(NewsAnalysis(event_id=event_id, stage=stage, basis=basis, engine=engine, content=content,
                               created_at=self.clock()))
            s.commit()
        return self.event_detail(event_id)["analysis"]

    def auto_ai(self) -> None:
        """High-impact USD / gold events: one analysis in the 24 h before, one after the actual arrives."""
        if not self.ai.available()[0]:
            return
        now = self.clock()
        for e in self.events(now - timedelta(hours=12), now + timedelta(hours=24), ["High"], ["USD"]):
            d = self.event_detail(e["id"])
            stage = "post" if d["actual"] else "pre"
            if d["analysis"] and d["analysis"]["stage"] == stage:
                continue
            try:
                self.analyse(e["id"])
            except Exception as ex:
                log.info("news AI: %s", ex)
                return

    def sentiment(self, refresh: bool = False) -> dict:
        ok, why = self.ai.available()
        if self._sentiment and not refresh:
            return self._sentiment
        heads = self.headlines(40, instrument="XAUUSD")
        if not heads:
            return {"available": False, "why": "no gold-related headlines loaded yet"}
        if not ok:
            return {"available": False, "why": why, "headlines": len(heads)}
        try:
            r = self.ai.sentiment(heads)
        except Exception as e:
            return {"available": False, "why": str(e)}
        model = r.pop("_model", self.ai.model)
        self._sentiment = {"available": True, **r, "engine": model, "created_at": iso(self.clock()),
                           "headlines": len(heads), "label": "AI analysis of headlines - not a forecast",
                           "cited": [heads[i - 1] for i in r.get("headlines_used", []) if 0 < i <= len(heads)]}
        with self.Session() as s:
            s.add(NewsAnalysis(stage="sentiment", basis=f"{len(heads)} headlines", engine=model, content=self._sentiment,
                               created_at=self.clock()))
            s.commit()
        return self._sentiment

    # ------------------------------------------------------------------ alerts
    def _alert(self, dedupe: str, kind: str, title: str, text: str, level: str = "info", event_id=None,
               minutes=None) -> bool:
        with self.lock, self.Session() as s:
            if s.scalar(select(NewsAlert.id).where(NewsAlert.dedupe == dedupe)) is not None:
                return False
            s.add(NewsAlert(dedupe=dedupe, kind=kind, title=title[:200], text=text, level=level, event_id=event_id,
                            minutes_before=minutes, created_at=self.clock()))
            s.commit()
        p = self.prefs()["alerts"]
        if p.get("telegram") and self.notify is not None:
            try:
                self.notify(f"📰 {title}\n{text}")
            except Exception:
                pass
        return True

    def _wanted(self, e: dict, p: dict) -> bool:
        g = e["group"]
        if p.get("fomc") and g in ("fomc", "fomc_minutes"):
            return True
        if p.get("cpi") and g == "cpi" or p.get("nfp") and g == "nfp" or p.get("pce") and g == "pce":
            return True
        return bool(p.get("high_impact") and e["impact"] == "High" and e["currency"] in (p.get("currencies") or ["USD"]))

    def run_alerts(self) -> int:
        p = self.prefs()["alerts"]
        if not p.get("enabled"):
            return 0
        now, made = self.clock(), 0
        for e in self.events(now - timedelta(hours=6), now + timedelta(hours=2)):
            if not self._wanted(e, p):
                continue
            t = datetime.fromisoformat(e["time"])
            for m in p.get("offsets", []):
                if m > 0 and t - timedelta(minutes=m) <= now < min(t, t - timedelta(minutes=m) + timedelta(minutes=5)):
                    made += self._alert(f"{e['id']}|before|{m}", "before", f"{e['title']} ({e['currency']}) in {m} min",
                                        f"{e['impact']} impact. Forecast {e['forecast'] or 'n/a'}, previous "
                                        f"{e['previous'] or 'n/a'}. Expect wider spreads and fast moves around the release.",
                                        "high" if m <= 15 else "warning", e["id"], m)
            if 0 in p.get("offsets", []) and t <= now < t + timedelta(minutes=30):
                made += self._alert(f"{e['id']}|released", "released", f"{e['title']} ({e['currency']}): released",
                                    f"Actual {e['actual'] or 'not available yet from SPARKZ sources'}; forecast "
                                    f"{e['forecast'] or 'n/a'}; previous {e['previous'] or 'n/a'}.", "high", e["id"], 0)
            c = e.get("comparison") or {}
            if e["actual"] and t <= now < t + timedelta(hours=6):
                made += self._alert(f"{e['id']}|actual", "actual", f"{e['title']}: actual {e['actual']}",
                                    f"{(c.get('vs_forecast') or 'no comparable forecast').capitalize()}"
                                    f"{' expectations' if c.get('vs_forecast') in ('above', 'below') else ''}. "
                                    f"{c.get('reading') or ''}", "warning", e["id"])
                if p.get("surprises") and c.get("surprise"):
                    made += self._alert(f"{e['id']}|surprise", "surprise", f"Surprise: {e['title']} {c['vs_forecast']} forecast",
                                        f"Actual {e['actual']} vs forecast {e['forecast']}. {c.get('reading') or ''}",
                                        "high", e["id"])
        if p.get("geopolitics") or p.get("breaking"):
            for h in self.headlines(30):
                pub = datetime.fromisoformat(h["published_at"]) if h["published_at"] else None
                if pub is None or now - pub > timedelta(minutes=45):
                    continue
                if (p.get("geopolitics") and h["category"] == "geopolitics") or \
                        (p.get("breaking") and h["official"] and h["category"] in ("fed", "central banks", "official")):
                    made += self._alert(f"news|{h['id']}", "headline", h["title"],
                                        f"{h['source']} ({h['kind']}). {h['url']}", "info")
        return made

    def alerts(self, limit: int = 50) -> list[dict]:
        with self.Session() as s:
            return [{"id": a.id, "kind": a.kind, "title": a.title, "text": a.text, "level": a.level,
                     "event_id": a.event_id, "minutes_before": a.minutes_before, "created_at": iso(a.created_at),
                     "read": a.read} for a in s.scalars(select(NewsAlert).order_by(NewsAlert.created_at.desc())
                                                       .limit(limit))]

    def mark_read(self, ids: list[int] | None = None) -> None:
        with self.Session() as s:
            q = select(NewsAlert).where(NewsAlert.read.is_(False))
            if ids:
                q = q.where(NewsAlert.id.in_(ids))
            for a in s.scalars(q):
                a.read = True
            s.commit()

    # ------------------------------------------------------------------ volatility (real gold candles)
    def volatility(self) -> dict:
        at, cached = self._vol
        if time.time() - at < 60 and cached is not None:
            return cached
        out = {"available": False, "why": "no gold price feed"}
        if self.volatility_fn is not None:
            try:
                out = self.volatility_fn() or out
            except Exception as e:
                out = {"available": False, "why": f"{type(e).__name__}"}
        self._vol = (time.time(), out)
        return out

    # ------------------------------------------------------------------ overview
    def overview(self) -> dict:
        now = self.clock()
        day_end = now + timedelta(hours=24)
        upcoming = self.events(now - timedelta(minutes=30), now + timedelta(days=8), ["High"])
        nxt = next((e for e in upcoming if e["seconds_to"] > -60), None)
        today = self.events(now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(hours=12), day_end)
        return {"now": iso(now), "calendar": self.calendar_state(),
                "upcoming_high": [e for e in upcoming if e["seconds_to"] > 0][:12],
                "next_major": nxt,
                "today_count": len([e for e in today if e["seconds_to"] > -12 * 3600]),
                "today_high": len([e for e in today if e["impact"] == "High" and e["seconds_to"] > -12 * 3600]),
                "sentiment": self._sentiment or {"available": False, "why": self.ai.available()[1]
                                                 if not self.ai.available()[0] else "not generated yet"},
                "volatility": self.volatility(), "ai": dict(zip(("available", "why"), self.ai.available())),
                "unread_alerts": sum(1 for a in self.alerts(100) if not a["read"])}

    # ------------------------------------------------------------------ loop
    def tick(self, force: bool = False, parts: tuple | None = None) -> None:
        now = time.time()

        def due(k):
            if force or now - self._last.get(k, 0) >= self.every[k]:
                self._last[k] = now
                return True
            return False
        for k, f in (("calendar", self.refresh_calendar), ("actuals", self.refresh_actuals),
                     ("news", self.refresh_news), ("alerts", self.run_alerts), ("ai", self.auto_ai),
                     ("sentiment", lambda: self.sentiment(refresh=True))):
            if (parts is None or k in parts) and due(k):
                try:
                    f()
                except Exception as e:                       # one part never stops the others
                    log.warning("news centre %s: %s", k, e)

    def start(self, every: float = 10.0) -> None:
        if self._thread is not None:
            return
        self._stop = False

        def loop():
            while not self._stop:
                self.tick()
                time.sleep(every)
        self._thread = threading.Thread(target=loop, daemon=True, name="news-centre")
        self._thread.start()

    def stop(self) -> None:
        self._stop = True
        self._thread = None
