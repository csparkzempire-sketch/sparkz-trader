# Incident report: no BUY / SELL signal for the US November 2026 CPI (10 December 2026, 13:30 UTC / 14:30 Lagos)

## What was available to the review
- The owner's archived engine session (`data/news_intel/sessions/us_cpi_2026_11.json` on the owner's PC) is **not
  available** in the development environment. The only `us_cpi_2026_11` session files here are the developer's own
  pre-release checks (11:14-11:38 UTC, before the release, no or simulated gold feed) and unit-test files: none of them
  is a record of the real event, and none is used as one.
- Recorded in the project: the owner's pre-release reference estimates (git `5da9039`, 11:18:18 UTC) and the official
  figures supplied by the owner afterwards (`reports/news_perf/records.jsonl`). No calendar consensus snapshot, no
  gold price snapshot, no DXY, no Treasury yields, no decision record.
- Therefore: the forecast provider actually used, the gold feed's freshness, DXY availability, whether confirmation
  conditions were met and whether the window expired **cannot be established** from records. They are open until the
  owner's session file (if any) is imported with `python -m app.news.perf.cli import-sessions`.

## Root cause (established from the code)
1. **Design limitation.** In `app/news/intel/engine.decide`, the check `if not hyp: return WAIT` ran *before* any
   market check. The official figures equal the pre-release forecasts on record (headline -0.1 % m/m, 3.7 % y/y; core
   +0.2 % m/m, 2.9 % y/y) -> scenario **IN_LINE** -> no directional hypothesis -> **WAIT on every evaluation,
   whatever gold did**. Price action was never examined; a BUY or SELL was impossible by construction. This is
   deterministic: it holds for any feed state and any price path.
2. **Probable environmental cause.** PR #74, which contains the news engine, was not merged on 10 December, so a PC
   running `main` had no engine running at all. Only the owner's session file can confirm whether it ran.

## Fix
`app/news/intel/pathways.py` adds two independent price-action pathways (post-news momentum, reversal) next to the
macro pathway, a selector with structured reason codes, market-structure analysis and hypothetical-signal recording.
An IN_LINE or MIXED release can now produce a **price-action** BUY / SELL when the market's own structure confirms it
under stricter rules, labelled as such and never as a news surprise. All protections still apply first.

## Replay of 10 December
Not possible yet: there is no gold 1-minute history for 2026-12-10 on the development machine (Dukascopy unreachable
from it). Whether the momentum pathway would have recognised the bearish move after the release is **unknown** until
the owner exports the MT5 history (`python bridge/export_mt5_history.py --date 2026-12-10`); the AI NEWS PERFORMANCE
tab then replays the event minute by minute without look-ahead.
