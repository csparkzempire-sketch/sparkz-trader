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
        self.approval_bot = None       # app.approvals.telegram_bot.TelegramApprovals
        self.portfolio = None          # app.risk.portfolio.PortfolioRisk (total risk limit)
        self.weekly = None             # app.weekly_report.WeeklyReport
        self.news = None               # app.market.news.NewsFilter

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
        self.approval_bot = TelegramApprovals.from_env(self.approvals) if cfg.enabled else None
        self.approvals.notify = self.approval_bot
        from app.execution.mt5_executor import ORDERS
        from app.risk.portfolio import PortfolioRisk, total_risk_percent
        live = getattr(r.robot, "live", False)
        self.portfolio = PortfolioRisk(total_risk_percent(), ORDERS, robot_fn=lambda: r.robot if live else None,
                                       approvals_fn=lambda: self.approvals)
        self.approvals.portfolio = self.portfolio
        if live:
            r.robot.executor.portfolio_check = self.portfolio.check_robot_intent
        from app.market.news import NewsFilter
        self.news = NewsFilter()
        self.approvals.news = self.news
        if live:
            r.robot.executor.news_check = self.news.check
        self._build_weekly()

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
        if self.approvals is not None and os.getenv("SPARKZ_NO_APPROVAL_LOOP") != "1":
            self.approvals.start()
            if self.approval_bot is not None:
                self.approval_bot.start()
        if self.weekly is not None and os.getenv("SPARKZ_NO_APPROVAL_LOOP") != "1":
            self.weekly.start()

    async def stop_loop(self) -> None:
        if self.approvals is not None:
            self.approvals.stop()
        if self.approval_bot is not None:
            self.approval_bot.stop()
        if self.weekly is not None:
            self.weekly.stop()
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
