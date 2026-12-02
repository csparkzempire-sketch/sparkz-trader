"""Live results against each market's history study."""

import pytest

from app.engine.vs_history import FIRM, MIN_JUDGE, build, compare, study_for


def hist(avg=0.25, sd=1.2, win=48.0):
    return {"file": "x", "trades": 232, "win_rate_pct": win, "avg_r": avg, "sd_r": sd, "t": 3.0}


def test_studies_are_found_for_robot_and_broker_names():
    for name in ("XAUUSD", "BTCUSDm", "ETHUSD", "EURJPYm", "USTECm", "USOIL"):
        h = study_for(name)
        assert h is not None and h["trades"] > 100 and h["sd_r"] > 0, name
    assert study_for("DOGEUSD") is None
    assert study_for("XAUUSD", "4h")["file"] == "assistant_dukascopy_4h.json"


def test_verdicts():
    assert compare([], hist())["verdict"] == "no closed trade yet"
    few = compare([1.0, -1.0, 2.0], hist())
    assert few["level"] == "wait" and few["expected_avg_r"][0] < 0.25 < few["expected_avg_r"][1]
    ok = compare([2.0, -1.0] * 8, hist())                                         # 16 trades, avg +0.5
    assert ok["level"] == "ok" and "firmer" in ok["verdict"]
    bad = compare([-1.0] * 25 + [2.0] * 5, hist())                                # avg -0.5 over 30
    assert bad["level"] == "bad" and "look closer" in bad["verdict"]
    good = compare([2.0] * 30, hist())
    assert good["level"] == "good" and "luck" in good["verdict"]
    assert compare([1.0], None)["level"] == "none"
    assert MIN_JUDGE < FIRM


def test_build_rows_from_both_robots():
    robot = {"symbol": "XAUUSD", "r_unit_usd": 60.0, "trades": [{"pnl": 50.0, "planned_risk": 25.0}, {"pnl": -60.0}]}
    appr = {"history": [{"symbol": "BTCUSD", "status": "CLOSED", "profit": 20.0, "risk_per_trade": 10.0},
                        {"symbol": "BTCUSD", "status": "EXPIRED", "profit": None}],
            "market_modes": [{"symbol": "BTCUSD", "mode": "auto"}, {"symbol": "ETHUSD", "mode": "ask"},
                             {"symbol": "EURUSD", "mode": "off"}]}
    rows = {r["market"]: r for r in build(robot, appr)}
    assert rows["XAUUSD"]["live"]["avg_r"] == pytest.approx((2.0 - 1.0) / 2)   # planned risk when known, else the unit
    assert rows["BTCUSD"]["live"] == {"trades": 1, "avg_r": 2.0, "win_rate_pct": 100.0, "net_r": 2.0}
    assert rows["ETHUSD"]["verdict"] == "no closed trade yet" and "EURUSD" not in rows


def test_closed_basket_records_its_planned_risk():
    from tests.test_plan_exits import assistant_driver, plan_report
    d = assistant_driver(plan_report())                                          # BUY 2000, stop 1990
    d.bar(2000.0, "BUY")
    d.tick(2000.0)
    d.path(2021.0, 2021.0)
    rec = d.robot.completed[-1]
    # lot size from equity: 0.25% of 10,000 = 25 at a 10 $ stop -> 0.02 lot (rounded down), about 20.4 at risk
    assert rec.total_lots == pytest.approx(0.02)
    assert rec.planned_risk_usd == pytest.approx(20.4, abs=0.4) and rec.to_dict()["planned_risk_usd"] == rec.planned_risk_usd


def test_api(client):
    d = client.get("/api/trades/vs-history").json()
    assert d["markets"][0]["robot"] == "gold robot" and "verdict" in d["markets"][0]


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    import os
    from fastapi.testclient import TestClient
    os.environ["SPARKZ_V2_DB_URL"] = f"sqlite:///{tmp_path_factory.mktemp('vh') / 'a.db'}"
    os.environ["MARKET_DATA_PROVIDER"] = "MOCK"
    os.environ["SPARKZ_NO_APPROVAL_LOOP"] = "1"
    from app.main import app
    with TestClient(app) as c:
        yield c
    for k in ("SPARKZ_V2_DB_URL", "MARKET_DATA_PROVIDER", "SPARKZ_NO_APPROVAL_LOOP"):
        os.environ.pop(k, None)
