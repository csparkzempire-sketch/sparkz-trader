"""
Historical replay of the news engine: what WOULD the engine have decided, minute by minute, using only what was
available at each moment. A replay is research, never a record of a live decision, and is labelled REPLAY.

No look-ahead:
  - at each decision time t the engine sees only 1-minute candles that had CLOSED by t (the frame is cut at t
    before anything else touches it);
  - the actual figures are given to it only from release + `actual_delay` (default 1 minute: an assumption about
    when official data reaches the screen, stated in every result);
  - forecasts are only those recorded before the release (origin PRE_RELEASE_REFERENCE / LIVE_CAPTURE or a
    retrospective record whose forecast kind is a pre-release consensus); a later provider estimate is never used.
The engine's own decision function (app/news/intel/engine.decide) and settings are used unchanged: no parameter is
fitted here, and nothing changes the live engine.

Development / evaluation split: events are sorted by release time; the first 60 % are DEVELOPMENT (look at them as
much as needed), the last 40 % are EVALUATION. Each evaluation run is counted (data/news_perf/eval_runs.json) and
the count is shown with the results: repeated looks at the evaluation set make it less trustworthy.

Historical events can be loaded from data/news_perf/historical_events.csv (one row per figure) - see import_csv.
"""

from __future__ import annotations

import csv
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from app.config import DATA_DIR
from app.news.intel import cpi as cpi_mod
from app.news.intel import market as mk
from app.news.intel.engine import Settings, phase
from app.news.perf.records import RecordStore, event_header

DEV_SHARE = 0.6
PRE_RELEASE_FORECAST_KINDS = ("PROVIDER_CONSENSUS", "REFERENCE_ESTIMATE", "PRE_RELEASE_CONSENSUS")


def candles_until(df: pd.DataFrame, t: datetime) -> pd.DataFrame:
    """Only candles that had closed by t."""
    ts = pd.to_datetime(df["timestamp"], utc=True)
    return df[(ts + pd.Timedelta(minutes=1)) <= pd.Timestamp(t)].reset_index(drop=True)


def ohlc(df: pd.DataFrame) -> pd.DataFrame:
    """Mid OHLC for the engine's reaction measure (from bid/ask when available)."""
    if "mid_open" in df:
        return pd.DataFrame({"timestamp": df["timestamp"], "open": df["mid_open"], "high": df["mid_high"],
                             "low": df["mid_low"], "close": df["mid_close"]})
    sp = (df["ask_close"] - df["bid_close"]) if "ask_close" in df else 0.0
    return pd.DataFrame({"timestamp": df["timestamp"], "open": df["bid_open"] + sp / 2, "high": df["bid_high"] + sp / 2,
                         "low": df["bid_low"] + sp / 2, "close": df["bid_close"] + sp / 2})


def figures_for_replay(record: dict) -> tuple[dict, list[str]]:
    """{figure: {actual, forecast, previous}} using only pre-release forecasts; notes on what was excluded."""
    figs, notes = {}, []
    for k, f in (record.get("figures") or {}).items():
        fc = f.get("forecast") or {}
        ok = fc.get("kind") in PRE_RELEASE_FORECAST_KINDS and fc.get("value") is not None
        if fc.get("value") is not None and not ok:
            notes.append(f"{k}: forecast of kind {fc.get('kind')} not known to be pre-release - excluded")
        figs[k] = {"actual": (f.get("actual") or {}).get("value"), "forecast": fc.get("value") if ok else None,
                   "previous": (f.get("previous") or {}).get("value")}
    return figs, notes


def replay(record: dict, df: pd.DataFrame | None, info: dict, s: Settings | None = None,
           actual_delay: float = 1.0, step_min: int = 1) -> dict:
    """The engine's decisions for one event, minute by minute from 5 minutes before to the end of the window."""
    s = s or Settings()
    ev = record["event"]
    out = {"event": ev["key"], "label": "REPLAY (not a live decision)", "actual_delay_min": actual_delay,
           "assumptions": [f"official figures assumed visible {actual_delay:g} minute(s) after the release",
                           "decisions use only candles closed at each minute", "engine settings unchanged"],
           "timeline": []}
    if ev.get("family") not in ("cpi", "core_cpi"):
        out.update(status="NOT_SUPPORTED", why="the engine decides only for US CPI releases so far")
        return out
    if df is None or not len(df):
        out.update(status="INCOMPLETE", why=info.get("why") or "no historical prices")
        return out
    rel = datetime.fromisoformat(ev["release_utc"])
    figs, notes = figures_for_replay(record)
    out["notes"] = notes
    verified = all((f.get("forecast") or {}).get("kind") == "PROVIDER_CONSENSUS" for f in (record.get("figures") or {}).values())
    full = ohlc(df)
    spreads_pre = []
    if "ask_close" in df:
        w = df[(pd.to_datetime(df["timestamp"], utc=True) < pd.Timestamp(rel)) &
               (pd.to_datetime(df["timestamp"], utc=True) >= pd.Timestamp(rel - timedelta(minutes=30)))]
        spreads_pre = list((w["ask_close"] - w["bid_close"]).astype(float))
    t = rel - timedelta(minutes=5)
    end = rel + timedelta(minutes=s.window)
    last = None
    while t <= end:
        seen = candles_until(df, t)                                    # nothing after t exists for the engine
        known = t >= rel + timedelta(minutes=actual_delay)
        f_now = {k: {**v, "actual": v["actual"] if known else None} for k, v in figs.items()}
        analysis = {**cpi_mod.analyse(f_now), "official": True}
        has_actual = any(v["actual"] is not None for v in f_now.values())
        ph = phase(rel, t, has_actual, s)
        if len(seen):
            row = seen.iloc[-1]
            age = (pd.Timestamp(t) - (pd.to_datetime(row["timestamp"], utc=True) + pd.Timedelta(minutes=1))).total_seconds()
            if "ask_close" in seen:
                q = {"bid": float(row["bid_close"]), "ask": float(row["ask_close"]),
                     "mid": float(row["bid_close"] + row["ask_close"]) / 2,
                     "spread": float(row["ask_close"] - row["bid_close"])}
            else:
                q = {"mid": float(row["mid_close"]), "spread": None}
            q.update(age_s=max(age, 0.0), tick_time_age_s=max(age, 0.0), source=info.get("source"))
            ref = mk.price_at(ohlc(seen), rel - timedelta(minutes=5))
            react = mk.reaction(ohlc(seen), rel, t, q, spreads_pre, ref)
        else:
            q, react = {"unavailable": "no candle yet"}, {"available": False, "why": "no candle yet"}
        from app.news.intel.pathways import select
        d = select(ph=ph, analysis=analysis, react=react, quote=q, dxy=None, yields_available=False, now=t,
                   release=rel, s=s, df1=ohlc(seen) if len(seen) else None, consensus_verified=verified)
        key = (d["decision"], d.get("confidence"), ph, d.get("reason_code"), d.get("pathway"))
        if key != last:
            out["timeline"].append({"time": t.isoformat(), "phase": ph, "decision": d["decision"],
                                    "confidence": d.get("confidence"), "scenario": analysis.get("scenario"),
                                    "reasons": d["reasons"], "against": d.get("against"),
                                    "reason_code": d.get("reason_code"), "pathway": d.get("pathway"),
                                    "signal_type": d.get("signal_type")})
            last = key
        t += timedelta(minutes=step_min)
    trades = [x for x in out["timeline"] if x["decision"] in ("BUY", "SELL")]
    out["evaluated_decision"] = trades[0] if trades else (out["timeline"][-2] if len(out["timeline"]) > 1 else out["timeline"][-1])
    out["status"] = "COMPLETE"
    return out


def split(events: list[dict]) -> dict:
    """Chronological development / evaluation split."""
    ev = sorted(events, key=lambda e: e["release_utc"])
    cut = int(len(ev) * DEV_SHARE)
    return {"development": [e["key"] for e in ev[:cut]], "evaluation": [e["key"] for e in ev[cut:]]}


def count_eval_run(path: Path | None = None) -> int:
    p = path or DATA_DIR / "news_perf" / "eval_runs.json"
    try:
        n = json.loads(p.read_text()).get("runs", 0)
    except (OSError, ValueError):
        n = 0
    n += 1
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"runs": n, "last": datetime.now(timezone.utc).isoformat(timespec="seconds")}))
    except OSError:
        pass
    return n


FIELDS = ("key", "name", "country", "currency", "family", "release_utc", "figure", "actual", "forecast", "previous",
          "revised_previous", "actual_source", "forecast_source", "forecast_kind", "retrieved_at")


def import_csv(path: Path, store: RecordStore) -> list[dict]:
    """Historical events (one row per figure, columns FIELDS) -> RETROSPECTIVE records. Rows must name a source for
    every value; forecast_kind PRE_RELEASE_CONSENSUS only when the forecast is the consensus published BEFORE the
    release (e.g. an archived calendar snapshot)."""
    rows = list(csv.DictReader(path.open(encoding="utf-8")))
    by: dict[str, list[dict]] = {}
    for r in rows:
        missing = [k for k in FIELDS if k not in r]
        if missing:
            raise ValueError(f"missing columns: {', '.join(missing)}")
        if r["actual"] and not r["actual_source"]:
            raise ValueError(f"{r['key']} {r['figure']}: an actual value needs its source")
        by.setdefault(r["key"], []).append(r)
    out = []
    for key, rs in by.items():
        r0 = rs[0]
        rel = datetime.fromisoformat(r0["release_utc"])
        if rel.tzinfo is None:
            raise ValueError(f"{key}: release_utc must include the time zone (e.g. +00:00)")
        figs = {}
        for r in rs:
            num = (lambda v: float(v) if v not in ("", None) else None)
            figs[r["figure"]] = {
                "actual": {"value": num(r["actual"]), "kind": "OFFICIAL_ACTUAL", "source": r["actual_source"],
                           "retrieved_at": r["retrieved_at"]},
                "forecast": {"value": num(r["forecast"]), "kind": r["forecast_kind"] or "UNKNOWN",
                             "source": r["forecast_source"], "retrieved_at": r["retrieved_at"]},
                "previous": {"value": num(r["previous"]), "kind": "PREVIOUS_PUBLISHED", "source": r["actual_source"]},
                "revised_previous": {"value": num(r["revised_previous"]), "kind": "PREVIOUS_REVISED",
                                     "source": r["actual_source"]} if r["revised_previous"] else None}
        out.append(store.append({"origin": "RETROSPECTIVE",
                                 "event": event_header(key, r0["name"], r0["country"], r0["currency"], r0["family"], rel),
                                 "figures": figs, "provenance": {"imported_from": path.name}}))
    return out
