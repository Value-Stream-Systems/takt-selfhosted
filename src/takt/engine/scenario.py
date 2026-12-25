"""What-if scenario solves: copy the live problem, apply overrides, re-solve,
and diff against the baseline. Powers the AI copilot planner."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

from pydantic import BaseModel, Field

from ..analysis.customers import customer_impact
from ..models import ScheduleResult, SchedulingProblem
from .scheduler import solve
from .strategies import STRATEGIES, apply_strategy


class ScenarioRequest(BaseModel):
    name: str = "What-if scenario"
    strategy: Optional[str] = None  # re-prioritize; default keeps baseline weights
    add_machines: dict[str, int] = Field(default_factory=dict)  # wc -> extra machines
    add_saturday: bool = False
    add_sunday: bool = False
    shift_hours: Optional[float] = None  # plant hours/day override
    priority_orders: list[str] = Field(default_factory=list)
    priority_weight: int = 50
    due_date_changes: dict[str, datetime] = Field(default_factory=dict)
    delay_po: dict[str, int] = Field(default_factory=dict)  # purchase order no -> days late
    rebalance_due_dates: bool = False  # propose achievable demand dates for late orders
    rebalance_buffer_days: int = 2
    apply: bool = False  # promote the scenario to the live board
    time_limit_seconds: Optional[int] = None


def _match_work_center(problem: SchedulingProblem, key: str) -> Optional[str]:
    low = key.strip().lower()
    for wc in problem.work_centers:
        if wc.id.lower() == low or wc.name.lower() == low:
            return wc.id
    for wc in problem.work_centers:  # lenient: substring match
        if low in wc.id.lower() or (wc.name and low in wc.name.lower()):
            return wc.id
    return None


def run_scenario(
    baseline_problem: SchedulingProblem,
    baseline_result: ScheduleResult,
    req: ScenarioRequest,
    default_time_limit: int = 60,
    pins: Optional[dict[str, dict]] = None,
) -> tuple[SchedulingProblem, ScheduleResult, dict]:
    """Solve a modified copy of the problem and return (problem, result, payload).

    `pins` is the planner's locked work-center lineup: a what-if keeps it, so
    the scenario is compared against the plan the floor is actually running."""
    problem = baseline_problem.model_copy(deep=True)
    applied: dict = {}
    warnings: list[str] = []

    if req.strategy:
        if req.strategy not in STRATEGIES:
            warnings.append(f"unknown strategy '{req.strategy}' ignored")
        else:
            apply_strategy(problem, req.strategy)
            applied["strategy"] = req.strategy

    resolved_machines: dict[str, int] = {}
    for key, extra in req.add_machines.items():
        wc_id = _match_work_center(problem, key)
        if wc_id is None:
            warnings.append(f"work center '{key}' not found")
            continue
        wc = next(w for w in problem.work_centers if w.id == wc_id)
        wc.machines = max(wc.machines, 1) + int(extra)
        resolved_machines[wc_id] = int(extra)
    if resolved_machines:
        applied["add_machines"] = resolved_machines

    cal = problem.calendar
    if req.add_saturday and 5 not in cal.work_days:
        cal.work_days = sorted([*cal.work_days, 5])
        applied["add_saturday"] = True
    if req.add_sunday and 6 not in cal.work_days:
        cal.work_days = sorted([*cal.work_days, 6])
        applied["add_sunday"] = True
    if req.shift_hours and req.shift_hours > 0:
        cal.shift_hours = float(req.shift_hours)
        applied["shift_hours"] = float(req.shift_hours)

    order_by_id = {o.id: o for o in problem.orders}
    boosted = []
    for oid in req.priority_orders:
        order = order_by_id.get(oid.strip())
        if order is None:
            warnings.append(f"order '{oid}' not found")
            continue
        order.weight = max(order.weight, req.priority_weight)
        boosted.append(order.id)
    if boosted:
        applied["priority_orders"] = boosted

    due_changed = {}
    for oid, new_due in req.due_date_changes.items():
        order = order_by_id.get(oid.strip())
        if order is None:
            warnings.append(f"order '{oid}' not found")
            continue
        order.due_date = new_due
        due_changed[order.id] = new_due.date().isoformat()
    if due_changed:
        applied["due_date_changes"] = due_changed

    po_delayed: dict[str, dict] = {}
    for po_no, days in req.delay_po.items():
        pno = po_no.strip().lower()
        dd = int(days)
        pushed: list[str] = []
        for order in problem.orders:
            for comp in order.components:
                if not comp.next_receipt_po or comp.next_receipt_po.strip().lower() != pno:
                    continue
                if comp.on_hand >= comp.required_qty:
                    continue  # stock already covers this order; PO slip doesn't gate it
                base = comp.next_receipt_date or order.release_date or problem.horizon_start
                new_release = base + timedelta(days=dd)
                if order.release_date is None or new_release > order.release_date:
                    order.release_date = new_release
                    pushed.append(order.id)
                break
        if pushed:
            po_delayed[po_no] = {"days": dd, "orders_pushed": sorted(set(pushed))}
        else:
            warnings.append(
                f"purchase order '{po_no}' does not gate any open production order "
                "(no uncovered component expects it)"
            )
    if po_delayed:
        applied["delay_po"] = po_delayed

    result = solve(problem, time_limit_seconds=req.time_limit_seconds or default_time_limit, pins=pins)
    result.kpis["strategy"] = applied.get("strategy", baseline_result.kpis.get("strategy", "due"))
    result.kpis["scenario"] = req.name

    base_kpis = baseline_result.kpis
    kpis = result.kpis

    def _d(key: str) -> Optional[float]:
        a, b = base_kpis.get(key), kpis.get(key)
        return round(b - a, 1) if isinstance(a, (int, float)) and isinstance(b, (int, float)) else None

    makespan_delta_days = None
    if base_kpis.get("makespan_end") and kpis.get("makespan_end"):
        makespan_delta_days = round(
            (datetime.fromisoformat(kpis["makespan_end"]) - datetime.fromisoformat(base_kpis["makespan_end"])).days
        )

    date_proposals = []
    if req.rebalance_due_dates:
        buffer = timedelta(days=req.rebalance_buffer_days)
        for r in sorted(result.orders, key=lambda r: -r.tardiness_minutes):
            if not r.late:
                continue
            order = order_by_id.get(r.order_id)
            sales = next((d for d in (order.demand_links if order else []) if d.kind == "sales"), None)
            proposed = (r.completion + buffer).date()
            date_proposals.append(
                {
                    "order_id": r.order_id,
                    "item_no": r.item_no,
                    "sales_order": sales.document_no if sales else "",
                    "customer": sales.customer if sales else "",
                    "current_due": r.due_date.date().isoformat(),
                    "proposed_due": proposed.isoformat(),
                    "slip_days": (proposed - r.due_date.date()).days,
                }
            )

    # ---- customer / sales order effect of the scenario ----
    base_ci = customer_impact(baseline_problem, baseline_result)
    sc_ci = customer_impact(problem, result)
    customer_delta = None
    if base_ci["summary"]["sales_orders_total"] > 0:
        base_risk = {c["customer"]: c["revenue_at_risk"] for c in base_ci["customers"]}
        sc_risk = {c["customer"]: c["revenue_at_risk"] for c in sc_ci["customers"]}
        movers = []
        for cust in set(base_risk) | set(sc_risk):
            d = sc_risk.get(cust, 0.0) - base_risk.get(cust, 0.0)
            if abs(d) >= 1:
                movers.append(
                    {
                        "customer": cust,
                        "before": base_risk.get(cust, 0.0),
                        "after": sc_risk.get(cust, 0.0),
                        "delta": round(d, 0),
                    }
                )
        movers.sort(key=lambda m: m["delta"])  # biggest de-risking first
        customer_delta = {
            "baseline": base_ci["summary"],
            "scenario": sc_ci["summary"],
            "customers_improved": sum(1 for m in movers if m["delta"] < 0),
            "customers_worsened": sum(1 for m in movers if m["delta"] > 0),
            "revenue_derisked": round(
                base_ci["summary"]["revenue_at_risk"] - sc_ci["summary"]["revenue_at_risk"], 0
            ),
            "top_movers": movers[:8],
        }

    payload = {
        "name": req.name,
        "status": result.status,
        "applied": applied,
        "warnings": warnings,
        "baseline": {
            "orders_late": base_kpis.get("orders_late"),
            "total_tardiness_hours": base_kpis.get("total_tardiness_hours"),
            "makespan_end": base_kpis.get("makespan_end"),
        },
        "scenario": {
            "orders_late": kpis.get("orders_late"),
            "total_tardiness_hours": kpis.get("total_tardiness_hours"),
            "makespan_end": kpis.get("makespan_end"),
        },
        "delta": {
            "orders_late": _d("orders_late"),
            "total_tardiness_hours": _d("total_tardiness_hours"),
            "makespan_days": makespan_delta_days,
        },
        "date_proposals": date_proposals,
        "date_proposals_total": len(date_proposals),
        "customer_impact": customer_delta,
        "request": req.model_dump(mode="json", exclude={"apply"}),
        "applied_to_board": False,
    }
    return problem, result, payload
