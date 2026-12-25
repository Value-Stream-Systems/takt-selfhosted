"""Insights analytics on a small solved problem."""
from datetime import datetime, timedelta

from takt.analysis import compute_insights
from takt.data.materials import ComponentDemand, SupplySchedule, compute_release_dates
from takt.engine.scheduler import solve
from takt.models import (
    Operation,
    PlantCalendar,
    ProductionOrder,
    SchedulingProblem,
    WorkCenter,
)

HORIZON = datetime(2026, 10, 26, 6, 0)  # a Monday 06:00


def _problem() -> SchedulingProblem:
    orders = [
        ProductionOrder(
            id="PO-A",
            item_no="FG-1",
            due_date=HORIZON + timedelta(days=2),
            operations=[
                Operation(id="A-10", order_id="PO-A", sequence=1, work_center_id="PRESS",
                          setup_minutes=30, run_minutes=300),
                Operation(id="A-20", order_id="PO-A", sequence=2, work_center_id="PACK",
                          setup_minutes=10, run_minutes=60),
            ],
        ),
        ProductionOrder(
            id="PO-B",
            item_no="FG-2",
            due_date=HORIZON + timedelta(days=1),
            operations=[
                Operation(id="B-10", order_id="PO-B", sequence=1, work_center_id="PRESS",
                          setup_minutes=30, run_minutes=300),
            ],
        ),
    ]
    demands = [ComponentDemand(order_id="PO-A", item_no="RM-1", qty=100)]
    supply = {"RM-1": SupplySchedule(on_hand=0, receipts=[(HORIZON + timedelta(days=5), 100)])}
    compute_release_dates(orders, demands, supply, HORIZON)
    return SchedulingProblem(
        horizon_start=HORIZON,
        calendar=PlantCalendar(),
        work_centers=[WorkCenter(id="PRESS"), WorkCenter(id="PACK")],
        orders=orders,
    )


def test_material_gate_recorded():
    problem = _problem()
    order_a = next(o for o in problem.orders if o.id == "PO-A")
    assert order_a.release_date == HORIZON + timedelta(days=5)
    assert len(order_a.material_gates) == 1
    gate = order_a.material_gates[0]
    assert gate.item_no == "RM-1"
    assert gate.reason == "po_receipt"


def test_insights_structure_and_causes():
    problem = _problem()
    result = solve(problem, time_limit_seconds=5)
    insights = compute_insights(problem, result)

    assert insights["summary"]["orders_total"] == 2
    assert insights["summary"]["orders_material_gated"] == 1

    wcs = {b["work_center"] for b in insights["bottlenecks"]}
    assert {"PRESS", "PACK"} <= wcs

    # PO-A is late because its material arrives after its due date
    late_a = next(w for w in insights["worst_orders"] if w["order_id"] == "PO-A")
    assert late_a["cause"] == "material"
    assert late_a["gating_items"] == ["RM-1"]

    gates = insights["material_gates"]
    assert gates[0]["item_no"] == "RM-1"
    assert gates[0]["orders_blocked"] == 1

    assert len(insights["weekly_load"][0]["weeks"]) == 12
