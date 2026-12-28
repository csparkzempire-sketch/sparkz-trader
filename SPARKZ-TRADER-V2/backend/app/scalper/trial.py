"""
The scalper's DEMO TRIAL: a measured test of the press scalper on a demo account, so the owner's strategy gets a
fair, honest answer from real fills instead of a backtest.

What it adds to the demo scalper (app/scalper/robot.py):
  SCORECARD   every run closed while the trial is on is recorded (data/scalper_trial.json, kept even when the
              scalper's own history is trimmed): runs, win %, net, average run, profit factor, drawdown, best /
              worst, per market and per closing reason, and the trades (legs) inside the runs. Gold is compared
              with the backtest of the same settings (reports/studies/scalp_press.json, 2025 gold, spread 0.24 +
              slippage 0.05, $1,000, start lot 0.01). Markets without a backtest say so: nothing is invented.
  SAFETY      DAILY LOSS: closed-run losses today (SCALP_TRIAL_TZ, default Africa/Lagos) reach
              SCALP_TRIAL_DAILY_LOSS_PCT of the trial's starting balance -> no new run until tomorrow.
              LOSING STREAK: SCALP_TRIAL_LOSS_STREAK losing runs in a row -> SCALP_TRIAL_STREAK_PAUSE_HOURS pause.
              MAXIMUM LOSS: the trial's net loss reaches SCALP_TRIAL_MAX_LOSS_PCT -> the trial ends (FAILED) and
              the scalper is stopped.
              LOT CAP: no scalper trade larger than SCALP_TRIAL_LOT_CAP lots while the trial is on (the press
              doubling still runs, it just stops doubling at the cap).
  FINISH LINE SCALP_TRIAL_RUNS runs (default 300). The verdict is decided by the numbers, with a t statistic on the
              run results (mean / standard error): PASSED = net profit and t >= 2; FAILED = a net loss; otherwise
              NOT_PROVEN. Even PASSED unlocks nothing: real money stays behind the Phase F checklist; a pass only
              earns a review.

The trial never trades by itself: the scalper's Start / Stop stays the owner's switch, and it stays DEMO only.
"""

from __future__ import annotations

import json
import math
import os
import threading
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from app.config import DATA_DIR, REPORTS_DIR

MIN_FOR_VERDICT = 30          # runs before "so far" says anything but "too early"
PASS_T = 2.0


@dataclass
class TrialConfig:
    target_runs: int = 300
    daily_loss_pct: float = 3.0
    max_loss_pct: float = 15.0
    loss_streak: int = 10
    streak_pause_hours: float = 2.0
    lot_cap: float = 0.32
    tz: str = "Africa/Lagos"

    @classmethod
    def from_env(cls, env=os.environ) -> "TrialConfig":
        def num(key, default, lo, hi):
            try:
                return min(hi, max(lo, float(env.get(key, default))))
            except ValueError:
                return default
        tz = env.get("SCALP_TRIAL_TZ", "Africa/Lagos").strip() or "Africa/Lagos"
        try:
            ZoneInfo(tz)
        except Exception:
            tz = "Africa/Lagos"
        return cls(target_runs=int(num("SCALP_TRIAL_RUNS", 300, 10, 100_000)),
                   daily_loss_pct=num("SCALP_TRIAL_DAILY_LOSS_PCT", 3.0, 0.1, 50),
                   max_loss_pct=num("SCALP_TRIAL_MAX_LOSS_PCT", 15.0, 0.5, 100),
                   loss_streak=int(num("SCALP_TRIAL_LOSS_STREAK", 10, 2, 1000)),
                   streak_pause_hours=num("SCALP_TRIAL_STREAK_PAUSE_HOURS", 2.0, 0, 72),
                   lot_cap=round(num("SCALP_TRIAL_LOT_CAP", 0.32, 0.01, 5.0), 2), tz=tz)


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def t_stat(xs: list[float]) -> float | None:
    n = len(xs)
    if n < 2:
        return None
    mean = sum(xs) / n
    var = sum((x - mean) ** 2 for x in xs) / (n - 1)
    if var <= 0:
        return None
    return round(mean / math.sqrt(var / n), 2)


def _stats(rows: list[dict]) -> dict:
    ps = [r["profit"] for r in rows]
    won = [p for p in ps if p > 0]
    lost = [p for p in ps if p <= 0]
    legs = [p for r in rows for p in r.get("leg_profits") or []]
    eq, peak, dd = 0.0, 0.0, 0.0
    for p in ps:
        eq += p
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    return {"runs": len(ps), "runs_won_pct": round(100 * len(won) / len(ps), 1) if ps else None,
            "net_usd": round(sum(ps), 2), "avg_run_usd": round(sum(ps) / len(ps), 2) if ps else None,
            "profit_factor": round(sum(won) / -sum(lost), 2) if lost and sum(lost) < 0 else None,
            "best_run_usd": max(ps, default=None), "worst_run_usd": min(ps, default=None),
            "max_drawdown_usd": round(dd, 2), "trades": len(legs),
            "trades_won_pct": round(100 * sum(p > 0 for p in legs) / len(legs), 1) if legs else None,
            "t_stat": t_stat(ps)}


def backtest_baseline(cfg, path: Path | None = None) -> dict | None:
    """The gold backtest with the scalper's own take profit / stop / doubling, if that variant was tested."""
    path = path or REPORTS_DIR / "studies" / "scalp_press.json"
    try:
        d = json.loads(path.read_text())
    except Exception:
        return None
    if getattr(cfg, "sizing", "double") != "double" or getattr(cfg, "max_doublings", 0):
        return None                                  # house money / a capped ladder were never backtested
    key = f"tp{cfg.press_tp:g}_sl{cfg.press_sl:g}_{'doubling' if cfg.win_double else 'fixed_0.01'}"
    v = (d.get("variants") or {}).get(key)
    full = ((v or {}).get("$1000") or {}).get("full")
    if not full:
        return None
    m = d.get("meta") or {}
    return {"variant": key, "source": "reports/studies/scalp_press.json",
            "data": m.get("data"), "costs": f"spread {m.get('spread')} + slippage {m.get('slippage')}",
            "account": "$1,000, start lot 0.01",
            **{k: full.get(k) for k in ("runs", "runs_won_pct", "trades", "trades_won_pct", "avg_run_usd",
                                        "worst_run_usd", "best_run_usd", "max_drawdown_pct", "final_balance",
                                        "blown_at")}}


def _rate(xs: list[bool]) -> float | None:
    return round(100 * sum(xs) / len(xs), 1) if xs else None


def conditions(rows: list[dict], min_n: int = 30) -> dict:
    """The two things lot doubling needs (docs/SCALPER_TRIAL.md):
    1. FIXED-LOT EDGE: every trade's result scaled to 0.01 lot, so the lot size cannot hide or inflate anything.
    A BASKET (SCALP_MODE=basket) counts as one trade: its trades move together, so counting them apart would
    inflate the sample.
    2. STREAKS: is a trade that follows a win (every bigger trade of a press run does) more often a win than the
       first trade of a run? Doubling after wins only adds value if it is, clearly (z >= 2)."""
    per001, first, after = [], [], []
    for r in rows:
        ps, ls = r.get("leg_profits") or [], r.get("leg_lots") or []
        if r.get("sizing") == "basket":
            # a basket's trades open and close together: one trade, scaled by its total lots; no streak data
            lots = sum(float(x) for x in ls if x)
            if ps and lots:
                per001.append(sum(ps) * 0.01 / lots)
            continue
        for i, p in enumerate(ps):
            lot = ls[i] if i < len(ls) and ls[i] else None
            if lot:
                per001.append(p * 0.01 / float(lot))
            (first if i == 0 else after).append(p > 0)
    t = t_stat(per001)
    n = len(per001)
    mean = round(sum(per001) / n, 3) if n else None
    if n < min_n:
        edge = {"state": "TOO_EARLY", "text": f"{n} trades with a known lot size: needs {min_n}"}
    elif mean > 0 and t is not None and t >= PASS_T:
        edge = {"state": "YES", "text": f"positive at a fixed 0.01 lot: {mean:+.3f} per trade, t {t}"}
    elif mean <= 0:
        edge = {"state": "NO", "text": f"no edge: {mean:+.3f} per trade at 0.01 lot. No lot sizing can fix this"}
    else:
        edge = {"state": "UNCLEAR", "text": f"{mean:+.3f} per trade at 0.01 lot, t {t}: could be luck"}
    p1, p2 = _rate(first), _rate(after)
    z = None
    if first and after:
        pool = (sum(first) + sum(after)) / (len(first) + len(after))
        se = (pool * (1 - pool) * (1 / len(first) + 1 / len(after))) ** 0.5
        z = round((sum(after) / len(after) - sum(first) / len(first)) / se, 2) if se > 0 else None
    if len(first) < min_n or len(after) < min_n:
        streak = {"state": "TOO_EARLY", "text": f"{len(first)} first trades and {len(after)} trades after a win: "
                                                f"needs {min_n} of each"}
    elif z is not None and z >= PASS_T:
        streak = {"state": "YES", "text": f"wins come in streaks: {p2}% after a win vs {p1}% for a first trade, z {z}"}
    else:
        streak = {"state": "NO", "text": f"no streaks: {p2}% after a win vs {p1}% for a first trade, z {z}. "
                                         "Doubling after wins only adds risk"}
    return {"fixed_lot_edge": {**edge, "trades": n, "avg_per_001_lot": mean, "t_stat": t},
            "streaks": {**streak, "first_trades": len(first), "first_won_pct": p1, "after_win_trades": len(after),
                        "after_win_won_pct": p2, "z": z}}


class ScalpTrial:
    def __init__(self, cfg: TrialConfig | None = None, book=None, clock=time.time,
                 path: Path | None = DATA_DIR / "scalper_trial.json", notify=None, scalp_cfg=None):
        self.cfg = cfg or TrialConfig.from_env()
        self.book, self.clock, self.path, self.notify, self.scalp_cfg = book, clock, path, notify, scalp_cfg
        self.lock = threading.RLock()
        self.state = "NOT_STARTED"            # RUNNING, PASSED, FAILED, NOT_PROVEN, ENDED
        self.started_at: str | None = None
        self.ended_at: str | None = None
        self.end_reason: str | None = None
        self.start_balance: float | None = None
        self.settings: dict = {}
        self.runs: list[dict] = []
        self.pause_until = 0.0
        self.pause_reason: str | None = None
        self.want_stop = False               # read by ScalpManager.tick (outside the robots' locks)
        self.events: list[dict] = []
        self._load()

    # ------------------------------------------------------------------ persistence
    def _load(self) -> None:
        if not self.path or not self.path.exists():
            return
        try:
            d = json.loads(self.path.read_text())
        except Exception:
            return
        self.state = d.get("state", "NOT_STARTED")
        self.started_at, self.ended_at, self.end_reason = d.get("started_at"), d.get("ended_at"), d.get("end_reason")
        self.start_balance = d.get("start_balance")
        self.settings = d.get("settings") or {}
        if self.state == "RUNNING" and self.settings:
            try:
                self.cfg = TrialConfig(**{k: self.settings[k] for k in asdict(self.cfg) if k in self.settings})
            except TypeError:
                pass
        self.runs = d.get("runs") or []
        self.pause_until, self.pause_reason = float(d.get("pause_until") or 0), d.get("pause_reason")
        self.events = (d.get("events") or [])[-100:]

    def _save(self) -> None:
        if not self.path:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({
                "state": self.state, "started_at": self.started_at, "ended_at": self.ended_at,
                "end_reason": self.end_reason, "start_balance": self.start_balance, "settings": self.settings,
                "runs": self.runs, "pause_until": self.pause_until, "pause_reason": self.pause_reason,
                "events": self.events[-100:]}, default=str))
            tmp.replace(self.path)
        except Exception:
            pass

    def _event(self, text: str, tell: bool = False) -> None:
        self.events.append({"time": _iso(self.clock()), "text": text})
        self.events = self.events[-100:]
        if tell and self.notify is not None:
            try:
                self.notify.message(f"🧪 Scalper demo trial: {text}")
            except Exception:
                pass

    # ------------------------------------------------------------------ controls
    @property
    def active(self) -> bool:
        return self.state == "RUNNING"

    def _balance(self) -> float | None:
        acc = self.book.account_report() if self.book is not None else None
        try:
            b = float((acc or {}).get("balance") or 0)
        except (TypeError, ValueError):
            return None
        return b if b > 0 else None

    def begin(self, target_runs: int | None = None) -> dict:
        """A new trial (the previous one's record is replaced)."""
        with self.lock:
            acc = self.book.account_report() if self.book is not None else None
            if acc is not None and not acc.get("demo"):
                raise ValueError("the demo trial runs on a DEMO account only, and MT5 is on a REAL account")
            if target_runs is not None:
                self.cfg = TrialConfig(**{**asdict(self.cfg), "target_runs": max(10, int(target_runs))})
            self.state, self.started_at, self.ended_at, self.end_reason = "RUNNING", _iso(self.clock()), None, None
            self.start_balance = self._balance()
            self.settings = asdict(self.cfg)
            self.runs, self.pause_until, self.pause_reason, self.events, self.want_stop = [], 0.0, None, [], False
            self._event(f"started: {self.cfg.target_runs} runs, daily loss limit {self.cfg.daily_loss_pct:g}%, "
                        f"trial loss limit {self.cfg.max_loss_pct:g}%, lot cap {self.cfg.lot_cap:g}"
                        + ("" if self.start_balance else " (waiting for the MT5 balance)"), tell=True)
            self._save()
            return self.snapshot()

    def end(self, why: str = "ended by you") -> dict:
        with self.lock:
            if self.state != "RUNNING":
                raise ValueError("no demo trial is running")
            self._close("ENDED", why)
            return self.snapshot()

    def _close(self, state: str, why: str) -> None:
        self.state, self.ended_at, self.end_reason = state, _iso(self.clock()), why
        self._event(f"{state}: {why}", tell=True)
        self._save()

    # ------------------------------------------------------------------ the robots' hooks
    def _day(self, t: float) -> str:
        return datetime.fromtimestamp(t, ZoneInfo(self.cfg.tz)).date().isoformat()

    def today_loss(self) -> float:
        today = self._day(self.clock())
        return round(-sum(r["profit"] for r in self.runs if r.get("day") == today and r["profit"] < 0), 2)

    def block(self) -> str | None:
        """Why no new run may start now (None = it may)."""
        with self.lock:
            if self.state != "RUNNING":
                return None
            if self.start_balance is None:
                self.start_balance = self._balance()
                if self.start_balance is None:
                    return "demo trial: waiting for the MT5 account balance"
                self._save()
            if self.clock() < self.pause_until:
                return f"demo trial: {self.pause_reason} (until {_iso(self.pause_until)[11:16]} UTC)"
            limit = self.start_balance * self.cfg.daily_loss_pct / 100
            if self.today_loss() >= limit:
                return (f"demo trial: daily loss limit reached ({self.today_loss():.2f} of {limit:.2f}); "
                        "next run tomorrow")
            return None

    def lot_limit(self) -> float | None:
        return self.cfg.lot_cap if self.state == "RUNNING" else None

    def record(self, cycle: dict) -> None:
        """A run of the scalper ended (ScalpRobot._finish)."""
        with self.lock:
            if self.state != "RUNNING" or cycle.get("profit") is None:
                return
            if self.started_at and str(cycle.get("opened_at", "")) < self.started_at:
                return                                       # opened before the trial began
            now = self.clock()
            legs = cycle.get("legs") or []
            row = {"symbol": cycle.get("symbol"), "side": cycle.get("side"), "id": cycle.get("id"),
                   "opened_at": cycle.get("opened_at"), "closed_at": cycle.get("closed_at") or _iso(now),
                   "day": self._day(now), "profit": round(float(cycle["profit"]), 2),
                   "minutes": cycle.get("minutes"), "reason": cycle.get("close_reason"),
                   "trades": len(legs), "max_lot": max((leg.get("volume") or 0 for leg in legs), default=None),
                   "leg_profits": [leg["profit"] for leg in legs if leg.get("profit") is not None],
                   "leg_lots": [leg.get("volume") for leg in legs if leg.get("profit") is not None],
                   "sizing": cycle.get("sizing")}
            self.runs.append(row)
            self._check(now)
            self._save()

    def _check(self, now: float) -> None:
        n, net = len(self.runs), sum(r["profit"] for r in self.runs)
        if self.start_balance and -net >= self.start_balance * self.cfg.max_loss_pct / 100:
            self._close("FAILED", f"trial loss limit reached: {net:.2f} after {n} runs "
                                  f"({self.cfg.max_loss_pct:g}% of {self.start_balance:.2f})")
            self.want_stop = True
            return
        if n >= self.cfg.target_runs:
            v = self.verdict()
            self._close(v["state"], v["text"])
            self.want_stop = True
            return
        streak = 0
        for r in reversed(self.runs):
            if r["profit"] > 0:
                break
            streak += 1
        if streak and streak % self.cfg.loss_streak == 0 and self.cfg.streak_pause_hours > 0:
            self.pause_until = now + self.cfg.streak_pause_hours * 3600
            self.pause_reason = f"{streak} losing runs in a row: pause"
            self._event(f"{streak} losing runs in a row: no new run for {self.cfg.streak_pause_hours:g} h", tell=True)
        limit = (self.start_balance or 0) * self.cfg.daily_loss_pct / 100
        if limit and self.today_loss() >= limit and self.runs[-1]["profit"] < 0:
            self._event(f"daily loss limit reached ({self.today_loss():.2f} of {limit:.2f}): no new run today",
                        tell=True)

    # ------------------------------------------------------------------ verdict and scorecard
    def verdict(self) -> dict:
        ps = [r["profit"] for r in self.runs]
        n, net, t = len(ps), round(sum(ps), 2), t_stat(ps)
        tgt = self.cfg.target_runs
        if self.state == "ENDED":
            return {"state": "ENDED", "text": f"ended early after {n} of {tgt} runs (net {net:+.2f}): no verdict"}
        if n >= tgt or self.state not in ("RUNNING", "NOT_STARTED"):
            if net > 0 and t is not None and t >= PASS_T:
                return {"state": "PASSED", "text": f"{n} runs, net {net:+.2f}, t {t}: positive after real costs. "
                        "This earns a review, not real money: the Phase F checklist still applies"}
            if net <= 0:
                return {"state": "FAILED", "text": f"{n} runs, net {net:+.2f}: the scalper lost money on the demo"}
            return {"state": "NOT_PROVEN", "text": f"{n} runs, net {net:+.2f}, t {t}: positive but could be luck "
                    f"(needs t >= {PASS_T:g})"}
        if n < MIN_FOR_VERDICT:
            return {"state": "TOO_EARLY", "text": f"{n} of {tgt} runs: too early to say anything"}
        lean = "positive" if net > 0 else "negative"
        return {"state": "SO_FAR", "text": f"{n} of {tgt} runs: so far {lean} ({net:+.2f}, t {t}); "
                f"the answer comes at {tgt}"}

    def snapshot(self) -> dict:
        with self.lock:
            by_market: dict[str, list] = {}
            by_reason: dict[str, list] = {}
            for r in self.runs:
                by_market.setdefault(r.get("symbol") or "?", []).append(r)
                by_reason.setdefault(r.get("reason") or "?", []).append(r)
            base = backtest_baseline(self.scalp_cfg) if self.scalp_cfg is not None else None
            gold = [r for r in self.runs if (r.get("symbol") or "").upper().startswith(("XAUUSD", "GOLD"))]
            limit_day = (self.start_balance or 0) * self.cfg.daily_loss_pct / 100 or None
            limit_all = (self.start_balance or 0) * self.cfg.max_loss_pct / 100 or None
            return {"state": self.state, "demo_only": True, "started_at": self.started_at, "ended_at": self.ended_at,
                    "end_reason": self.end_reason, "start_balance": self.start_balance, "settings": asdict(self.cfg),
                    "progress": {"runs": len(self.runs), "target": self.cfg.target_runs},
                    "verdict": self.verdict(), "overall": _stats(self.runs), "conditions": conditions(self.runs),
                    "sizing": {"mode": "basket" if getattr(self.scalp_cfg, "mode", "") == "basket"
                               else getattr(self.scalp_cfg, "sizing", None),
                               "basket": None if getattr(self.scalp_cfg, "mode", "") != "basket" else {
                                   k: getattr(self.scalp_cfg, k) for k in ("basket_count", "basket_tp",
                                                                           "basket_stop_pct", "basket_per_001")},
                               "max_doublings": getattr(self.scalp_cfg, "max_doublings", None),
                               "take_profit": getattr(self.scalp_cfg, "press_tp", None),
                               "stop_loss": getattr(self.scalp_cfg, "press_sl", None)},
                    "markets": [{"symbol": s, **_stats(rs)} for s, rs in sorted(by_market.items())],
                    "reasons": [{"reason": k, "runs": len(v), "net_usd": round(sum(r["profit"] for r in v), 2)}
                                for k, v in sorted(by_reason.items(), key=lambda kv: -len(kv[1]))],
                    "backtest": {"gold": base, "gold_live": _stats(gold) if gold else None,
                                 "note": None if base else "no backtest of these settings: comparison not available",
                                 "other_markets": "no backtest: only the live demo numbers count"},
                    "safety": {"today_loss": self.today_loss(), "daily_limit": limit_day,
                               "trial_net": round(sum(r["profit"] for r in self.runs), 2), "trial_limit": limit_all,
                               "paused_until": _iso(self.pause_until) if self.clock() < self.pause_until else None,
                               "pause_reason": self.pause_reason if self.clock() < self.pause_until else None,
                               "blocked": self.block()},
                    "recent": list(reversed(self.runs[-50:])), "events": list(reversed(self.events[-30:]))}

    def summary_text(self) -> str:
        s = self.snapshot()
        o, v, sf = s["overall"], s["verdict"], s["safety"]
        if s["state"] == "NOT_STARTED":
            return "🧪 Scalper demo trial: not started (dashboard > Scalper > Start the demo trial)."
        lines = [f"🧪 Scalper demo trial: {s['state']}", v["text"],
                 f"Runs {o['runs']}/{s['progress']['target']}, won {o['runs_won_pct'] or 0}%, net {o['net_usd']:+.2f}, "
                 f"avg {o['avg_run_usd'] if o['avg_run_usd'] is not None else '-'}",
                 f"Today's loss {sf['today_loss']:.2f} of {sf['daily_limit'] or 0:.2f}; "
                 f"trial {sf['trial_net']:+.2f} (limit -{sf['trial_limit'] or 0:.2f})"]
        cd = s["conditions"]
        lines.append(f"1. Edge at 0.01 lot: {cd['fixed_lot_edge']['state']} - {cd['fixed_lot_edge']['text']}")
        lines.append(f"2. Win streaks: {cd['streaks']['state']} - {cd['streaks']['text']}")
        b = s["backtest"]["gold"]
        if b:
            lines.append(f"Gold backtest of these settings: {b['runs_won_pct']}% runs won, avg {b['avg_run_usd']} per run")
        if sf["blocked"]:
            lines.append(f"Now: {sf['blocked']}")
        return "\n".join(lines)
