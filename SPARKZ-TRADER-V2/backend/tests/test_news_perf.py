"""AI NEWS PERFORMANCE: immutable records, provenance, prices and their quality, reaction measures, BUY / SELL /
WAIT / NO_TRADE assessment, look-ahead-free replay, statistics with sample sizes, and the 10 Dec 2026 CPI record."""

import csv
import gzip
import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from app.news.perf import assess as A
from app.news.perf.prices import Prices
from app.news.perf.records import RecordStore, event_header, from_engine_session
from app.news.perf.replay import candles_until, count_eval_run, import_csv, replay, split
from app.news.perf.service import Performance

REL = datetime(2026, 12, 10, 13, 30, tzinfo=timezone.utc)
EV = event_header("us_cpi_2026_11", "US NOVEMBER 2026 CPI", "US", "USD", "cpi", REL)


def store(tmp_path):
    return RecordStore(local=tmp_path / "records.jsonl", seed=tmp_path / "seed.jsonl")


def write_prices(folder: Path, path=lambda m: 0.0, spread_pts=20, day=REL, gap=None):
    """MT5-export style CSV (BID candles + recorded spread) around the release; gold point 0.01."""
    folder.mkdir(parents=True, exist_ok=True)
    rows = []
    prev = None
    for i in range(-90, 300):
        t = day + timedelta(minutes=i)
        c = 4000.0 + (path(i) if i >= 0 else 0.0) + 0.05 * np.sin(i)
        o = c if prev is None else prev                  # each candle opens at the previous close
        prev = c
        if gap and gap[0] <= i < gap[1]:
            continue
        rows.append([t.isoformat(), o, max(o, c) + 0.3, min(o, c) - 0.3, c, spread_pts, 0.01, "XAUUSDm"])
    p = folder / f"XAUUSD_{day:%Y-%m-%d}.csv"
    with open(p, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time_utc", "open", "high", "low", "close", "spread_points", "point", "broker_symbol"])
        w.writerows(rows)
    return p


def prices_with(tmp_path, **kw):
    write_prices(tmp_path / "news_perf" / "prices", **kw)
    return Prices(tmp_path)


def hot_record(kind="PROVIDER_CONSENSUS"):
    def f(a, fc):
        return {"actual": {"value": a, "kind": "OFFICIAL_ACTUAL", "source": "BLS"},
                "forecast": {"value": fc, "kind": kind, "source": "calendar"}}
    return {"origin": "LIVE_CAPTURE" if kind == "PROVIDER_CONSENSUS" else "RETROSPECTIVE", "event": EV,
            "figures": {"cpi_mm": f(0.1, -0.1), "cpi_yy": f(3.9, 3.7), "core_cpi_mm": f(0.4, 0.2),
                        "core_cpi_yy": f(3.1, 2.9)}}


# ---------------------------------------------------------------- records: immutable, with provenance
def test_records_are_append_only_hashed_and_tamper_evident(tmp_path):
    s = store(tmp_path)
    r = s.append(hot_record())
    assert s.append(hot_record())["record_id"] == r["record_id"] and len(s.all()) == 1     # no duplicate
    lines = s.local.read_text().splitlines()
    bad = json.loads(lines[0])
    bad["figures"]["core_cpi_mm"]["actual"]["value"] = 0.9                               # edited after the fact
    s.local.write_text(json.dumps(bad) + "\n")
    assert s.tampered() and s.for_event("us_cpi_2026_11") == []
    with pytest.raises(ValueError):
        s.append({"origin": "GUESSED", "event": EV})


def test_corrections_supersede_never_overwrite(tmp_path):
    s = store(tmp_path)
    r1 = s.append({**hot_record(), "origin": "RETROSPECTIVE"})
    r2 = s.append({**hot_record(), "origin": "RETROSPECTIVE", "supersedes": r1["record_id"], "note": "fixed"})
    recs = s.for_event("us_cpi_2026_11")
    assert [x["_superseded"] for x in recs] == [True, False] and recs[1]["record_id"] == r2["record_id"]


def test_timestamps_and_time_zones():
    assert EV["release_utc"] == "2026-12-10T13:30:00+00:00" and EV["release_lagos"] == "2026-12-10T14:30:00+01:00"
    summer = event_header("x", "x", "US", "USD", "cpi", datetime(2026, 7, 14, 12, 30, tzinfo=timezone.utc))
    assert summer["release_lagos"].startswith("2026-07-14T13:30")
    with pytest.raises(ValueError):
        event_header("x", "x", "US", "USD", "cpi", datetime(2026, 12, 10, 13, 30))          # naive time refused


def test_missing_event_and_missing_forecast_snapshot(tmp_path):
    s = store(tmp_path)
    p = Performance(s, Prices(tmp_path))
    assert p.evaluate("nope")["status"] == "INCOMPLETE"
    rec = hot_record()
    for f in rec["figures"].values():
        f.pop("forecast")
    s.append(rec)
    e = p.evaluate("us_cpi_2026_11")
    assert e["status"] == "INCOMPLETE" and any("no forecast recorded before the release" in w for w in e["warnings"])
    assert e["analysis"]["figures"]["core_cpi_mm"]["status"] == "NO FORECAST"


def test_a_later_forecast_is_never_used_as_the_original(tmp_path):
    s = store(tmp_path)
    s.append(hot_record(kind="LATER_PROVIDER_ESTIMATE"))
    e = Performance(s, Prices(tmp_path)).evaluate("us_cpi_2026_11")
    assert all("forecast" not in f for f in e["figures"].values())


def test_revised_previous_kept_apart(tmp_path):
    s = store(tmp_path)
    rec = hot_record()
    rec["figures"]["cpi_mm"]["previous"] = {"value": 0.4, "kind": "PREVIOUS_PUBLISHED", "source": "calendar"}
    rec["figures"]["cpi_mm"]["revised_previous"] = {"value": 0.3, "kind": "PREVIOUS_REVISED", "source": "BLS"}
    s.append(rec)
    f = Performance(s, Prices(tmp_path)).merged("us_cpi_2026_11")["figures"]["cpi_mm"]
    assert f["previous"]["value"] == 0.4 and f["revised_previous"]["value"] == 0.3


# ---------------------------------------------------------------- prices and their quality
def test_price_sources_and_quality_labels(tmp_path):
    df, info = Prices(tmp_path).window("XAUUSD", REL - timedelta(hours=1), REL + timedelta(hours=4))
    assert df is None and info["quality"] == "NONE"
    df, info = prices_with(tmp_path).window("XAUUSD", REL - timedelta(hours=1), REL + timedelta(hours=4))
    assert info["quality"] == "BID_PLUS_MT5_SPREAD" and abs(float((df["ask_close"] - df["bid_close"]).iloc[0]) - 0.2) < 1e-9
    mid = tmp_path / "m" / "candles" / "dukascopy"
    mid.mkdir(parents=True)
    with gzip.open(mid / "XAUUSD_1m.csv.gz", "wt") as f:
        f.write("timestamp,open,high,low,close,volume\n")
        for i in range(-60, 250):
            f.write(f"{(REL + timedelta(minutes=i)).isoformat()},4000,4000.5,3999.5,4000.1,1\n")
    df, info = Prices(tmp_path / "m").window("XAUUSD", REL - timedelta(hours=1), REL + timedelta(hours=4))
    assert info["quality"] == "MID_ONLY" and "ask_close" not in df


def test_reaction_measures_every_horizon_without_look_ahead(tmp_path):
    pr = prices_with(tmp_path, path=lambda m: -0.5 * min(m, 20) + (0.4 * (m - 60) if m > 60 else 0))
    df, info = pr.window("XAUUSD", REL - timedelta(hours=1), REL + timedelta(hours=4, minutes=5))
    r = A.reaction(df, info, REL)
    assert r["status"] == "COMPLETE" and set(r["horizons"]) == {"1", "3", "5", "15", "30", "60", "240"}
    h15 = r["horizons"]["15"]
    assert h15["direction"] == "DOWN" and h15["mae_up"] > 0 and r["reference"]["spread"] == pytest.approx(0.2)
    assert r["horizons"]["240"]["direction"] == "UP" and r["reversal"] is True
    assert A.at(df, REL) == A.at(df[pd.to_datetime(df["timestamp"], utc=True) < pd.Timestamp(REL)], REL)


def test_missing_gold_prices_and_gaps(tmp_path):
    r = A.reaction(None, {"quality": "NONE", "why": "no history"}, REL)
    assert r["status"] == "INCOMPLETE"
    pr = prices_with(tmp_path, gap=(50, 75))
    df, info = pr.window("XAUUSD", REL - timedelta(hours=1), REL + timedelta(hours=4))
    assert A.reaction(df, info, REL)["horizons"]["60"]["status"] == "MISSING"           # never interpolated


# ---------------------------------------------------------------- decisions
def frame(tmp_path, path):
    return prices_with(tmp_path, path=path).window("XAUUSD", REL - timedelta(hours=1), REL + timedelta(hours=5))


def dec(d, minute=10, reasons=None):
    return {"decision": d, "time": (REL + timedelta(minutes=minute)).isoformat(), "reasons": reasons or []}


def test_buy_and_sell_assessment_with_costs(tmp_path):
    df, info = frame(tmp_path, lambda m: 0.3 * m)                    # gold rises 0.3 per minute
    b = A.assess(dec("BUY"), df, info)
    assert b["result"] == "CORRECT_DIRECTION" and b["executable_net"] > 0 and b["beats_costs"]
    assert b["round_trip_cost"] == pytest.approx(0.2 + 2 * A.SLIPPAGE)
    s = A.assess(dec("SELL"), df, info)
    assert s["result"] == "WRONG_DIRECTION" and s["executable_net"] < 0 and s["mae"] > 0


def test_direction_right_but_not_after_costs(tmp_path):
    df, info = frame(tmp_path, lambda m: 0.003 * m)                  # +0.18 in an hour: less than 0.4 costs
    b = A.assess(dec("BUY"), df, info)
    assert b["direction"] == "CORRECT_DIRECTION" and b["beats_costs"] is False


def test_adverse_move_first(tmp_path):
    df, info = frame(tmp_path, lambda m: -2.0 * (m - 10) if 10 <= m <= 20 else (-20 + 3 * (m - 20) if m > 20 else 0))
    b = A.assess(dec("BUY"), df, info)
    assert b["adverse_first"] is True and b["mae"] >= 19


def test_mid_only_never_gives_a_trading_result(tmp_path):
    mid = tmp_path / "candles" / "dukascopy"
    mid.mkdir(parents=True)
    with gzip.open(mid / "XAUUSD_1m.csv.gz", "wt") as f:
        f.write("timestamp,open,high,low,close,volume\n")
        for i in range(-60, 300):
            c = 4000 + 0.3 * max(i, 0)
            f.write(f"{(REL + timedelta(minutes=i)).isoformat()},{c},{c + .2},{c - .2},{c},1\n")
    df, info = Prices(tmp_path).window("XAUUSD", REL - timedelta(hours=1), REL + timedelta(hours=5))
    b = A.assess(dec("BUY"), df, info)
    assert b["direction"] == "CORRECT_DIRECTION" and b["executable_net"] is None and "no bid / ask" in b["executable_note"]
    w = A.assess(dec("WAIT"), df, info)
    assert w["result"] == "NEUTRAL" and "cannot say" in w["note"]


def test_wait_assessment(tmp_path):
    df, info = frame(tmp_path, lambda m: 0.0)
    assert A.assess(dec("WAIT"), df, info)["result"] == "AVOIDED"                        # nothing to catch
    df, info = frame(tmp_path / "b", lambda m: 0.5 * m)
    later = [dec("WAIT", 10), dec("BUY", 20)]
    w = A.assess(dec("WAIT"), df, info, later=later)
    assert w["result"] == "MISSED" and w["later_signal"].startswith("BUY")


def test_no_trade_assessment():
    for text, reason in (("live market confirmation unavailable: no MT5 price", "DATA UNAVAILABLE"),
                         ("spread 3.1 is 4.0x its pre-release normal", "SPREAD"),
                         ("the trading window (60 minutes after the release) is over", "WINDOW OVER"),
                         ("trading is stopped: EMERGENCY", "TRADING STOPPED")):
        r = A.assess(dec("NO_TRADE", reasons=[text]), None, {})
        assert r["result"] == "JUSTIFIED" and r["reason"] == reason
    assert A.assess(dec("NO_TRADE", reasons=["because"]), None, {})["result"] == "UNEXPLAINED"
    assert A.assess(None, None, {})["status"] == "INCOMPLETE"
    assert A.assess(dec("BUY"), None, {"why": "no prices"})["status"] == "INCOMPLETE"


# ---------------------------------------------------------------- replay without look-ahead
def test_replay_uses_only_closed_candles_and_finds_the_sell(tmp_path):
    df, info = frame(tmp_path, lambda m: -0.9 * min(m, 12))          # hot CPI, gold falls and holds
    rec = hot_record()
    out = replay(rec, df, info)
    phases = [x["phase"] for x in out["timeline"]]
    assert out["status"] == "COMPLETE" and phases[0] == "RELEASE_PENDING" and "MARKET_CONFIRMATION" in phases
    first = out["evaluated_decision"]
    assert first["decision"] == "SELL" and datetime.fromisoformat(first["time"]) >= REL + timedelta(minutes=5)
    # look-ahead check: change every price AFTER the decision time: the decision at that time is unchanged
    cut = datetime.fromisoformat(first["time"])
    df2 = df.copy()
    later = pd.to_datetime(df2["timestamp"], utc=True) >= pd.Timestamp(cut)
    for c in ("bid_open", "bid_high", "bid_low", "bid_close", "ask_close", "mid_close"):
        df2.loc[later, c] = df2.loc[later, c] + 50.0
    out2 = replay(rec, df2, info)
    assert out2["evaluated_decision"]["time"] == first["time"] and out2["evaluated_decision"]["decision"] == "SELL"
    assert len(candles_until(df, cut)) == int((pd.to_datetime(df["timestamp"], utc=True) + pd.Timedelta(minutes=1)
                                                <= pd.Timestamp(cut)).sum())


def test_replay_never_sees_the_actual_before_it_is_out(tmp_path):
    df, info = frame(tmp_path, lambda m: -0.9 * min(m, 12))
    out = replay(hot_record(), df, info, actual_delay=3)
    before = [x for x in out["timeline"] if datetime.fromisoformat(x["time"]) < REL + timedelta(minutes=3)]
    assert all(x["scenario"] in ("PENDING", None) for x in before)


def test_replay_of_unsupported_events_and_missing_prices():
    nfp = {"event": event_header("nfp", "NFP", "US", "USD", "nfp", REL), "figures": {}}
    assert replay(nfp, None, {})["status"] == "NOT_SUPPORTED"
    assert replay(hot_record(), None, {"why": "no prices"})["status"] == "INCOMPLETE"


def test_chronological_split_and_evaluation_counter(tmp_path):
    evs = [{"key": f"e{i}", "release_utc": (REL + timedelta(days=30 * i)).isoformat()} for i in (3, 0, 4, 1, 2)]
    sp = split(evs)
    assert sp == {"development": ["e0", "e1", "e2"], "evaluation": ["e3", "e4"]}
    assert count_eval_run(tmp_path / "runs.json") == 1 and count_eval_run(tmp_path / "runs.json") == 2


# ---------------------------------------------------------------- statistics
def test_statistics_report_sample_sizes_and_intervals():
    assert A.wilson(0, 0) is None and A.wilson(5, 10) == [0.237, 0.763]
    st = A.strategy([1.0, -0.5, 2.0, -1.0])
    assert st["trades"] == 4 and st["sample"] == "INSUFFICIENT SAMPLE" and st["profit_factor"] == 2.0
    assert st["max_drawdown"] == 1.0 and st["win_rate"]["ci95"] and st["expectancy"]["n"] == 4
    items = [{"event": "a", "category": "inflation", "instrument": "XAUUSD",
              "assessment": {"status": "ASSESSED", "decision": "BUY", "direction": "CORRECT_DIRECTION", "mfe": 3,
                             "mae": 1, "executable_net": 1.5, "result": "CORRECT_DIRECTION"}},
             {"event": "b", "category": "inflation", "instrument": "XAUUSD",
              "assessment": {"status": "ASSESSED", "decision": "SELL", "direction": "WRONG_DIRECTION", "mfe": 1,
                             "mae": 4, "executable_net": -2.0, "result": "WRONG_DIRECTION"}},
             {"event": "c", "category": "employment", "instrument": "XAUUSD",
              "assessment": {"status": "ASSESSED", "decision": "WAIT", "result": "AVOIDED"}},
             {"event": "d", "category": "inflation", "instrument": "XAUUSD", "assessment": {"status": "INCOMPLETE"}}]
    s = A.summary(items)
    assert s["events_total"] == 4 and s["assessed"] == 3 and s["incomplete"] == 1
    assert s["directional_accuracy"] == {"value": 0.5, "n": 2, "ci95": A.wilson(1, 2)}
    assert s["false_sell_rate"]["value"] == 1.0 and s["false_buy_rate"]["value"] == 0.0
    assert s["coverage"]["value"] == pytest.approx(2 / 3, abs=1e-3) and s["wait_results"]["AVOIDED"] == 1
    assert s["by_category"]["inflation"]["trades"] == 2 and s["strategy"]["sample"] == "INSUFFICIENT SAMPLE"


# ---------------------------------------------------------------- live captures and the 10 December record
def test_live_engine_session_becomes_a_live_record_and_is_assessed(tmp_path):
    sess = {"id": "us_cpi_2026_11", "title": "US NOVEMBER 2026 CPI", "release": REL.isoformat(), "currency": "USD",
            "figures": {"core_cpi_mm": {"actual": 0.4, "actual_kind": "OFFICIAL_BLS_ACTUAL", "actual_source": "BLS",
                                        "forecast": 0.2, "forecast_kind": "PROVIDER_CONSENSUS",
                                        "forecast_source": "calendar"}},
            "history": [{"time": (REL - timedelta(minutes=5)).isoformat(), "phase": "RELEASE_PENDING",
                         "decision": "WAIT", "reasons": ["waiting"]},
                        {"time": (REL + timedelta(minutes=9)).isoformat(), "phase": "MARKET_CONFIRMATION",
                         "decision": "SELL", "reasons": ["confirmed"]}], "snapshots": {}, "log": []}
    s = store(tmp_path)
    s.append(from_engine_session(sess))
    pr = prices_with(tmp_path, path=lambda m: -0.6 * m)
    e = Performance(s, pr).evaluate("us_cpi_2026_11")
    assert e["live"]["status"] == "RECORDED" and e["live"]["evaluated"]["decision"] == "SELL"
    assert e["live"]["assessment"]["result"] == "CORRECT_DIRECTION" and e["live"]["assessment"]["executable_net"] > 0
    ov = Performance(s, pr).overview()
    assert ov["live"]["counts"]["SELL"] == 1 and ov["live"]["strategy"]["sample"] == "INSUFFICIENT SAMPLE"
    assert "never mixed" in ov["note"]


def test_the_december_10_cpi_record_is_incomplete_not_invented(tmp_path):
    seed = Path(__file__).resolve().parents[2] / "reports" / "news_perf" / "records.jsonl"
    s = RecordStore(local=tmp_path / "local.jsonl", seed=seed)
    e = Performance(s, Prices(tmp_path)).evaluate("us_cpi_2026_11")
    assert e["status"] == "INCOMPLETE" and e["live"]["status"] == "NOT RECORDED"
    assert {r["origin"] for r in e["records"]} == {"PRE_RELEASE_REFERENCE", "RETROSPECTIVE"}
    f = e["figures"]
    assert f["cpi_mm"]["actual"]["value"] == -0.1 and f["core_cpi_yy"]["actual"]["value"] == 2.9
    assert f["cpi_mm"]["forecast"]["kind"] == "REFERENCE_ESTIMATE" and "5da9039" in f["cpi_mm"]["forecast"]["source"]
    assert e["analysis"]["scenario"] == "IN_LINE" and any("gasoline -8.6%" in x for x in e["analysis"]["details"])
    assert e["market"]["status"] == "INCOMPLETE" and e["logic_only"]["decision"] == "WAIT"
    text = " ".join(e["warnings"])
    assert "reference estimates, not a recorded market consensus" in text and "DXY" in text and "yields" in text
    review = {q["question"]: q["answer"] for q in e["interpretation_review"]}
    assert review["Gold analysis supported by actual price movement"].startswith("INCOMPLETE")
    assert review["Final decision"].startswith("LIVE: not recorded")
    assert not s.tampered()


def test_historical_csv_import(tmp_path):
    p = tmp_path / "h.csv"
    cols = ["key", "name", "country", "currency", "family", "release_utc", "figure", "actual", "forecast", "previous",
            "revised_previous", "actual_source", "forecast_source", "forecast_kind", "retrieved_at"]
    with open(p, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(cols)
        w.writerow(["cpi_2025_08", "US CPI", "US", "USD", "cpi", "2025-09-11T12:30:00+00:00", "core_cpi_mm", "0.3",
                    "0.3", "0.3", "", "BLS release", "archived calendar", "PRE_RELEASE_CONSENSUS", "2026-12-12"])
    s = store(tmp_path)
    r = import_csv(p, s)[0]
    assert r["origin"] == "RETROSPECTIVE" and r["figures"]["core_cpi_mm"]["forecast"]["kind"] == "PRE_RELEASE_CONSENSUS"
    bad = tmp_path / "bad.csv"
    bad.write_text(p.read_text().replace("2025-09-11T12:30:00+00:00", "2025-09-11T12:30:00"))
    with pytest.raises(ValueError):
        import_csv(bad, store(tmp_path / "x"))


def test_api_on_the_real_application(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    import app.api.news_perf as api
    import app.main as m
    monkeypatch.delenv("SPARKZ_DASHBOARD_PASSWORD", raising=False)
    monkeypatch.delenv("SPARKZ_DASHBOARD_PASSWORD_HASH", raising=False)
    seed = Path(__file__).resolve().parents[2] / "reports" / "news_perf" / "records.jsonl"
    monkeypatch.setattr(api, "PERF", Performance(RecordStore(local=tmp_path / "l.jsonl", seed=seed), Prices(tmp_path)))
    c = TestClient(m.app)
    ov = c.get("/api/news/performance").json()
    assert ov["events"][0]["key"] == "us_cpi_2026_11" and ov["events"][0]["status"] == "INCOMPLETE"
    assert ov["live"]["assessed"] == 0 and ov["tampered_records"] == 0
    e = c.get("/api/news/performance/events/us_cpi_2026_11").json()
    assert e["live"]["status"] == "NOT RECORDED" and "horizon_table" in e
    assert c.get("/api/news/performance/events/nope").status_code == 404


# ---------------------------------------------------------------- the read-only MT5 history export
def test_mt5_history_export_is_read_only_and_feeds_the_evaluation(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location(
        "export_mt5_history", Path(__file__).resolve().parents[2] / "bridge" / "export_mt5_history.py")
    ex = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ex)
    off = 2

    class FakeMT5:
        TIMEFRAME_M1 = 1
        trading = []

        def initialize(self): return True
        def shutdown(self): pass
        def last_error(self): return (1, "ok")
        def symbol_select(self, s, on): return s == "XAUUSDm"
        def symbol_info(self, s): return SimpleNamespace(point=0.01)
        def symbol_info_tick(self, s): return SimpleNamespace(time_msc=int((REL.timestamp() + off * 3600) * 1000))
        def order_send(self, *a): self.trading.append("order_send")

        def copy_rates_range(self, s, tf, a, b):
            assert a.tzinfo is not None                               # never a naive (local-time) datetime
            t0 = int(REL.timestamp()) + off * 3600 - 3600
            return np.array([(t0 + 60 * i, 4000, 4001, 3999, 4000.5, 1, 25, 0) for i in range(300)],
                            dtype=[("time", "i8"), ("open", "f8"), ("high", "f8"), ("low", "f8"), ("close", "f8"),
                                   ("tick_volume", "i8"), ("spread", "i4"), ("real_volume", "i8")])
    mt5 = FakeMT5()
    monkeypatch.setattr(ex.time, "time", lambda: REL.timestamp())
    lines = []
    out = tmp_path / "news_perf" / "prices"
    code = ex.main(["--date", "2026-12-10", "--symbol", "XAUUSDm"], environ={}, mt5_module=mt5, out=lines.append,
                   out_dir=str(out))
    assert code == 0 and "broker clock UTC+2" in lines[0] and not mt5.trading
    with pytest.raises(PermissionError):
        ex.ReadOnlyMT5(mt5).order_send
    rows = list(csv.DictReader(open(next(out.glob("*.csv")))))
    assert rows[60]["time_utc"].startswith("2026-12-10T13:30")       # broker time converted to UTC
    df, info = Prices(tmp_path).window("XAUUSD", REL - timedelta(hours=1), REL + timedelta(hours=2))
    assert info["quality"] == "BID_PLUS_MT5_SPREAD" and info["source"] == "MT5 history export (XAUUSDm)"
    assert float((df["ask_close"] - df["bid_close"]).iloc[0]) == pytest.approx(0.25)    # 25 points x 0.01
