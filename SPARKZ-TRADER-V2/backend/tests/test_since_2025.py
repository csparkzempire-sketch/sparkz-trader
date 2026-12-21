"""Before / since a cut date: exact date split for trades, quarter split for quarterly records, honest verdicts."""

import json

import numpy as np

from app.research import since_2025 as S


def trades(n, r, start_year, side="BUY"):
    return [{"entry_time": f"{start_year + i // 12}-{i % 12 + 1:02d}-25 00:00:00+00:00", "r": r, "side": side}
            for i in range(n)]


def test_trend_split_is_by_exact_date_and_flags_a_break():
    rng = np.random.default_rng(0)
    t = trades(60, 0.3, 2015) + [{"entry_time": "2025-01-19 00:00:00+00:00", "r": 0.3, "side": "BUY"}] \
        + trades(24, -1.0, 2025, "SELL")
    out = S.trend_split(t, "2025-01-20", rng)
    assert out["before"]["trades"] == 61 and out["since"]["trades"] == 24      # 19 Jan counts as before
    assert out["since"]["avg_r"] == -1.0 and out["verdict"] == "BROKEN"
    assert out["p_value_changed"] < 0.05
    assert out["by_direction"]["SELL"]["since"]["trades"] == 24 and out["by_direction"]["SELL"]["before"]["trades"] == 0
    assert set(out["since_by_half_year"]) == {"2025H1", "2025H2", "2026H1", "2026H2"}


def test_verdicts():
    assert S.verdict({"trades": 10, "avg_r": 0.1, "avg_r_ci95": [-0.2, 0.4]}) == "HOLDING_UP"
    assert S.verdict({"trades": 10, "avg_r": -0.1, "avg_r_ci95": [-0.4, 0.2]}) == "WEAKER"
    assert S.verdict({"trades": 10, "avg_r": -0.3, "avg_r_ci95": [-0.6, -0.05]}) == "BROKEN"
    assert S.verdict({"trades": 0}) == "NO_TRADES"


def test_quarterly_split_weights_by_trades():
    q = {"2024Q4": {"trades": 10, "expectancy_r": 0.2, "win_rate_pct": 50.0, "net_usd": 1},
         "2025Q1": {"trades": 3, "expectancy_r": -0.5, "win_rate_pct": 20.0, "net_usd": -1},
         "2025Q2": {"trades": 1, "expectancy_r": 1.5, "win_rate_pct": 100.0, "net_usd": 1}}
    out = S.quarterly_split(q, "2025-01-20", np.random.default_rng(0))
    assert out["split_quarter"] == "2025Q1" and out["before"]["trades"] == 10
    assert out["since"]["trades"] == 4 and out["since"]["avg_r"] == round((3 * -0.5 + 1.5) / 4, 3)


def test_run_on_the_stored_reports(tmp_path):
    res = S.run()
    assert set(res["trend_following"]) == {"XAUUSD", "BTCUSD", "ETHUSD"}
    g = res["trend_following"]["XAUUSD"]
    assert g["before"]["trades"] + g["since"]["trades"] == 487                  # every stored gold trade, once
    assert "not a true future test" in res["caveat"]
    assert json.loads(json.dumps(res))                                         # plain JSON
