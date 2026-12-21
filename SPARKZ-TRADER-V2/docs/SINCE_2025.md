# Have the markets changed since January 2025?

`python -m app.research.since_2025` (from `backend/`) splits every daily strategy's stored history-study trades at
**20 January 2025** (the US presidential inauguration). It compares the record before with the record since, up to the
end of the data (October to December 2026). Nothing is re-optimised. Results: `reports/studies/since_2025.json`. Use
`--cut YYYY-MM-DD` for another date.

R = result per trade in units of the risk taken, after costs. The 95 % range is a bootstrap range. With about
22 months since the cut, single markets have only 40 to 70 trades, so the ranges are wide.

## The strategy SPARKZ trades: daily trend-following (every trade)

| Market | Before: trades, avg R, win % | Since 20 Jan 2025: trades, avg R (95 % range), win % | Changed? (p) | Verdict |
|---|---|---|---|---|
| Gold | 448, +0.126, 44.9 % | 39, **+0.171** (-0.18 to +0.53), 51.3 % | no (0.83) | holding up |
| BTC | 187, +0.224, 45.5 % | 45, **+0.379** (+0.03 to +0.73), 60.0 % | no (0.45) | holding up |
| ETH | 163, +0.252, 49.1 % | 43, **+0.327** (-0.01 to +0.67), 55.8 % | no (0.73) | holding up |

- None of the three got worse; all three did a little better. The changes are within normal luck (p well above 0.05).
- Short trades (SELL) improved the most: gold +0.03 to +0.14, BTC +0.07 to +0.37, ETH +0.07 to +0.26 R.
- Half-years since the cut: gold 2025H1 was negative (-0.18 R, 8 trades), and both gold and BTC are near zero in 2026H2.
  Watch it, but these are 10-trade samples.

## The daily assistant on 11 markets (per quarter, from 2025 Q1)

| Market | Before: avg R | Since 2025: avg R (95 % range) | Verdict |
|---|---|---|---|
| Gold | +0.118 | +0.264 (-0.04 to +0.59) | holding up |
| BTC | +0.222 | +0.385 (+0.18 to +0.61) | holding up |
| ETH | +0.252 | +0.308 (+0.05 to +0.56) | holding up |
| EURUSD | +0.047 | +0.092 (-0.10 to +0.30) | about zero, as before |
| USDJPY | +0.001 | +0.046 (-0.25 to +0.30) | about zero, as before |
| Nasdaq 100 | +0.031 | +0.070 (-0.30 to +0.44) | about zero, as before |
| GBPUSD | -0.059 | -0.082 (-0.22 to +0.03) | weaker (was already negative) |
| EURJPY | -0.029 | -0.164 (-0.39 to +0.06) | weaker |
| GBPJPY | +0.008 | -0.226 (-0.50 to +0.04) | weaker |
| US oil | +0.070 | -0.191 (-0.41 to +0.12) | weaker |
| S&P 500 | -0.029 | -0.173 (-0.58 to +0.31) | weaker |

## What it means

1. **Markets changed for some instruments, not for the ones SPARKZ trades.** Yen crosses (EURJPY, GBPJPY), oil and
   the S&P 500 did worse since 2025. They were never traded by SPARKZ because they had no edge before either. Gold,
   BTC and ETH, the PROVEN markets, held up.
2. **Don't flip the signals.** No market is BROKEN, meaning significantly negative. Trading the opposite way would
   bet on noise while still paying the spread on every trade.
3. **The true future test is the demo forward test** (`docs/FORWARD_TEST.md`). The strategies were chosen on history
   that includes 2025 and 2026, so this is a period split, not an unseen future. Let the forward test run on the MT5
   demo for 2 to 3 months before trusting any strategy with real money.
4. Re-run this study whenever the history studies are refreshed with new data, to see whether the recent record keeps
   holding up.
