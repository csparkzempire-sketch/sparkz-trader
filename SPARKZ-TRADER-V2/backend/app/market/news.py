"""
News filter: no NEW trade around high-impact economic news (US jobs report, interest-rate decisions, CPI, ...) for
the currencies a market depends on; spreads widen and prices jump then. Closing is never blocked.

The calendar is the free weekly export at NEWS_CALENDAR_URL (default: Fair Economy / Forex Factory,
https://nfs.faireconomy.media/ff_calendar_thisweek.json; no account), read at most once an hour. If it cannot be
read, the filter blocks nothing and says so (dashboard: Multi-market robot page): it never stops trading because of
its own failure.

  NEWS_FILTER=on|off            (default on)
  NEWS_MINUTES_BEFORE=30        a new trade waits this long before an event...
  NEWS_MINUTES_AFTER=30         ...and this long after it
  NEWS_IMPACT=High              High, or High,Medium

Currencies per market: a currency pair's two currencies (EURJPY: EUR and JPY); gold, silver, oil, Bitcoin, Ethereum,
US indices: USD; DAX: EUR; FTSE: GBP; Nikkei: JPY.
"""

from __future__ import annotations

import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone

DEFAULT_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
CURRENCIES = {"USD", "EUR", "GBP", "JPY", "CHF", "CAD", "AUD", "NZD", "CNY"}
USD_MARKETS = ("XAU", "XAG", "GOLD", "SILVER", "BTC", "ETH", "XRP", "SOL", "LTC", "OIL", "WTI", "BRENT", "UKOIL", "USOIL",
               "US30", "US500", "USTEC", "NAS", "SPX", "DJ", "USA500", "USATECH", "NGAS", "XNG", "LIGHTCMD", "BRENTCMD")


def currencies_of(symbol: str) -> set[str]:
    s = re.sub(r"[^A-Z0-9]", "", symbol.upper())
    if len(s) >= 6 and s[:3] in CURRENCIES and s[3:6] in CURRENCIES:
        return {s[:3], s[3:6]}
    if s.startswith(("DE30", "DE40", "GER", "DAX", "EU50", "STOXX")):
        return {"EUR"}
    if s.startswith(("UK100", "FTSE")):
        return {"GBP"}
    if s.startswith(("JP225", "JPN", "NIKKEI")):
        return {"JPY"}
    if s.startswith(USD_MARKETS) or s.endswith("USD"):
        return {"USD"}
    return {"USD"}                                    # most other CFDs and US stocks are priced in dollars


def parse(events: list) -> list[dict]:
    """The calendar export -> [{"time": aware datetime, "currency", "impact", "title"}], unreadable rows skipped."""
    out = []
    for e in events or []:
        try:
            t = datetime.fromisoformat(str(e["date"]).replace("Z", "+00:00"))
            if t.tzinfo is None:
                t = t.replace(tzinfo=timezone.utc)
            out.append({"time": t.astimezone(timezone.utc), "currency": str(e.get("country", "")).upper(),
                        "impact": str(e.get("impact", "")).strip().title(), "title": str(e.get("title", ""))[:80]})
        except Exception:
            continue
    return sorted(out, key=lambda x: x["time"])


class NewsFilter:
    def __init__(self, env=os.environ, fetch=None, clock=lambda: datetime.now(timezone.utc), refresh_seconds=3600):
        self.enabled = env.get("NEWS_FILTER", "on").strip().lower() not in ("off", "0", "false", "no")
        self.url = env.get("NEWS_CALENDAR_URL", DEFAULT_URL).strip() or DEFAULT_URL

        def minutes(key, default):
            try:
                return max(0, min(720, int(env.get(key, default))))
            except ValueError:
                return default
        self.before, self.after = minutes("NEWS_MINUTES_BEFORE", 30), minutes("NEWS_MINUTES_AFTER", 30)
        self.impacts = {x.strip().title() for x in env.get("NEWS_IMPACT", "High").split(",") if x.strip()} or {"High"}
        self.fetch = fetch or self._fetch
        self.clock, self.refresh_seconds = clock, refresh_seconds
        self.events: list[dict] = []
        self.loaded_at: float | None = None
        self.error: str | None = None
        self.lock = threading.Lock()

    def _fetch(self) -> list:
        import httpx

        r = httpx.get(self.url, headers={"User-Agent": "Mozilla/5.0"}, timeout=20)
        r.raise_for_status()
        return r.json()

    def refresh(self, force: bool = False) -> None:
        with self.lock:
            fresh = self.loaded_at is not None and time.time() - self.loaded_at < self.refresh_seconds
            failed_recently = self.error is not None and self.loaded_at is not None and time.time() - self.loaded_at < 600
            if (fresh and self.error is None or failed_recently) and not force:
                return
            try:
                ev = parse(self.fetch())
                self.events, self.error = ev, None if ev else "the calendar was empty"
            except Exception as e:
                self.error = f"calendar not available ({type(e).__name__}); the news filter blocks nothing until it is"
            self.loaded_at = time.time()

    def blocking(self, symbol: str, now: datetime | None = None) -> dict | None:
        """The event that blocks a new trade on `symbol` now, or None."""
        if not self.enabled:
            return None
        self.refresh()
        now = now or self.clock()
        cur = currencies_of(symbol)
        for e in self.events:
            if e["impact"] in self.impacts and e["currency"] in cur and \
                    e["time"] - timedelta(minutes=self.before) <= now <= e["time"] + timedelta(minutes=self.after):
                return e
        return None

    def check(self, symbol: str, now: datetime | None = None) -> str | None:
        e = self.blocking(symbol, now)
        if e is None:
            return None
        when = (e["time"] - (now or self.clock())).total_seconds() / 60
        rel = f"in {when:.0f} min" if when >= 0 else f"{-when:.0f} min ago"
        return (f"news filter: {e['impact'].lower()}-impact {e['currency']} news {rel} ({e['title']}, "
                f"{e['time']:%H:%M} UTC); no new {symbol} trade from {self.before} min before to {self.after} min after")

    def upcoming(self, symbols: list[str], hours: int = 48) -> list[dict]:
        if not self.enabled:
            return []
        self.refresh()
        now = self.clock()
        cur = set().union(*[currencies_of(s) for s in symbols]) if symbols else {"USD"}
        return [{**e, "time": e["time"].isoformat()} for e in self.events
                if e["impact"] in self.impacts and e["currency"] in cur
                and now - timedelta(minutes=self.after) <= e["time"] <= now + timedelta(hours=hours)][:20]

    def status(self) -> dict:
        return {"enabled": self.enabled, "minutes_before": self.before, "minutes_after": self.after,
                "impacts": sorted(self.impacts), "events_loaded": len(self.events), "error": self.error,
                "source": self.url}

