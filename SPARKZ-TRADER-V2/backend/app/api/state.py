"""Process-wide state for the API: the paper runner, its loop task, background research jobs."""

from __future__ import annotations

import asyncio
import os
import threading
import uuid
from datetime import datetime, timezone

from app.config import Settings, load_settings
from app.database.repository import Repository
from app.market.data_provider import make_provider
from app.paper.runner import PaperRunner


class AppState:
    def __init__(self):
        self.repo: Repository | None = None
        self.runner: PaperRunner | None = None
        self.task: asyncio.Task | None = None
        self.settings: Settings | None = None
        self.jobs: dict[str, dict] = {}
        self.lock = threading.Lock()
        self.approvals = None          # app.approvals.manager.ApprovalManager
        self.forward = None            # app.forward.runner.ForwardTest (demo forward test; FORWARD_TEST=on)
        self.approval_bot = None       # app.approvals.telegram_bot.TelegramApprovals
        self.portfolio = None          # app.risk.portfolio.PortfolioRisk (total risk limit)
        self.guard = None              # app.risk.guard.TradeGuard (BUY/SELL-only mode, margin level)
        self.selector = None           # app.hybrid.selector.HybridSelector (which strategy may trade, recorded)
        self.weekly = None             # app.weekly_report.WeeklyReport
        self.news = None               # app.news.risk.NewsRiskMonitor (NORMAL / CAUTION / RESTRICTED for new trades)
        self.news_centre = None        # app.news.centre.NewsCentre (calendar, actuals, headlines, AI, alerts)
        self.news_intel = None         # app.news.intel.engine.Engine (release interpretation + market reaction)
        self.control = None            # app.control.TradingPause (one pause switch for both robots)
        self.scalper = None            # app.scalper.robot.ScalpManager (demo only)
        self.settings_store = None     # app.settings_store.SettingsStore (changes from the phone)
        self.live_switch = None        # app.live_switch.LiveSwitch (real money on/off, armed on the PC)

    def build(self, preset: str | None = None, overrides: dict | None = None) -> None:
        self.settings = load_settings(preset or os.getenv("SPARKZ_PRESET") or None, overrides=overrides)
        if self.repo is None:
            self.repo = Repository(os.getenv("SPARKZ_V2_DB_URL") or None)
        self.runner = PaperRunner(self.settings, make_provider(self.settings), self.repo)
        self.runner.start()
        self._build_approvals()

    def _build_approvals(self) -> None:
        from app.approvals.manager import ApprovalConfig, ApprovalManager
        from app.approvals.telegram_bot import TelegramApprovals

        cfg = ApprovalConfig.from_env()
        if self.approvals is not None:
            self.approvals.stop()
        if self.approval_bot is not None:
            self.approval_bot.stop()
        r = self.runner
        self.approvals = ApprovalManager(cfg, executor_fn=lambda: r.robot.executor if getattr(r.robot, "live", False)
                                         else None, robot_symbol=self.settings.market.symbol)
        self.approval_bot = TelegramApprovals.from_env(self.approvals)   # proposals + /pause, /status, ... commands
        self.approvals.notify = self.approval_bot
        from app.execution.mt5_executor import ORDERS
        from app.risk.portfolio import PortfolioRisk, total_risk_percent
        live = getattr(r.robot, "live", False)
        self.portfolio = PortfolioRisk(total_risk_percent(), ORDERS, robot_fn=lambda: r.robot if live else None,
                                       approvals_fn=lambda: self.approvals)
        self.approvals.portfolio = self.portfolio
        from app.positions import close_newest
        from app.risk.guard import TradeGuard
        if self.guard is not None:
            self.guard.stop()
        self.guard = TradeGuard.from_env(ORDERS)
        from app.config import DATA_DIR
        from app.risk.account_guard import AccountGuard
        self.guard.account = AccountGuard.from_env(DATA_DIR / "account_guard.json")
        self.guard.close_newest = lambda: close_newest(ORDERS, self.approvals)
        self.guard.log = lambda kind, text: r.robot.log.add(datetime.now(timezone.utc), kind, text, {})
        self.approvals.guard = self.guard
        if live:
            r.robot.executor.account_guard = self.guard.account

            def robot_check(intent, g=self.guard, p=self.portfolio, rb=r.robot):
                extra = None
                try:
                    t = rb.last_tick
                    extra = rb.strategy.inst.margin_usd(intent.lots, t.mid) if t is not None else None
                except Exception:
                    pass
                why = g.check(intent.direction, intent.symbol, extra) or p.check_robot_intent(intent)
                if why:
                    return why
                return self.robot_selector_gate(intent)
            r.robot.executor.portfolio_check = robot_check
        from app.news.centre import NewsCentre
        from app.news.risk import NewsRiskMonitor
        if self.news_centre is None:                      # one centre per server run (it keeps its own schedule)
            self.news_centre = NewsCentre(self.repo.Session, volatility_fn=self.gold_volatility)
        self.news = NewsRiskMonitor(self.news_centre)
        self.approvals.news = self.news
        from app.hybrid.selector import HybridSelector
        self.selector = HybridSelector(self.repo.Session, news=self.news, guard=self.guard)
        self.approvals.selector = self.selector
        r.robot.risk.risk_scale_fn = self.news.risk_scale  # CAUTION: smaller trades (never larger)
        if live:
            r.robot.executor.news_check = self.news.check
        from app.scalper.robot import ScalpConfig, ScalpManager
        if self.scalper is not None:
            self.scalper.stop_loop()
        self.scalper = ScalpManager(ScalpConfig.from_env(), executor_fn=lambda: r.robot.executor if live else None,
                                    notify=self.approval_bot)
        self.scalper.news = self.news
        self.scalper.guard = self.guard
        self.scalper.selector = self.selector
        from app.scalper.trial import ScalpTrial
        self.scalper.trial = ScalpTrial(book=self.scalper.book, notify=self.approval_bot, scalp_cfg=self.scalper.cfg)
        self._build_weekly()
        from app.control import TradingPause
        self.control = TradingPause(lambda: self.runner.robot if self.runner else None, lambda: self.approvals,
                                    lock_fn=lambda: self.runner.lock, scalper_fn=lambda: self.scalper)
        self.control.apply_saved()
        if self.news_intel is None:                       # one engine per server run (its own 5 s loop)
            from app.news.intel.engine import Engine
            self.news_intel = Engine(self.news_centre, guard_fn=self._intel_guard, stopped_fn=self._intel_stopped)
            from app.news.perf.records import RecordStore
            self.news_intel.records = RecordStore()
        else:
            self.news_intel.centre = self.news_centre
        from app.settings_store import SettingsStore
        self.settings_store = SettingsStore(self)
        self.settings_store.apply_saved()
        from app.live_switch import LiveSwitch
        self.live_switch = LiveSwitch(self)
        if self.approval_bot is not None:
            self.approval_bot.control = self.control
            self.approval_bot.status_fn = self.status_text
            self.approval_bot.link_fn = phone_link
            self.approval_bot.scalper = self.scalper
            self.approval_bot.live_off = lambda: self.live_switch.turn_off("Telegram /live_off")
            self.guard.notify = self.approval_bot.message
            self.news_centre.notify = self.approval_bot.message

    def _intel_guard(self) -> str | None:
        g = self.guard
        return g.account.problem() if g is not None and getattr(g, "account", None) is not None else None

    def _intel_stopped(self) -> str | None:
        c = self.control
        if c is not None and c.paused:
            return f"{(c.state.get('kind') or 'pause').upper()} by {c.state.get('by') or 'the owner'}"
        r = self.runner
        if r is not None and getattr(r.robot, "emergency", None):
            return f"emergency stop: {r.robot.emergency}"
        return None

    def robot_selector_gate(self, intent) -> str | None:
        """The gold robot's opening order, through the hybrid selector (its own timeframe's closed candles)."""
        if self.selector is None or self.runner is None:
            return None
        r = self.runner
        from app.execution.mt5_executor import ORDERS
        from app.hybrid.selector import account_mode
        try:
            df = r.provider.get_candles(r.s.market.timeframe, 600)
            df = df.iloc[:-1] if df is not None and len(df) else df          # closed candles only
        except Exception:
            df = None
        t = r.robot.last_tick
        ex = (intent.meta or {}).get("exits") or {}
        entry = (t.ask if intent.direction == "BUY" else t.bid) if t is not None else None
        return self.selector.gate(intent.symbol, r.s.market.timeframe, df, spread=t.spread if t is not None else 0.0,
                                  account=account_mode(ORDERS), side=intent.direction,
                                  plan={"entry": entry, "stop": ex.get("stop")} if ex.get("stop") and entry else None,
                                  source="gold robot")

    def gold_volatility(self) -> dict:
        """Gold's current 1h volatility (ATR14) against its recent normal (median of the last 100 hours), from the
        real feed: the bridge's watched gold market, else the robot's own feed if it trades gold."""
        import numpy as np
        from app.market.indicators import atr as atr_fn
        from app.market.watch import WATCH
        df, feed = None, None
        for sym in ("XAUUSD",):
            if WATCH.has(sym):
                df, feed = WATCH.frame(sym, "1h", closed_only=True), "MT5 (bridge)"
        r = self.runner
        if (df is None or len(df) < 120) and r is not None and r.s.market.symbol.upper().startswith("XAU"):
            try:
                with r.lock:
                    df = r.provider.get_candles("1h", 300)
                feed = r.info.kind
            except Exception:
                df = None
        if df is None or len(df) < 120:
            return {"available": False, "why": "no gold 1h candles yet (start the MT5 bridge)"}
        a = atr_fn(df.reset_index(drop=True), 14).to_numpy(float)
        now, normal = float(a[-1]), float(np.nanmedian(a[-101:-1]))
        ratio = now / normal if normal > 0 else float("nan")
        level = ("LOW" if ratio < 0.8 else "NORMAL" if ratio < 1.3 else "ELEVATED" if ratio < 1.8 else "HIGH")
        return {"available": True, "level": level, "ratio": round(ratio, 2), "atr": round(now, 2),
                "normal_atr": round(normal, 2), "feed": feed, "simulated": feed in ("MOCK", "SIMULATION"),
                "as_of": str(df["timestamp"].iloc[-1])}

    def status_text(self) -> str:
        """The /status answer on Telegram."""
        r = self.runner
        lines = ["📊 SPARKZ status"]
        if self.control is not None and self.control.paused:
            lines.append(f"⏸ PAUSED since {str(self.control.state.get('since'))[:16]} UTC by {self.control.state.get('by')}"
                         " (/resume)")
        else:
            lines.append("▶️ Trading allowed")
        if r is not None:
            rb = r.robot
            lines.append(f"Gold robot ({r.s.market.symbol} {r.s.market.timeframe}): {rb.status}")
            b = rb.strategy.basket
            if b is not None:
                lines.append(f"  open: {b.direction} {b.total_lots:g} lot at {b.avg_entry:.2f}, P&L {b.last_pnl:+.2f}")
            acc = rb.executor.book.account_report() if getattr(rb, "live", False) else None
            if acc:
                lines.append(f"MT5 {'demo' if acc.get('demo') else 'REAL'}: balance {acc.get('balance', 0):,.2f}, "
                             f"equity {acc.get('equity', 0):,.2f} {acc.get('currency', '')}")
        if self.approvals is not None:
            snap = self.approvals.snapshot()
            act = snap.get("active") or []
            on = [f"{m['symbol']} {m['mode']}" for m in snap.get("market_modes") or [] if m.get("mode") != "off"]
            lines.append(f"Multi-market robot: {', '.join(on) or 'no market on'}; {len(snap.get('pending') or [])} "
                         f"waiting for approval, {len(act)} open")
            for p in act[:6]:
                lines.append(f"  #{p['id']} {p['side']} {p['symbol']}: {p.get('profit') if p.get('profit') is not None else '-'}")
        if self.scalper is not None and self.scalper.cfg.enabled:
            sc = self.scalper.snapshot()
            c = sc.get("cycle")
            lines.append(f"Scalper (demo): {'ON' if sc['running'] else 'off'}; {sc['status']}; next lot {sc['next_lot']:g}; "
                         f"{sc['summary']['cycles']} cycles, net {sc['summary']['net_profit']:+.2f}")
            if c:
                lines.append(f"  cycle #{c['id']} {c['side']}: {len(c.get('legs') or [])} trades, floating {c.get('floating')}")
            tr = sc.get("trial")
            if tr and tr.get("state") != "NOT_STARTED":
                lines.append(f"  demo trial {tr['state']}: {tr['verdict']['text']}")
        if self.live_switch is not None:
            ls = self.live_switch.status()
            lines.append("🔴 REAL MONEY ON (/live_off to stop)" if ls["live"] else
                         f"Real money: off{' (armed on the PC)' if ls['armed'] else ''}")
        if self.guard is not None and self.guard.account is not None:
            a = self.guard.account.snapshot()
            if a["equity"]:
                lines.append(f"Account guard: today {a['daily_loss_pct']:.1f}% (limit {a['daily_loss_limit_pct']:g}%), "
                             f"drawdown {a['drawdown_pct']:.1f}% (limit {a['max_drawdown_pct']:g}%)"
                             + (" - NEW TRADES BLOCKED" if a["problem"] else ""))
        if self.portfolio is not None:
            t = self.portfolio.snapshot()
            if t.get("cap"):
                lines.append(f"Total risk: {t['open_risk']:,.2f} of {t['cap']:,.2f} allowed")
        return "\n".join(lines)

    def _build_weekly(self) -> None:
        from app.utils.alerts import telegram_sender
        from app.weekly_report import WeeklyReport

        if self.weekly is not None:
            self.weekly.stop()
        token, chat = os.getenv("TELEGRAM_BOT_TOKEN", "").strip(), os.getenv("TELEGRAM_CHAT_ID", "").strip()

        def send(text: str) -> None:
            if not token or not chat:
                raise RuntimeError("Telegram is not set up (TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID)")
            telegram_sender(token, chat)(text)

        def collect():
            from app.api.trades import trades
            r = self.runner
            try:
                t = trades(mode=r.s.execution.mode)
            except Exception:
                t = None
            a = self.approvals.snapshot() if self.approvals is not None else None
            risk = self.portfolio.snapshot() if self.portfolio is not None else None
            return t, a, risk, r.s.market.timeframe
        self.weekly = WeeklyReport(collect, send)

    async def start_loop(self) -> None:
        if self.runner and (self.task is None or self.task.done()):
            self.task = asyncio.create_task(self.runner.run())
        if self.forward is None:
            from app.execution.mt5_executor import ORDERS
            from app.forward.runner import ForwardTest
            self.forward = ForwardTest(book=ORDERS)
            if self.approval_bot is not None:
                self.forward.notify = self.approval_bot.message
        if os.getenv("SPARKZ_NO_APPROVAL_LOOP") != "1":
            self.forward.start()                  # does nothing unless FORWARD_TEST=on
            from app.desk.scanner import DESK
            if self.approval_bot is not None:
                DESK.notify = self.approval_bot.message
            DESK.start()                          # analysis desk (read-only); DESK=off turns it off
        if self.approvals is not None and os.getenv("SPARKZ_NO_APPROVAL_LOOP") != "1":
            self.approvals.start()
            if self.approval_bot is not None:
                self.approval_bot.start()
        if self.weekly is not None and os.getenv("SPARKZ_NO_APPROVAL_LOOP") != "1":
            self.weekly.start()
        if self.scalper is not None and os.getenv("SPARKZ_NO_APPROVAL_LOOP") != "1":
            self.scalper.start_loop()
        if self.news_centre is not None and os.getenv("SPARKZ_NO_APPROVAL_LOOP") != "1" \
                and os.getenv("NEWS_CENTRE", "on").strip().lower() not in ("off", "0", "false"):
            self.news_centre.start()
        if self.news_intel is not None and os.getenv("SPARKZ_NO_APPROVAL_LOOP") != "1" \
                and os.getenv("NEWS_INTEL", "on").strip().lower() not in ("off", "0", "false"):
            self.news_intel.start()
        if self.guard is not None and os.getenv("SPARKZ_NO_APPROVAL_LOOP") != "1":
            from app.execution.mt5_executor import ORDERS
            from app.positions import collect_results
            self.guard.start(extra=lambda: (ORDERS.expire("manual"), collect_results(ORDERS)))

    async def stop_loop(self) -> None:
        if self.news_centre is not None:
            self.news_centre.stop()
        if self.news_intel is not None:
            self.news_intel.stop()
        if self.guard is not None:
            self.guard.stop()
        if self.forward is not None:
            self.forward.stop()
        from app.desk.scanner import DESK
        DESK.stop()
        if self.approvals is not None:
            self.approvals.stop()
        if self.approval_bot is not None:
            self.approval_bot.stop()
        if self.weekly is not None:
            self.weekly.stop()
        if self.scalper is not None:
            self.scalper.stop_loop()
        if self.runner:
            self.runner.stop_loop()
        if self.task:
            try:
                await asyncio.wait_for(self.task, timeout=30)
            except Exception:
                self.task.cancel()
        self.task = None

    # ------------------------------------------------------------------ research jobs
    def submit(self, kind: str, fn, *args) -> str:
        jid = uuid.uuid4().hex[:12]
        job = {"id": jid, "kind": kind, "status": "running", "started_at": datetime.now(timezone.utc).isoformat(),
               "result": None, "error": None}
        self.jobs[jid] = job

        def work():
            try:
                if getattr(fn, "with_progress", False):
                    job["result"] = fn(*args, progress=lambda m: job.__setitem__("progress", str(m)[:200]))
                else:
                    job["result"] = fn(*args)
                job["status"] = "done"
            except Exception as e:  # reported to the UI, never swallowed
                job["status"], job["error"] = "error", f"{type(e).__name__}: {e}"
            job["finished_at"] = datetime.now(timezone.utc).isoformat()
        threading.Thread(target=work, daemon=True).start()
        if len(self.jobs) > 50:
            for k in list(self.jobs)[:-50]:
                self.jobs.pop(k, None)
        return jid


def phone_link() -> str | None:
    """The phone dashboard address saved by phone/phone_access.py (None when it is not running)."""
    from app.config import DATA_DIR
    f = DATA_DIR / "phone_link.txt"
    try:
        link = f.read_text().strip() if f.exists() else ""
    except OSError:
        link = ""
    return link or None


STATE = AppState()


def runner() -> PaperRunner:
    if STATE.runner is None:
        from fastapi import HTTPException
        raise HTTPException(503, "paper runner not started")
    return STATE.runner


def locked(fn):
    """Run an endpoint under the paper runner's lock and make the result JSON-safe."""
    import functools

    from app.backtest.metrics import clean

    @functools.wraps(fn)
    def wrapper(*a, **kw):
        rn = STATE.runner
        if rn is None:
            return clean(fn(*a, **kw))
        with rn.lock:
            return clean(fn(*a, **kw))
    return wrapper
