# Changelog

All notable changes to SPARKZ Trader. Versions follow [semantic versioning](https://semver.org): 1.x keeps the
current setup working; a 2.0 would mean something you must change on your side.

## [Unreleased]

### Changed
- sparkz-trader.vercel.app is now the SPARKZ front door: it checks that your SPARKZ is online and opens the current
  dashboard (or the phone app on phones). The old research site is retired from Vercel, and its addresses redirect.
### Added
- `SETUP_FIXED_ADDRESS.bat`: a permanent https address for SPARKZ through a named Cloudflare tunnel. START_SPARKZ
  opens it at every start, and setup works again on a second machine such as a VPS (`docs/FIXED_ADDRESS.md`).
- `/api/ping`: a login-free "is SPARKZ online" check for the front door.
- The scalper's demo trial (dashboard > Scalper, Telegram `/scalp_trial`): every demo run recorded and compared with
  the gold backtest of the same settings; safety stops (daily loss, losing streak, trial loss limit, lot cap); and a
  finish line (300 runs: PASSED / FAILED / NOT PROVEN). DEMO only; a pass unlocks nothing (`docs/SCALPER_TRIAL.md`).
- The trial checks the two things lot doubling needs: an edge at a fixed 0.01 lot, and wins coming in streaks.
- House-money doubling for the press scalper (`SCALP_SIZING=house`): a bigger trade risks only the run's winnings
  plus the first trade's risk; `SCALP_MAX_DOUBLINGS` banks a run after that many bigger trades.
- Basket mode for the demo scalper (`SCALP_MODE=basket`): N identical trades with one take profit and one stop at a
  set % of equity, lots growing with the balance; the trial counts each basket as one trade.
### Fixed
- The research site's pages answered 404 on Vercel (#80).
- The provenance check ("is the running strategy code the code the study tested?") hashed Python's ast.dump text,
  which changed in Python 3.13, so unchanged code looked changed on Python 3.12/3.13. It now hashes a fixed,
  version-independent form of the code; the record was re-made after confirming on Python 3.11 that the code is
  unchanged since the study (evidence commit 694394e).
- A second assistant backtest in the same server could crash ("single positional indexer is out-of-bounds") or use
  the wrong candles: the study cached each context's close times by id(ctx), and Python reuses ids. The close times
  now live on the context itself. Live robots were not affected (they do not use this cache). The provenance record
  was re-made: only app/assistant/study.py changed, and a single study per process (how the evidence was made)
  gives the same results either way.
- `SCALP_MODE=basket` in .env was overridden by a scalper setting saved earlier in the phone app's Settings: the
  Mode choice there only offered press and ladder, and saved settings are kept over .env. Basket, house-money sizing
  and the basket settings can now be chosen there, and the trial's scorecard follows the settings in use.

## [1.0.0] - 2026-12-19

The first official release. It brings together everything built since September 2026 (pull requests #1 to #78).

### Research site (`frontend/`, `backend/`, live at sparkz-trader.vercel.app)
- FX and crypto market data, indicators, market regimes, ML probability estimates, cost-aware backtests with
  look-ahead checks, walk-forward tests and stress tests (#1, #2, #14, #17).
- Paper-trading accounts with fixed targets, drawdown halts, live-trading readiness checklist and hourly updates
  from the `paper-trading` branch (#3, #4, #7, #8, #15, #16, #18, #20).
- Research results page and hosted Paper Desk (#9, #10, #11, #12, #19).
- Landing page with one call to action, privacy policy, terms, cookie consent, consent-gated Vercel Web
  Analytics, SEO, social preview image and accessibility fixes (#78).

### SPARKZ dashboard, robot and phone app (`SPARKZ-TRADER-V2/`)
- Market data from MOCK, Yahoo, OANDA, Dukascopy and MetaTrader 5; candle archives and downloaders (#21, #23, #24, #25).
- Adaptive grid and basket simulator, market structure, structure setups and walk-forward filters (#21, #26, #27).
- MT5 bridge: live quotes, demo execution, real-account execution behind explicit switches, real stop loss and
  take profit, safer execution (stale price, order check, never twice, reconnect) (#27, #30, #31, #48, #57).
- Market assistant across timeframes and strategies, chart page with scans and price-action map (#29, #39-#42, #65, #67, #69).
- Multi-market robot with Off / Ask me / Automatic, trade approvals, total risk limit, direction switch, margin
  guard, account guard on MT5 equity (#44, #48, #50, #62, #70, #72).
- Telegram alerts, weekly report and pause / resume / status commands (#37, #51, #56).
- Economic news centre, news filter, news intelligence and news performance engines (#54, #71, #74).
- Hybrid strategy selector with validation review and provisional status; read-only MT5 specification collector (#73).
- Candlestick, chart-pattern and SPARKZ Quant engines, and SUMI unified market intelligence, all in shadow mode (#74).
- Demo forward test of every strategy side by side on the MT5 demo account (#75).
- Analysis desk: manual-trading setups for every watched market, drawn on the dashboard and in MT5 with the
  drawing-only `SPARKZ_Desk` expert (#76, #77).
- Installable phone app (PWA) with secure login, live updates and remote controls (#60, #61, #64).
- One-click Windows start, auto-start on a VPS, phone access through a Cloudflare tunnel (#43, #46, #47, #54, #56, #68).
- Login dialog with spam trap, HTTPS behind a public proxy, security headers, compression, real 404 page (#78).

### Research and studies
- Edge searches on gold, EURUSD, GBPUSD, USDJPY, crypto, yen crosses, US indices and oil; lot-escalation,
  compounding, break-even and split-exit studies. Published results include the strategies that failed (#32-#36, #38, #52, #53, #66, #70).
- The recommended setup (daily trend-following on gold, BTC and ETH) is the only strategy family with a positive
  record after costs; everything else stays in shadow or demo.

### Safety defaults in 1.0.0
- Real-money trading stays locked unless it is switched on deliberately on the PC; the demo forward test only
  trades demo accounts; new engines run in shadow mode; the risk manager is the final authority.

### Licence
- SPARKZ Trader is proprietary: all rights reserved by C-SPARKZ EMPIRE (see `LICENSE`).

[1.0.0]: https://github.com/csparkzempire-sketch/sparkz-trader/releases/tag/v1.0.0
