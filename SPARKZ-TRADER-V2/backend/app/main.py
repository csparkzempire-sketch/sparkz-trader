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

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from starlette.middleware.gzip import GZipMiddleware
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
from app import web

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


app = FastAPI(title="SPARKZ TRADER V2", version="1.0.0", description="Market data + adaptive grid & basket SIMULATOR. "
              "No live trading.", lifespan=lifespan)
def dashboard_key_ok(key: str | None, ip: str = "local") -> bool:
    """A login token or (older pages) the password itself; always true when no dashboard password is set (on your
    own PC). The bridge endpoints use their own SPARKZ_BRIDGE_TOKEN. See app/auth.py."""
    return get_auth().request_ok(None, key, ip)            # a token, or (older pages) the password


OPEN_PATHS = ("/api/auth/login", "/api/auth/status", "/api/ping")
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


async def _web(request, call_next):
    """https redirect behind a public proxy, security headers, long caching of the hashed dashboard files (app/web.py)."""
    to_https = web.https_redirect(request)
    if to_https is not None:
        return to_https
    return web.add_headers(request, await call_next(request))


app.add_middleware(BaseHTTPMiddleware, dispatch=_dashboard_guard)       # inside CORS: a 401 still gets CORS headers
app.add_middleware(CORSMiddleware, allow_origins=os.getenv("CORS_ORIGINS", "http://localhost:5173").split(","),
                   allow_methods=["*"], allow_headers=["*"])
app.add_middleware(BaseHTTPMiddleware, dispatch=_web)
app.add_middleware(GZipMiddleware, minimum_size=1000)                  # outermost: compresses pages, scripts and JSON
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


@app.get("/api/ping", include_in_schema=False)
def ping():
    """Is SPARKZ online? Answered without a login and to any website (the Vercel front door asks before it sends
    you here). It says nothing but yes and the release number."""
    from app.api.system import RELEASE
    return JSONResponse({"ok": True, "app": "SPARKZ", "version": RELEASE},
                        headers={"Access-Control-Allow-Origin": "*", "Cache-Control": "no-store"})


@app.get("/robots.txt", include_in_schema=False)
def robots(request: Request):
    return PlainTextResponse(web.robots_txt(request))


@app.get("/sitemap.xml", include_in_schema=False)
def sitemap(request: Request):
    return Response(web.sitemap_xml(request), media_type="application/xml")


@app.get("/_vercel/insights/{rest:path}", include_in_schema=False)
def no_vercel_analytics(rest: str):
    """Vercel Web Analytics exists only on Vercel; here the consent banner's request gets an empty script."""
    return Response("", media_type="application/javascript")


if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    NO_CACHE = {"Cache-Control": "no-cache, no-store, must-revalidate"}
    PAGES = {"privacy": "privacy.html", "terms": "terms.html"}      # public pages at clean addresses (/privacy)
    # dashboard pages live at /#name; an old bookmark such as /approvals is sent there instead of to the 404 page
    DASHBOARD_PAGES = {"live", "desk", "sumi", "forward", "chart", "candles", "patterns", "quant", "news", "approvals",
                       "scalper", "trades", "assistant", "events", "assistant-backtest", "run", "stress", "walk-forward",
                       "lab", "system"}

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path == "app" or path.startswith("app/"):              # the phone app (installable, frontend/mobile.html)
            return FileResponse(DIST / "mobile.html", headers=NO_CACHE)
        if path in ("", "index.html"):
            # the page itself is never kept by the browser, so a new version of the dashboard shows at once
            return FileResponse(DIST / "index.html", headers=NO_CACHE)
        clean = path.rstrip("/")
        if clean in DASHBOARD_PAGES:
            return RedirectResponse(f"/#{clean}", status_code=307)
        if clean in PAGES and (DIST / PAGES[clean]).is_file():
            return FileResponse(DIST / PAGES[clean], headers={"Cache-Control": "no-cache"})
        f = (DIST / path).resolve()
        if path and f.is_file() and DIST.resolve() in f.parents and f.name not in ("index.html", "mobile.html"):
            if f.name in ("sw.js", "app-manifest.json"):
                return FileResponse(f, headers=NO_CACHE, media_type="application/javascript" if f.suffix == ".js"
                                    else "application/manifest+json")
            return FileResponse(f)
        if path.startswith("api/"):
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        # anything else is a real 404 (a custom page, with the 404 status so search engines drop the address)
        if (DIST / "404.html").is_file():
            return FileResponse(DIST / "404.html", status_code=404, headers={"Cache-Control": "no-cache"})
        return PlainTextResponse("Not Found", status_code=404)
