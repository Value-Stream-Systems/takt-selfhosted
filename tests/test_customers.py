from datetime import datetime

from takt.analysis.customers import customer_impact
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
            due_date=due,
            demand_links=[
                DemandLink(kind="sales", document_no="S-100", customer="ACME", quantity=10,
                           ship_date=ship, amount=50_000, tier="A"),
            ],
        ),
        ProductionOrder(
            id="REL-2",
            due_date=due,
            demand_links=[
                DemandLink(kind="sales", document_no="S-100", customer="ACME", quantity=5,
                           ship_date=ship, amount=20_000, tier="A"),
                DemandLink(kind="sales", document_no="S-200", customer="BETA", quantity=2,
                           amount=5_000, tier="C"),
            ],
        ),
        ProductionOrder(id="REL-3", due_date=due,
                        demand_links=[DemandLink(kind="transfer", document_no="T-1")]),
    ]
    problem = SchedulingProblem(horizon_start=datetime(2026, 10, 1), orders=orders)
    results = [
        OrderResult(order_id="REL-1", due_date=due, completion=datetime(2026, 11, 9),
                    tardiness_minutes=600, late=True),
        OrderResult(order_id="REL-2", due_date=due, completion=datetime(2026, 10, 20), late=False),
        OrderResult(order_id="REL-3", due_date=due, completion=datetime(2026, 12, 1),
                    tardiness_minutes=900, late=True),
    ]
    result = ScheduleResult(status="FEASIBLE", horizon_start=problem.horizon_start, orders=results)
    return problem, result


def test_customer_rollup():
    problem, result = _problem_and_result()
    ci = customer_impact(problem, result)
    s = ci["summary"]
    assert s["customers_total"] == 2
    assert s["sales_orders_total"] == 2
    assert s["sales_orders_late"] == 1  # only S-100 is fed by a late order
    assert s["customers_affected"] == 1
    assert s["revenue_at_risk"] == 50_000  # late REL-1 only; on-time REL-2 lines excluded
    acme = next(c for c in ci["customers"] if c["customer"] == "ACME")
    assert acme["tier"] == "A"
    assert acme["sales_orders"] == 1 and acme["late_sales_orders"] == 1
    # slip measured against ship date: Nov 9 completion vs Oct 30 ship = 10 days
    assert acme["worst_slip_days"] == 10
    beta = next(c for c in ci["customers"] if c["customer"] == "BETA")
    assert beta["revenue_at_risk"] == 0 and beta["late_sales_orders"] == 0


def test_late_sales_order_detail():
    problem, result = _problem_and_result()
    ci = customer_impact(problem, result)
    assert len(ci["late_sales_orders"]) == 1
    so = ci["late_sales_orders"][0]
    assert so["sales_order"] == "S-100"
    assert so["revenue"] == 70_000  # both feeding orders' lines
    assert so["slip_days"] == 10
    assert so["projected"] == "2026-11-09"
    assert set(so["orders"]) == {"REL-1", "REL-2"}


def test_no_pegging_is_empty():
    problem, result = _problem_and_result()
    for o in problem.orders:
        o.demand_links = []
    ci = customer_impact(problem, result)
    assert ci["summary"]["sales_orders_total"] == 0
    assert ci["customers"] == [] and ci["late_sales_orders"] == []
