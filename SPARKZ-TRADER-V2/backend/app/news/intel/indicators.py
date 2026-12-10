"""
What each major economic release MEANS, so a number is never read as "higher = good".

For every indicator: the currency, whether a higher-than-expected value is HAWKISH (more restrictive policy is more
likely -> the currency tends to firm, gold tends to soften for USD data) or DOVISH, the tolerance inside which a
result counts as IN LINE (the precision the figure is published with), and a plain explanation of why it matters.
These are tendencies, conditional on what was expected and on the broader policy context - never certainties.

Rate decisions are read from the decision itself vs expectations (hike / hold / cut), not from "higher" alone.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

HAWKISH, DOVISH = "hawkish", "dovish"


@dataclass(frozen=True)
class Indicator:
    key: str
    name: str
    group: str                 # inflation / employment / rates / growth
    currency: str
    higher_is: str | None      # HAWKISH / DOVISH / None (no simple reading)
    tol: float                 # |actual - forecast| <= tol counts as in line (published precision / 2)
    unit: str                  # "%" or "K" or "index"
    why: str


I = Indicator
CATALOG: dict[str, Indicator] = {i.key: i for i in [
    # ---- inflation (US) - higher than expected = more pressure to keep policy restrictive
    I("cpi_mm", "CPI m/m", "inflation", "USD", HAWKISH, 0.05, "%",
      "Consumer prices: higher-than-expected inflation makes Fed rate cuts less likely (higher yields, firmer USD)."),
    I("cpi_yy", "CPI y/y", "inflation", "USD", HAWKISH, 0.05, "%", "Annual consumer inflation against the 2 % target."),
    I("core_cpi_mm", "Core CPI m/m", "inflation", "USD", HAWKISH, 0.05, "%",
      "Excludes food and energy: the Fed's better guide to underlying inflation pressure; usually moves markets most."),
    I("core_cpi_yy", "Core CPI y/y", "inflation", "USD", HAWKISH, 0.05, "%", "Annual underlying inflation."),
    I("pce_mm", "PCE Price Index m/m", "inflation", "USD", HAWKISH, 0.05, "%", "The Fed's preferred inflation gauge."),
    I("pce_yy", "PCE Price Index y/y", "inflation", "USD", HAWKISH, 0.05, "%", "The Fed's 2 % target is set on PCE."),
    I("core_pce_mm", "Core PCE Price Index m/m", "inflation", "USD", HAWKISH, 0.05, "%",
      "The Fed's preferred underlying inflation measure."),
    I("core_pce_yy", "Core PCE Price Index y/y", "inflation", "USD", HAWKISH, 0.05, "%", "Annual core PCE."),
    I("ppi_mm", "PPI m/m", "inflation", "USD", HAWKISH, 0.05, "%", "Producer prices: pipeline pressure for consumer prices."),
    I("core_ppi_mm", "Core PPI m/m", "inflation", "USD", HAWKISH, 0.05, "%", "Producer prices without food and energy."),
    # ---- employment (US) - stronger labour market = less need to cut; but read with inflation
    I("nfp", "Non-Farm Employment Change", "employment", "USD", HAWKISH, 0.5e3, "K",
      "Jobs added: strong hiring supports spending and wages, so the Fed can stay restrictive (USD supportive)."),
    I("unemployment", "Unemployment Rate", "employment", "USD", DOVISH, 0.05, "%",
      "A HIGHER jobless rate is DOVISH: a weakening labour market raises the odds of rate cuts."),
    I("earnings_mm", "Average Hourly Earnings m/m", "employment", "USD", HAWKISH, 0.05, "%",
      "Wage growth feeds services inflation: faster wages are hawkish."),
    I("claims", "Unemployment Claims", "employment", "USD", DOVISH, 0.5e3, "K",
      "MORE initial jobless claims is DOVISH: layoffs rising."),
    I("continuing_claims", "Continuing Jobless Claims", "employment", "USD", DOVISH, 0.5e3, "K",
      "More people staying on benefits: harder to find work (dovish)."),
    I("jolts", "JOLTS Job Openings", "employment", "USD", HAWKISH, 0.005e6, "M",
      "More openings = tight labour market (hawkish)."),
    # ---- growth
    I("gdp", "GDP q/q", "growth", "USD", HAWKISH, 0.05, "%", "Faster growth lowers the need for rate cuts."),
    I("retail_mm", "Retail Sales m/m", "growth", "USD", HAWKISH, 0.05, "%", "Consumer spending strength."),
    I("ism_mfg", "ISM Manufacturing PMI", "growth", "USD", HAWKISH, 0.05, "index", "Above 50 = expansion."),
    I("ism_svc", "ISM Services PMI", "growth", "USD", HAWKISH, 0.05, "index",
      "Services are most of the US economy; its prices index also matters for inflation."),
    I("confidence", "Consumer Confidence", "growth", "USD", HAWKISH, 0.05, "index", "Household mood; weaker signal."),
    # ---- central-bank decisions: read as decision vs expectation (see rate_surprise)
    I("fomc", "Federal Funds Rate", "rates", "USD", HAWKISH, 0.005, "%",
      "A higher rate than expected (or a hawkish hold) raises yields and the USD; read the statement, dots and "
      "press conference: forward guidance often matters more than the decision."),
    I("ecb", "ECB Main Refinancing Rate", "rates", "EUR", HAWKISH, 0.005, "%", "Euro-area policy rate."),
    I("boe", "BOE Official Bank Rate", "rates", "GBP", HAWKISH, 0.005, "%", "UK policy rate; vote split matters."),
    I("boj", "BOJ Policy Rate", "rates", "JPY", HAWKISH, 0.005, "%", "Japan policy rate."),
    I("rbnz", "RBNZ Official Cash Rate", "rates", "NZD", HAWKISH, 0.005, "%", "New Zealand policy rate."),
    I("rba", "RBA Cash Rate", "rates", "AUD", HAWKISH, 0.005, "%", "Australia policy rate."),
    I("boc", "BOC Overnight Rate", "rates", "CAD", HAWKISH, 0.005, "%", "Canada policy rate."),
]}

# calendar titles (as Forex Factory / FMP name them) -> indicator key
TITLE_PATTERNS = [
    (r"^core cpi m/m", "core_cpi_mm"), (r"^core cpi y/y", "core_cpi_yy"), (r"^cpi m/m", "cpi_mm"),
    (r"^cpi y/y", "cpi_yy"), (r"^core pce price index m/m", "core_pce_mm"), (r"^core pce price index y/y", "core_pce_yy"),
    (r"^pce price index m/m", "pce_mm"), (r"^pce price index y/y", "pce_yy"), (r"^core ppi m/m", "core_ppi_mm"),
    (r"^ppi m/m", "ppi_mm"), (r"non-?farm employment change", "nfp"), (r"^unemployment rate", "unemployment"),
    (r"average hourly earnings m/m", "earnings_mm"), (r"^unemployment claims", "claims"),
    (r"continuing (jobless )?claims", "continuing_claims"), (r"jolts", "jolts"), (r"gdp q/q", "gdp"),
    (r"^retail sales m/m", "retail_mm"), (r"ism manufacturing pmi", "ism_mfg"), (r"ism services pmi", "ism_svc"),
    (r"cb consumer confidence", "confidence"), (r"federal funds rate", "fomc"), (r"main refinancing rate", "ecb"),
    (r"official bank rate", "boe"), (r"boj policy rate", "boj"), (r"official cash rate", "rbnz"), (r"cash rate", "rba"),
    (r"overnight rate", "boc"),
]
_PAT = [(re.compile(p, re.I), k) for p, k in TITLE_PATTERNS]
RATE_CCY = {"fomc": "USD", "ecb": "EUR", "boe": "GBP", "boj": "JPY", "rbnz": "NZD", "rba": "AUD", "boc": "CAD"}


def indicator_for(title: str, currency: str) -> Indicator | None:
    for rx, key in _PAT:
        if rx.search(title.strip()):
            ind = CATALOG[key]
            if ind.currency == currency:
                return ind
    return None


_NUM = re.compile(r"^\s*([<>]?)(-?\d+(?:[.,]\d+)?)\s*([%KMB]?)\s*$", re.I)
_SCALE = {"": 1.0, "%": 1.0, "K": 1e3, "M": 1e6, "B": 1e9}


def number(v) -> float | None:
    """'0.3%' -> 0.3, '143K' -> 143000; None when it is not a plain number (never guessed)."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    m = _NUM.match(str(v))
    if not m:
        return None
    return float(m.group(2).replace(",", ".")) * _SCALE[m.group(3).upper()]


def surprise(ind: Indicator, actual, forecast) -> dict:
    """One figure vs its forecast: direction of the surprise and its policy meaning for the indicator's currency."""
    a, f = number(actual), number(forecast)
    if a is None:
        return {"status": "DATA UNAVAILABLE", "what": "no actual value yet", "policy": None, "diff": None}
    if f is None:
        return {"status": "NO FORECAST", "what": "released, but no forecast to compare with", "policy": None,
                "diff": None}
    d = a - f
    if abs(d) <= ind.tol + 1e-12:
        return {"status": "IN LINE", "what": f"{ind.name} in line with the forecast", "policy": "neutral", "diff": 0.0}
    up = d > 0
    if ind.higher_is is None:
        policy = None
    else:
        policy = HAWKISH if (up == (ind.higher_is == HAWKISH)) else DOVISH
    scale = 1e3 if ind.unit == "K" else 1e6 if ind.unit == "M" else 1.0
    return {"status": "ABOVE" if up else "BELOW", "diff": round(d / scale, 4),
            "what": f"{ind.name} {'above' if up else 'below'} the forecast by {abs(d) / scale:g}{ind.unit if ind.unit != 'index' else ''}",
            "policy": policy}


def rate_surprise(ind: Indicator, decided, expected, previous) -> dict:
    """A central-bank decision against what was expected: a hike, hold or cut is only a surprise vs expectations."""
    d, e, p = number(decided), number(expected), number(previous)
    if d is None:
        return {"status": "DATA UNAVAILABLE", "what": "decision not available yet", "policy": None}
    move = None if p is None else ("HIKE" if d > p + 1e-9 else "CUT" if d < p - 1e-9 else "HOLD")
    if e is None:
        return {"status": "NO FORECAST", "move": move, "policy": None,
                "what": f"{ind.name} {move or 'decided'} at {d:g}%; no expectation available to compare"}
    if abs(d - e) <= ind.tol:
        return {"status": "AS EXPECTED", "move": move, "policy": "neutral",
                "what": f"{move or 'decision'} as expected; the statement, projections and vote split decide the reaction"}
    return {"status": "ABOVE" if d > e else "BELOW", "move": move, "policy": HAWKISH if d > e else DOVISH,
            "what": f"{ind.name} {'higher' if d > e else 'lower'} than expected ({d:g}% vs {e:g}%)"}


# how a policy reading tends to move each instrument, for a release of currency `ccy` (sign of the tendency)
INSTRUMENT_TILT = {
    "USD": {"XAUUSD": -1, "EURUSD": -1, "GBPUSD": -1, "AUDUSD": -1, "NZDUSD": -1, "USDJPY": +1, "USDCAD": +1,
            "BTCUSD": -1, "ETHUSD": -1},
    "EUR": {"EURUSD": +1}, "GBP": {"GBPUSD": +1}, "JPY": {"USDJPY": -1}, "AUD": {"AUDUSD": +1},
    "NZD": {"NZDUSD": +1}, "CAD": {"USDCAD": -1},
}


def tilt(ccy: str, policy: str | None) -> dict[str, str]:
    """hawkish for `ccy` -> which way each instrument TENDS to move (UP / DOWN), or {} when no reading."""
    if policy not in (HAWKISH, DOVISH):
        return {}
    s = 1 if policy == HAWKISH else -1
    return {sym: ("UP" if s * k > 0 else "DOWN") for sym, k in INSTRUMENT_TILT.get(ccy, {}).items()}
