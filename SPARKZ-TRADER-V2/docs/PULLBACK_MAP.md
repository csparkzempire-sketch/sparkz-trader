# Trend and pullback map (Chart page → Scan)

When you press **Scan this chart**, the new **Trend and pullback map** panel tells you:

| | What it shows |
|---|---|
| **Trend** | BULLISH or BEARISH from market structure (the last break of a swing high or low) |
| **Phase** | **moving with the trend** (at or near the leg's high/low), **pullback in progress** (15 % or more of the last leg given back), or **trend broken** (a close beyond the leg's start: change of character) |
| **Usual pullback zone** | where past pullbacks on *this chart* usually stopped: the middle half of their depths, as prices on the current leg (orange band on the chart) |
| **Pullback usually ends** | the usual time window (Lagos time) from the leg's high/low to the pullback's end |
| **Trend resumes / breaks** | the close that is the first sign the pullback is over (green dashed: the last lower high inside the pullback) and the close that breaks the trend (red dashed: the leg's start) |
| **Backtest on this chart** | how many past pullbacks there were, how often the trend then made a new high/low, and how many candles that took |
| **Zone test** | walk-forward: each past pullback checked against a zone built only from earlier pullbacks |

Code: `backend/app/assistant/pullback.py` (episodes, stats, calibration, analyse), drawn in
`frontend/src/pages/ChartPage.tsx`. Below 20 past pullbacks, no zone is given (38.2–61.8 % is shown for reference).

## Tested on real prices (Yahoo, about 2 years of 1h candles, December 2026)

| Chart | Past pullbacks | Usual zone (middle half of depths) | Zone test: low inside | Trend resumed afterwards |
|---|---|---|---|---|
| Gold 1h | 836 | 37–74 % up, 43–77 % down | 49.3 % (515 tested) | 55 % up / 45 % down |
| EURUSD 1h | 914 | 38–72 % | 48.7 % (530) | 46 % up / 51 % down |
| BTC 1h | 1,296 | 41–76 % up, 38–76 % down | 50.7 % (820) | 52 % up / 51 % down |
| GBPJPY 1h | 930 | 40–77 % | 47.2 % (578) | 53 % up / 48 % down |
| Gold 15m (60 days) | 344 | 38–81 % | 45.1 % (193) | 46 % up / 57 % down |

**What this means**

- **The zone is honest.** About half of pullbacks end inside it, a quarter stop before it and a quarter go deeper. That
  is exactly what a middle-half zone should do, and it holds on every market tested. So the zone is a good guide to
  *where* a pullback usually ends.
- **It doesn't predict the trend will continue.** After a pullback, the trend made a new high or low only 45–57 % of the
  time, close to a coin flip. A pullback reaching the zone is not by itself a reason to trade. Wait for the close
  beyond the green "pullback over" line, and keep the stop beyond the red "trend breaks" line.
- **Pullbacks are short.** On 1h charts the median pullback took 5–6 candles from the high/low, and a resumption took
  about 5 more.
