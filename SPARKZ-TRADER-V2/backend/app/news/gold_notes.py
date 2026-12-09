"""
Reference notes: why each kind of release matters to gold, written by hand and shown as "SPARKZ reference notes".
They are general relationships, not forecasts: the reaction to any release depends on what was expected, what came
out, and what the market was already pricing. Nothing here contains a number about a specific release.

Each entry: name, group (A US data / B Federal Reserve / C global), why, gold_up (conditions that have tended to
support gold), gold_down (conditions that have tended to pressure it), watch (other variables), volatility
(typical size of the reaction on gold: moderate / high / very high), higher_is (what a higher-than-expected reading
usually means for the dollar: "hawkish" = firmer dollar / higher yields, "dovish" = the opposite).
"""

from __future__ import annotations

COMMON_WATCH = ["US dollar index (DXY)", "US 2-year and 10-year Treasury yields", "real yields (TIPS)",
                "Fed funds futures (expected rate path)", "gold's own spread and volatility"]

NOTES: dict[str, dict] = {
    "cpi": {
        "name": "US Consumer Price Index (CPI)", "group": "A", "volatility": "very high", "higher_is": "hawkish",
        "why": "CPI is the most watched US inflation number. It moves expectations for Federal Reserve interest rates, "
               "which move the dollar and Treasury yields - the two biggest day-to-day drivers of gold.",
        "gold_up": "Inflation coming in BELOW expectations can lower expected Fed rates, weaken the dollar and lower "
                   "real yields, which has tended to support gold. Very high inflation that worries markets about "
                   "purchasing power can also support gold as a store of value.",
        "gold_down": "Inflation ABOVE expectations can raise expected Fed rates, lift the dollar and real yields, and "
                     "pressure gold, which pays no interest.",
        "watch": ["Core CPI versus headline CPI", "the month-on-month figure (markets weight it heavily)"] + COMMON_WATCH,
    },
    "core_cpi": {
        "name": "US Core CPI (excluding food and energy)", "group": "A", "volatility": "very high", "higher_is": "hawkish",
        "why": "Core CPI strips out volatile food and energy, so the Fed and markets often treat it as the cleaner read "
               "of underlying inflation. It frequently drives the reaction more than headline CPI.",
        "gold_up": "Core inflation BELOW expectations can lower expected Fed rates and real yields - historically "
                   "supportive for gold.",
        "gold_down": "Core inflation ABOVE expectations can push expected rates and the dollar higher - historically "
                     "a headwind for gold.",
        "watch": ["shelter / services inflation within the report"] + COMMON_WATCH,
    },
    "ppi": {
        "name": "US Producer Price Index (PPI)", "group": "A", "volatility": "moderate", "higher_is": "hawkish",
        "why": "PPI measures prices received by producers; it can hint at future consumer inflation and feeds some PCE "
               "components, so it can shift inflation expectations.",
        "gold_up": "Producer inflation below expectations can soften rate expectations and the dollar.",
        "gold_down": "Producer inflation above expectations can firm rate expectations and the dollar.",
        "watch": ["components that feed PCE (health care, airfares, portfolio fees)"] + COMMON_WATCH,
    },
    "pce": {
        "name": "US PCE price index", "group": "A", "volatility": "high", "higher_is": "hawkish",
        "why": "PCE inflation is the Federal Reserve's preferred inflation measure for its 2% target.",
        "gold_up": "PCE below expectations can support expectations of lower Fed rates - supportive for gold.",
        "gold_down": "PCE above expectations can support higher-for-longer rates - a headwind for gold.",
        "watch": ["core PCE", "personal income and spending in the same release"] + COMMON_WATCH,
    },
    "core_pce": {
        "name": "US Core PCE price index", "group": "A", "volatility": "high", "higher_is": "hawkish",
        "why": "Core PCE is the Fed's preferred gauge of underlying inflation. Because CPI and PPI come first, much of it "
               "is often anticipated, so the surprise can be smaller than for CPI.",
        "gold_up": "Core PCE below expectations can lower expected rates and real yields.",
        "gold_down": "Core PCE above expectations can raise expected rates and the dollar.",
        "watch": COMMON_WATCH,
    },
    "nfp": {
        "name": "US Non-Farm Payrolls (jobs report)", "group": "A", "volatility": "very high", "higher_is": "hawkish",
        "why": "The monthly jobs report shows the health of the US labour market, one half of the Fed's mandate. It is "
               "one of the largest scheduled moves for gold and the dollar.",
        "gold_up": "Fewer jobs than expected (or downward revisions, or a rising unemployment rate) can lower expected "
                   "Fed rates and weaken the dollar - historically supportive for gold.",
        "gold_down": "More jobs than expected and firm wage growth can lift expected rates and the dollar - "
                     "historically a headwind for gold.",
        "watch": ["unemployment rate", "average hourly earnings", "revisions to earlier months"] + COMMON_WATCH,
    },
    "unemployment": {
        "name": "US Unemployment Rate", "group": "A", "volatility": "high", "higher_is": "dovish",
        "why": "Released with the jobs report; a rising rate signals a cooling labour market.",
        "gold_up": "A higher-than-expected unemployment rate can lower expected Fed rates - supportive for gold.",
        "gold_down": "A lower-than-expected rate can support a firmer dollar and higher yields.",
        "watch": ["payrolls and wages in the same report"] + COMMON_WATCH,
    },
    "claims": {
        "name": "US Initial Jobless Claims", "group": "A", "volatility": "moderate", "higher_is": "dovish",
        "why": "A weekly, timely read of layoffs. One week rarely changes the picture unless it is far from expectations "
               "or part of a trend.",
        "gold_up": "Claims well above expectations can point to a weakening labour market and lower expected rates.",
        "gold_down": "Claims well below expectations point to a firm labour market.",
        "watch": ["4-week average", "continuing claims"] + COMMON_WATCH,
    },
    "earnings": {
        "name": "US Average Hourly Earnings", "group": "A", "volatility": "high", "higher_is": "hawkish",
        "why": "Wage growth feeds services inflation; markets read it together with payrolls.",
        "gold_up": "Softer wage growth than expected can ease inflation worries and rate expectations.",
        "gold_down": "Stronger wage growth than expected can raise rate expectations.",
        "watch": COMMON_WATCH,
    },
    "gdp": {
        "name": "GDP (economic growth)", "group": "A", "volatility": "moderate", "higher_is": "hawkish",
        "why": "GDP measures the size of the economy's growth. The first (advance) estimate usually moves markets most.",
        "gold_up": "Weaker growth than expected can lower expected rates; very weak growth can also lift safe-haven demand.",
        "gold_down": "Stronger growth than expected can support the dollar and higher yields.",
        "watch": ["the price index inside the GDP report", "consumer spending"] + COMMON_WATCH,
    },
    "retail": {
        "name": "US Retail Sales", "group": "A", "volatility": "moderate", "higher_is": "hawkish",
        "why": "Consumer spending drives most of the US economy; retail sales are its fastest monthly read.",
        "gold_up": "Weaker spending than expected can lower expected rates and weaken the dollar.",
        "gold_down": "Stronger spending than expected can support the dollar and yields.",
        "watch": ["the 'control group' (core retail sales)"] + COMMON_WATCH,
    },
    "ism_mfg": {
        "name": "ISM Manufacturing PMI", "group": "A", "volatility": "moderate", "higher_is": "hawkish",
        "why": "A monthly survey of US factories; above 50 means expansion. Its prices-paid component also hints at inflation.",
        "gold_up": "A weaker survey than expected can lower expected rates.",
        "gold_down": "A stronger survey (or rising prices paid) can support the dollar and yields.",
        "watch": ["prices paid", "new orders", "employment"] + COMMON_WATCH,
    },
    "ism_svc": {
        "name": "ISM Services PMI", "group": "A", "volatility": "moderate", "higher_is": "hawkish",
        "why": "Services are most of the US economy; the survey's prices component tracks services inflation.",
        "gold_up": "A weaker survey than expected can lower expected rates.",
        "gold_down": "A stronger survey or higher prices paid can lift the dollar and yields.",
        "watch": ["prices paid", "employment"] + COMMON_WATCH,
    },
    "confidence": {
        "name": "US Consumer Confidence / Sentiment", "group": "A", "volatility": "moderate", "higher_is": "hawkish",
        "why": "Surveys of households' mood; the inflation-expectations questions can matter more than the headline.",
        "gold_up": "Weaker confidence than expected, or rising inflation expectations that worry markets.",
        "gold_down": "Stronger confidence than expected can support the dollar.",
        "watch": ["inflation expectations in the survey"] + COMMON_WATCH,
    },
    "fomc_rate": {
        "name": "FOMC interest rate decision", "group": "B", "volatility": "very high", "higher_is": "hawkish",
        "why": "The Federal Reserve sets US interest rates. Gold reacts to the decision AND to the statement, the "
               "projections (when published) and the press conference - often more to the guidance than the decision.",
        "gold_up": "A cut larger than expected, or guidance pointing to more or sooner cuts (dovish), can weaken the "
                   "dollar and lower real yields - historically supportive for gold.",
        "gold_down": "Holding when a cut was expected, or guidance pointing to fewer or later cuts (hawkish), can lift "
                     "the dollar and real yields - historically a headwind for gold.",
        "watch": ["the statement's wording", "the dot plot / projections", "the press conference"] + COMMON_WATCH,
    },
    "fomc_press": {
        "name": "Federal Reserve press conference", "group": "B", "volatility": "very high", "higher_is": "hawkish",
        "why": "The Chair explains the decision and answers questions; moves can reverse the first reaction to the "
               "statement.",
        "gold_up": "Remarks read as dovish (more concern about growth or jobs, openness to cuts).",
        "gold_down": "Remarks read as hawkish (concern about inflation, patience on cuts).",
        "watch": COMMON_WATCH,
    },
    "fomc_minutes": {
        "name": "FOMC meeting minutes", "group": "B", "volatility": "high", "higher_is": "hawkish",
        "why": "The detailed record of the last meeting, three weeks later; it shows how divided or united officials were.",
        "gold_up": "Minutes showing more officials open to cuts than the market assumed.",
        "gold_down": "Minutes showing more concern about inflation than the market assumed.",
        "watch": COMMON_WATCH,
    },
    "fed_speech": {
        "name": "Federal Reserve Chair / Governor speech", "group": "B", "volatility": "high", "higher_is": "hawkish",
        "why": "Officials' speeches can shift rate expectations between meetings, especially the Chair's.",
        "gold_up": "Comments read as dovish relative to market pricing.",
        "gold_down": "Comments read as hawkish relative to market pricing.",
        "watch": ["whether the speech covers monetary policy or another topic"] + COMMON_WATCH,
    },
    "ecb": {
        "name": "European Central Bank decision", "group": "C", "volatility": "moderate", "higher_is": "dovish",
        "why": "The euro is the largest part of the dollar index; an ECB surprise moves EUR/USD and so the dollar.",
        "gold_up": "A hawkish ECB surprise can strengthen the euro and weaken the dollar index.",
        "gold_down": "A dovish ECB surprise can weaken the euro and lift the dollar index.",
        "watch": ["EUR/USD", "the ECB press conference"] + COMMON_WATCH,
    },
    "boe": {
        "name": "Bank of England decision", "group": "C", "volatility": "moderate", "higher_is": "dovish",
        "why": "Moves sterling and, through it, the dollar index a little; a smaller effect on gold than the Fed.",
        "gold_up": "A hawkish surprise can weaken the dollar against sterling.",
        "gold_down": "A dovish surprise can strengthen the dollar against sterling.",
        "watch": ["GBP/USD"] + COMMON_WATCH,
    },
    "boj": {
        "name": "Bank of Japan decision", "group": "C", "volatility": "high", "higher_is": "dovish",
        "why": "Japanese policy moves the yen and global bond yields; large yen moves can spill into the dollar and gold.",
        "gold_up": "A hawkish BoJ surprise (higher rates, less bond buying) can weaken the dollar against the yen.",
        "gold_down": "A dovish surprise can strengthen the dollar against the yen.",
        "watch": ["USD/JPY", "Japanese government bond yields"] + COMMON_WATCH,
    },
    "pboc": {
        "name": "People's Bank of China announcement", "group": "C", "volatility": "moderate", "higher_is": "dovish",
        "why": "China is the largest consumer of gold, and the PBoC has been a large official buyer; its policy affects "
               "Chinese demand and the yuan.",
        "gold_up": "Easier policy or signs of continued central-bank gold buying can support demand.",
        "gold_down": "Signs of weaker Chinese demand or a pause in official buying.",
        "watch": ["USD/CNY", "PBoC monthly gold reserve data"] + COMMON_WATCH,
    },
}

GEOPOLITICS = {
    "name": "Geopolitical developments and trade tensions", "group": "C", "volatility": "high",
    "why": "Wars, sanctions, tariffs and crises can raise demand for safe-haven assets, including gold. Unlike scheduled "
           "releases they come without warning and their effect can fade quickly once the situation is clearer.",
    "gold_up": "Escalation and uncertainty have tended to support gold as a safe haven.",
    "gold_down": "De-escalation (ceasefires, trade deals) can remove that premium.",
    "watch": ["oil prices", "equity market stress (VIX)"] + COMMON_WATCH,
}

DISCLAIMER = ("Reference notes on how these releases have tended to relate to gold. The real reaction depends on the "
              "expectations, the actual result and what the market had already priced in; it must be confirmed by "
              "price itself. Not a trade signal.")


def note_for(family: str | None) -> dict | None:
    return NOTES.get(family or "")
