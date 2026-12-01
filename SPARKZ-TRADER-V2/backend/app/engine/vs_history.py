"""
Live results against history, per market: is each market doing what its history study (reports/studies) says?

For the gold robot and every market of the multi-market robot: the live closed trades (count, win rate, average R,
net), the study's numbers, and the RANGE history expects for an average over that many trades (study average
± 2 standard errors: sd / sqrt(n)), and the same for the win rate. A verdict:

  no trades yet / too few to judge (under 10; 30 for a firm view) / in line with history /
  below what history expects (look closer: costs, fills, the market may differ) / above history's range (likely luck)

R: the loss at the stop when the trade opened (the gold robot's planned risk; a multi-market trade's APPROVAL_RISK).
"""

from __future__ import annotations

import json
import math
import re

from app.config import REPORTS_DIR

# market (plain or broker name) -> daily study file
STUDIES = {"XAUUSD": "assistant_dukascopy_1d", "GOLD": "assistant_dukascopy_1d", "BTCUSD": "assistant_btcusd_1d",
           "ETHUSD": "assistant_ethusd_1d", "EURUSD": "assistant_eurusd_1d", "GBPUSD": "assistant_gbpusd_1d",
           "USDJPY": "assistant_usdjpy_1d", "EURJPY": "assistant_eurjpy_1d", "GBPJPY": "assistant_gbpjpy_1d",
           "US500": "assistant_usa500idxusd_1d", "USA500": "assistant_usa500idxusd_1d", "SPX500": "assistant_usa500idxusd_1d",
           "USTEC": "assistant_usatechidxusd_1d", "NAS100": "assistant_usatechidxusd_1d", "USTECH": "assistant_usatechidxusd_1d",
           "USOIL": "assistant_lightcmdusd_1d", "WTI": "assistant_lightcmdusd_1d", "XTIUSD": "assistant_lightcmdusd_1d"}
ROBOT_TF = {"1d": "assistant_dukascopy_1d", "4h": "assistant_dukascopy_4h", "15m": "assistant_dukascopy"}
MIN_JUDGE, FIRM = 10, 30


def study_for(symbol: str, timeframe: str = "1d") -> dict | None:
    from app.market.watch import canonical

    s = re.sub(r"[^A-Z0-9]", "", canonical(symbol))                       # BTCUSDm -> BTCUSD
    name = STUDIES.get(s) if timeframe == "1d" else (ROBOT_TF.get(timeframe) if s in ("XAUUSD", "GOLD") else None)
    if not name:
        return None
    f = REPORTS_DIR / "studies" / f"{name}.json"
    if not f.exists():
        return None
    o = json.loads(f.read_text())["overall"]
    n, se = o.get("trades") or 0, o.get("standard_error_r")
    if not n or se is None:
        return None
    return {"file": f.name, "trades": n, "win_rate_pct": o.get("win_rate_pct"), "avg_r": o.get("expectancy_r"),
            "sd_r": se * math.sqrt(n), "t": o.get("t_stat")}


def compare(live_r: list[float], hist: dict | None) -> dict:
    n = len(live_r)
    live = {"trades": n, "avg_r": round(sum(live_r) / n, 3) if n else None,
            "win_rate_pct": round(100 * sum(r > 0 for r in live_r) / n, 1) if n else None,
            "net_r": round(sum(live_r), 2)}
    out = {"live": live, "history": hist, "expected_avg_r": None, "expected_win_rate_pct": None}
    if hist is None:
        out["verdict"], out["level"] = "no history study for this market", "none"
        return out
    if n == 0:
        out["verdict"], out["level"] = "no closed trade yet", "none"
        return out
    half = 2 * hist["sd_r"] / math.sqrt(n)
    lo, hi = hist["avg_r"] - half, hist["avg_r"] + half
    p = (hist["win_rate_pct"] or 0) / 100
    wh = 2 * math.sqrt(max(p * (1 - p), 1e-9) / n)
    out["expected_avg_r"] = [round(lo, 3), round(hi, 3)]
    out["expected_win_rate_pct"] = [round(100 * max(0.0, p - wh), 1), round(100 * min(1.0, p + wh), 1)]
    if n < MIN_JUDGE:
        out["verdict"], out["level"] = f"too few trades to judge ({n}; at least {MIN_JUDGE}, {FIRM} for a firm view)", "wait"
    elif live["avg_r"] < lo:
        out["verdict"], out["level"] = ("below what history expects: look closer (costs, fills, or the market may "
                                        "behave differently now)"), "bad"
    elif live["avg_r"] > hi:
        out["verdict"], out["level"] = "above history's range: good, but most likely luck so far", "good"
    else:
        out["verdict"], out["level"] = ("in line with history" + ("" if n >= FIRM else f" (firmer after {FIRM} trades)")), "ok"
    return out


def build(robot_trades: dict | None, approvals: dict | None, robot_timeframe: str = "1d") -> list[dict]:
    """One row per market: the gold robot's market from GET /api/trades, the others from the multi-market robot."""
    rows = []
    t = robot_trades or {}
    if t:
        unit = t.get("r_unit_usd")
        rs = [x["pnl"] / (x.get("planned_risk") or unit) for x in t.get("trades", []) if (x.get("planned_risk") or unit)]
        rows.append({"market": t.get("symbol", "XAUUSD"), "robot": "gold robot",
                     **compare(rs, study_for(t.get("symbol", "XAUUSD"), robot_timeframe))})
    a = approvals or {}
    by: dict[str, list[float]] = {}
    for p in a.get("history", []):
        if p.get("status") == "CLOSED" and p.get("profit") is not None and p.get("risk_per_trade"):
            by.setdefault(p["symbol"], []).append(p["profit"] / p["risk_per_trade"])
    symbols = set(by) | {m["symbol"] for m in a.get("market_modes", []) if m.get("mode") != "off"}
    for sym in sorted(symbols):
        rows.append({"market": sym, "robot": "multi-market robot", **compare(by.get(sym, []), study_for(sym))})
    return rows
