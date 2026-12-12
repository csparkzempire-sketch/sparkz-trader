"""
Official US CPI figures from the Bureau of Labor Statistics public data API (api.bls.gov), the original source.

  v1 (no key, 25 requests a day) or v2 with BLS_API_KEY. Series (CPI-U, U.S. city average):
    seasonally adjusted (for m/m):  CUSR0000SA0 all items, CUSR0000SA0L1E core, CUSR0000SAH1 shelter,
                                    CUSR0000SA0E energy, CUSR0000SAF1 food, CUSR0000SASLE services less energy,
                                    CUSR0000SACL1E core goods
    not seasonally adjusted (y/y):  CUUR0000SA0 all items, CUUR0000SA0L1E core
m/m and y/y are computed from the published index levels (BLS rounds its own published percentages from the same
indexes, so a computed value can very rarely differ by 0.1 from the press release: shown with its source).
The value is used ONLY when the latest observation is the expected reference month (e.g. November 2026 for the
10 December 2026 release): last month's number is never shown as this month's.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone

SA = {"cpi": "CUSR0000SA0", "core": "CUSR0000SA0L1E", "shelter": "CUSR0000SAH1", "energy": "CUSR0000SA0E",
      "food": "CUSR0000SAF1", "services_less_energy": "CUSR0000SASLE", "core_goods": "CUSR0000SACL1E"}
NSA = {"cpi": "CUUR0000SA0", "core": "CUUR0000SA0L1E"}
URL_V1 = "https://api.bls.gov/publicAPI/v1/timeseries/data/"
URL_V2 = "https://api.bls.gov/publicAPI/v2/timeseries/data/"


class BlsError(RuntimeError):
    pass


def _series(payload: dict) -> dict[str, list[tuple[str, float]]]:
    """BLS JSON -> series id -> [(YYYY-MM, value)] newest first."""
    if payload.get("status") != "REQUEST_SUCCEEDED":
        raise BlsError("; ".join(payload.get("message") or []) or f"BLS status {payload.get('status')}")
    out = {}
    for s in payload.get("Results", {}).get("series", []):
        rows = []
        for d in s.get("data", []):
            p = d.get("period", "")
            if not p.startswith("M") or p == "M13":
                continue
            try:
                rows.append((f"{d['year']}-{p[1:]}", float(d["value"])))
            except (KeyError, ValueError):
                continue                                   # "-" = not available
        rows.sort(reverse=True)
        out[s.get("seriesID")] = rows
    return out


def pct(a: float, b: float) -> float:
    return round(100.0 * (a / b - 1.0), 1)


def figures_from(series: dict[str, list[tuple[str, float]]], ref_month: str) -> dict | None:
    """Official figures for `ref_month` ('2026-11'), or None when BLS has not published that month yet."""
    head = series.get(SA["cpi"]) or []
    if not head or head[0][0] != ref_month:
        return None

    def mm(sid, i=0):
        s = series.get(sid) or []
        return pct(s[i][1], s[i + 1][1]) if len(s) > i + 1 and s[0][0] == ref_month else None

    def yy(sid):
        s = dict(series.get(sid) or [])
        y, m = map(int, ref_month.split("-"))
        prev = f"{y - 1}-{m:02d}"
        return pct(s[ref_month], s[prev]) if ref_month in s and prev in s else None
    return {
        "reference_month": ref_month,
        "cpi_mm": mm(SA["cpi"]), "core_cpi_mm": mm(SA["core"]), "cpi_yy": yy(NSA["cpi"]), "core_cpi_yy": yy(NSA["core"]),
        "previous_cpi_mm_now": mm(SA["cpi"], 1), "previous_core_cpi_mm_now": mm(SA["core"], 1),
        "components": {f"{k}_mm": mm(v) for k, v in SA.items() if k not in ("cpi", "core")},
    }


class BlsCpi:
    name = "BLS (official)"

    def __init__(self, env=os.environ, http=None, clock=lambda: datetime.now(timezone.utc)):
        self.key = env.get("BLS_API_KEY", "").strip()
        self.http, self.clock = http, clock

    def fetch(self, ref_month: str) -> dict | None:
        import httpx
        y = int(ref_month[:4])
        body = {"seriesid": list(SA.values()) + list(NSA.values()), "startyear": str(y - 1), "endyear": str(y)}
        if self.key:
            body["registrationkey"] = self.key
        r = (self.http or httpx).post(URL_V2 if self.key else URL_V1, content=json.dumps(body),
                                      headers={"Content-type": "application/json",
                                               "User-Agent": "SPARKZ trading dashboard"}, timeout=20)
        if r.status_code >= 400:
            raise BlsError(f"HTTP {r.status_code}")
        figs = figures_from(_series(r.json()), ref_month)
        if figs is not None:
            figs["source"] = f"BLS api.bls.gov {'v2' if self.key else 'v1'} (index levels, computed)"
            figs["retrieved_at"] = self.clock().isoformat(timespec="seconds")
        return figs
