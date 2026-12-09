"""'Strategy agreement' is never shown as a probability; only the history study's real results per band are."""

from app.approvals.telegram_bot import proposal_text
from app.assistant.calibration import agreement_history, band_of


def test_bands_and_real_history_for_gold_btc_eth():
    assert band_of(55) == "55-65" and band_of(85) == "85+" and band_of(100) == "85+" and band_of(None) is None
    g = agreement_history("XAUUSDm", "1d", 92.0)
    assert g["available"] and g["band"] == "85+" and g["is_probability"] is False
    assert g["record"]["trades"] == 267 and g["record"]["expectancy_r"] == 0.111         # from the 2008-2026 study
    assert g["higher_is_better_in_history"] is False and "not a chance of winning" in g["note"]
    assert "2008-2026" in g["text"] and "+0.11R" in g["text"]
    assert agreement_history("BTCUSD", "1d", 60)["record"]["trades"] == 20
    assert agreement_history("ETHUSD", "1d", 80)["record"]["expectancy_r"] < 0          # shown even when it lost


def test_no_figure_without_a_study():
    assert agreement_history("XAUUSD", "15m", 90)["available"] is False                 # no study on 15m
    assert agreement_history("NOTAMARKET", "1d", 90)["available"] is False
    assert "why" in agreement_history("XAUUSD", "1d", 40)                                # below the 55 % minimum


def test_telegram_proposal_says_agreement_not_confidence():
    p = {"id": 3, "side": "BUY", "symbol": "XAUUSD", "timeframe": "1d", "entry": 2000.0, "stop": 1980.0,
         "target": 2040.0, "risk_reward": 2.0, "confidence_pct": 91.0, "bias": "BULLISH", "strategy": "trend_following",
         "top_strategies": [], "risk_per_trade": 50.0, "expires_at": "2026-12-10T02:00:00+00:00", "digits": 2,
         "agreement_history": agreement_history("XAUUSD", "1d", 91.0)}
    t = proposal_text(p)
    assert "Strategy agreement 91.0% (not a probability)" in t and "Confidence" not in t
    assert "History at this agreement level" in t and "267 trades" in t
