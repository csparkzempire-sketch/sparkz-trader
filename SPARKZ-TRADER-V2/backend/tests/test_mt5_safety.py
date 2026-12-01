"""Phase B safety: never twice (uid + done file + MT5 comment), stale price / disconnected / closed symbol,
MT5's order_check and order_calc_profit before opening, bridge reconnect, and the checks list."""

from types import SimpleNamespace

import app.execution.mt5_executor as mx
from tests.test_bridge import NOW, mb
from tests.test_mt5_execution import TOKEN, FakeTradingMT5, book, client, demo_settings, http, mt  # noqa: F401


class SafeMT5(FakeTradingMT5):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.connected, self.trade_mode, self.check_code, self.loss_per_lot = True, 4, 0, 4000.0
        self.tick_lag = 1.0            # seconds behind NOW
        self.checks = 0

    def terminal_info(self):
        return SimpleNamespace(trade_allowed=self.algo, connected=self.connected)

    def symbol_info(self, symbol):
        return SimpleNamespace(point=0.001, digits=2, filling_mode=2, trade_mode=self.trade_mode,
                               trade_tick_value=1.0, trade_tick_size=0.01, volume_min=0.01, volume_step=0.01,
                               volume_max=100.0)

    def symbol_info_tick(self, symbol):
        t = super().symbol_info_tick(symbol)
        t.time_msc = int((NOW.timestamp() - self.tick_lag + 3 * 3600) * 1000)     # server time UTC+3
        return t

    def order_check(self, req):
        self.checks += 1
        return SimpleNamespace(retcode=self.check_code, comment="No money" if self.check_code else "Done")

    def order_calc_profit(self, kind, symbol, volume, price, close):
        return -abs(price - close) * volume * 100

    def order_send(self, req):
        res = super().order_send(req)
        if "position" not in req and res.retcode == 10009:
            self.positions[-1].comment = req["comment"]
            self.positions[-1].price_open = req["price"]
            self.positions[-1].tp = req.get("tp", 0.0)
        return res


def trader(mt5, tmp_path=None, **kw):
    t = mt.Trader(mt5, "XAUUSDm", "http://x", TOKEN, lambda *a: None, lambda *a: {"orders": []}, log=lambda m: None,
                  done_path=str(tmp_path / "done.json") if tmp_path else None, clock=lambda: NOW.timestamp(), **kw)
    t.offset = 3.0
    return t


OPEN = {"id": 1, "uid": "run1-1", "kind": "OPEN", "side": "BUY", "volume": 0.01, "age_seconds": 0,
        "protective_distance": 30.0, "sl_price": 2640.0, "tp_price": 2670.0}


def test_done_file_survives_a_bridge_restart_and_a_new_server_run_is_not_confused(tmp_path):
    mt5 = SafeMT5()
    t = trader(mt5, tmp_path)
    t.get = lambda *a: {"orders": [OPEN]}
    t.step()
    assert len(mt5.sent) == 1
    t2 = trader(mt5, tmp_path)                       # bridge restarted: same order handed out again
    t2.get = lambda *a: {"orders": [OPEN]}
    assert t2.step() == [] and len(mt5.sent) == 1
    mt5.positions = []                               # a new server run reuses id 1 with a new uid: it is executed
    t2.get = lambda *a: {"orders": [{**OPEN, "uid": "run2-1"}]}
    assert t2.step()[0]["status"] == "FILLED" and len(mt5.sent) == 2


def test_position_already_in_mt5_is_reported_not_sent_again():
    mt5 = SafeMT5()
    t = trader(mt5)
    first = t.execute(OPEN)
    t.done = []                                      # lost done file
    again = t.execute(OPEN)
    assert first["status"] == again["status"] == "FILLED"
    assert "not sent twice" in again["message"] and len(mt5.sent) == 1


def test_stale_price_disconnected_terminal_and_closed_symbol_block_openings_not_closes():
    mt5 = SafeMT5()
    t = trader(mt5)
    mt5.tick_lag = 300
    assert "300 s old" in t.execute(OPEN)["message"]
    mt5.tick_lag, mt5.connected = 1.0, False
    assert "not connected" in t.execute(OPEN)["message"]
    mt5.connected, mt5.trade_mode = True, 3                  # close only
    assert "no new trades" in t.execute(OPEN)["message"]
    assert mt5.sent == []
    mt5.trade_mode = 4
    assert t.execute(OPEN)["status"] == "FILLED"
    mt5.connected = False                                    # closing is never blocked by these checks
    r = t.execute({"id": 2, "kind": "CLOSE", "side": "SELL", "volume": 0.01, "age_seconds": 0})
    assert r["status"] == "FILLED" and mt5.positions == []


def test_order_check_and_risk_at_stop_come_before_order_send():
    mt5 = SafeMT5()
    t = trader(mt5)
    mt5.check_code = 10019
    r = t.execute(OPEN)
    assert r["status"] == "REJECTED" and "No money" in r["message"] and mt5.sent == []
    mt5.check_code = 0
    r = t.execute({**OPEN, "uid": "x", "max_risk": 5.0})        # 0.01 lot x ~10.4 $ to the stop x 100 = ~10.4
    assert r["status"] == "REJECTED" and "MT5's figure" in r["message"] and mt5.sent == []
    r = t.execute({**OPEN, "uid": "y", "max_risk": 20.0})
    assert r["status"] == "FILLED" and 10 < r["risk_at_stop"] < 11 and mt5.checks >= 1


def test_approved_trade_refused_when_mt5_risk_is_above_one_and_a_half_times_the_risk():
    mt5 = SafeMT5()
    t = trader(mt5)
    o = {"id": 5, "kind": "OPEN_PLAN", "symbol": "XAUUSDm", "side": "BUY", "stop": 2640.0, "target": 2680.0,
         "risk": 5.0, "proposal": 9, "age_seconds": 0}
    r = t.execute(o)                                          # smallest lot risks ~10.4 > 1.5 x 5
    assert r["status"] == "REJECTED" and mt5.sent == []
    r = t.execute({**o, "risk": 12.0})
    assert r["status"] == "FILLED" and r["risk_at_stop"]
    again = t.execute({**o, "risk": 12.0, "id": 6})
    assert "not sent twice" in again["message"] and len(mt5.sent) == 1


def test_bridge_reconnects_when_mt5_stops_answering(client):
    post, get = http(client)
    mt5 = SafeMT5()
    b = mb.Bridge(mt5, "XAUUSDm", "XAUUSD", "http://x", TOKEN, utc_offset=3.0, post=post, log=lambda m: None,
                  clock=lambda: NOW.timestamp(), sleep=lambda s: None, history=300)
    alive = [True]
    mt5.terminal_info = lambda: SimpleNamespace(trade_allowed=True, connected=True) if alive[0] else None
    inits = []
    orig = mt5.initialize

    def init():
        inits.append(1)
        alive[0] = True
        return orig()
    mt5.initialize, mt5.shutdown = init, lambda: None
    b.connect()
    alive[0] = False
    b.run(max_steps=mb.RECONNECT_AFTER + 1)
    assert len(inits) >= 2 and alive[0]


def test_server_refuses_openings_on_a_stale_or_disconnected_report_and_lists_the_checks(book):
    from app.execution.mt5_executor import MT5BridgeExecutor
    from app.market.instruments import get_instrument
    ex = MT5BridgeExecutor(get_instrument("XAUUSD"), demo_settings(), book)
    base = {"demo": True, "trade_allowed": True, "currency": "USD", "balance": 1000, "equity": 1000,
            "server": "Exness-MT5Trial", "connected": True, "symbol": "XAUUSDm", "symbol_tradable": True,
            "tick_age_seconds": 2.0}
    book.set_account(base)
    assert ex.account_problem() is None and all(c["ok"] for c in ex.verify())
    book.set_account({**base, "tick_age_seconds": 500})
    assert "500 s old" in ex.account_problem()
    book.set_account({**base, "connected": False})
    assert "not connected" in ex.account_problem()
    book.set_account({**base, "symbol_tradable": False})
    assert "no new trades" in ex.account_problem()
    assert [c for c in ex.verify() if not c["ok"]][0]["check"] == "Symbol open for trading"


def test_orders_carry_a_uid_of_this_server_run(book):
    book.add({"id": 3, "kind": "OPEN"})
    assert book.open_orders()[0]["uid"] == f"{mx.RUN_ID}-3"
