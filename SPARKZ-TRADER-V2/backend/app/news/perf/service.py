"""
AI NEWS PERFORMANCE: every recorded event, what the engine decided at the time (LIVE), what it would decide on
replay (REPLAY, research only), what the market then did, and whether the decision held up - with everything that
is missing shown as INCOMPLETE. Read-only: nothing here changes a setting, a strategy status or a trade.

Calibration policy: results here may SUGGEST a change to the engine (e.g. a confirmation threshold), but nothing is
changed automatically. A change needs enough events (at least 30 assessed trades), an out-of-sample check on the
EVALUATION split, a version-controlled commit with its reason, and an independent review. Results never bypass the
strategy eligibility rules: the news strategy stays unvalidated (DEMO_ONLY) until that process says otherwise.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from app.news.intel import cpi as cpi_mod
from app.news.perf import assess as A
from app.news.perf.prices import Prices, event_window
from app.news.perf.records import RecordStore
from app.news.perf.replay import figures_for_replay, replay

CALIBRATION_POLICY = ("No automatic calibration. A change needs >= 30 assessed trades, an out-of-sample check on the "
                      "evaluation split, a version-controlled commit with its reason and an independent review.")


class Performance:
    def __init__(self, store: RecordStore | None = None, prices: Prices | None = None):
        self.store = store or RecordStore()
        self.prices = prices or Prices()

    # ---------------------------------------------------------------- one event
    def merged(self, key: str) -> dict:
        """The event's figures from all its valid records, each value with its own provenance and record origin.
        Forecasts come only from pre-release records; actuals from the latest record that has them."""
        recs = [r for r in self.store.for_event(key) if not r.get("_superseded")]
        if not recs:
            return {}
        figs: dict = {}
        comps: dict = {}
        for r in recs:
            for k, f in (r.get("figures") or {}).items():
                cur = figs.setdefault(k, {})
                for part in ("actual", "forecast", "previous", "revised_previous"):
                    v = f.get(part)
                    if not v or v.get("value") is None:
                        continue
                    if part == "forecast" and r["origin"] == "RETROSPECTIVE" and v.get("kind") != "PRE_RELEASE_CONSENSUS":
                        continue                                 # a later estimate is never the original forecast
                    cur[part] = {**v, "record": r["record_id"][:12], "origin": r["origin"]}
            for k, v in (r.get("components") or {}).items():
                if isinstance(v, dict) and v.get("value") is not None:
                    comps[k] = {**v, "origin": r["origin"]}
                elif isinstance(v, (int, float)):
                    comps[k] = {"value": v, "origin": r["origin"]}
        live = [r for r in recs if r["origin"] == "LIVE_CAPTURE"]
        return {"event": recs[0]["event"], "records": [{"record_id": r["record_id"], "origin": r["origin"],
                                                        "created_at": r.get("created_at"), "store": r["_store"],
                                                        "provenance": r.get("provenance")} for r in recs],
                "figures": figs, "components": comps,
                "live": live[-1] if live else None}

    def evaluate(self, key: str) -> dict:
        m = self.merged(key)
        if not m:
            return {"key": key, "status": "INCOMPLETE", "warnings": ["no record of this event"]}
        ev = m["event"]
        rel = datetime.fromisoformat(ev["release_utc"])
        warnings = []
        if not any(f.get("forecast") for f in m["figures"].values()):
            warnings.append("no forecast recorded before the release: the surprise cannot be measured")
        elif all((f.get("forecast") or {}).get("kind") == "REFERENCE_ESTIMATE" for f in m["figures"].values() if f.get("forecast")):
            warnings.append("the only pre-release forecasts are reference estimates, not a recorded market consensus")
        if not any(f.get("actual") for f in m["figures"].values()):
            warnings.append("no actual figures recorded")
        df, info = self.prices.window("XAUUSD", *event_window(rel))
        react = A.reaction(df, info, rel)
        if react.get("status") == "INCOMPLETE":
            warnings.append(f"gold prices: {react.get('why')}")
        warnings.append("DXY: no historical observations recorded - not used")
        warnings.append("US Treasury yields: no historical observations recorded - not used")
        # figures as the engine would read them
        rec_like = {"event": ev, "figures": {k: {p: v for p, v in f.items()} for k, f in m["figures"].items()}}
        simple, excluded = figures_for_replay(rec_like)
        comps = {k: v["value"] for k, v in m["components"].items()}
        analysis = cpi_mod.analyse(simple, comps) if ev.get("family") in ("cpi", "core_cpi") else None
        # LIVE decision (only if the engine recorded one)
        live = m.get("live")
        if live and live.get("decisions"):
            hist = live["decisions"]
            trades = [x for x in hist if x["decision"] in ("BUY", "SELL")]
            chosen = trades[0] if trades else [x for x in hist if x.get("phase") != "EVENT_EXPIRED"][-1]
            live_assessment = A.assess(chosen, df, info, later=hist)
            live_view = {"status": "RECORDED", "timeline": hist, "evaluated": chosen, "assessment": live_assessment}
        else:
            live_view = {"status": "NOT RECORDED",
                         "why": "the engine did not record this event (no LIVE_CAPTURE record): no live decision exists "
                                "to assess, and none is reconstructed as if it had been made"}
            warnings.append("live decision not recorded")
        rp = replay({**rec_like, "figures": rec_like["figures"]}, df, info)
        logic = None
        if rp.get("status") == "INCOMPLETE" and analysis is not None:
            logic = self._logic_only(analysis, rel)
        out = {"key": key, "event": ev, "records": m["records"], "figures": m["figures"], "components": m["components"],
               "excluded": excluded, "analysis": analysis, "market": react, "price_quality": info,
               "live": live_view, "replay": rp, "logic_only": logic, "warnings": warnings,
               "status": "COMPLETE" if live_view["status"] == "RECORDED" and react.get("status") == "COMPLETE" else "INCOMPLETE"}
        if analysis is not None:
            out["interpretation_review"] = self._cpi_review(analysis, m, react, live_view, logic or rp)
        return out

    @staticmethod
    def _logic_only(analysis: dict, rel: datetime) -> dict:
        """What the engine's rules say from the figures alone (no prices): only conclusions that do not depend on
        the market are stated; anything that would need prices stays open."""
        if analysis.get("gold") is None:
            return {"label": "LOGIC ONLY (no prices; not a live decision)", "decision": "WAIT",
                    "why": f"scenario {analysis.get('scenario')}: the engine forms no directional hypothesis, so its "
                           "rules give WAIT whatever the price did (price alone is never a reason)"}
        return {"label": "LOGIC ONLY (no prices; not a live decision)", "decision": None,
                "why": f"scenario {analysis['scenario']}: hypothesis gold {analysis['gold']}; BUY / SELL / WAIT would "
                       "depend on the market reaction, which is not available"}

    @staticmethod
    def _cpi_review(analysis: dict, m: dict, react: dict, live: dict, decision_src: dict) -> list[dict]:
        f = analysis.get("figures") or {}

        def fig(k):
            x = f.get(k) or {}
            return f"{x.get('name')}: actual {x.get('actual')} vs forecast {x.get('forecast')} -> {x.get('status')}"
        comps = m.get("components") or {}
        energy = comps.get("gasoline_mm") or comps.get("energy_mm")
        rev = [{"question": "Headline inflation interpreted", "answer": fig("cpi_mm") + "; " + fig("cpi_yy")},
               {"question": "Core inflation interpreted", "answer": fig("core_cpi_mm") + "; " + fig("core_cpi_yy")},
               {"question": "Falling energy identified",
                "answer": (f"gasoline / energy {energy['value']:+.1f}% m/m is listed in the analysis details: it explains "
                           "headline below core" if energy else "no energy or gasoline component recorded")},
               {"question": "Underlying inflation evaluated",
                "answer": f"core carries the most weight (core m/m x3); scenario {analysis.get('scenario')}"},
               {"question": "Initial directional interpretation justified",
                "answer": ("no directional hypothesis (all figures in line with the only pre-release forecasts): "
                           "justified on the recorded data" if analysis.get("scenario") == "IN_LINE" else
                           f"scenario {analysis.get('scenario')}, gold {analysis.get('gold')}")},
               {"question": "Gold analysis supported by actual price movement",
                "answer": "INCOMPLETE - no gold price history for the event on this PC" if react.get("status") == "INCOMPLETE"
                else f"gold moved {(react['horizons'].get('60') or {}).get('direction')} over 60 minutes"},
               {"question": "Final decision",
                "answer": (f"LIVE: {live['evaluated']['decision']}" if live.get("status") == "RECORDED" else
                           "LIVE: not recorded. " + (f"{decision_src.get('label')}: {decision_src.get('decision') or (decision_src.get('evaluated_decision') or {}).get('decision')}"
                                                     if decision_src else ""))}]
        return rev

    # ---------------------------------------------------------------- all events
    def overview(self) -> dict:
        items_live, items_replay, rows = [], [], []
        for ev in self.store.events():
            e = self.evaluate(ev["key"])
            rows.append({"key": ev["key"], "name": ev["name"], "category": ev.get("category"), "release_utc": ev["release_utc"],
                         "release_lagos": ev.get("release_lagos"), "status": e["status"],
                         "live": e["live"]["status"], "live_decision": (e["live"].get("evaluated") or {}).get("decision"),
                         "replay_decision": (e["replay"].get("evaluated_decision") or {}).get("decision"),
                         "logic_only": (e.get("logic_only") or {}).get("decision"),
                         "price_quality": e["price_quality"].get("quality"), "warnings": len(e["warnings"])})
            if e["live"]["status"] == "RECORDED":
                items_live.append({"event": ev["key"], "category": ev.get("category"), "instrument": "XAUUSD",
                                   "assessment": e["live"]["assessment"]})
            if e["replay"].get("status") == "COMPLETE":
                d = e["replay"]["evaluated_decision"]
                df, info = self.prices.window("XAUUSD", *event_window(datetime.fromisoformat(ev["release_utc"])))
                items_replay.append({"event": ev["key"], "category": ev.get("category"), "instrument": "XAUUSD",
                                     "assessment": A.assess(d, df, info, later=e["replay"]["timeline"])})
        return {"events": rows, "live": A.summary(items_live), "replay": A.summary(items_replay),
                "tampered_records": len(self.store.tampered()), "calibration_policy": CALIBRATION_POLICY,
                "note": "LIVE = decisions the engine recorded at the time. REPLAY = research re-runs on stored data; "
                        "never mixed with LIVE results."}


def horizon_table(react: dict) -> list[dict]:
    return [{"minutes": int(h), **v} for h, v in (react.get("horizons") or {}).items()]


__all__ = ["Performance", "horizon_table", "CALIBRATION_POLICY", "timedelta"]
