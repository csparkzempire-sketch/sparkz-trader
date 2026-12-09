"""
News risk monitor: what the news calendar means for a NEW trade on a market right now. It replaces the old news
filter (same check / status / upcoming calls), reads the news centre's calendar and the "policy" preferences, and
answers one of three modes. It never opens, closes or changes a trade, never removes a stop loss and never raises
risk - only the risk engine decides, and these modes can only hold a trade back or make it smaller.

  NORMAL       no relevant event near: normal strategy and risk limits.
  CAUTION      a high-impact event for the market's currencies is within `caution_before` minutes ahead (or
               `caution_after` behind): new trades of the gold robot and the multi-market robot are sized at
               `caution_risk_scale` x the normal risk (default 0.5); the demo scalper waits.
  RESTRICTED   inside the event's restricted window (default 30 min before / 30 after; FOMC 60 / 90, CPI and NFP
               45 / 45, PCE 30 / 30 - each changeable, or switched off per event group): no NEW position at all.
Open positions keep their stop loss and take profit in MT5 and are managed as usual.

If the calendar cannot be loaded or is stale, `if_calendar_unavailable` decides: allow (default, as before: trading
is not stopped by a feed failure - the page and /status say protection is off), caution, or restrict.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.market.news import currencies_of
from app.news.centre import FAMILY_GROUPS, group_of


class NewsRiskMonitor:
    def __init__(self, centre, clock=lambda: datetime.now(timezone.utc)):
        self.centre, self.clock = centre, clock

    # the old news filter's attributes, for the pages that show them
    @property
    def policy(self) -> dict:
        return self.centre.prefs()["policy"]

    @property
    def enabled(self) -> bool:
        return bool(self.policy.get("enabled"))

    def _window(self, e: dict, p: dict) -> tuple[int, int] | None:
        g = e.get("group")
        if g in (p.get("disabled") or []):
            return None
        w = (p.get("events") or {}).get(g) or {}
        if e["impact"] not in (p.get("restrict_impacts") or ["High"]) and not w:
            return None
        return int(w.get("before", p.get("before", 30))), int(w.get("after", p.get("after", 30)))

    def mode(self, symbol: str, now: datetime | None = None) -> dict:
        p = self.policy
        now = now or self.clock()
        if not p.get("enabled"):
            return {"mode": "NORMAL", "reason": "news protection is off (policy disabled)", "risk_scale": 1.0}
        cal = self.centre.calendar_state()
        if cal["stale"]:
            fall = p.get("if_calendar_unavailable", "allow")
            why = (f"the economic calendar is {'not loaded' if not cal['last_success'] else 'stale'}"
                   f" ({cal['error'] or 'no recent update'})")
            if fall == "restrict":
                return {"mode": "RESTRICTED", "reason": f"{why}: new trades held back (policy)", "risk_scale": 0.0,
                        "calendar_problem": True}
            if fall == "caution":
                return {"mode": "CAUTION", "reason": f"{why}: reduced risk (policy)",
                        "risk_scale": float(p.get("caution_risk_scale", 0.5)), "calendar_problem": True}
            return {"mode": "NORMAL", "reason": f"{why}: news protection is NOT active", "risk_scale": 1.0,
                    "calendar_problem": True}
        cur = currencies_of(symbol)
        horizon = max(int(p.get("caution_before", 120)), 180)
        evs = [e for e in self.centre.events(now - timedelta(hours=3), now + timedelta(minutes=horizon + 1))
               if e["currency"] in cur and not e["all_day"]]
        best_caution = None
        for e in evs:
            t = datetime.fromisoformat(e["time"])
            mins = (t - now).total_seconds() / 60
            w = self._window(e, p)
            if w and -w[1] <= mins <= w[0]:
                rel = f"in {mins:.0f} min" if mins >= 0 else f"{-mins:.0f} min ago"
                return {"mode": "RESTRICTED", "event": e, "minutes": round(mins, 1), "risk_scale": 0.0,
                        "reason": f"news restricted: {e['impact'].lower()}-impact {e['currency']} {e['title']} {rel} "
                                  f"({t:%H:%M} UTC); no new {symbol} trade from {w[0]} min before to {w[1]} min after"}
            if p.get("caution") and e["impact"] == "High" and \
                    -int(p.get("caution_after", 60)) <= mins <= int(p.get("caution_before", 120)):
                if best_caution is None or abs(mins) < abs(best_caution[1]):
                    best_caution = (e, mins)
        if best_caution:
            e, mins = best_caution
            scale = float(p.get("caution_risk_scale", 0.5))
            rel = f"in {mins:.0f} min" if mins >= 0 else f"{-mins:.0f} min ago"
            return {"mode": "CAUTION", "event": e, "minutes": round(mins, 1), "risk_scale": scale,
                    "reason": f"news caution: high-impact {e['currency']} {e['title']} {rel}; new trades use "
                              f"{scale:g} x the normal risk"}
        return {"mode": "NORMAL", "reason": "no high-impact event near", "risk_scale": 1.0}

    # ------------------------------------------------------------------ what the robots call
    def check(self, symbol: str, now: datetime | None = None) -> str | None:
        """None, or why a NEW trade must wait (RESTRICTED)."""
        m = self.mode(symbol, now)
        return m["reason"] if m["mode"] == "RESTRICTED" else None

    def check_scalper(self, symbol: str, now: datetime | None = None) -> str | None:
        m = self.mode(symbol, now)
        if m["mode"] == "RESTRICTED" or (m["mode"] == "CAUTION" and self.policy.get("scalper_waits_in_caution", True)):
            return m["reason"]
        return None

    def risk_scale(self, symbol: str, now: datetime | None = None) -> tuple[float, str | None]:
        """1.0 normally; < 1 in CAUTION. Never above 1: the news can only make a trade smaller."""
        m = self.mode(symbol, now)
        s = min(1.0, max(0.0, float(m.get("risk_scale", 1.0))))
        return (s, m["reason"]) if m["mode"] == "CAUTION" else (1.0, None)

    def upcoming(self, symbols: list[str], hours: int = 48) -> list[dict]:
        p = self.policy
        if not p.get("enabled"):
            return []
        now = self.clock()
        cur = set().union(*[currencies_of(s) for s in symbols]) if symbols else {"USD"}
        imp = set(p.get("restrict_impacts") or ["High"])
        return [e for e in self.centre.events(now - timedelta(minutes=int(p.get("after", 30))), now + timedelta(hours=hours))
                if e["currency"] in cur and e["impact"] in imp][:20]

    def status(self) -> dict:
        p = self.policy
        cal = self.centre.calendar_state()
        return {"enabled": bool(p.get("enabled")), "minutes_before": p.get("before"), "minutes_after": p.get("after"),
                "impacts": sorted(p.get("restrict_impacts") or []), "events_loaded": None,
                "error": None if not cal["stale"] else (
                    f"calendar {'failing: ' + cal['error'] if cal['error'] else 'stale or not loaded'} - news protection "
                    + ("NOT active" if p.get("if_calendar_unavailable", "allow") == "allow" else "in fail-safe mode")),
                "source": cal["source"], "caution": p.get("caution"), "caution_risk_scale": p.get("caution_risk_scale"),
                "event_windows": p.get("events"), "groups": sorted(FAMILY_GROUPS)}

    def snapshot(self, symbols: list[str]) -> list[dict]:
        out = []
        for s in symbols:
            m = self.mode(s)
            out.append({"symbol": s, "mode": m["mode"], "reason": m["reason"], "risk_scale": m.get("risk_scale", 1.0),
                        "event": (m.get("event") or {}).get("title"), "minutes": m.get("minutes"),
                        "calendar_problem": bool(m.get("calendar_problem"))})
        return out


__all__ = ["NewsRiskMonitor", "group_of"]
