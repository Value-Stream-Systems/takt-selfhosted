"""Planner decision support: bottlenecks, queue time, material gating,
lateness root causes, weekly load vs. capacity.

Everything is computed from the solved schedule + the problem it came from,
so the numbers reflect the *finite-capacity* plan, not infinite-capacity MRP.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta

from ..models import ScheduleResult, SchedulingProblem
from .customers import customer_impact
from .dimensions import dimension_codes

_WEEKS = 12
_TOP_WCS = 10


def compute_insights(problem: SchedulingProblem, result: ScheduleResult) -> dict:
    horizon = result.horizon_start
    cal = problem.calendar
    weekly_cap_per_machine = cal.shift_hours * len(cal.work_days)

    orders_by_id = {o.id: o for o in problem.orders}
    order_results = {r.order_id: r for r in result.orders}
    sched_by_op = {op.operation_id: op for op in result.operations}
    wc_by_id = {w.id: w for w in problem.work_centers}

    # ---- per-work-center stats: busy, queue, orders flowing through ----
    wc_stats: dict[str, dict] = defaultdict(
        lambda: {
            "busy_hours": 0.0,
            "queue_hours": 0.0,
            "ops": 0,
            "orders": set(),
            "late_orders": set(),
            "late_tardiness_hours": 0.0,
        }
    )
    for order in problem.orders:
        res = order_results.get(order.id)
        avail = max(order.release_date or horizon, horizon)
        for op in sorted(order.operations, key=lambda o: o.sequence):
            sop = sched_by_op.get(op.id)
            if sop is None:
                continue
            s = wc_stats[sop.work_center_id]
            s["busy_hours"] += (op.setup_minutes + op.run_minutes) / 60.0
            s["queue_hours"] += max((sop.start - avail).total_seconds() / 3600.0, 0.0)
            s["ops"] += 1
            s["orders"].add(order.id)
            if res and res.late:
                s["late_orders"].add(order.id)
                s["late_tardiness_hours"] += res.tardiness_minutes / 60.0
            avail = sop.end

    util = result.kpis.get("work_center_utilization_pct", {})
    bottlenecks = []
    for wc_id, s in wc_stats.items():
        wc = wc_by_id.get(wc_id)
        bottlenecks.append(
            {
                "work_center": wc_id,
                "dimensions": wc.dimensions if wc else {},
                "machines": wc.machines if wc else 1,
                "cal_hours_week": (
                    round((wc.daily_hours or 0) * (wc.days_week or 0), 1)
                    if wc and wc.daily_hours is not None
                    else None
                ),
                "utilization_pct": util.get(wc_id, 0.0),
                "busy_hours": round(s["busy_hours"], 1),
                "queue_hours": round(s["queue_hours"], 1),
                "avg_queue_days": round(s["queue_hours"] / s["ops"] / 24.0, 1) if s["ops"] else 0.0,
                "operations": s["ops"],
                "orders_through": len(s["orders"]),
                "late_orders_through": len(s["late_orders"]),
                "tardiness_through_hours": round(s["late_tardiness_hours"], 0),
            }
        )
    bottlenecks.sort(key=lambda b: (-b["utilization_pct"], -b["queue_hours"]))

    # ---- weekly load vs capacity for the top work centers ----
    top_wcs = [b["work_center"] for b in bottlenecks[:_TOP_WCS]]
    week0 = (horizon - timedelta(days=horizon.weekday())).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    load: dict[str, list[float]] = {wc: [0.0] * _WEEKS for wc in top_wcs}
    for op in result.operations:
        if op.work_center_id not in load:
            continue
        idx = int((op.start - week0).days // 7)
        if 0 <= idx < _WEEKS:
            load[op.work_center_id][idx] += (op.setup_minutes + op.run_minutes) / 60.0
    weekly_load = []
    for wc_id in top_wcs:
        wc = wc_by_id.get(wc_id)
        if wc and wc.daily_hours and wc.days_week:
            cap = wc.daily_hours * wc.days_week * wc.machines
        else:
            cap = weekly_cap_per_machine * (wc.machines if wc else 1)
        weekly_load.append(
            {
                "work_center": wc_id,
                "dimensions": wc.dimensions if wc else {},
                "weekly_capacity_hours": round(cap, 0),
                "weeks": [
                    {
                        "week_start": (week0 + timedelta(days=7 * i)).date().isoformat(),
                        "load_hours": round(h, 1),
                        "load_pct": round(h / cap * 100.0, 0) if cap else 0.0,
                    }
                    for i, h in enumerate(load[wc_id])
                ],
            }
        )

    # ---- lateness root causes ----
    causes = {"past_due_backlog": [], "material": [], "capacity": []}
    for r in result.orders:
        if not r.late:
            continue
        order = orders_by_id.get(r.order_id)
        if r.due_date <= horizon:
            causes["past_due_backlog"].append(r)
        elif order and order.release_date and order.release_date > horizon:
            work_days = sum(o.total_minutes for o in order.operations) / 60.0 / cal.shift_hours
            if order.release_date + timedelta(days=work_days) >= r.due_date:
                causes["material"].append(r)
            else:
                causes["capacity"].append(r)
        else:
            causes["capacity"].append(r)
    lateness = {
        k: {
            "orders": len(v),
            "tardiness_hours": round(sum(r.tardiness_minutes for r in v) / 60.0, 0),
            "order_ids": sorted(r.order_id for r in v),
        }
        for k, v in causes.items()
    }

    worst = sorted(
        (r for r in result.orders if r.late),
        key=lambda r: -r.tardiness_minutes,
    )[:20]
    consumers: dict[str, list[str]] = defaultdict(list)
    for o in problem.orders:
        for p in o.predecessor_order_ids:
            consumers[p].append(o.id)
    worst_orders = []
    for r in worst:
        order = orders_by_id.get(r.order_id)
        cause = next((k for k, v in causes.items() if r in v), "capacity")
        gates = order.material_gates if order else []
        # downstream closure: orders consuming this output + customers/SOs they serve
        feeds: set[str] = set()
        frontier = [r.order_id]
        while frontier:
            for nxt in consumers.get(frontier.pop(), []):
                if nxt not in feeds:
                    feeds.add(nxt)
                    frontier.append(nxt)
        custs: set[str] = set()
        sales_docs: set[str] = set()
        for oid in {r.order_id, *feeds}:
            for d in orders_by_id[oid].demand_links:
                if d.kind == "prod_order":
                    continue
                if d.customer:
                    custs.add(d.customer)
                sales_docs.add(d.document_no)
        worst_orders.append(
            {
                "order_id": r.order_id,
                "item_no": r.item_no,
                "due": r.due_date.date().isoformat(),
                "completes": r.completion.date().isoformat(),
                "tardiness_days": round(r.tardiness_minutes / 60.0 / 24.0, 1),
                "cause": cause,
                "gating_items": sorted({g.item_no for g in gates})[:3],
                "feeds_orders": sorted(feeds),
                "customers": sorted(custs),
                "sales_orders": sorted(sales_docs),
            }
        )

    # ---- material gating: which purchased items block the most work ----
    item_supply: dict[str, dict] = {}
    for order in problem.orders:
        for c in order.components:
            item_supply.setdefault(
                c.item_no,
                {
                    "description": c.description,
                    "on_hand": c.on_hand,
                    "on_po": c.on_po,
                    "next_receipt": c.next_receipt_date.date().isoformat() if c.next_receipt_date else None,
                    "next_po": c.next_receipt_po,
                    "lead_days": c.lead_days,
                },
            )
    item_gates: dict[str, dict] = defaultdict(
        lambda: {"orders": set(), "late_orders": set(), "max_ready": None, "reasons": set(), "qty_short": 0.0}
    )
    for order in problem.orders:
        res = order_results.get(order.id)
        for g in order.material_gates:
            ig = item_gates[g.item_no]
            ig["orders"].add(order.id)
            if res and res.late:
                ig["late_orders"].add(order.id)
            ig["reasons"].add(g.reason)
            ig["qty_short"] += g.qty_short
            if ig["max_ready"] is None or g.ready > ig["max_ready"]:
                ig["max_ready"] = g.ready
    material_gates = sorted(
        (
            {
                "item_no": item,
                "orders_blocked": len(ig["orders"]),
                "late_orders_blocked": len(ig["late_orders"]),
                "ready": ig["max_ready"].date().isoformat() if ig["max_ready"] else None,
                "wait_days": round((ig["max_ready"] - horizon).days, 0) if ig["max_ready"] else 0,
                "reason": "needs purchase" if "lead_time" in ig["reasons"] else "awaiting PO receipt",
                "qty_short": round(ig["qty_short"], 1),
                **{
                    k: item_supply.get(item, {}).get(k)
                    for k in ("description", "on_hand", "on_po", "next_receipt", "next_po", "lead_days")
                },
            }
            for item, ig in item_gates.items()
        ),
        key=lambda x: (-x["orders_blocked"], -x["wait_days"]),
    )[:25]

    gated_orders = [o for o in problem.orders if o.release_date and o.release_date > horizon]

    # ---- demand nothing is supplying: not stock, not reservations, not production ----
    unsupplied_lines = []
    for s in problem.open_sales:
        if s.unsupplied_qty <= 1e-6:
            continue
        rev = s.amount * (s.unsupplied_qty / s.outstanding_qty) if s.outstanding_qty else 0.0
        unsupplied_lines.append(
            {
                "sales_order": s.document_no,
                "line_no": s.line_no,
                "customer": s.customer,
                "tier": s.tier,
                "item_no": s.item_no,
                "description": s.description,
                "ship": s.ship_date.date().isoformat() if s.ship_date else None,
                "days_until_ship": (s.ship_date.date() - horizon.date()).days if s.ship_date else None,
                "outstanding_qty": round(s.outstanding_qty, 1),
                "unsupplied_qty": round(s.unsupplied_qty, 1),
                "revenue_at_risk": round(rev, 2),
            }
        )
    unsupplied_lines.sort(key=lambda r: (r["ship"] or "9999-12-31", -r["revenue_at_risk"]))
    unsupplied_demand = {
        "summary": {
            "lines": len(unsupplied_lines),
            "sales_orders": len({r["sales_order"] for r in unsupplied_lines}),
            "customers": len({r["customer"] for r in unsupplied_lines if r["customer"]}),
            "revenue": round(sum(r["revenue_at_risk"] for r in unsupplied_lines), 2),
        },
        "lines": unsupplied_lines[:300],
    }

    return {
        "generated_at": datetime.now().isoformat(),
        "horizon_start": horizon.isoformat(),
        "summary": {
            "orders_total": len(result.orders),
            "orders_late": sum(1 for r in result.orders if r.late),
            "orders_material_gated": len(gated_orders),
            "items_gating": len(item_gates),
            "top_bottleneck": bottlenecks[0]["work_center"] if bottlenecks else None,
        },
        "lateness_causes": lateness,
        "material_gated_order_ids": sorted(o.id for o in gated_orders),
        "wc_dimensions": dimension_codes(problem),
        "bottlenecks": bottlenecks[:20],
        "weekly_load": weekly_load,
        "material_gates": material_gates,
        "worst_orders": worst_orders,
        "customer_impact": customer_impact(problem, result),
        "unsupplied_demand": unsupplied_demand,
    }
