from datetime import datetime, timedelta

import pytest

from takt.data.sample_loader import load_sample_problem
from takt.engine.scenario import ScenarioRequest, run_scenario
from takt.engine.scheduler import solve


@pytest.fixture(scope="module")
def baseline():
    problem = load_sample_problem()
    return problem, solve(problem, time_limit_seconds=20)


def test_scenario_add_machines_improves_or_matches(baseline):
    problem, result = baseline
    wc = max(result.kpis["work_center_busy_hours"], key=result.kpis["work_center_busy_hours"].get)
    _, sc_result, payload = run_scenario(
        problem, result, ScenarioRequest(name="extra machine", add_machines={wc: 1}), default_time_limit=20
    )
    assert sc_result.status in ("OPTIMAL", "FEASIBLE")
    assert payload["applied"]["add_machines"] == {wc: 1}
    assert payload["scenario"]["total_tardiness_hours"] <= payload["baseline"]["total_tardiness_hours"]
    # baseline problem untouched
    assert all(w.machines == bw.machines for w, bw in zip(load_sample_problem().work_centers, problem.work_centers))


def test_scenario_rebalance_proposes_dates(baseline):
    problem, result = baseline
    _, sc_result, payload = run_scenario(
        problem, result, ScenarioRequest(name="balance", rebalance_due_dates=True, rebalance_buffer_days=2),
        default_time_limit=20,
    )
    late = [r for r in sc_result.orders if r.late]
    assert payload["date_proposals_total"] == len(late)
    for p in payload["date_proposals"]:
        assert p["proposed_due"] > p["current_due"] or p["slip_days"] >= 0


def test_scenario_due_date_change_and_unknown_warnings(baseline):
    problem, result = baseline
    order = problem.orders[0]
    new_due = order.due_date + timedelta(days=30)
    _, _, payload = run_scenario(
        problem,
        result,
        ScenarioRequest(
            name="move due",
            due_date_changes={order.id: new_due, "NOPE-999": datetime(2027, 1, 1)},
            add_machines={"NOT-A-WC": 2},
        ),
        default_time_limit=20,
    )
    assert payload["applied"]["due_date_changes"] == {order.id: new_due.date().isoformat()}
    assert any("NOPE-999" in w for w in payload["warnings"])
    assert any("NOT-A-WC" in w for w in payload["warnings"])
    # baseline due date unchanged
    assert problem.orders[0].due_date == order.due_date


def test_scenario_delay_po_pushes_gated_orders(baseline):
    from takt.models import ComponentInfo

    problem, result = baseline
    problem = problem.model_copy(deep=True)
    gated = problem.orders[0]
    covered = problem.orders[1]
    receipt = problem.horizon_start + timedelta(days=3)
    gated.components = [
        ComponentInfo(item_no="RAW-1", required_qty=100, on_hand=0, on_po=100,
                      next_receipt_date=receipt, next_receipt_qty=100, next_receipt_po="PO-7001")
    ]
    covered.components = [
        ComponentInfo(item_no="RAW-1", required_qty=10, on_hand=50, on_po=100,
                      next_receipt_date=receipt, next_receipt_qty=100, next_receipt_po="PO-7001")
    ]
    _, sc_result, payload = run_scenario(
        problem, result,
        ScenarioRequest(name="PO slip", delay_po={"PO-7001": 5, "PO-NOPE": 3}),
        default_time_limit=20,
    )
    assert sc_result.status in ("OPTIMAL", "FEASIBLE")
    assert payload["applied"]["delay_po"]["PO-7001"]["orders_pushed"] == [gated.id]
    assert any("PO-NOPE" in w for w in payload["warnings"])
    # gated order can't start before the delayed receipt
    starts = [op.start for op in sc_result.operations if op.order_id == gated.id]
    assert min(starts) >= receipt + timedelta(days=5)
