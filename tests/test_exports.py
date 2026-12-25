from datetime import datetime

from takt.analysis.exports import sales_date_changes, to_csv
from takt.models import (
    DemandLink,
    OrderResult,
    ProductionOrder,
    ScheduleResult,
    SchedulingProblem,
)


def _problem_and_result():
    due = datetime(2026, 11, 2)
    ship = datetime(2026, 10, 30)
    orders = [
        ProductionOrder(
            id="REL-1",
            item_no="ITEM-A",
            due_date=due,
            demand_links=[
                DemandLink(kind="sales", document_no="S-100", line_no=10000, customer="ACME",
                           quantity=10, ship_date=ship, amount=50_000, tier="A"),
                DemandLink(kind="transfer", document_no="T-1"),
            ],
        ),
        ProductionOrder(
            id="REL-2",
            item_no="ITEM-B",
            due_date=due,
            demand_links=[
                # on-time line: completion before ship date -> excluded
                DemandLink(kind="sales", document_no="S-200", line_no=20000, customer="BETA",
                           quantity=5, ship_date=ship, amount=20_000),
            ],
        ),
        ProductionOrder(
            id="REL-3",
            item_no="ITEM-C",
            due_date=due,
            demand_links=[
                # no ship date -> falls back to order due date
                DemandLink(kind="sales", document_no="S-100", line_no=20000, customer="ACME",
                           quantity=2, amount=5_000, tier="A"),
            ],
        ),
    ]
    problem = SchedulingProblem(horizon_start=datetime(2026, 10, 1), orders=orders)
    results = [
        OrderResult(order_id="REL-1", due_date=due, completion=datetime(2026, 11, 9),
                    tardiness_minutes=600, late=True),
        OrderResult(order_id="REL-2", due_date=due, completion=datetime(2026, 10, 20), late=False),
        OrderResult(order_id="REL-3", due_date=due, completion=datetime(2026, 11, 5),
                    tardiness_minutes=300, late=True),
    ]
    result = ScheduleResult(status="FEASIBLE", horizon_start=problem.horizon_start, orders=results)
    return problem, result


def test_sales_date_changes_rows():
    problem, result = _problem_and_result()
    rows = sales_date_changes(problem, result, buffer_days=2)
    assert [(r["sales_order"], r["line_no"]) for r in rows] == [("S-100", 10000), ("S-100", 20000)]

    r1 = rows[0]
    assert r1["prod_order"] == "REL-1"
    assert r1["item_no"] == "ITEM-A"
    assert r1["current_promise"] == "2026-10-30"
    assert r1["projected_completion"] == "2026-11-09"
    assert r1["proposed_promise"] == "2026-11-11"  # completion + 2-day buffer
    assert r1["slip_days"] == 10

    r2 = rows[1]  # no ship date: promise falls back to the order due date
    assert r2["current_promise"] == "2026-11-02"
    assert r2["slip_days"] == 3


def test_sales_date_changes_csv():
    problem, result = _problem_and_result()
    csv_text = to_csv(sales_date_changes(problem, result))
    lines = csv_text.strip().splitlines()
    assert lines[0].startswith("sales_order,line_no,customer,tier,item_no,prod_order")
    assert len(lines) == 3  # header + 2 late lines
    assert "S-100,10000,ACME,A,ITEM-A,REL-1" in lines[1]
