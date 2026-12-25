"""BC baseline view: the board shows BC's own plan before the first solve."""
from datetime import datetime

from fastapi.testclient import TestClient

from takt.api import app as api
from takt.data.sample_loader import load_sample_problem
from takt.engine.baseline import nav_baseline

client = TestClient(api.app)


def test_nav_baseline_from_sample_problem():
    problem = load_sample_problem()
    result = nav_baseline(problem)
    assert result.status == "BC"
    assert result.kpis["mode"] == "nav"
    total_ops = sum(len(o.operations) for o in problem.orders)
    assert len(result.operations) == total_ops
    assert len(result.orders) == len(problem.orders)
    for op in result.operations:
        assert op.end > op.start


def test_nav_baseline_uses_nav_dates_when_present():
    problem = load_sample_problem()
    op = problem.orders[0].operations[0]
    op.nav_start = datetime(2026, 11, 2)  # midnight → shifted to 06:00
    op.nav_end = datetime(2026, 11, 3)
    result = nav_baseline(problem)
    so = next(s for s in result.operations if s.operation_id == op.id)
    assert so.start == datetime(2026, 11, 2, 6, 0)
    assert so.end == datetime(2026, 11, 3, 16, 0)


def test_nav_endpoint_populates_board():
    api._state["problem"] = None
    api._state["result"] = None
    r = client.post("/api/schedule/nav?source=sample")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "BC"
    assert body["kpis"]["mode"] == "nav"
    assert body["operations"]

    board = client.get("/api/schedule/board")
    assert board.status_code == 200
    assert board.json()["mode"] == "nav" and board.json()["events"]

    # solving afterwards replaces the baseline with a real schedule
    r2 = client.post("/api/schedule/run?source=sample&strategy=due")
    assert r2.status_code == 200
    assert r2.json()["status"] in ("OPTIMAL", "FEASIBLE")
    assert "mode" not in r2.json()["kpis"]
