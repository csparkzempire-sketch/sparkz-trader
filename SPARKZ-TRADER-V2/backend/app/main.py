"""
SPARKZ TRADER V2 API.

  uvicorn app.main:app --port 8000          (from backend/)

Starts the paper runner with the configured provider (MARKET_DATA_PROVIDER,
default MOCK) and serves the dashboard API plus a live WebSocket. Orders are
simulated, unless EXECUTION_MODE=MT5_DEMO or MT5_LIVE sends them to the user's MT5 account through the bridge (app/execution/mt5_executor.py).
"""

from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from fastapi.staticfiles import StaticFiles

from app.api import auth as auth_api
from app.api import settings as settings_api
from app.api import live as live_api
from app.api import (account, approvals, assistant, backtest, baskets, bot, bridge, candles, chart, chart_patterns, quant, sumi, forward, desk, control, costs, execution, hybrid, news_intel, news_perf, market, mobile, news, positions, scalper,
                     strategy, system, trades, weekly)
from app.api.state import STATE
from app.auth import client_ip, get_auth
from app.config import load_env_file
from app.utils.logging import setup as log_setup

load_env_file()
log_setup(os.getenv("LOG_LEVEL", "INFO"))


@asynccontextmanager
async def lifespan(app: FastAPI):
    if os.getenv("SPARKZ_NO_PAPER") != "1":
        STATE.build()
        await STATE.start_loop()

        def tell(text: str) -> None:                  # login alerts to Telegram
            if STATE.approval_bot is not None:
                STATE.approval_bot.message(text)
        get_auth().notify = tell
    yield
    await STATE.stop_loop()


app = FastAPI(title="SPARKZ TRADER V2", description="Market data + adaptive grid & basket SIMULATOR. "
              "No live trading.", lifespan=lifespan)
def dashboard_key_ok(key: str | None, ip: str = "local") -> bool:
    """A login token or (older pages) the password itself; always true when no dashboard password is set (on your
    own PC). The bridge endpoints use their own SPARKZ_BRIDGE_TOKEN. See app/auth.py."""
    return get_auth().request_ok(None, key, ip)            # a token, or (older pages) the password


OPEN_PATHS = ("/api/auth/login", "/api/auth/status")
# machine endpoints that check SPARKZ_BRIDGE_TOKEN themselves instead of the dashboard login
BRIDGE_TOKEN_ROUTES = {("POST", "/api/costs/swaps/report")}


async def _dashboard_guard(request, call_next):
    p = request.url.path
    if request.method == "OPTIONS" or not p.startswith("/api/") or p.startswith("/api/bridge/") \
            or (request.method, p.rstrip("/")) in BRIDGE_TOKEN_ROUTES:
        return await call_next(request)
    a, ip = get_auth(), client_ip(request.headers, request.client)
    if a.enabled and not a.rate_ok(ip):
        return JSONResponse({"detail": "too many requests: slow down"}, status_code=429)
    if p in OPEN_PATHS:
        return await call_next(request)
    bearer = request.headers.get("authorization", "")
    bearer = bearer[7:].strip() if bearer.lower().startswith("bearer ") else None
    if not a.request_ok(bearer, request.headers.get("x-dashboard-key"), ip):
        why = a.blocked(ip)
        return JSONResponse({"detail": why or "login required"}, status_code=429 if why else 401)
    return await call_next(request)


app.add_middleware(BaseHTTPMiddleware, dispatch=_dashboard_guard)       # inside CORS: a 401 still gets CORS headers
app.add_middleware(CORSMiddleware, allow_origins=os.getenv("CORS_ORIGINS", "http://localhost:5173").split(","),
                   allow_methods=["*"], allow_headers=["*"])
for r in (market.router, bot.router, mobile.router, scalper.router, strategy.router, baskets.router, account.router, backtest.router, system.router,
          bridge.router, assistant.router, execution.router, chart.router, trades.router, approvals.router, weekly.router,
          control.router, auth_api.router, settings_api.router, live_api.router, positions.router, news_intel.router, news_perf.router, news.router, hybrid.router, costs.router, candles.router, chart_patterns.router, quant.router, sumi.router, forward.router, desk.router):
    app.include_router(r)


@app.get("/api/dashboard")
def dashboard(events: int = 150):
    from app.api.state import runner
    return runner().dashboard(events)


@app.websocket("/ws/live")
async def live(ws: WebSocket):
    """Pushes the full dashboard state whenever something changed (checked every second)."""
    if not dashboard_key_ok(ws.query_params.get("token") or ws.query_params.get("key"), client_ip(ws.headers, ws.client)):
        await ws.close(code=4401)
        return
    await ws.accept()
    last = None
    try:
        while True:
            r = STATE.runner
            if r is not None:
                lt = r.last_tick
                key = (id(r), r.robot.log.seq, lt.time if lt else None, lt.bid if lt else None, r.robot.status)
                if key != last:
                    last = key
                    await ws.send_json(r.dashboard(150))
            await asyncio.sleep(1.0)
    except (WebSocketDisconnect, RuntimeError):
        return


@app.websocket("/ws/mobile")
async def mobile_live(ws: WebSocket):
    """The phone app's live feed: the /api/mobile/summary payload, pushed within a second of any change."""
    if not dashboard_key_ok(ws.query_params.get("token"), client_ip(ws.headers, ws.client)):
        await ws.close(code=4401)
        return
    await ws.accept()
    import json as _json

    from app.api.mobile import summary
    last = None
    try:
        while True:
            try:
                s = await asyncio.to_thread(summary)
            except Exception:
                s = None
            if s is not None:
                key = _json.dumps({k: v for k, v in s.items() if k != "time"}, sort_keys=True, default=str)
                if key != last:
                    last = key
                    await ws.send_json(s)
            await asyncio.sleep(1.0)
    except (WebSocketDisconnect, RuntimeError):
        return


DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    NO_CACHE = {"Cache-Control": "no-cache, no-store, must-revalidate"}

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path == "app" or path.startswith("app/"):              # the phone app (installable, frontend/mobile.html)
            return FileResponse(DIST / "mobile.html", headers=NO_CACHE)
        f = (DIST / path).resolve()
        if path and f.is_file() and DIST.resolve() in f.parents and f.name not in ("index.html", "mobile.html"):
            if f.name in ("sw.js", "app-manifest.json"):
                return FileResponse(f, headers=NO_CACHE, media_type="application/javascript" if f.suffix == ".js"
                                    else "application/manifest+json")
            return FileResponse(f)
        # the page itself is never kept by the browser, so a new version of the dashboard shows at once
        return FileResponse(DIST / "index.html", headers={"Cache-Control": "no-cache, no-store, must-revalidate"})
