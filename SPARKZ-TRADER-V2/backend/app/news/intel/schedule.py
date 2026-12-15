"""
Check a CPI session against the official BLS release schedule (https://www.bls.gov/schedule/news_release/cpi.htm).

The page lists each reference month with its release date and time (Eastern). The check passes only when the page
shows the session's reference month together with its release date and 08:30 AM; otherwise the session is shown as
NOT VERIFIED with the reason (e.g. the page could not be fetched). The release time itself is always converted with
IANA time zones (America/New_York -> UTC -> the display zone), never with a fixed offset.
"""

from __future__ import annotations

import re
from datetime import datetime
from zoneinfo import ZoneInfo

URL = "https://www.bls.gov/schedule/news_release/cpi.htm"
NY = ZoneInfo("America/New_York")
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December"]
SHORT = ["Jan.", "Feb.", "Mar.", "Apr.", "May", "June", "July", "Aug.", "Sept.", "Oct.", "Nov.", "Dec."]


def text_of(html: str) -> str:
    t = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
    t = re.sub(r"<[^>]+>", " ", t)
    return re.sub(r"\s+", " ", t.replace("&nbsp;", " "))


def check(html: str, ref_month: str, release_utc: datetime) -> dict:
    """Does the schedule list `ref_month` (YYYY-MM) released at `release_utc`?"""
    t = text_of(html)
    y, m = map(int, ref_month.split("-"))
    ny = release_utc.astimezone(NY)
    month_names = [f"{MONTHS[m - 1]} {y}", f"{SHORT[m - 1]} {y}"]
    day = ny.day
    dates = [f"{SHORT[ny.month - 1]} {day}, {ny.year}", f"{MONTHS[ny.month - 1]} {day}, {ny.year}",
             f"{SHORT[ny.month - 1]} {day:02d}, {ny.year}"]
    clock = ny.strftime("%I:%M %p")                                  # 08:30 AM
    for name in month_names:
        for mt in re.finditer(re.escape(name), t):
            window = t[mt.start(): mt.start() + 160]
            if any(dd in window for dd in dates) and (clock in window or clock.lstrip("0") in window):
                return {"verified": True, "detail": f"bls.gov schedule lists {name}: {window[:80].strip()}",
                        "release_new_york": ny.strftime("%Y-%m-%d %H:%M %Z")}
    return {"verified": False, "detail": f"the BLS schedule page does not show {month_names[0]} released on "
                                         f"{dates[0]} at {clock} ET", "release_new_york": ny.strftime("%Y-%m-%d %H:%M %Z")}


def fetch_and_check(ref_month: str, release_utc: datetime, http=None) -> dict:
    import httpx
    try:
        r = (http or httpx).get(URL, timeout=10, follow_redirects=True,
                                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) SPARKZ dashboard"})
        if r.status_code >= 400:
            return {"verified": False, "detail": f"bls.gov schedule not reachable (HTTP {r.status_code})"}
        return check(r.text, ref_month, release_utc)
    except Exception as e:
        return {"verified": False, "detail": f"bls.gov schedule not reachable ({type(e).__name__})"}
