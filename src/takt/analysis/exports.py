"""Exportable sales-line date changes implied by the optimized schedule."""
from __future__ import annotations

import csv
import io
import re
from datetime import timedelta

from ..models import ScheduleResult, SchedulingProblem
from .dimensions import dimension_codes

COLUMNS = [
    "sales_order",
    "line_no",
    "customer",
    "tier",
    "item_no",
    "prod_order",
    "quantity",
    "revenue",
    "current_promise",
    "projected_completion",
    "proposed_promise",
    "slip_days",
]


def sales_date_changes(
    problem: SchedulingProblem, result: ScheduleResult, buffer_days: int = 2
) -> list[dict]:
    """One row per sales line whose promised ship date the plan cannot meet.

    Promise falls back to the production order due date when the line has no
    ship date. Proposed = projected completion + buffer. Lines the plan already
    meets are omitted. Each work-center dimension adds a wc_<code> column listing
    the values of the work centers on the production order's routing.
    """
    res_by_id = {r.order_id: r for r in result.orders}
    wc_dims = {wc.id: wc.dimensions for wc in problem.work_centers}
    dim_cols = {code: "wc_" + re.sub(r"[^a-z0-9]+", "_", code.lower()) for code in dimension_codes(problem)}
    rows: list[dict] = []
    for order in problem.orders:
        r = res_by_id.get(order.id)
        if r is None:
            continue
        completion = r.completion.date()
        routing_dims = {
            col: "; ".join(
                dict.fromkeys(
                    v for op in order.operations if (v := wc_dims.get(op.work_center_id, {}).get(code))
                )
            )
            for code, col in dim_cols.items()
        }
        for d in order.demand_links:
            if d.kind != "sales":
                continue
            promised = (d.ship_date or r.due_date).date()
            slip = (completion - promised).days
            if slip <= 0:
                continue
            rows.append(
                {
                    "sales_order": d.document_no,
                    "line_no": d.line_no,
                    "customer": d.customer,
                    "tier": d.tier,
                    "item_no": order.item_no,
                    "prod_order": order.id,
                    "quantity": round(d.quantity, 2),
                    "revenue": round(d.amount, 2),
                    "current_promise": promised.isoformat(),
                    "projected_completion": completion.isoformat(),
                    "proposed_promise": (completion + timedelta(days=buffer_days)).isoformat(),
                    "slip_days": slip,
                    **routing_dims,
                }
            )
    rows.sort(key=lambda x: (x["sales_order"], x["line_no"]))
    return rows


def to_csv(rows: list[dict]) -> str:
    buf = io.StringIO()
    extra = [k for k in (rows[0] if rows else {}) if k not in COLUMNS]
    writer = csv.DictWriter(buf, fieldnames=COLUMNS + extra, lineterminator="\r\n")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue()
