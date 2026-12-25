"""Roll schedule lateness up to sales orders and customers (revenue at risk)."""
from __future__ import annotations

from ..models import ScheduleResult, SchedulingProblem


def customer_impact(problem: SchedulingProblem, result: ScheduleResult) -> dict:
    """Aggregate per-customer and per-sales-order effect of the current schedule.

    An order is counted against every sales line it feeds; slip is measured
    against the sales line ship date when present, else the order due date.
    """
    res_by_id = {r.order_id: r for r in result.orders}
    customers: dict[str, dict] = {}
    sales_orders: dict[str, dict] = {}

    for order in problem.orders:
        r = res_by_id.get(order.id)
        if r is None:
            continue
        for d in order.demand_links:
            if d.kind != "sales":
                continue
            cust = d.customer or "Unknown"
            promised = (d.ship_date or r.due_date).date()
            slip = max((r.completion.date() - promised).days, 0)
            # late for the CUSTOMER = completion past the promised ship date
            # (an order can be late vs its internal due date yet still make the ship date)
            late = slip > 0

            c = customers.setdefault(
                cust,
                {
                    "customer": cust,
                    "tier": d.tier,
                    "sales_orders": set(),
                    "late_sales_orders": set(),
                    "orders": set(),
                    "late_orders": set(),
                    "revenue": 0.0,
                    "revenue_at_risk": 0.0,
                    "worst_slip_days": 0,
                },
            )
            if d.tier and not c["tier"]:
                c["tier"] = d.tier
            c["sales_orders"].add(d.document_no)
            c["orders"].add(order.id)
            c["revenue"] += d.amount
            if late:
                c["late_sales_orders"].add(d.document_no)
                c["late_orders"].add(order.id)
                c["revenue_at_risk"] += d.amount
                c["worst_slip_days"] = max(c["worst_slip_days"], slip)

            so = sales_orders.setdefault(
                d.document_no,
                {
                    "sales_order": d.document_no,
                    "customer": cust,
                    "tier": d.tier,
                    "ship": d.ship_date.date().isoformat() if d.ship_date else None,
                    "projected": None,
                    "slip_days": 0,
                    "revenue": 0.0,
                    "orders": [],
                    "late": False,
                },
            )
            so["revenue"] += d.amount
            so["orders"].append(order.id)
            projected = r.completion.date().isoformat()
            if so["projected"] is None or projected > so["projected"]:
                so["projected"] = projected
            if late:
                so["late"] = True
                so["slip_days"] = max(so["slip_days"], slip)

    customer_rows = sorted(
        (
            {
                "customer": c["customer"],
                "tier": c["tier"],
                "sales_orders": len(c["sales_orders"]),
                "late_sales_orders": len(c["late_sales_orders"]),
                "orders": len(c["orders"]),
                "late_orders": len(c["late_orders"]),
                "revenue": round(c["revenue"], 0),
                "revenue_at_risk": round(c["revenue_at_risk"], 0),
                "worst_slip_days": c["worst_slip_days"],
            }
            for c in customers.values()
        ),
        key=lambda x: (-x["revenue_at_risk"], -x["late_sales_orders"]),
    )
    late_sos = sorted(
        (
            {**so, "revenue": round(so["revenue"], 0), "orders": so["orders"][:8]}
            for so in sales_orders.values()
            if so["late"]
        ),
        key=lambda x: (-x["revenue"], -x["slip_days"]),
    )
    return {
        "summary": {
            "customers_total": len(customers),
            "customers_affected": sum(1 for c in customers.values() if c["late_sales_orders"]),
            "sales_orders_total": len(sales_orders),
            "sales_orders_late": len(late_sos),
            "revenue_total": round(sum(c["revenue"] for c in customers.values()), 0),
            "revenue_at_risk": round(sum(c["revenue_at_risk"] for c in customers.values()), 0),
        },
        "customers": customer_rows[:40],
        "late_sales_orders": [{k: v for k, v in so.items() if k != "late"} for so in late_sos[:80]],
    }
