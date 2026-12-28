"""
Settings you may change from the phone app or the dashboard (GET / POST /api/settings), checked here before they
apply, applied at once (no restart), saved in data/settings_overrides.json (kept over .env at the next start), told
to Telegram and written in the event log.

Only the settings listed in SPEC can change this way; everything else stays in .env (SETUP_SPARKZ.bat). Changing
real money on or off is not a setting: see app/live_switch.py.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, replace
from pathlib import Path


@dataclass(frozen=True)
class Item:
    key: str
    group: str
    label: str
    kind: str                     # float / int / choice / markets
    lo: float | None = None
    hi: float | None = None
    choices: tuple = ()
    help: str = ""


SPEC = [
    Item("RISK_PERCENT", "Gold robot", "Risk per trade (% of equity)", "float", 0, 5,
         help="Lot size so that the stop loss costs about this much of your current equity (0 = the preset's lots)."),
    Item("MAX_RISK_PERCENT", "Gold robot", "Maximum risk per trade (%)", "float", 0.01, 10,
         help="If even 0.01 lot would lose more than this at the stop, the trade is skipped."),
    Item("MAX_TRADES_PER_SESSION", "Gold robot", "Trades per session", "int", 1, 50),
    Item("MAX_CONSECUTIVE_LOSSES", "Gold robot", "Pause after this many losses in a row (0 = off)", "int", 0, 50),
    Item("LOSS_STREAK_PAUSE_HOURS", "Gold robot", "Pause length after a losing streak (hours)", "float", 0, 720),
    Item("TOTAL_RISK_PERCENT", "All robots", "Total risk limit (% of equity, 0 = off)", "float", 0, 100,
         help="The most all open trades together may lose at their stop losses."),
    Item("TRADE_DIRECTION", "All robots", "Trade direction", "choice", choices=("auto", "buy_only", "sell_only"),
         help="auto: each robot follows its analysis. buy_only / sell_only: no robot opens the other side. "
              "Open trades are never closed or reversed by this."),
    Item("MARGIN_MIN_LEVEL", "All robots", "Margin guard: no new trade below this margin level (%, 0 = off)", "float",
         0, 100000, help="Margin level = equity / used margin. The trade is refused if the level would fall below this."),
    Item("MARGIN_ALERT_LEVEL", "All robots", "Margin guard: close the newest trade below (%, 0 = off)", "float",
         0, 100000, help="Below this, Telegram is told and the newest SPARKZ position is closed (one a minute) "
                         "until the level is back above it. Brokers force-close far lower (Exness: stop out 0 %)."),
    Item("ACCOUNT_DAILY_LOSS_PERCENT", "All robots", "Account guard: daily loss limit (% of MT5 equity, 0 = off)",
         "float", 0, 50, help="No new trade from any robot once MT5 equity is this far below the day's start (UTC)."),
    Item("ACCOUNT_MAX_DRAWDOWN_PERCENT", "All robots", "Account guard: maximum drawdown (% below the high point, 0 = off)",
         "float", 0, 90, help="No new trade from any robot until you reset it on the Bot screen."),
    Item("SCALP_MODE", "Scalper (demo)", "Mode", "choice", choices=("press", "basket", "ladder"),
         help="press: one trade, small profit, then double. basket: N identical trades with one take profit and one "
              "stop (docs/SCALPER_TRIAL.md). ladder: the earlier mode."),
    Item("SCALP_SIZING", "Scalper (demo)", "Press: lot sizing", "choice", choices=("double", "house"),
         help="double: 0.01, 0.02, 0.04 ... house: a bigger trade risks only the run's winnings."),
    Item("SCALP_MAX_DOUBLINGS", "Scalper (demo)", "Press: bank the run after this many bigger trades (0 = no limit)",
         "int", 0, 20),
    Item("SCALP_BASKET_COUNT", "Scalper (demo)", "Basket: identical trades opened together", "int", 1, 20),
    Item("SCALP_BASKET_TP", "Scalper (demo)", "Basket: take profit ($ of gold price)", "float", 0.1, 50),
    Item("SCALP_BASKET_STOP_PCT", "Scalper (demo)", "Basket: stop for all trades together (% of equity)", "float",
         0.5, 50),
    Item("SCALP_BASKET_BALANCE_PER_001", "Scalper (demo)", "Basket: $ of balance per 0.01 lot per trade", "float",
         1, 1_000_000),
    Item("SCALP_MARKETS", "Scalper (demo)", "Markets (all, or e.g. XAUUSD,EURUSD,BTCUSD)", "markets"),
    Item("SCALP_MAX_MARKETS", "Scalper (demo)", "Runs open at the same time", "int", 1, 20),
    Item("SCALP_PRESS_TP", "Scalper (demo)", "Gold: take profit per trade ($)", "float", 0.1, 50),
    Item("SCALP_PRESS_SL", "Scalper (demo)", "Gold: stop loss per trade ($)", "float", 0.2, 100),
    Item("SCALP_PRESS_TP_ATR", "Scalper (demo)", "Other markets: take profit (x 5m ATR)", "float", 0.05, 10),
    Item("SCALP_PRESS_SL_ATR", "Scalper (demo)", "Other markets: stop loss (x 5m ATR)", "float", 0.05, 20),
    Item("SCALP_LOT_CAP", "Scalper (demo)", "Largest lot after doubling", "float", 0.01, 5),
    Item("SCALP_MAX_MINUTES", "Scalper (demo)", "Longest run (minutes)", "float", 1, 240),
    Item("SCALP_SECONDS_WINDOW", "Scalper (demo)", "Seconds view (seconds)", "float", 4, 600),
    Item("APPROVAL_RISK_PERCENT", "Multi-market robot", "Risk per trade (% of equity, 0 = the amount below)", "float", 0, 5),
    Item("APPROVAL_RISK", "Multi-market robot", "Risk per trade (account currency)", "float", 0.01, 1_000_000),
    Item("APPROVAL_MAX_OPEN", "Multi-market robot", "Trades open at the same time", "int", 1, 50),
]
BY_KEY = {i.key: i for i in SPEC}
RISK_FIELDS = {"RISK_PERCENT": "risk_percent", "MAX_RISK_PERCENT": "max_risk_percent",
               "MAX_TRADES_PER_SESSION": "max_trades_per_session", "MAX_CONSECUTIVE_LOSSES": "max_consecutive_losses",
               "LOSS_STREAK_PAUSE_HOURS": "loss_streak_pause_hours"}
SCALP_FIELDS = {"SCALP_MODE": "mode", "SCALP_MARKETS": "markets", "SCALP_MAX_MARKETS": "max_markets",
                "SCALP_PRESS_TP": "press_tp", "SCALP_PRESS_SL": "press_sl", "SCALP_PRESS_TP_ATR": "press_tp_atr",
                "SCALP_PRESS_SL_ATR": "press_sl_atr", "SCALP_LOT_CAP": "lot_cap", "SCALP_MAX_MINUTES": "max_minutes",
                "SCALP_SECONDS_WINDOW": "seconds_window", "SCALP_SIZING": "sizing",
                "SCALP_MAX_DOUBLINGS": "max_doublings", "SCALP_BASKET_COUNT": "basket_count",
                "SCALP_BASKET_TP": "basket_tp", "SCALP_BASKET_STOP_PCT": "basket_stop_pct",
                "SCALP_BASKET_BALANCE_PER_001": "basket_per_001"}
GUARD_FIELDS = {"TRADE_DIRECTION": "direction", "MARGIN_MIN_LEVEL": "min_level", "MARGIN_ALERT_LEVEL": "alert_level"}
ACCOUNT_FIELDS = {"ACCOUNT_DAILY_LOSS_PERCENT": "daily_loss_pct", "ACCOUNT_MAX_DRAWDOWN_PERCENT": "max_drawdown_pct"}
APPROVAL_FIELDS = {"APPROVAL_RISK_PERCENT": "risk_percent", "APPROVAL_RISK": "risk", "APPROVAL_MAX_OPEN": "max_open"}


class SettingsError(ValueError):
    pass


def parse(item: Item, raw) -> object:
    if item.kind in ("float", "int"):
        try:
            v = float(str(raw).strip().replace(",", "."))
        except ValueError:
            raise SettingsError(f"{item.label}: a number, please")
        if item.kind == "int":
            if v != int(v):
                raise SettingsError(f"{item.label}: a whole number, please")
            v = int(v)
        if (item.lo is not None and v < item.lo) or (item.hi is not None and v > item.hi):
            raise SettingsError(f"{item.label}: between {item.lo:g} and {item.hi:g}")
        return v
    if item.kind == "choice":
        v = str(raw).strip().lower().replace("-", "_").replace(" ", "_")
        if v not in item.choices:
            raise SettingsError(f"{item.label}: one of {', '.join(item.choices)}")
        return v
    if item.kind == "markets":
        v = str(raw).strip().upper().replace(" ", "")
        if v in ("ALL", ""):
            return "all"
        if not re.fullmatch(r"[A-Z0-9._]{2,20}(,[A-Z0-9._]{2,20}){0,19}", v):
            raise SettingsError(f"{item.label}: 'all' or names separated by commas, e.g. XAUUSD,EURUSD")
        return v
    raise SettingsError(f"{item.key}: cannot be changed here")


class SettingsStore:
    def __init__(self, state, path: Path | None = None, env=os.environ):
        from app.config import DATA_DIR
        self.state, self.env = state, env
        self.path = path or DATA_DIR / "settings_overrides.json"
        self.overrides: dict = self._read()

    def _read(self) -> dict:
        try:
            d = json.loads(self.path.read_text()) if self.path and self.path.exists() else {}
            return {k: v for k, v in d.items() if k in BY_KEY}
        except Exception:
            return {}

    def _write(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.overrides, indent=1))
            tmp.replace(self.path)
        except OSError:
            pass

    # ------------------------------------------------------------------ current values
    def current(self) -> dict:
        S = self.state
        out = {}
        r = S.runner.robot.s.risk if S.runner else None
        for k, f in RISK_FIELDS.items():
            out[k] = getattr(r, f) if r is not None else None
        out["TOTAL_RISK_PERCENT"] = S.portfolio.percent if S.portfolio is not None else None
        g = getattr(S, "guard", None)
        for k, f in GUARD_FIELDS.items():
            out[k] = getattr(g, f) if g is not None else None
        ag = getattr(g, "account", None)
        for k, f in ACCOUNT_FIELDS.items():
            out[k] = getattr(ag, f) if ag is not None else None
        sc = S.scalper.cfg if S.scalper is not None else None
        for k, f in SCALP_FIELDS.items():
            out[k] = getattr(sc, f) if sc is not None else None
        ac = S.approvals.cfg if S.approvals is not None else None
        for k, f in APPROVAL_FIELDS.items():
            out[k] = getattr(ac, f) if ac is not None else None
        return out

    def view(self) -> dict:
        cur = self.current()
        groups: dict[str, list] = {}
        for i in SPEC:
            groups.setdefault(i.group, []).append({"key": i.key, "label": i.label, "kind": i.kind, "min": i.lo,
                                                    "max": i.hi, "choices": list(i.choices), "help": i.help,
                                                    "value": cur.get(i.key), "changed": i.key in self.overrides})
        return {"groups": [{"name": n, "items": v} for n, v in groups.items()],
                "note": "Checked by the SPARKZ server before they apply; kept over .env after a restart."}

    # ------------------------------------------------------------------ changing
    def apply(self, changes: dict, by: str = "the phone app", save: bool = True) -> dict:
        """All or nothing: every value is checked (alone and together) before anything changes."""
        if not changes:
            return {}
        vals = {}
        for k, raw in changes.items():
            if k not in BY_KEY:
                raise SettingsError(f"{k} cannot be changed from here")
            vals[k] = parse(BY_KEY[k], raw)
        S = self.state
        from app.config import RiskCfg
        new_risk = None
        if S.runner is not None and any(k in RISK_FIELDS for k in vals):
            cur = S.runner.robot.s.risk.model_dump()
            cur.update({RISK_FIELDS[k]: v for k, v in vals.items() if k in RISK_FIELDS})
            try:
                new_risk = RiskCfg.model_validate(cur)
            except Exception as e:
                msg = str(e).split("\n")
                raise SettingsError(next((m for m in msg if "cannot be above" in m or "Value error" in m), msg[-1]).strip())
        new_scalp = None
        if S.scalper is not None and any(k in SCALP_FIELDS for k in vals):
            new_scalp = replace(S.scalper.cfg, **{SCALP_FIELDS[k]: v for k, v in vals.items() if k in SCALP_FIELDS})
        # apply
        if new_risk is not None:
            with S.runner.lock:
                S.runner.robot.s.risk = new_risk
        if "TOTAL_RISK_PERCENT" in vals and S.portfolio is not None:
            S.portfolio.percent = float(vals["TOTAL_RISK_PERCENT"])
        g = getattr(S, "guard", None)
        if g is not None:
            for k, f in GUARD_FIELDS.items():
                if k in vals:
                    setattr(g, f, vals[k])
            if getattr(g, "account", None) is not None:
                for k, f in ACCOUNT_FIELDS.items():
                    if k in vals:
                        setattr(g.account, f, float(vals[k]))
        if new_scalp is not None:
            S.scalper.cfg = new_scalp
            for r in S.scalper.robots.values():
                r.cfg = replace(new_scalp, symbol=r.cfg.symbol)
            if getattr(S.scalper, "trial", None) is not None:
                S.scalper.trial.scalp_cfg = new_scalp           # the scorecard shows the settings in use
        if S.approvals is not None:
            for k, f in APPROVAL_FIELDS.items():
                if k in vals:
                    setattr(S.approvals.cfg, f, vals[k])
        if save:
            self.overrides.update(vals)
            self._write()
            text = ", ".join(f"{BY_KEY[k].label} = {v}" for k, v in vals.items())
            if S.runner is not None:
                try:
                    from datetime import datetime, timezone
                    S.runner.robot.log.add(datetime.now(timezone.utc), "SETTINGS_CHANGED", f"Changed from {by}: {text}",
                                           {"changes": vals})
                except Exception:
                    pass
            if S.approval_bot is not None:
                try:
                    S.approval_bot.message(f"⚙️ SPARKZ settings changed from {by}: {text}")
                except Exception:
                    pass
        return vals

    def apply_saved(self) -> None:
        """At start: the changes made from the phone, over .env."""
        if self.overrides:
            try:
                self.apply(dict(self.overrides), save=False)
            except SettingsError:
                pass

    def reset(self, key: str) -> None:
        """Back to the .env value."""
        if key not in BY_KEY:
            raise SettingsError(f"{key} cannot be changed from here")
        self.overrides.pop(key, None)
        self._write()
        default = self.env_default(key)
        if default is not None:
            self.apply({key: default}, save=False)

    def env_default(self, key: str):
        from app.approvals.manager import ApprovalConfig
        from app.config import load_settings
        from app.risk.portfolio import total_risk_percent
        from app.scalper.robot import ScalpConfig
        if key in RISK_FIELDS:
            s = load_settings(self.env.get("SPARKZ_PRESET") or None)
            return getattr(s.risk, RISK_FIELDS[key])
        if key == "TOTAL_RISK_PERCENT":
            return total_risk_percent(self.env)
        if key in ACCOUNT_FIELDS:
            from app.risk.account_guard import AccountGuard
            return getattr(AccountGuard.from_env(None, self.env), ACCOUNT_FIELDS[key])
        if key in GUARD_FIELDS:
            from app.risk.guard import TradeGuard
            return getattr(TradeGuard.from_env(None, self.env), GUARD_FIELDS[key])
        if key in SCALP_FIELDS:
            return getattr(ScalpConfig.from_env(self.env), SCALP_FIELDS[key])
        if key in APPROVAL_FIELDS:
            return getattr(ApprovalConfig.from_env(self.env), APPROVAL_FIELDS[key])
        return None
