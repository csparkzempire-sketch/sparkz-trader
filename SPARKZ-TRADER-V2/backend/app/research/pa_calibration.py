"""
Are the price action map's percentages any good? An out-of-sample check on gold 1h (Dukascopy).

  python -m app.research.pa_calibration [--years 5] [--every 24]

Every `every` hours over the last `years` years, the map is computed on the 1,500 hourly candles BEFORE that moment
only; its continuation percentage (this chart's earlier structures with the same trend that continued first) is
recorded, then the following candles decide what happened: a close beyond the continuation level first (continued)
or beyond the reversal level first (reversed), within 150 candles. Reported: calibration by forecast band, and the
Brier score of the forecasts against a constant "base rate" forecast and a coin flip (lower is better).
Writes reports/studies/pa_calibration.json. Result (technical report section 27): no better than the base rate.
"""

from __future__ import annotations

import argparse
import json

import pandas as pd

from app.assistant.pa_map import pa_map
from app.config import REPORTS_DIR
from app.market.history import load_history


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--years", type=float, default=5)
    ap.add_argument("--every", type=int, default=24)
    a = ap.parse_args(argv)
    h = load_history("XAUUSD", "1h", "dukascopy").sort_values("timestamp").reset_index(drop=True)
    c = h["close"].to_numpy()
    rows = []
    for end in range(max(1500, len(h) - int(24 * 365 * a.years)), len(h) - 160, a.every):
        m = pa_map(h.iloc[end - 1500:end], 3600, 2)
        if not m or not m.get("scenarios") or m["history"].get("continue_pct") is None:
            continue
        sa, sb = m["scenarios"]
        up = sa["direction"] == "UP"
        hit = None
        for j in range(end, min(len(h), end + 150)):
            if (c[j] > sa["level"]) if up else (c[j] < sa["level"]):
                hit = 1
                break
            if (c[j] < sb["level"]) if up else (c[j] > sb["level"]):
                hit = 0
                break
        if hit is not None:
            rows.append((m["history"]["continue_pct"], hit))
    r = pd.DataFrame(rows, columns=["pred", "hit"])
    r["band"] = pd.cut(r.pred, [0, 50, 55, 60, 65, 100]).astype(str)
    p = r.pred / 100
    out = {"forecasts": len(r), "continued_pct": round(100 * r.hit.mean(), 1),
           "average_forecast_pct": round(float(r.pred.mean()), 1),
           "bands": {b: {"n": int(len(g)), "forecast_pct": round(float(g.pred.mean()), 1),
                         "actual_pct": round(100 * float(g.hit.mean()), 1)} for b, g in r.groupby("band")},
           "brier_map": round(float(((p - r.hit) ** 2).mean()), 4),
           "brier_base_rate": round(float(((r.hit.mean() - r.hit) ** 2).mean()), 4),
           "brier_coin_flip": round(float(((0.5 - r.hit) ** 2).mean()), 4)}
    print(json.dumps(out, indent=1))
    (REPORTS_DIR / "studies" / "pa_calibration.json").write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
