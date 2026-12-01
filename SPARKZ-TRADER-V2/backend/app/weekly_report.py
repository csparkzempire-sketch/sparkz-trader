"""
Weekly report on Telegram: every Sunday (WEEKLY_REPORT_DAY / WEEKLY_REPORT_HOUR, UTC; default Sunday 18:00) one
message sums up the week: the gold robot's and the multi-market robot's closed trades (count, wins, net), the MT5
balance and its change since the last report, open trades, the total risk now, and how the robot compares with its
history study. Sent once per week (the last week sent is kept in data/weekly_report.json, with the balance then).
WEEKLY_REPORT=off disables it. GET /api/weekly-report previews it; POST /api/weekly-report/send sends it now.
"""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.config import DATA_DIR, REPORTS_DIR

DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def schedule(env=os.environ) -> tuple[bool, int, int]:
    on = env.get("WEEKLY_REPORT", "on").strip().lower() not in ("off", "0", "false", "no")
    day = env.get("WEEKLY_REPORT_DAY", "sunday").strip().lower()
    try:
        hour = min(23, max(0, int(env.get("WEEKLY_REPORT_HOUR", "18"))))
    except ValueError:
        hour = 18
    return on, DAYS.index(day) if day in DAYS else 6, hour


def history_reference(timeframe: str) -> dict | None:
    """The gold robot's history study for its timeframe (reports/studies)."""
    name = {"1d": "assistant_dukascopy_1d.json", "4h": "assistant_dukascopy_4h.json"}.get(timeframe, "assistant_dukascopy.json")
    f = REPORTS_DIR / "studies" / name
    if not f.exists():
        return None
    o = json.loads(f.read_text())["overall"]
    return {"trades": o.get("trades"), "win_rate_pct": o.get("win_rate_pct"), "expectancy_r": o.get("expectancy_r")}


def _money(v, cur="") -> str:
    return "-" if v is None else f"{v:+,.2f}{(' ' + cur) if cur else ''}"


def build(now: datetime, since: datetime, robot_trades: dict | None, approvals: dict | None, risk: dict | None,
          prev_balance: float | None, timeframe: str = "1d") -> str:
    """The message. `robot_trades`: GET /api/trades; `approvals`: the multi-market robot's snapshot."""
    cur = (robot_trades or {}).get("currency") or ((approvals or {}).get("summary") or {}).get("currency") or ""
    lines = [f"📊 SPARKZ weekly report: {since:%d %b} to {now:%d %b %Y}"]
    # ---- gold robot
    t = robot_trades or {}
    week = [x for x in t.get("trades", []) if x.get("closed_at") and datetime.fromisoformat(x["closed_at"]) >= since]
    won = [x for x in week if x["pnl"] > 0]
    s = t.get("summary") or {}
    lines.append(f"\n🥇 {t.get('symbol', 'Gold')} robot ({str(t.get('mode', '')).replace('_', ' ').lower()})")
    lines.append(f"This week: {len(week)} trade(s), {len(won)} won, net {_money(sum(x['pnl'] for x in week), cur)}"
                 if week else "This week: no trade closed (the daily robot trades about twice a month)")
    if s.get("trades"):
        lines.append(f"Since the start: {s['trades']} trades, win rate {s.get('win_rate_pct')}%, net {_money(s.get('net'), cur)}")
    ref = history_reference(timeframe)
    if ref and s.get("trades"):
        lines.append(f"History study: win rate {ref['win_rate_pct']}% over {ref['trades']} trades"
                     + ("; too few live trades to judge yet (30+ needed)" if s["trades"] < 30 else ""))
    if t.get("open_trade"):
        o = t["open_trade"]
        lines.append(f"Open now: {o.get('direction')} at {o.get('average_entry'):.2f}, floating {_money(o.get('floating_pnl'), cur)}")
    # ---- multi-market robot
    a = approvals or {}
    closed = [p for p in a.get("history", []) if p.get("status") == "CLOSED" and p.get("closed_at")
              and datetime.fromisoformat(p["closed_at"]) >= since]
    made = [p for p in a.get("history", []) + a.get("active", []) + a.get("pending", [])
            if p.get("created_at") and datetime.fromisoformat(p["created_at"]) >= since]
    lines.append("\n🌍 Multi-market robot")
    modes = a.get("market_modes") or []
    if modes:
        lines.append("Markets: " + ", ".join(f"{m['symbol']} {m['mode']}" for m in modes))
    lines.append(f"This week: {len(made)} proposal(s), {len(closed)} trade(s) closed"
                 + (f", net {_money(sum(p.get('profit') or 0 for p in closed), cur)}" if closed else ""))
    for p in closed[:8]:
        lines.append(f"  #{p['id']} {p['side']} {p['symbol']}: {_money(p.get('profit'), cur)} ({p.get('close_reason')})")
    for p in a.get("active", [])[:8]:
        lines.append(f"  open #{p['id']} {p['side']} {p['symbol']}: {_money(p.get('profit'), cur)}")
    # ---- live against history
    try:
        from app.engine.vs_history import build as vs
        rows = [r for r in vs(robot_trades, approvals, timeframe) if r["live"]["trades"]]
    except Exception:
        rows = []
    if rows:
        lines.append("\n📈 Live vs the 18-year tests")
        for r in rows:
            h = r.get("history") or {}
            lines.append(f"  {r['market']}: {r['live']['trades']} trades, avg {r['live']['avg_r']:+.2f} R "
                         f"(history {h.get('avg_r', 0):+.2f} R): {r['verdict']}")
    # ---- account
    now_t = t.get("now") or {}
    bal = now_t.get("mt5_balance")
    lines.append("\n💼 Account")
    if bal is not None:
        change = "" if prev_balance is None else f" ({_money(bal - prev_balance, cur)} since the last report)"
        lines.append(f"MT5 balance {bal:,.2f} {cur}, equity {now_t.get('mt5_equity') or 0:,.2f}{change}")
    else:
        lines.append("MT5 balance: not reported now (is the bridge running?)")
    if risk and risk.get("percent"):
        lines.append(f"Total risk now: {risk.get('open_risk', 0):,.2f} of {risk.get('cap') or 0:,.2f} allowed "
                     f"({risk['percent']:g}% of equity)")
    lines.append("\nPast results do not promise future ones; demo first.")
    return "\n".join(lines)


class WeeklyReport:
    def __init__(self, collect, send, path: Path | None = DATA_DIR / "weekly_report.json", env=os.environ,
                 clock=lambda: datetime.now(timezone.utc)):
        """`collect()` -> (robot_trades, approvals, risk, timeframe); `send(text)` delivers it."""
        self.collect, self.send, self.path, self.clock = collect, send, path, clock
        self.enabled, self.day, self.hour = schedule(env)
        self.state = {"last_week": None, "last_balance": None, "last_sent": None}
        self.last_error: str | None = None
        self._stop = False
        self._thread: threading.Thread | None = None
        if path and path.exists():
            try:
                self.state.update(json.loads(path.read_text()))
            except Exception:
                pass

    def text(self) -> tuple[str, float | None]:
        now = self.clock()
        since = (datetime.fromisoformat(self.state["last_sent"]) if self.state.get("last_sent")
                 else now - timedelta(days=7))
        robot_trades, approvals, risk, tf = self.collect()
        msg = build(now, since, robot_trades, approvals, risk, self.state.get("last_balance"), tf)
        bal = ((robot_trades or {}).get("now") or {}).get("mt5_balance")
        return msg, bal

    def send_now(self) -> str:
        msg, bal = self.text()
        self.send(msg)
        now = self.clock()
        iso = now.isocalendar()
        self.state.update(last_week=f"{iso[0]}-W{iso[1]:02d}", last_sent=now.isoformat(),
                          last_balance=bal if bal is not None else self.state.get("last_balance"))
        if self.path:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(json.dumps(self.state))
            except Exception:
                pass
        return msg

    def due(self) -> bool:
        now = self.clock()
        iso = now.isocalendar()
        week = f"{iso[0]}-W{iso[1]:02d}"
        return (self.enabled and now.weekday() == self.day and now.hour >= self.hour
                and self.state.get("last_week") != week)

    def tick(self) -> bool:
        if not self.due():
            return False
        try:
            self.send_now()
            self.last_error = None
            return True
        except Exception as e:
            self.last_error = f"{type(e).__name__}: {e}"[:200]
            return False

    def start(self, every: float = 60.0) -> None:
        if self._thread is not None or not self.enabled:
            return
        self._stop = False

        def loop():
            while not self._stop:
                self.tick()
                time.sleep(every)
        self._thread = threading.Thread(target=loop, daemon=True, name="weekly-report")
        self._thread.start()

    def stop(self) -> None:
        self._stop = True
        self._thread = None
