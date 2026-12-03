"""The recommended setup: BTC and ETH start in auto, the multi-market risk follows the equity, settings editable."""

from app.approvals.manager import ApprovalConfig
from tests.test_approvals import setup  # noqa: F401  (fixture)


def test_auto_markets_and_risk_percent_from_env(setup):
    cfg = ApprovalConfig.from_env({"APPROVAL_AUTO_MARKETS": "btcusd, ETHUSD", "APPROVAL_RISK_PERCENT": "0.5",
                                   "APPROVAL_DEFAULT_MODE": "off"})
    assert cfg.auto_markets == ("BTCUSD", "ETHUSD") and cfg.risk_percent == 0.5 and cfg.default_mode == "off"
    m = setup.m
    m.cfg = cfg
    assert m.mode("BTCUSD") == "auto" and m.mode("EURUSD") == "off"
    m.modes["BTCUSD"] = "ask"                                   # your own saved choice wins
    assert m.mode("BTCUSD") == "ask"
    setup.book.set_account({"demo": True, "features": ["approvals"], "approved_positions": [], "equity": 20_000.0})
    assert m.trade_risk() == 100.0                              # 0.5 % of 20,000
    m.cfg.risk_percent = 0
    assert m.trade_risk() == m.cfg.risk


def test_risk_percent_is_a_phone_setting():
    from app.settings_store import BY_KEY, parse
    assert parse(BY_KEY["APPROVAL_RISK_PERCENT"], "0.5") == 0.5
