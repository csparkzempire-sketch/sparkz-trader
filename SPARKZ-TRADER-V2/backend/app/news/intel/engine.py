"""
News intelligence engine: an economic release creates a HYPOTHESIS; the market's own reaction confirms, weakens or
rejects it. A figure beating or missing its forecast is never, on its own, a reason to trade.

Event session (one per release, e.g. US CPI): data with source and time for every figure, snapshots of the market,
a phase, a decision and the full history of how the decision changed.

Phases (configurable minutes, NEWS_CONFIRM_AFTER_MIN / NEWS_FINAL_AFTER_MIN / NEWS_TRADE_WINDOW_MIN):
  PRE_EVENT             more than 5 minutes before the release
  RELEASE_PENDING       from 5 minutes before until the actual figures arrive
  ACTUAL_DATA_RECEIVED  figures in, first minute after the release
  INITIAL_REACTION      1 minute until NEWS_CONFIRM_AFTER_MIN (5): the first spike is NOT a direction
  MARKET_CONFIRMATION   until NEWS_FINAL_AFTER_MIN (15): the reaction may confirm the hypothesis
  FINAL_ANALYSIS        until NEWS_TRADE_WINDOW_MIN (60)
  EVENT_EXPIRED         afterwards: no new decision; the session is written to the history dataset

Decision (deterministic; app/news/intel/engine.decide): BUY, SELL, WAIT or NO_TRADE for XAUUSD, with confidence
LOW / MODERATE / HIGH (labels, NOT probabilities: no calibrated probability exists for this engine), the reasons,
the evidence against, what would invalidate it, and an expiry. BUY / SELL only when:
  - the release gives a clear hypothesis (CPI HOT -> gold DOWN, COOL -> gold UP; MIXED / IN LINE give none);
  - at least NEWS_CONFIRM_AFTER_MIN minutes have passed;
  - gold has moved at least NEWS_MIN_MOVE_ATR x M5 ATR from the pre-release reference in that direction, has broken
    the 30-minute pre-release range, has not given back more than NEWS_MAX_RETRACE of the move, and at least 2 of
    the last 3 closed 1-minute candles agree;
  - the spread is at most NEWS_MAX_SPREAD_RATIO x its pre-release median and the MT5 feed is fresh;
  - the dollar (DXY, when a feed exists) does not contradict;
  - no emergency stop / pause and no account-guard problem.
Anything contradictory or missing gives WAIT; things that make trading unsafe or impossible give NO_TRADE.

Modes (NEWS_INTEL_MODE): MANUAL (default: signals only, you decide in MT5), DEMO_AUTO (a decision becomes a
proposal through the existing approvals pipeline: every existing check applies - news filter, account guard,
hybrid selector, total risk, position size, demo-only), LIVE: refused (real money stays locked).
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

from app.config import DATA_DIR, PROJECT_DIR
from app.news.intel import cpi as cpi_mod
from app.news.intel import market as mk
from app.news.intel.indicators import number

log = logging.getLogger(__name__)
PHASES = ("PRE_EVENT", "RELEASE_PENDING", "ACTUAL_DATA_RECEIVED", "INITIAL_REACTION", "MARKET_CONFIRMATION",
          "FINAL_ANALYSIS", "EVENT_EXPIRED")
EVENTS_DIR = PROJECT_DIR / "config" / "news_events"
BLS_SCHEDULE = (15, 45, 90, 180, 300, 600, 1200, 1800)   # seconds after the release (BLS v1: 25 requests a day)
CPI_TITLES = {"cpi m/m": "cpi_mm", "cpi y/y": "cpi_yy", "core cpi m/m": "core_cpi_mm", "core cpi y/y": "core_cpi_yy"}
CONF = ("LOW", "MODERATE", "HIGH")
MODES = ("MANUAL", "DEMO_AUTO", "LIVE")


@dataclass
class Settings:
    confirm_after: float = 5.0
    final_after: float = 15.0
    window: float = 60.0
    min_move_atr: float = 0.5
    max_retrace: float = 0.6
    max_spread_ratio: float = 2.5
    decision_ttl: float = 5.0
    no_actual_after: float = 30.0
    spike_atr: float = 3.0

    @classmethod
    def from_env(cls, env=os.environ) -> Settings:
        def f(k, d):
            try:
                return float(env.get(k, "") or d)
            except ValueError:
                return d
        return cls(f("NEWS_CONFIRM_AFTER_MIN", 5), f("NEWS_FINAL_AFTER_MIN", 15), f("NEWS_TRADE_WINDOW_MIN", 60),
                   f("NEWS_MIN_MOVE_ATR", 0.5), f("NEWS_MAX_RETRACE", 0.6), f("NEWS_MAX_SPREAD_RATIO", 2.5),
                   f("NEWS_DECISION_TTL_MIN", 5), f("NEWS_NO_ACTUAL_AFTER_MIN", 30), f("NEWS_SPIKE_ATR", 3.0))


# ======================================================================================== phases
def phase(release: datetime, now: datetime, has_actual: bool, s: Settings) -> str:
    m = (now - release).total_seconds() / 60
    if m >= s.window:
        return "EVENT_EXPIRED"
    if m < -5:
        return "PRE_EVENT"
    if not has_actual:
        return "RELEASE_PENDING"
    if m < 1:
        return "ACTUAL_DATA_RECEIVED"
    if m < s.confirm_after:
        return "INITIAL_REACTION"
    if m < s.final_after:
        return "MARKET_CONFIRMATION"
    return "FINAL_ANALYSIS"


# ======================================================================================== the decision
def _lower(c: str) -> str:
    return CONF[max(0, CONF.index(c) - 1)]


def decide(*, ph: str, analysis: dict, react: dict, quote: dict, dxy: dict | None, yields_available: bool,
           now: datetime, release: datetime, s: Settings, guard_problem: str | None = None,
           stopped: str | None = None, data_notes: list[str] | None = None, consensus_verified: bool = True,
           discrepancy: str | None = None, instrument: str = "XAUUSD") -> dict:
    """Pure function: the decision for `instrument` from the release analysis and the market evidence."""
    reasons, against, invalid = [], [], []
    minutes = (now - release).total_seconds() / 60
    hyp = analysis.get("gold") if instrument == "XAUUSD" else analysis.get("eurusd")
    out = {"instrument": instrument, "phase": ph, "analysis_time": now.isoformat(timespec="seconds"),
           "hypothesis": hyp, "scenario": analysis.get("scenario"), "strength": analysis.get("strength"),
           "confidence": None, "spread": quote.get("spread"), "volatility": react.get("volatility"),
           "technical": {k: react.get(k) for k in ("reference_price", "last_price", "move", "move_atr", "direction",
                                                   "broke_range", "retracement", "last_closes", "pre_range_high",
                                                   "pre_range_low", "atr_m5")},
           "dollar": dxy or {"status": "DATA UNAVAILABLE", "why": "no DXY feed (set NEWS_DXY_SYMBOL and --watch it)"},
           "yields": {"status": "AVAILABLE"} if yields_available else
                     {"status": "DATA UNAVAILABLE", "why": "no intraday Treasury-yield feed; confidence lowered"},
           "notes": list(data_notes or []),
           "evidence": evidence(analysis, react, quote, dxy, yields_available, s)}

    def done(decision, conf=None, ttl=s.decision_ttl, code=None):
        end = release + timedelta(minutes=s.window)
        exp = min(now + timedelta(minutes=ttl), end) if decision in ("BUY", "SELL", "WAIT") else end
        out.update(decision=decision, confidence=conf, reasons=reasons, against=against, invalidation=invalid,
                   expires_at=exp.isoformat(timespec="seconds"), reason_code=code)
        return out

    if ph == "EVENT_EXPIRED":
        reasons.append(f"the trading window ({s.window:g} minutes after the release) is over")
        return done("NO_TRADE", code="EVENT_EXPIRED")
    if stopped:
        reasons.append(f"trading is stopped: {stopped}")
        return done("NO_TRADE", code="EMERGENCY_STOP")
    if guard_problem:
        reasons.append(f"account protection: {guard_problem}")
        return done("NO_TRADE", code="ACCOUNT_GUARD_BLOCK")
    if ph == "PRE_EVENT":
        reasons.append("before the release: no actual data; a pre-release hypothesis is never traded")
        return done("WAIT", code="WAITING_FOR_RELEASE")
    if ph == "RELEASE_PENDING":
        if minutes >= s.no_actual_after:
            reasons.append(f"DATA UNAVAILABLE: no actual figures {minutes:.0f} minutes after the release time; "
                           "forecasts are never used in their place, so no signal")
            return done("WAIT", code="NEWS_DATA_UNAVAILABLE")
        reasons.append("waiting for the actual figures (never replaced by forecasts)")
        return done("WAIT", code="NEWS_DATA_UNAVAILABLE")
    if discrepancy and not analysis.get("official"):
        reasons.append(f"data sources disagree: {discrepancy}")
        return done("WAIT", code="DATA_DISCREPANCY")
    if analysis.get("scenario") == "INCOMPLETE":
        reasons.append(analysis.get("summary") or "release incomplete")
        return done("WAIT", code="NEWS_INCOMPLETE")
    if not hyp:
        reasons.append(f"{analysis.get('scenario')}: no directional hypothesis from the release - "
                       "price alone is never a reason here")
        if react.get("direction") in ("UP", "DOWN"):
            against.append(f"gold is moving {react['direction']} ({react.get('move_atr')} ATR) without a clear news reason")
        return done("WAIT", code="MIXED_NEWS" if analysis.get("scenario") == "MIXED" else "IN_LINE_NO_MACRO_BIAS")
    reasons.append(f"CPI {analysis['scenario']} ({analysis.get('strength')}): hypothesis gold {hyp}")
    # market evidence
    if "unavailable" in quote or not react.get("available"):
        reasons.append("live market confirmation unavailable: "
                       f"{quote.get('unavailable') or react.get('why')} - no BUY or SELL without it")
        return done("WAIT", code="DATA_STALE")
    if quote.get("age_s") is None or quote["age_s"] > mk.TICK_MAX_AGE:
        reasons.append("live market confirmation unavailable: the MT5 gold price is "
                       + ("of unknown age" if quote.get("age_s") is None else f"{quote['age_s']:.0f} s old")
                       + f" (stale above {mk.TICK_MAX_AGE:g} s) - no BUY or SELL")
        return done("WAIT", code="DATA_STALE")
    tta = quote.get("tick_time_age_s")
    if "tick_time_age_s" in quote and (tta is None or tta > mk.TICK_TIME_MAX_AGE or tta < -120):
        reasons.append("live market confirmation unavailable: the broker's last gold tick time is "
                       + ("unknown" if tta is None else f"{tta:.0f} s old") + " (frozen quote, closed market or wrong "
                       "--utc-offset) - no BUY or SELL")
        return done("WAIT", code="DATA_STALE")
    if react.get("last_bar_age_s") is None or react["last_bar_age_s"] > mk.BAR_MAX_AGE:
        reasons.append("live market confirmation unavailable: the latest MT5 1-minute candle is "
                       + ("missing" if react.get("last_bar_age_s") is None else f"{react['last_bar_age_s']:.0f} s old")
                       + " - no BUY or SELL")
        return done("WAIT", code="DATA_STALE")
    if ph in ("ACTUAL_DATA_RECEIVED", "INITIAL_REACTION"):
        reasons.append(f"initial reaction ({minutes:.1f} min): the first spike is not a confirmed direction; "
                       f"confirmation is checked from {s.confirm_after:g} minutes")
        return done("WAIT", code="WAITING_FOR_CONFIRMATION")
    want = 1 if hyp == "UP" else -1
    ratio = react.get("spread_ratio")
    if ratio is not None and ratio > s.max_spread_ratio:
        reasons.append(f"spread {react.get('spread')} is {ratio:.1f}x its pre-release normal (limit {s.max_spread_ratio:g}x)")
        return done("WAIT", code="SPREAD_TOO_HIGH")
    if react.get("volatility") is not None and react["volatility"] > s.spike_atr and (react.get("retracement") or 0) > s.max_retrace:
        reasons.append("volatility spike that has already reversed: whipsaw conditions")
        return done("WAIT", code="VOLATILITY_WHIPSAW")
    mv = react.get("move_atr")
    moved = react.get("direction")
    if mv is None:
        reasons.append("no ATR measure before the release")
        return done("WAIT", code="DATA_STALE")
    if moved in ("UP", "DOWN") and (1 if moved == "UP" else -1) != want and abs(mv) >= s.min_move_atr:
        against.append(f"gold moved {moved} {abs(mv):.2f} ATR: the market contradicts the hypothesis")
        reasons.append("contradictory price action: the reaction rejects the news hypothesis")
        return done("WAIT", code="PRICE_CONTRADICTS_NEWS")
    if abs(mv) < s.min_move_atr or (1 if moved == "UP" else -1) != want:
        reasons.append(f"reaction too small so far ({mv:+.2f} ATR, need {s.min_move_atr:g} in the hypothesis direction)")
        return done("WAIT", code="INSUFFICIENT_PRICE_MOVEMENT")
    reasons.append(f"gold {moved} {abs(mv):.2f} x M5 ATR from the pre-release price {react.get('reference_price')}")
    if react.get("broke_range") != hyp:
        against.append("price is still inside (or back inside) the 30-minute pre-release range")
        return done("WAIT", code="RANGE_NOT_BROKEN")
    reasons.append(f"broke the pre-release range ({react.get('pre_range_low')} - {react.get('pre_range_high')})")
    if (react.get("retracement") or 0) > s.max_retrace:
        against.append(f"{react['retracement']:.0%} of the move already given back (limit {s.max_retrace:.0%})")
        return done("WAIT", code="RETRACEMENT_TOO_LARGE")
    agree = sum(1 for c in react.get("last_closes") or [] if c == hyp)
    if agree < 2:
        against.append("the last closed 1-minute candles do not confirm the direction")
        return done("WAIT", code="MOMENTUM_NOT_CONFIRMED")
    reasons.append(f"{agree} of the last 3 closed 1-minute candles agree")
    conf = "HIGH" if analysis.get("strength") == "STRONG" else "MODERATE"
    d = (dxy or {}).get("direction")
    if d in ("UP", "DOWN"):
        if (d == "UP") == (want == 1):                    # dollar moving the same way as gold: contradiction
            against.append(f"the dollar (DXY) moved {d} with gold: the dollar does not confirm")
            reasons.append("contradictory evidence: gold and the dollar disagree")
            return done("WAIT", code="DXY_CONTRADICTION")
        else:
            reasons.append(f"the dollar (DXY) moved {d}: confirms")
    else:
        against.append("dollar confirmation unavailable")
        conf = _lower(conf) if conf == "HIGH" else conf
    if not yields_available:
        against.append("Treasury-yield confirmation unavailable")
        conf = "MODERATE" if conf == "HIGH" else conf
    if not consensus_verified:
        against.append("forecasts are pre-release reference estimates, not a verified consensus")
        conf = "MODERATE" if conf == "HIGH" else conf
    if discrepancy:
        against.append(f"data discrepancy: {discrepancy}")
        conf = _lower(conf)
    if conf == "LOW":
        reasons.append("evidence too weak or contradictory for a trade")
        return done("WAIT", code="LOW_CONFIDENCE")
    ref, a5 = react.get("reference_price"), react.get("atr_m5") or 0
    ext = react.get("post_low") if want == 1 else react.get("post_high")
    stop = ext - want * 0.25 * a5 if ext is not None else (react.get("last_price") or 0) - want * 1.5 * a5
    out["plan"] = {"entry": react.get("last_price"), "stop": round(stop, 2),
                   "risk": round(abs((react.get("last_price") or 0) - stop), 2),
                   "note": "illustrative levels for a manual decision; any order still goes through the risk manager"}
    invalid += [f"price back through the pre-release reference {ref}",
                f"price back inside the pre-release range ({react.get('pre_range_low')} - {react.get('pre_range_high')})",
                "the dollar reverses against the move", f"spread above {s.max_spread_ratio:g}x normal",
                f"the decision expires after {s.decision_ttl:g} minutes and is re-checked"]
    return done("BUY" if want == 1 else "SELL", conf, code="MACRO_NEWS_CONFIRMED")


def evidence(analysis: dict, react: dict, quote: dict, dxy: dict | None, yields_available: bool, s: Settings) -> dict:
    """Each piece of evidence judged on its own (status + detail), before they are combined into the decision."""
    hyp = analysis.get("gold")
    ev = {}
    sc = analysis.get("scenario")
    ev["cpi_surprise"] = {"status": sc or "UNKNOWN",
                          "detail": f"gold hypothesis {hyp}" if hyp else "no directional hypothesis"}
    if not react.get("available") or "unavailable" in quote:
        na = {"status": "DATA UNAVAILABLE", "detail": quote.get("unavailable") or react.get("why") or "no MT5 data"}
        for k in ("gold_reaction", "market_structure", "momentum", "volatility"):
            ev[k] = dict(na)
    else:
        mv, d = react.get("move_atr"), react.get("direction")
        agree = None if not hyp or d not in ("UP", "DOWN") else (d == hyp)
        ev["gold_reaction"] = {"status": "NONE" if mv is None or abs(mv) < s.min_move_atr else
                               ("CONFIRMS" if agree else "CONTRADICTS" if agree is False else d),
                               "detail": f"{d} {mv} x M5 ATR from {react.get('reference_price')}"}
        br = react.get("broke_range")
        ev["market_structure"] = {"status": f"BROKE {br}" if br else "INSIDE PRE-RELEASE RANGE",
                                  "detail": f"pre-release range {react.get('pre_range_low')} - {react.get('pre_range_high')}, "
                                            f"retracement {react.get('retracement')}"}
        lc = react.get("last_closes") or []
        ev["momentum"] = {"status": f"{sum(c == hyp for c in lc)}/{len(lc)} candles agree" if hyp else
                          ("/".join(lc) or "no post-release candle yet"),
                          "detail": "last closed 1-minute candles"}
        v = react.get("volatility")
        ev["volatility"] = {"status": "SPIKE" if v is not None and v > s.spike_atr else "NORMAL" if v is not None else "N/A",
                            "detail": f"biggest post-release minute {v} x M5 ATR" if v is not None else "no post-release candle"}
    r = react.get("spread_ratio")
    ev["spread"] = {"status": "ABNORMAL" if r is not None and r > s.max_spread_ratio else "NORMAL" if r is not None
                    else ("UNKNOWN" if "unavailable" not in quote else "DATA UNAVAILABLE"),
                    "detail": f"{quote.get('spread')} ({r}x the pre-release median)" if r is not None else
                    f"current {quote.get('spread')}; no pre-release spreads recorded"}
    ev["dxy"] = ({"status": "DATA UNAVAILABLE", "detail": (dxy or {}).get("why") or "no DXY feed configured"}
                 if not dxy or dxy.get("status") != "AVAILABLE" else
                 {"status": "CONFIRMS" if hyp and dxy.get("direction") not in (None, "FLAT") and (dxy["direction"] == "UP") != (hyp == "UP")
                  else "CONTRADICTS" if hyp and dxy.get("direction") not in (None, "FLAT") else dxy.get("direction"),
                  "detail": f"{dxy.get('symbol')} {dxy.get('direction')} {dxy.get('move')}"})
    ev["us_yields"] = ({"status": "AVAILABLE", "detail": "configured MT5 bond symbol"} if yields_available else
                       {"status": "DATA UNAVAILABLE", "detail": "no intraday 2-year / 10-year / real-yield feed; not invented"})
    return ev


# ======================================================================================== sessions
def load_definitions(folder: Path = EVENTS_DIR) -> list[dict]:
    out = []
    for p in sorted(folder.glob("*.yaml")) if folder.exists() else []:
        try:
            d = yaml.safe_load(p.read_text()) or {}
        except Exception as e:                                       # a broken file is skipped, never guessed
            log.warning("news event %s unreadable: %s", p.name, e)
            continue
        tz = ZoneInfo(d.get("release_tz", "UTC"))
        d["release"] = datetime.strptime(d["release_local"], "%Y-%m-%d %H:%M").replace(tzinfo=tz).astimezone(timezone.utc)
        d["file"] = p.name
        out.append(d)
    return out


class Engine:
    def __init__(self, centre=None, feed=None, bls=None, clock=lambda: datetime.now(timezone.utc), env=os.environ,
                 folder: Path | None = None, events_dir: Path = EVENTS_DIR, guard_fn=None, stopped_fn=None,
                 demo_fn=None):
        self.centre, self.clock, self.env = centre, clock, env
        self.feed = feed
        if bls is None:
            from app.news.intel.bls import BlsCpi
            bls = BlsCpi(env)
        self.bls = bls
        self.settings = Settings.from_env(env)
        self.folder = folder or DATA_DIR / "news_intel"
        self.events_dir = events_dir
        self.guard_fn, self.stopped_fn, self.demo_fn = guard_fn, stopped_fn, demo_fn
        self.lock = threading.RLock()
        self.sessions: dict[str, dict] = {}
        self.records = None                      # app.news.perf.records.RecordStore (set by the server)
        self.schedule_fn = None                  # (ref_month, release) -> {"verified", "detail"}; None = bls.gov
        self._stop = threading.Event()
        self._thread = None
        want = (env.get("NEWS_INTEL_MODE") or "MANUAL").strip().upper()
        self.mode_note = None
        if want == "LIVE":
            self.mode_note = "LIVE mode refused: real-money execution stays locked; MANUAL used"
            want = "MANUAL"
        elif want == "DEMO_AUTO":
            self.mode_note = ("DEMO AUTO is not enabled yet: the news strategy has no approved eligibility and the "
                              "45-minute news protection stays in force; MANUAL used")
            want = "MANUAL"
        self.mode = want if want in MODES else "MANUAL"

    # ---------------------------------------------------------------- persistence
    def _path(self, sid: str) -> Path:
        return self.folder / "sessions" / f"{sid}.json"

    def _save(self, sess: dict) -> None:
        try:
            p = self._path(sess["id"])
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(sess, indent=1, default=str))
        except OSError:
            pass

    def _load(self, sid: str) -> dict | None:
        try:
            return json.loads(self._path(sid).read_text())
        except (OSError, ValueError):
            return None

    # ---------------------------------------------------------------- sessions
    def refresh_sessions(self) -> None:
        """Sessions from config/news_events plus every USD CPI release the calendar knows in the next 8 days."""
        now = self.clock()
        defs = {d["id"]: d for d in load_definitions(self.events_dir)}
        for e in self._calendar_cpi(now):
            sid = f"us_cpi_{e['release']:%Y%m%d}"
            if not any(abs((d["release"] - e["release"]).total_seconds()) < 120 for d in defs.values()):
                defs[sid] = {"id": sid, "title": f"US CPI ({e['release']:%d %b %Y})", "kind": "us_cpi",
                             "reference_month": e["reference_month"], "release": e["release"], "currency": "USD",
                             "importance": "High", "display_tz": "Africa/Lagos", "file": None}
        with self.lock:
            for sid, d in defs.items():
                if d["release"] < now - timedelta(days=2) or d["release"] > now + timedelta(days=8):
                    continue
                if sid not in self.sessions:
                    old = self._load(sid) or {}
                    self.sessions[sid] = {
                        "id": sid, "title": d["title"], "kind": d.get("kind", "us_cpi"),
                        "reference_month": d.get("reference_month"), "release": d["release"].isoformat(),
                        "currency": d.get("currency", "USD"), "importance": d.get("importance", "High"),
                        "display_tz": d.get("display_tz", "Africa/Lagos"), "definition_file": d.get("file"),
                        "reference_estimates": d.get("reference_estimates"),
                        "previous_reference": d.get("previous_reference"),
                        "snapshots": old.get("snapshots", {}), "actuals": old.get("actuals", {}),
                        "bls_polls": old.get("bls_polls", []), "history": old.get("history", []),
                        "manual_actuals": old.get("manual_actuals"), "recorded": old.get("recorded", False),
                        "log": old.get("log", []), "schedule_check": old.get("schedule_check"),
                    }

    def _calendar_cpi(self, now: datetime) -> list[dict]:
        if self.centre is None:
            return []
        try:
            rows = self.centre.events(now - timedelta(days=2), now + timedelta(days=8), ["High", "Medium"], ["USD"])
        except Exception:
            return []
        out = {}
        for r in rows:
            if (r.get("title") or "").strip().lower() in CPI_TITLES:
                t = datetime.fromisoformat(r["time"])
                ref = (t.replace(day=1) - timedelta(days=1))
                out[t] = {"release": t, "reference_month": f"{ref:%Y-%m}"}
        return list(out.values())

    def _calendar_rows(self, release: datetime) -> dict[str, dict]:
        """The calendar's CPI rows at this release time: key -> {forecast, previous, actual, source, ...}."""
        if self.centre is None:
            return {}
        try:
            rows = self.centre.events(release - timedelta(minutes=2), release + timedelta(minutes=2), None, ["USD"])
        except Exception:
            return {}
        out = {}
        for r in rows:
            k = CPI_TITLES.get((r.get("title") or "").strip().lower())
            if k:
                out[k] = r
        return out

    # ---------------------------------------------------------------- data
    def figures(self, sess: dict, cal: dict[str, dict]) -> tuple[dict, list[str], bool, str | None, dict]:
        """Every CPI figure with where it came from. Returns (figures, notes, consensus_verified, discrepancy, meta)."""
        notes, discrepancies = [], []
        ref = sess.get("reference_estimates") or {}
        prev_ref = sess.get("previous_reference") or {}
        bls = sess.get("actuals", {}).get("bls")
        manual = sess.get("manual_actuals")
        cal_state = self._calendar_state()
        verified = True
        figs = {}
        ref_file = f"config/news_events/{sess.get('definition_file')}" if sess.get("definition_file") else "event definition"
        cal_time = cal_state.get("last_success")
        for k in cpi_mod.FIGURES:
            row = cal.get(k) or {}
            fc, fsrc = row.get("forecast"), (f"calendar consensus ({row.get('source') or cal_state.get('source')})"
                                             if row.get("forecast") else None)
            fkind, ftime = ("PROVIDER_CONSENSUS", cal_time) if fc is not None else (None, None)
            if fc is None and ref.get(k) is not None:
                fc, fsrc = ref[k], ref.get("label") or "pre-release reference estimate"
                fkind, ftime = "REFERENCE_ESTIMATE", f"read from {ref_file}"
                verified = False
            elif fc is not None and ref.get(k) is not None and abs((number(fc) or 0) - float(ref[k])) > 0.05:
                notes.append(f"{k}: calendar consensus {fc} differs from the reference estimate {ref[k]}%")
            pv, psrc = row.get("previous"), (f"calendar ({row.get('source') or cal_state.get('source')})"
                                             if row.get("previous") else None)
            pkind = "PREVIOUS_PUBLISHED" if pv is not None else None
            if pv is None and prev_ref.get(k) is not None:
                pv, psrc, pkind = prev_ref[k], prev_ref.get("label") or "owner reference", "REFERENCE_ESTIMATE"
            revised = None
            if bls and k in ("cpi_mm", "core_cpi_mm"):
                now_prev = bls.get(f"previous_{k}_now")
                if now_prev is not None:
                    revised = {"value": now_prev, "kind": "PREVIOUS_REVISED", "source": bls.get("source"),
                               "retrieved_at": bls.get("retrieved_at"),
                               "changed": pv is not None and number(pv) is not None and abs(number(pv) - now_prev) > 0.05}
            act, asrc, at, akind = None, None, None, None
            if bls and bls.get(k) is not None:
                act, asrc, at, akind = bls[k], bls.get("source"), bls.get("retrieved_at"), "OFFICIAL_BLS_ACTUAL"
            elif manual and manual.get(k) is not None:
                act, asrc, at, akind = (manual[k], f"entered by the owner from {manual.get('source')}",
                                        manual.get("entered_at"), "OWNER_ENTERED_ACTUAL")
            elif row.get("actual"):
                act, asrc, at, akind = (row["actual"], row.get("actual_source") or row.get("source") or "calendar",
                                        cal_time, "PROVIDER_ACTUAL")
            other = row.get("actual")
            if act is not None and other and asrc and not str(asrc).startswith(str(row.get("actual_source") or "calendar")):
                if abs((number(act) or 0) - (number(other) or 0)) > 0.05:
                    discrepancies.append(f"{k}: {asrc} says {act}, calendar says {other}")
            figs[k] = {"actual": act, "actual_source": asrc, "actual_time": at, "actual_kind": akind,
                       "forecast": fc, "forecast_source": fsrc, "forecast_kind": fkind, "forecast_retrieved_at": ftime,
                       "previous": pv, "previous_source": psrc, "previous_kind": pkind, "previous_revised": revised}
        meta = {"calendar": cal_state, "official": bool(bls)}
        if bls:
            pr = prev_ref.get("cpi_mm") if not (cal.get("cpi_mm") or {}).get("previous") else number(cal["cpi_mm"]["previous"])
            now_prev = bls.get("previous_cpi_mm_now")
            if pr is not None and now_prev is not None:
                meta["revision"] = {"was": pr, "now": now_prev, "changed": abs(float(pr) - float(now_prev)) > 0.05}
        if cal_state.get("stale"):
            notes.append(f"economic calendar data is stale (last update {cal_state.get('last_success') or 'never'}; {cal_state.get('error') or 'no error reported'})")
        return figs, notes, verified, "; ".join(discrepancies) or None, meta

    def _calendar_state(self) -> dict:
        try:
            return self.centre.calendar_state() if self.centre is not None else {}
        except Exception:
            return {}

    @staticmethod
    def log_event(sess: dict, now: datetime, kind: str, text: str, **data) -> None:
        sess.setdefault("log", []).append({"time": now.isoformat(timespec="seconds"), "kind": kind, "text": text,
                                           **data})
        sess["log"] = sess["log"][-500:]

    def check_schedule(self, sess: dict, now: datetime) -> None:
        """Against the official BLS schedule: until verified, re-checked every 15 minutes while the event is ahead."""
        last = sess.get("schedule_check") or {}
        if sess.get("kind") != "us_cpi" or not sess.get("reference_month"):
            return
        if last.get("verified") or (last.get("at") and now - datetime.fromisoformat(last["at"]) < timedelta(minutes=15)):
            return
        rel = datetime.fromisoformat(sess["release"])
        if now > rel + timedelta(hours=1):
            return
        if self.schedule_fn is not None:
            res = self.schedule_fn(sess["reference_month"], rel)
        else:
            from app.news.intel.schedule import fetch_and_check
            res = fetch_and_check(sess["reference_month"], rel)
        sess["schedule_check"] = {**res, "at": now.isoformat(timespec="seconds")}
        self.log_event(sess, now, "schedule", ("VERIFIED: " if res.get("verified") else "NOT VERIFIED: ") + res["detail"])

    def poll_bls(self, sess: dict, now: datetime) -> None:
        rel = datetime.fromisoformat(sess["release"])
        if sess.get("actuals", {}).get("bls") or not sess.get("reference_month") or self.bls is None:
            return
        due = [rel + timedelta(seconds=x) for x in BLS_SCHEDULE]
        done = {p["slot"] for p in sess["bls_polls"]}
        slot = next((i for i, t in enumerate(due) if t <= now < t + timedelta(minutes=10) and i not in done), None)
        if slot is None:
            return
        rec = {"slot": slot, "at": now.isoformat(timespec="seconds")}
        try:
            figs = self.bls.fetch(sess["reference_month"])
            if figs:
                sess.setdefault("actuals", {})["bls"] = figs
                rec["result"] = "received"
                self.log_event(sess, now, "actual", "official BLS figures received: " + ", ".join(
                    f"{k} {figs.get(k)}" for k in cpi_mod.FIGURES), source=figs.get("source"))
            else:
                rec["result"] = f"BLS has not published {sess['reference_month']} yet"
        except Exception as e:
            rec["result"] = f"error: {e}"[:200]
        sess["bls_polls"].append(rec)
        if rec["result"] != "received":
            self.log_event(sess, now, "bls_poll", rec["result"])

    # ---------------------------------------------------------------- market
    def _market(self, sess: dict, now: datetime) -> tuple[dict, dict, dict | None, object]:
        feed = self.feed or mk.Feed()
        rel = datetime.fromisoformat(sess["release"])
        q = feed.quote("XAUUSD")
        df1 = feed.candles("XAUUSD", "1m")
        ref_snap = (sess["snapshots"].get("T-5m") or {}).get("prices", {}).get("XAUUSD", {}).get("mid")
        spreads = feed.recent_spreads("XAUUSD", (rel - timedelta(minutes=30)).timestamp(), rel.timestamp())
        react = mk.reaction(df1, rel, now, q, spreads, ref_snap)
        dxy = None
        sym = feed.symbol_for("DXY")
        if sym:
            dq = feed.quote(sym)
            base = (sess["snapshots"].get("T-5m") or {}).get("prices", {}).get(sym, {}).get("mid")
            if "unavailable" in dq or base is None:
                dxy = {"status": "DATA UNAVAILABLE", "why": dq.get("unavailable") or "no pre-release DXY snapshot"}
            else:
                mv = dq["mid"] - base
                dxy = {"status": "AVAILABLE", "symbol": sym, "move": round(mv, 4),
                       "direction": "UP" if mv > 0 else "DOWN" if mv < 0 else "FLAT", "source": dq["source"]}
        return q, react, dxy, df1

    def capture(self, sess: dict, now: datetime) -> None:
        feed = self.feed or mk.Feed()
        rel = datetime.fromisoformat(sess["release"])
        syms = ["XAUUSD"] + [s for s in (feed.symbol_for("DXY"), feed.symbol_for("US10Y"), feed.symbol_for("US02Y"),
                                         "EURUSD") if s]
        for label, when in mk.offsets(rel):
            if label in sess["snapshots"]:
                continue
            if when <= now < when + timedelta(seconds=45):
                sess["snapshots"][label] = snap = mk.snapshot(feed, syms, label, now)
                g = snap["prices"].get("XAUUSD", {})
                self.log_event(sess, now, "snapshot", f"{label} market snapshot: gold "
                               + (f"{g.get('bid')} / {g.get('ask')}" if "bid" in g else g.get("unavailable", "n/a")))
            elif now >= when + timedelta(seconds=45) and label != "T+0":
                rec = mk.reconstructed(feed.candles("XAUUSD", "1m"), label, when)
                if rec is not None and now - when < timedelta(hours=6):
                    sess["snapshots"][label] = rec
                    self.log_event(sess, now, "snapshot", f"{label} rebuilt from the MT5 1-minute candle close: "
                                   f"{rec['prices']['XAUUSD']['mid']}")

    # ---------------------------------------------------------------- evaluation
    def evaluate(self, sid: str) -> dict:
        with self.lock:
            sess = self.sessions[sid]
            now = self.clock()
            rel = datetime.fromisoformat(sess["release"])
            self.capture(sess, now)
            self.check_schedule(sess, now)
            self.poll_bls(sess, now)
            cal = self._calendar_rows(rel)
            figs, notes, verified, discrepancy, meta = self.figures(sess, cal)
            bls = sess.get("actuals", {}).get("bls") or {}
            analysis = cpi_mod.analyse(figs, bls.get("components"), meta.get("revision"))
            analysis["official"] = meta["official"]
            has_actual = any(figs[k]["actual"] is not None for k in cpi_mod.FIGURES)
            ph = phase(rel, now, has_actual, self.settings)
            q, react, dxy, df1 = self._market(sess, now)
            yields = bool((self.feed or mk.Feed()).symbol_for("US10Y"))
            from app.news.intel.pathways import PathSettings, select
            d = select(ph=ph, analysis=analysis, react=react, quote=q, dxy=dxy, yields_available=yields, now=now,
                       release=rel, s=self.settings, df1=df1, guard_problem=self._safe(self.guard_fn),
                       stopped=self._safe(self.stopped_fn), data_notes=notes, consensus_verified=verified,
                       discrepancy=discrepancy, ps=PathSettings.from_env(self.env))
            d["strategy_status"] = ("NEWS_REACTION is unvalidated (DEMO_ONLY: no historical validation yet). The gold "
                                    "daily robot stays PROVISIONALLY_VALIDATED; nothing here is live-eligible.")
            last = sess["history"][-1] if sess["history"] else None
            key = (ph, d["decision"], d.get("confidence"), analysis.get("scenario"), d.get("reason_code"), d.get("pathway"))
            if last is None or (last["phase"], last["decision"], last.get("confidence"), last.get("scenario"),
                                last.get("reason_code"), last.get("pathway")) != key:
                why = d["reasons"][-1] if d["reasons"] else ""
                if d.get("against"):
                    why += ("; against: " + d["against"][-1]) if d["decision"] in ("WAIT",) else ""
                prev = last["decision"] if last else None
                sess["history"].append({"time": now.isoformat(timespec="seconds"), "phase": ph, "decision": d["decision"],
                                        "confidence": d.get("confidence"), "scenario": analysis.get("scenario"),
                                        "why": why, "price": react.get("last_price"), "reasons": d["reasons"],
                                        "against": d.get("against"), "evidence": d.get("evidence"),
                                        "reason_code": d.get("reason_code"), "pathway": d.get("pathway"),
                                        "signal_type": d.get("signal_type"), "macro_bias": d.get("macro_bias"),
                                        "transition": f"{prev} -> {d['decision']}" if prev and prev != d["decision"] else None,
                                        "supporting": d.get("supporting"), "conflicting": d.get("conflicting")})
                if last is None or last["phase"] != ph:
                    self.log_event(sess, now, "phase", f"phase {ph.replace('_', ' ')}")
                self.log_event(sess, now, "decision", f"{d['decision']}" + (f" ({d['confidence']})" if d.get("confidence") else "")
                               + f": {'; '.join(d['reasons'])}" + (f" | against: {'; '.join(d['against'])}" if d.get("against") else ""))
            seen = sess.setdefault("actual_seen", {})
            for k, f in figs.items():
                if f["actual"] is not None and seen.get(k) != f["actual"]:
                    seen[k] = f["actual"]
                    self.log_event(sess, now, "actual", f"{k} actual {f['actual']} ({f['actual_kind']}: {f['actual_source']})")
            self.track_shadow(sess, d, react, now)
            feed = self.feed or mk.Feed()
            status = feed.status("XAUUSD") if hasattr(feed, "status") else None
            sess.update(phase=ph, figures=figs, analysis=analysis, decision=d, quote=q, reaction=react, dxy=dxy,
                        consensus_verified=verified, discrepancy=discrepancy, meta=meta, evaluated_at=now.isoformat(),
                        feed_status=status)
            if ph == "EVENT_EXPIRED" and not sess.get("recorded"):
                self._record(sess)
            self._save(sess)
            if self.mode == "DEMO_AUTO" and d["decision"] in ("BUY", "SELL") and self.demo_fn is not None:
                d["demo_auto"] = self._safe(lambda: self.demo_fn(sess, d)) or "submitted for the approval checks"
            return self.view(sess)

    @staticmethod
    def track_shadow(sess: dict, d: dict, react: dict, now: datetime) -> None:
        """Hypothetical signals: every BUY / SELL the engine shows is recorded with its entry reference and
        invalidation level, then followed (best and worst move, invalidated or expired). No order is ever sent."""
        sh = sess.setdefault("shadow", [])
        px = react.get("last_price")
        last = sh[-1] if sh else None
        if d["decision"] in ("BUY", "SELL") and (last is None or last["status"] != "OPEN" or last["decision"] != d["decision"]
                                                  or last["pathway"] != d.get("pathway")):
            if last is not None and last["status"] == "OPEN":
                last.update(status="SUPERSEDED", closed_at=now.isoformat(timespec="seconds"))
            plan = d.get("plan") or {}
            sh.append({"time": now.isoformat(timespec="seconds"), "decision": d["decision"], "pathway": d.get("pathway"),
                       "signal_type": d.get("signal_type"), "reason_code": d.get("reason_code"),
                       "entry_reference": px, "invalidation": plan.get("stop"), "expires_at": d.get("expires_at"),
                       "status": "OPEN", "best": 0.0, "worst": 0.0, "last_price": px,
                       "note": "hypothetical: recorded only, no order was sent"})
        for x in sh:
            if x["status"] != "OPEN" or px is None or x["entry_reference"] is None:
                continue
            sgn = 1 if x["decision"] == "BUY" else -1
            mv = (px - x["entry_reference"]) * sgn
            x["best"], x["worst"], x["last_price"] = round(max(x["best"], mv), 3), round(min(x["worst"], mv), 3), px
            if x["invalidation"] is not None and (px - x["invalidation"]) * sgn <= 0:
                x.update(status="INVALIDATED", closed_at=now.isoformat(timespec="seconds"))
            elif d["decision"] in ("WAIT", "NO_TRADE") and d.get("reason_code") == "EVENT_EXPIRED":
                x.update(status="WINDOW_ENDED", closed_at=now.isoformat(timespec="seconds"))

    @staticmethod
    def _safe(fn):
        if fn is None:
            return None
        try:
            return fn()
        except Exception as e:
            return f"check failed: {type(e).__name__}"

    def view(self, sess: dict) -> dict:
        rel = datetime.fromisoformat(sess["release"])
        tz = ZoneInfo(sess.get("display_tz") or "Africa/Lagos")
        return {**{k: v for k, v in sess.items() if k not in ("bls_polls",)},
                "release_local": rel.astimezone(tz).strftime("%a %d %b %Y %H:%M"), "display_tz": str(tz),
                "release_new_york": rel.astimezone(ZoneInfo("America/New_York")).strftime("%H:%M ET"),
                "bls_polls": sess.get("bls_polls", [])[-8:], "mode": self.mode, "mode_note": self.mode_note,
                "settings": self.settings.__dict__}

    def _record(self, sess: dict) -> None:
        """One line per finished event in data/news_intel/history.jsonl (the dataset for later evaluation)."""
        snaps = sess.get("snapshots", {})

        def px(label):
            return ((snaps.get(label) or {}).get("prices", {}).get("XAUUSD") or {}).get("mid")
        rec = {"id": sess["id"], "title": sess["title"], "release": sess["release"],
               "figures": sess.get("figures"), "revision": (sess.get("meta") or {}).get("revision"),
               "scenario": (sess.get("analysis") or {}).get("scenario"),
               "gold": {lab: px(lab) for lab, _ in mk.SNAPSHOT_OFFSETS},
               "dxy": sess.get("dxy"), "yields": "DATA UNAVAILABLE",
               "decisions": sess.get("history"), "final_decision": (sess.get("decision") or {}).get("decision"),
               "trade_outcome": None}
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            with open(self.folder / "history.jsonl", "a") as f:
                f.write(json.dumps(rec, default=str) + "\n")
            sess["recorded"] = True
            if self.records is not None:                      # immutable LIVE_CAPTURE for the performance review
                from app.news.perf.records import from_engine_session
                self.records.append(from_engine_session(sess))
        except OSError:
            pass

    # ---------------------------------------------------------------- public
    def current(self) -> dict | None:
        """The session to show: the next or running one (else the most recent)."""
        self.refresh_sessions()
        now = self.clock()
        with self.lock:
            if not self.sessions:
                return None
            live = [s for s in self.sessions.values()
                    if datetime.fromisoformat(s["release"]) + timedelta(minutes=self.settings.window + 120) >= now]
            pick = min(live or self.sessions.values(), key=lambda s: abs((datetime.fromisoformat(s["release"]) - now).total_seconds()))
            return self.evaluate(pick["id"])

    def enter_actuals(self, sid: str, values: dict, source: str) -> dict:
        """The owner types the official figures (e.g. from bls.gov) when no API delivers them: labelled as such."""
        with self.lock:
            sess = self.sessions[sid]
            sess["manual_actuals"] = {**{k: values.get(k) for k in cpi_mod.FIGURES},
                                      "source": source, "entered_at": self.clock().isoformat(timespec="seconds")}
            self._save(sess)
        return self.evaluate(sid)

    def history(self) -> list[dict]:
        try:
            return [json.loads(x) for x in (self.folder / "history.jsonl").read_text().splitlines() if x.strip()]
        except (OSError, ValueError):
            return []

    def start(self, every: float = 5.0) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop = threading.Event()

        def loop():
            while not self._stop.wait(every):
                try:
                    self.refresh_sessions()
                    now = self.clock()
                    for sid, s in list(self.sessions.items()):
                        rel = datetime.fromisoformat(s["release"])
                        if rel - timedelta(minutes=35) <= now <= rel + timedelta(minutes=self.settings.window + 5):
                            self.evaluate(sid)
                except Exception as e:                               # the loop never dies on one bad cycle
                    log.warning("news intelligence cycle failed: %s", e)
        self._thread = threading.Thread(target=loop, name="news-intel", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()


def epoch() -> float:
    return time.time()
