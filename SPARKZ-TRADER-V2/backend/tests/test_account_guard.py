"""Account guard: daily loss and drawdown on MT5 equity, for every robot, kept over a restart."""

from datetime import datetime, timezone
from types import SimpleNamespace

from app.execution.mt5_executor import OrderBook
from app.risk.account_guard import AccountGuard
from app.risk.guard import TradeGuard

DAY1 = datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc).timestamp()
DAY2 = datetime(2026, 12, 11, 0, 5, tzinfo=timezone.utc).timestamp()


def book(equity):
    b = OrderBook()
    b.set_account({"demo": True, "equity": equity, "margin": 0.0, "features": []})
    return b


def test_daily_loss_blocks_every_new_trade_survives_a_restart_and_ends_at_midnight(tmp_path):
    t = [DAY1]
    path = tmp_path / "account_guard.json"
    b = book(10_000)
    g = TradeGuard(b, min_level=0)
    g.account = AccountGuard(path, 3.0, 10.0, clock=lambda: t[0])
    told = []
    g.notify = told.append
    assert g.check("BUY", "XAUUSD") is None                       # the day starts at 10,000
    b.set_account({"equity": 9_750})
    assert g.check("SELL", "BTCUSD") is None and not g.watch_account()   # -2.5 %: allowed
    b.set_account({"equity": 9_690})
    assert g.watch_account() and "today's start" in told[0]
    assert "today's start" in g.check("BUY", "ETHUSD")            # -3.1 %: every robot is blocked
    assert not g.watch_account()                                  # told once
    # restart: a new guard reads the saved day start, so the limit is NOT reset
    g2 = TradeGuard(b, min_level=0)
    g2.account = AccountGuard(path, 3.0, 10.0, clock=lambda: t[0])
    assert g2.account.snapshot()["day_start_equity"] == 10_000
    assert "today's start" in g2.check("BUY", "XAUUSD")
    t[0] = DAY2                                                   # next UTC day: a fresh start
    assert g2.check("BUY", "XAUUSD") is None and g2.account.snapshot()["day_start_equity"] == 9_690


def test_drawdown_halts_until_a_person_resets_it(tmp_path):
    t = [DAY1]
    path = tmp_path / "g.json"
    ag = AccountGuard(path, 0.0, 10.0, clock=lambda: t[0])          # daily limit off
    ag.observe(10_000)
    ag.observe(11_000)                                             # new high point
    assert ag.snapshot()["peak_equity"] == 11_000
    msgs = ag.observe(9_850)                                       # 10.45 % below the high
    assert msgs and "high point" in msgs[0] and "high point" in ag.problem()
    t[0] = DAY2
    ag.observe(10_500)                                             # recovering does not lift the halt by itself
    assert ag.problem() is not None
    again = AccountGuard(path, 0.0, 10.0, clock=lambda: t[0])       # nor does a restart
    assert again.problem() is not None
    snap = again.reset_peak("test")
    assert snap["problem"] is None and snap["peak_equity"] == 10_500 and snap["resets"][-1]["was_halted"]
    assert AccountGuard(path, 0.0, 10.0, clock=lambda: t[0]).problem() is None


def test_limits_can_be_off_and_no_report_blocks_nothing(tmp_path):
    ag = AccountGuard(tmp_path / "x.json", 0.0, 0.0, clock=lambda: DAY1)
    ag.observe(10_000)
    ag.observe(5_000)
    assert ag.problem() is None
    g = TradeGuard(OrderBook(), min_level=0)
    g.account = AccountGuard(tmp_path / "y.json", 3.0, 10.0, clock=lambda: DAY1)
    assert g.check("BUY") is None                                  # no MT5 report: the other checks decide
    assert AccountGuard.from_env(None, {"LIVE_DAILY_LOSS_PERCENT": "2", "ACCOUNT_MAX_DRAWDOWN_PERCENT": "off"}).snapshot()[
        "daily_loss_limit_pct"] == 2.0


def test_the_executor_daily_stop_uses_the_saved_day_start(tmp_path):
    from app.config import load_settings
    from app.execution.mt5_executor import MT5BridgeExecutor
    from app.market.instruments import get_instrument
    s = load_settings("assistant_daily")
    ex = MT5BridgeExecutor(get_instrument("XAUUSD"), s, book(10_000))
    ag = AccountGuard(tmp_path / "g.json", 3.0, 10.0)
    ag.observe(10_000)
    ex.account_guard = ag
    d = ex._daily({"equity": 9_600})                               # the server restarted after a losing morning
    assert d["start_equity"] == 10_000 and d["stopped"] and d["loss_pct"] == 4.0


def test_settings_change_the_account_limits(tmp_path):
    from app.settings_store import SettingsStore
    g = TradeGuard(None)
    g.account = AccountGuard(tmp_path / "g.json", 3.0, 10.0)
    S = SimpleNamespace(runner=None, portfolio=None, scalper=None, approvals=None, approval_bot=None, guard=g)
    st = SettingsStore(S, path=None, env={})
    st.apply({"ACCOUNT_DAILY_LOSS_PERCENT": 2, "ACCOUNT_MAX_DRAWDOWN_PERCENT": 8}, save=False)
    assert (g.account.daily_loss_pct, g.account.max_drawdown_pct) == (2.0, 8.0)
    assert st.current()["ACCOUNT_MAX_DRAWDOWN_PERCENT"] == 8.0
