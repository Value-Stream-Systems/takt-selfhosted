"""Work-center dimensions (NAV default dimensions such as FACILITY): codes and roll-ups."""
from __future__ import annotations

from ..models import ScheduleResult, SchedulingProblem


def dimension_codes(problem: SchedulingProblem) -> list[str]:
    """Dimension codes carried by work centers that have work routed to them."""
    used = {op.work_center_id for o in problem.orders for op in o.operations}
    return sorted({code for wc in problem.work_centers if wc.id in used for code in wc.dimensions})


def dimension_rollup(problem: SchedulingProblem, result: ScheduleResult) -> dict[str, dict[str, dict]]:
    """Scheduled load and late orders per dimension value: code -> value -> totals."""
    dims = {wc.id: wc.dimensions for wc in problem.work_centers}
    late = {r.order_id for r in result.orders if r.late}
    acc: dict[tuple[str, str], dict] = {}
    for op in result.operations:
        for code, value in dims.get(op.work_center_id, {}).items():
            a = acc.setdefault((code, value), {"wcs": set(), "ops": 0, "hours": 0.0, "late": set()})
            a["wcs"].add(op.work_center_id)
            a["ops"] += 1
            a["hours"] += (op.setup_minutes + op.run_minutes) / 60.0
            if op.order_id in late:
                a["late"].add(op.order_id)
    out: dict[str, dict[str, dict]] = {}
    for (code, value), a in sorted(acc.items()):
        out.setdefault(code, {})[value] = {
            "work_centers": sorted(a["wcs"]),
            "operations": a["ops"],
            "scheduled_hours": round(a["hours"], 1),
            "late_orders": len(a["late"]),
        }
    return out
