"""
DEMO FORWARD TEST - every SPARKZ strategy traded side by side on the MT5 DEMO account, so each one earns (or loses)
its place with real prices, real fills and real costs. Off unless the owner turns it on (FORWARD_TEST=on).

What it does every FORWARD_EVERY seconds (60), for each market in FORWARD_SYMBOLS (default: the gold robot's symbol):
  1 builds the unified market snapshot and runs the engines (app.sumi): validated daily strategy (TREND_FOLLOWING),
    candlestick, chart pattern, quant
  2 for each strategy in FORWARD_STRATEGIES with an actionable BUY / SELL and no open forward trade of its own on that
    market, and a setup it has not traded before:
      PAPER  always: a virtual fill at the current ask (BUY) / bid (SELL), stop and target from the strategy's plan,
             closed when the bid / ask reaches the stop (at that price: a gap fills worse) or the target (checked
             every loop) - the reference result
      DEMO   when the MT5 account is a DEMO account and the trading bridge runs (--trade): the same plan is sent as an
             OPEN_PLAN order risking FORWARD_RISK_USD (default 5) at the stop; MT5 sizes it from its own contract
             data and holds the stop loss and take profit. A REAL account is always refused.
             Risk per trade: FORWARD_RISK_USD if set, else FORWARD_RISK_PERCENT (1) % of the demo equity at that
             moment (daily gold stops are about 100 dollars away: even 0.01 lot needs that much risk). Never raised
             after a loss.
  3 records fills, rejections and closes per strategy (data/forward/ledger.json, restart-safe)
Safety: the same risk rule for every trade (never raised after a loss: no martingale, no doubling), one open trade per strategy and
market, at most FORWARD_MAX_OPEN (6) open in total, and every check of the common risk authorisation must pass
(emergency stop, account guard, news window, spread, slippage, sizing, margin, exposure, direction) - except strategy
eligibility, which this demo-only test exists to measure. Nothing here can trade a real account.
"""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from app.config import DATA_DIR

FORWARD_BASE = 2_100_000_000          # order ids (approvals 2e9+, scalper 3e9+, manual closes 4e9+)
PROPOSAL_BASE = 900_000               # MT5 comment SPARKZ-A9xxxxx (approvals use small ids)
STRATEGIES = ("TREND_FOLLOWING", "CANDLESTICK", "CHART_PATTERN", "QUANT")
ENGINE_OF = {"TREND_FOLLOWING": "validated_strategy", "CANDLESTICK": "candlestick", "CHART_PATTERN": "chart_pattern",
             "QUANT": "quant"}


def settings(env=os.environ) -> dict:
    def num(k, d):
        try:
            return float(env.get(k, d))
        except (TypeError, ValueError):
            return d
    strat = [s.strip().upper() for s in (env.get("FORWARD_STRATEGIES") or ",".join(STRATEGIES)).split(",") if s.strip()]
    return {"enabled": (env.get("FORWARD_TEST") or "off").strip().lower() == "on",
            "symbols": [s.strip().upper() for s in (env.get("FORWARD_SYMBOLS") or "").split(",") if s.strip()],
            "strategies": [s for s in strat if s in STRATEGIES],
            "risk_usd": max(0.5, min(1000.0, num("FORWARD_RISK_USD", 0))) if env.get("FORWARD_RISK_USD") else None,
            "risk_percent": max(0.1, min(2.0, num("FORWARD_RISK_PERCENT", 1.0))),
            "max_open": int(max(1, min(20, num("FORWARD_MAX_OPEN", 6)))), "every": max(30.0, num("FORWARD_EVERY", 60))}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class ForwardTest:
    def __init__(self, path: Path | None = None, book=None, clock=time.time, env=os.environ):
        self.path = path or DATA_DIR / "forward" / "ledger.json"
        self.book = book
        self.clock = clock
        self.cfg = settings(env)
        self.lock = threading.Lock()
        self._stop = False
        self.thread = None
        self.last_error = None
        self.last_run = None
        self.notify = None
        try:
            d = json.loads(self.path.read_text())
        except (OSError, ValueError):
            d = {}
        self.trades: list[dict] = d.get("trades", [])
        self.seq: int = d.get("seq", 0)
        self.seen: set = set(d.get("seen", []))

    # ------------------------------------------------------------------ storage
    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"trades": self.trades[-5000:], "seq": self.seq, "seen": sorted(self.seen)[-5000:]},
                                      default=str))
            tmp.replace(self.path)
        except OSError:
            pass

    # ------------------------------------------------------------------ decisions
    def consider(self, symbol: str, engines: list, quote: dict | None, account: dict | None, authorise_fn) -> list[dict]:
        """Open paper (and demo) trades for new actionable signals. engines: EngineResult dicts."""
        opened = []
        if not quote or quote.get("bid") is None or quote.get("ask") is None:
            return opened
        by = {e["engine"]: e for e in engines}
        for strat in self.cfg["strategies"]:
            e = by.get(ENGINE_OF[strat])
            sig = (e or {}).get("signal")
            if not sig or sig.get("side") not in ("BUY", "SELL"):
                continue
            pl = sig.get("plan") or {}
            stop = pl.get("stop_loss")
            tps = pl.get("take_profit") or []
            tgt = tps[0] if tps else None
            if stop is None or tgt is None:
                continue
            key = f"{strat}|{symbol}|{sig['side']}|{round(float(stop), 2)}|{round(float(tgt), 2)}"
            with self.lock:
                if key in self.seen:
                    continue
                if any(t["strategy"] == strat and t["symbol"] == symbol and t["status"] in ("OPEN", "PENDING")
                       for t in self.trades):
                    continue
                if sum(t["status"] in ("OPEN", "PENDING") for t in self.trades) >= self.cfg["max_open"]:
                    continue
            d = 1 if sig["side"] == "BUY" else -1
            fill = float(quote["ask"] if d == 1 else quote["bid"])
            if (fill - stop) * d <= 0 or (tgt - fill) * d <= 0:
                with self.lock:
                    self.seen.add(key)
                continue
            auth = authorise_fn({"strategy": strat, "eligibility_status": "DEMO_FORWARD_TEST", "side": sig["side"],
                                 "entry": fill, "stop": stop, "symbol": symbol, "atr": None})
            blocking = [c for c in auth["checks"] if c["result"] == "FAIL" and c["check"] not in ("eligibility", "account")]
            with self.lock:
                self.seen.add(key)
                self.seq += 1
                t = {"id": self.seq, "strategy": strat, "symbol": symbol, "side": sig["side"], "opened_at": _now(),
                     "entry": fill, "stop": float(stop), "target": float(tgt), "risk_price": abs(fill - stop),
                     "spread_at_entry": float(quote["ask"]) - float(quote["bid"]), "status": "OPEN",
                     "paper": {"status": "OPEN"}, "demo": None, "plan_source": sig.get("strategy")}
                if blocking:
                    t["status"] = "BLOCKED"
                    t["paper"] = {"status": "NOT_OPENED"}
                    t["blocked_by"] = f"{blocking[0]['check']}: {blocking[0]['detail']}"
                else:
                    t["demo"] = self._send(t, account)
                self.trades.append(t)
                self._save()
            opened.append(t)
            self._tell(f"🧪 forward test {strat} {sig['side']} {symbol} at {fill} (stop {stop}, target {tgt})"
                       + (f" - blocked: {t['blocked_by']}" if blocking else ""))
        return opened

    def _send(self, t: dict, account: dict | None) -> dict:
        if self.book is None or not account:
            return {"status": "NOT_SENT", "why": "no MT5 account reported (paper only)"}
        if account.get("demo") is not True:
            return {"status": "NOT_SENT", "why": "not a DEMO account: the forward test never trades real money (paper only)"}
        if "approvals" not in (account.get("features") or []):
            return {"status": "NOT_SENT", "why": "the trading bridge (--trade) is not running (paper only)"}
        risk = self.cfg["risk_usd"]
        if risk is None:
            eq = account.get("equity")
            if not eq or eq <= 0:
                return {"status": "NOT_SENT", "why": "no demo equity reported to size the risk (paper only)"}
            risk = round(eq * self.cfg["risk_percent"] / 100, 2)
        oid = FORWARD_BASE + t["id"]
        pid = PROPOSAL_BASE + t["id"]
        self.book.add({"id": oid, "owner": "forward", "kind": "OPEN_PLAN", "symbol": t["symbol"], "side": t["side"],
                       "stop": t["stop"], "target": t["target"], "risk": risk, "proposal": pid, "created_at": _now()})
        return {"status": "PENDING", "order": oid, "comment": f"SPARKZ-A{pid}", "risk_usd": risk}

    # ------------------------------------------------------------------ following trades
    def follow(self, quotes: dict, account: dict | None) -> list[dict]:
        """Close paper trades on the quotes; update demo trades from the bridge's results and positions."""
        changed = []
        res = self.book.take_results("forward") if self.book is not None else []
        live = (account or {}).get("approved_positions") or []
        with self.lock:
            for r in res:
                t = next((x for x in self.trades if x.get("demo") and x["demo"].get("order") == r["id"]), None)
                if t is None:
                    continue
                if r.get("status") == "FILLED":
                    t["demo"].update(status="OPEN", fill=r.get("price"), volume=r.get("volume"),
                                     ticket=(r.get("tickets") or [None])[0], risk_at_stop=r.get("risk_at_stop"))
                else:
                    t["demo"].update(status="REJECTED", why=r.get("message"))
                changed.append(t)
            for t in self.trades:
                q = quotes.get(t["symbol"])
                if t["paper"].get("status") == "OPEN" and q:
                    d = 1 if t["side"] == "BUY" else -1
                    px = float(q["bid"] if d == 1 else q["ask"])          # the price the position would close at
                    hit = "STOP" if (px - t["stop"]) * d <= 0 else "TARGET" if (px - t["target"]) * d >= 0 else None
                    if hit:
                        ex = px if hit == "STOP" else t["target"]      # a gap through the stop fills worse

                        r_mult = d * (ex - t["entry"]) / t["risk_price"]
                        t["paper"] = {"status": "CLOSED", "exit": ex, "reason": hit, "r": round(r_mult, 3), "closed_at": _now()}
                        changed.append(t)
                    else:
                        t["paper"]["open_r"] = round(d * (px - t["entry"]) / t["risk_price"], 3)
                dm = t.get("demo") or {}
                if dm.get("status") == "OPEN" and account is not None:
                    pos = next((x for x in live if x.get("ticket") == dm.get("ticket")
                                or str(x.get("comment", "")).startswith(dm.get("comment", "~"))), None)
                    if pos is not None:
                        dm.update(profit=pos.get("profit"), missing=0, seen=True)
                    else:
                        dm["missing"] = dm.get("missing", 0) + 1
                        if dm["missing"] >= 2:
                            p = dm.get("profit")
                            risk = dm.get("risk_at_stop") or dm.get("risk_usd")
                            dm.update(status="CLOSED", closed_at=_now(),
                                      r=round(p / risk, 3) if p is not None and risk else None)
                            changed.append(t)
                done_paper = t["paper"].get("status") in ("CLOSED", "NOT_OPENED")
                done_demo = (t.get("demo") or {}).get("status") in (None, "CLOSED", "REJECTED", "NOT_SENT")
                if t["status"] == "OPEN" and done_paper and done_demo:
                    t["status"] = "CLOSED"
            if changed:
                self._save()
        for t in changed:
            p = t["paper"]
            if p.get("status") == "CLOSED" and not t.get("told_paper"):
                t["told_paper"] = True
                self._tell(f"🧪 forward test {t['strategy']} {t['side']} {t['symbol']}: {p['reason']} {p['r']:+.2f} R")
        return changed

    # ------------------------------------------------------------------ results
    def scoreboard(self, baselines: dict | None = None) -> dict:
        from app.news.perf.assess import mean_ci
        with self.lock:
            trades = list(self.trades)
        rows = []
        for s in self.cfg["strategies"] or STRATEGIES:
            ts = [t for t in trades if t["strategy"] == s]
            pr = [t["paper"]["r"] for t in ts if t["paper"].get("status") == "CLOSED"]
            dr = [t["demo"]["r"] for t in ts if (t.get("demo") or {}).get("status") == "CLOSED" and t["demo"].get("r") is not None]
            dp = [t["demo"].get("profit") or 0.0 for t in ts if (t.get("demo") or {}).get("status") == "CLOSED"]
            n = len(pr)
            rows.append({"strategy": s, "signals": len(ts), "open": sum(t["status"] == "OPEN" for t in ts),
                         "blocked": sum(t["status"] == "BLOCKED" for t in ts),
                         "demo_rejected": sum((t.get("demo") or {}).get("status") == "REJECTED" for t in ts),
                         "paper": {"closed": n, "wins": sum(r > 0 for r in pr), "win_rate": round(sum(r > 0 for r in pr) / n, 3) if n else None,
                                   "total_r": round(sum(pr), 2), "expectancy_r": mean_ci(pr)},
                         "demo": {"closed": len(dr), "total_r": round(sum(dr), 2), "profit": round(sum(dp), 2),
                                  "expectancy_r": mean_ci(dr)},
                         "historical": (baselines or {}).get(s),
                         "verdict": ("not enough trades yet (needs 30 closed)" if n < 30 else
                                     "positive so far" if mean_ci(pr)["ci95"][0] > 0 else
                                     "negative so far" if mean_ci(pr)["ci95"][1] < 0 else "no clear edge yet")})
        rows.sort(key=lambda r: (r["paper"]["expectancy_r"].get("mean") is not None, r["paper"]["expectancy_r"].get("mean") or 0),
                  reverse=True)
        return {"enabled": self.cfg["enabled"], "settings": self.cfg, "strategies": rows, "last_run": self.last_run,
                "last_error": self.last_error, "trades": trades[-60:][::-1]}

    # ------------------------------------------------------------------ loop
    def step(self) -> None:
        from app.api.state import STATE
        from app.risk.authorise import authorise
        from app.sumi import snapshot as S
        from app.sumi.orchestrator import run_engines
        syms = self.cfg["symbols"] or ([STATE.runner.s.market.symbol.upper()] if STATE.runner else [])
        account = self.book.account_report() if self.book is not None else None
        quotes = {}
        for sym in syms:
            snap = S.live(sym)
            q = snap.get("quote")
            if q:
                quotes[sym] = q
            q_ok = q and (q.get("age_s") or 0) <= 30
            safe = all((snap["quality"].get(tf) or {}).get("ok") for tf in ("1h", "15m"))
            if not (q_ok and safe):
                continue
            res, _ = run_engines(snap)
            ctx = {"account": account or {}, "spec": snap.get("spec"), "spread": snap.get("spread"),
                   "stopped": (snap.get("safety") or {}).get("stopped"), "guard_problem": (snap.get("safety") or {}).get("guard_problem"),
                   "news_mode": snap["news"]["mode"], "news_reason": snap["news"]["reason"],
                   "portfolio": STATE.portfolio, "guard": STATE.guard, "slippage": 0.0}
            a15 = (snap.get("atr") or {}).get("15m")
            self.consider(sym, [r.to_dict() for r in res], q, account,
                          lambda p, c=ctx, a=a15: authorise({**p, "atr": a}, c))
        self.follow(quotes, account)
        self.last_run = _now()

    def start(self) -> None:
        if not self.cfg["enabled"] or self.thread is not None:
            return

        def loop():
            while not self._stop:
                try:
                    self.step()
                    self.last_error = None
                except Exception as e:                    # visible on the page; the loop keeps going
                    self.last_error = f"{type(e).__name__}: {e}"[:300]
                for _ in range(int(self.cfg["every"])):
                    if self._stop:
                        return
                    time.sleep(1)
        self.thread = threading.Thread(target=loop, daemon=True, name="forward-test")
        self.thread.start()

    def stop(self) -> None:
        self._stop = True

    def _tell(self, text: str) -> None:
        if self.notify is not None:
            try:
                self.notify(text)
            except Exception:
                pass


def baselines() -> dict:
    """The historical results each strategy is compared with (stored studies; never invented)."""
    from app.config import REPORTS_DIR
    out = {}
    try:
        d = json.loads((REPORTS_DIR / "studies" / "portfolio_trades_XAUUSD.json").read_text())["overall"]
        out["TREND_FOLLOWING"] = f"gold daily 2008-2026: {d['trades']} trades, {d['expectancy_r']:+.2f} R per trade, PF {d['profit_factor']}"
    except (OSError, ValueError, KeyError):
        pass
    try:
        c = json.loads((REPORTS_DIR / "sumi" / "comparison.json").read_text())["comparison"]
        x = c["C_candles_and_chart_patterns"]
        out["CANDLESTICK"] = f"gold 1h 2016-2026 (with chart patterns): {x['trades']} trades, {x['expectancy_r']['mean']:+.3f} R"
        out["CHART_PATTERN"] = out["CANDLESTICK"] + "; 1h symmetrical-triangle breakout alone +0.33 R"
        q = c["B_quant_rule"]
        out["QUANT"] = f"gold 1h rule 2016-2026: {q['trades']} trades, {q['expectancy_r']['mean']:+.3f} R"
    except (OSError, ValueError, KeyError):
        pass
    return out
