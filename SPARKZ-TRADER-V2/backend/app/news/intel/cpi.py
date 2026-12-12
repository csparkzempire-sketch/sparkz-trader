"""
US CPI read as a whole, never from one number.

Figures: headline m/m, headline y/y, core m/m, core y/y (vs forecast), plus the components when BLS publishes them
(shelter, energy, food, services less energy, core goods) and the revision of last month's m/m.

Weights (core m/m carries most information about underlying pressure and usually moves markets most):
    core m/m 3, core y/y 1.5, headline m/m 1.5, headline y/y 1
Each figure scores +1 above forecast (hot), -1 below (cool), 0 in line.

Scenario:
  HOT      core and headline both hot, or core hot and headline in line      -> potentially USD up, gold down
  COOL     core and headline both cool, or core cool and headline in line    -> potentially USD down, gold up
  MIXED    core and headline point opposite ways, or only headline moved      -> no directional hypothesis:
           check the components and the market's own reaction
  IN_LINE  every available figure in line                                   -> no surprise: positioning and the
           actual reaction decide
  INCOMPLETE  core m/m actual or its forecast missing                         -> no reading
Strength: STRONG when the core m/m surprise is at least 0.2 points or core m/m and y/y both surprise the same way;
otherwise MODERATE. Everything is conditional on expectations and the Fed context; nothing here is a certainty.
"""

from __future__ import annotations

from app.news.intel.indicators import CATALOG, number, surprise

GUIDE = ("What each outcome would tend to mean, if the market confirms: A) headline and core ABOVE forecast -> "
         "USD up, gold down. B) both BELOW -> USD down, gold up. C) they disagree (e.g. headline below, core above) -> "
         "MIXED: no trade until the components and the reaction settle it. D) all IN LINE -> potentially neutral: the "
         "reaction and positioning decide.")
FIGURES = ("cpi_mm", "cpi_yy", "core_cpi_mm", "core_cpi_yy")
WEIGHTS = {"core_cpi_mm": 3.0, "core_cpi_yy": 1.5, "cpi_mm": 1.5, "cpi_yy": 1.0}
SIGN = {"ABOVE": 1, "BELOW": -1, "IN LINE": 0}


def analyse(figures: dict[str, dict], components: dict | None = None, revision: dict | None = None) -> dict:
    """figures: key -> {"actual", "forecast", "previous"} (strings or numbers; None when unavailable)."""
    rows, score = {}, {}
    for k in FIGURES:
        f = figures.get(k) or {}
        s = surprise(CATALOG[k], f.get("actual"), f.get("forecast"))
        rows[k] = {**f, **s, "name": CATALOG[k].name}
        if s["status"] in SIGN:
            score[k] = SIGN[s["status"]]
    core = score.get("core_cpi_mm")
    out = {"figures": rows, "components": components or {}, "revision": revision, "weights": WEIGHTS}
    if all(number((figures.get(k) or {}).get("actual")) is None for k in FIGURES):
        out.update(scenario="PENDING", strength=None, usd=None, gold=None, summary="Not released yet. " + GUIDE)
        return out
    if core is None:
        out.update(scenario="INCOMPLETE", strength=None, usd=None, gold=None,
                   summary="Core CPI m/m (actual or forecast) is not available: no reading of the release.")
        return out
    head = [score[k] for k in ("cpi_mm", "cpi_yy") if k in score and score[k] != 0]
    head_dir = 0 if not head else (1 if sum(head) > 0 else -1 if sum(head) < 0 else 0)
    core_dir = core or score.get("core_cpi_yy", 0)
    total = sum(WEIGHTS[k] * v for k, v in score.items())
    if core_dir == 0 and head_dir == 0:
        scenario = "IN_LINE"
    elif core_dir != 0 and head_dir in (0, core_dir):
        scenario = "HOT" if core_dir > 0 else "COOL"
    else:
        scenario = "MIXED"                      # opposite directions, or only the headline moved
    d_core = number((figures.get("core_cpi_mm") or {}).get("actual"))
    f_core = number((figures.get("core_cpi_mm") or {}).get("forecast"))
    big = d_core is not None and f_core is not None and abs(d_core - f_core) >= 0.15
    both = score.get("core_cpi_yy") == core and core != 0
    strength = ("STRONG" if (big or both) else "MODERATE") if scenario in ("HOT", "COOL") else None
    usd = {"HOT": "UP", "COOL": "DOWN"}.get(scenario)
    gold = {"HOT": "DOWN", "COOL": "UP"}.get(scenario)
    summary = {
        "HOT": "Inflation came in HOTTER than expected, led by core. That tends to push expected Fed rate cuts further "
               "out: higher Treasury yields and a firmer dollar, a headwind for gold (no yield). Potentially USD "
               "bullish / gold bearish - only if the market confirms.",
        "COOL": "Inflation came in COOLER than expected, led by core. That tends to bring expected Fed rate cuts closer: "
                "lower yields and a softer dollar, supportive for gold. Potentially USD bearish / gold bullish - only "
                "if the market confirms.",
        "MIXED": "MIXED: headline and core point different ways (or only the volatile headline moved). Food and energy "
                 "can swing the headline; core is the better guide but the market may weigh them differently. No "
                 "directional hypothesis: check the components and the actual reaction; do not force a trade.",
        "IN_LINE": "IN LINE with expectations: no surprise in the main figures. The reaction depends on positioning, "
                   "revisions and the details; potentially neutral.",
    }[scenario]
    out.update(scenario=scenario, strength=strength, score=round(total, 2), usd=usd, gold=gold,
               eurusd={"HOT": "DOWN", "COOL": "UP"}.get(scenario), summary=summary,
               core_weight_note="Core CPI carries the most weight: it excludes food and energy and shows underlying "
                                "inflation pressure.")
    notes = []
    if components:
        sh = components.get("shelter_mm")
        if sh is not None:
            notes.append(f"shelter {sh:+.1f}% m/m (about a third of CPI; slow-moving, drives core services)")
        sv = components.get("services_less_energy_mm")
        if sv is not None:
            notes.append(f"services less energy {sv:+.1f}% m/m (sticky inflation the Fed watches)")
        gd = components.get("core_goods_mm")
        if gd is not None:
            notes.append(f"core goods {gd:+.1f}% m/m (tariffs / supply)")
        en, fd = components.get("energy_mm"), components.get("food_mm")
        if en is not None:
            notes.append(f"energy {en:+.1f}% m/m (explains headline vs core gaps)")
        gs = components.get("gasoline_mm")
        if gs is not None:
            notes.append(f"gasoline {gs:+.1f}% m/m (the main swing in energy: a big fall pulls headline below core "
                         "without saying anything about underlying inflation)")
        if fd is not None:
            notes.append(f"food {fd:+.1f}% m/m")
    if revision and revision.get("changed"):
        notes.append(f"last month's m/m revised from {revision['was']} to {revision['now']}")
    out["details"] = notes
    return out
