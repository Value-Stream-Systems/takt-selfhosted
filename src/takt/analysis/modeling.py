"""Modeling & data-quality suggestions: tells planners which data gaps and
model simplifications are degrading schedule fidelity, with concrete fixes.

Rules run on the loaded problem (any source) plus the solved result when
available, so the advice always reflects the data actually being scheduled.
"""
from __future__ import annotations

from datetime import datetime

from ..models import ScheduleResult, SchedulingProblem

_SEVERITY_PENALTY = {"high": 18, "medium": 8, "info": 0}
_UTIL_SUSPECT_PCT = 85.0


def _pct(part: int, whole: int) -> float:
    return round(part / whole * 100.0, 1) if whole else 0.0


def compute_modeling_suggestions(
    problem: SchedulingProblem, result: ScheduleResult | None = None
) -> dict:
    horizon = problem.horizon_start
    orders = problem.orders
    n_orders = len(orders)
    suggestions: list[dict] = []

    def add(
        id: str,
        severity: str,
        category: str,
        title: str,
        detail: str,
        recommendation: str,
        count: int = 0,
        total: int = 0,
        examples: list[str] | None = None,
    ) -> None:
        suggestions.append(
            {
                "id": id,
                "severity": severity,
                "category": category,
                "title": title,
                "detail": detail,
                "recommendation": recommendation,
                "count": count,
                "total": total,
                "pct": _pct(count, total),
                "examples": (examples or [])[:5],
            }
        )

    # ---- stale released orders ----
    past_due = [o for o in orders if o.due_date < horizon]
    if past_due:
        oldest = min(past_due, key=lambda o: o.due_date)
        add(
            "past_due_orders",
            "high" if len(past_due) > n_orders * 0.15 else "medium",
            "data",
            "Released orders with due dates in the past",
            f"{len(past_due)} of {n_orders} scheduled orders are already past due "
            f"(oldest: {oldest.id} due {oldest.due_date.date().isoformat()}). "
            "Finished or abandoned orders left open inflate the late count and distort "
            "tardiness optimization.",
            "Close or finish completed production orders in BC; re-date orders that are "
            "genuinely still needed.",
            len(past_due),
            n_orders,
            [o.id for o in sorted(past_due, key=lambda o: o.due_date)],
        )

    # ---- operations with no time standards ----
    all_ops = [op for o in orders for op in o.operations]
    zero_ops = [op for op in all_ops if op.total_minutes <= 0]
    if zero_ops:
        wcs = sorted({op.work_center_id for op in zero_ops})
        add(
            "missing_time_standards",
            "high" if len(zero_ops) > len(all_ops) * 0.2 else "medium",
            "data",
            "Routing operations with zero setup and run time",
            f"{len(zero_ops)} of {len(all_ops)} operations carry no time standard, so they "
            f"consume no capacity in the plan. Affected work centers include {', '.join(wcs[:4])}.",
            "Populate setup/run times (or Expected Capacity Need) on routings — without them "
            "those work centers look infinitely fast and get over-committed.",
            len(zero_ops),
            len(all_ops),
            [f"{op.order_id} op {op.sequence} @ {op.work_center_id}" for op in zero_ops],
        )

    # ---- unpegged orders ----
    unpegged = [o for o in orders if not o.demand_links]
    if unpegged:
        add(
            "unpegged_orders",
            "medium",
            "process",
            "Orders with no demand pegging",
            f"{len(unpegged)} of {n_orders} orders have no link to a sales order, transfer, or "
            "consuming production order. Customer-tier and revenue strategies cannot "
            "prioritize them, and nobody can see which customer is at risk when they slip.",
            "Use reservations / order tracking (or make-to-order links) so every production "
            "order traces to the demand it serves.",
            len(unpegged),
            n_orders,
            [o.id for o in unpegged],
        )

    # ---- single-machine assumption at hot work centers ----
    if result is not None:
        util = result.kpis.get("work_center_utilization_pct", {}) or {}
        wc_by_id = {w.id: w for w in problem.work_centers}
        hot_single = [
            (wc_id, u)
            for wc_id, u in util.items()
            if u >= _UTIL_SUSPECT_PCT and wc_by_id.get(wc_id) and wc_by_id[wc_id].machines <= 1
        ]
        hot_single.sort(key=lambda t: -t[1])
        if hot_single:
            add(
                "machine_counts",
                "medium",
                "model",
                "Hot work centers modeled with a single machine",
                f"{len(hot_single)} work centers run above {_UTIL_SUSPECT_PCT:.0f}% utilization but "
                "have no machine centers defined, so the model assumes one machine each. If the "
                "floor actually has parallel machines there, real capacity is understated and "
                "orders show later than they will truly finish.",
                "Define machine centers (or confirm single-machine reality) for the hottest "
                "work centers first.",
                len(hot_single),
                len([w for w in problem.work_centers if w.machines <= 1]),
                [f"{wc} ({u:.0f}%)" for wc, u in hot_single],
            )

    # ---- component data quality ----
    comp_seen: set[str] = set()
    no_lead: set[str] = set()
    uncovered: set[str] = set()
    stale_po: set[str] = set()
    for o in orders:
        for c in o.components:
            comp_seen.add(c.item_no)
            short = c.required_qty > c.on_hand
            if short and not c.supplied_by_prod_order:
                if c.on_po <= 0 and c.lead_days <= 0:
                    no_lead.add(c.item_no)
                if c.on_po <= 0:
                    uncovered.add(c.item_no)
            if c.next_receipt_date and c.next_receipt_date < horizon:
                stale_po.add(c.item_no)
    if no_lead:
        add(
            "missing_lead_times",
            "medium",
            "data",
            "Short components with no lead time on the item card",
            f"{len(no_lead)} component items are short with no open PO and a blank lead time, "
            "so their material-ready dates are guesses.",
            "Fill in Lead Time Calculation on purchased item cards — it directly drives when "
            "gated orders are allowed to start.",
            len(no_lead),
            len(comp_seen),
            sorted(no_lead),
        )
    if uncovered:
        add(
            "uncovered_components",
            "high" if len(uncovered) >= 10 else "medium",
            "process",
            "Short components with no inbound supply at all",
            f"{len(uncovered)} items are required, short on hand, and have no open PO and no "
            "supplying production order. Orders needing them cannot start until someone buys.",
            "Review MRP/requisition worksheets and place purchase orders for these items.",
            len(uncovered),
            len(comp_seen),
            sorted(uncovered),
        )
    if stale_po:
        add(
            "stale_po_promises",
            "medium",
            "data",
            "Open POs promising receipt dates in the past",
            f"{len(stale_po)} component items have open purchase lines whose expected receipt "
            "date already passed. The model treats them as available now, which may be "
            "optimistic — or the goods arrived and the PO was never received in BC.",
            "Update vendor promise dates on late purchase lines (or post the receipts).",
            len(stale_po),
            len(comp_seen),
            sorted(stale_po),
        )

    # ---- orders with no routing ----
    no_routing = [o for o in orders if not o.operations]
    if no_routing:
        add(
            "orders_without_routing",
            "medium",
            "data",
            "Orders with no routing lines",
            f"{len(no_routing)} orders have no operations and cannot be scheduled.",
            "Attach routings to these orders or close them.",
            len(no_routing),
            n_orders,
            [o.id for o in no_routing],
        )

    # ---- standing model simplifications / synced-data status ----
    cal = problem.calendar
    wcs_with_cal = [w for w in problem.work_centers if w.daily_hours is not None]
    impossible_cal = [w for w in wcs_with_cal if (w.daily_hours or 0) > 24.0]
    if impossible_cal:
        add(
            "impossible_calendars",
            "high",
            "data",
            "Work-center calendars exceed 24 hours/day",
            f"{len(impossible_cal)} work centers have a synced shop calendar above 24h/day, "
            "which is physically impossible — almost always overlapping or duplicated shift "
            "entries in Shop Calendar Working Days in BC. Their capacity is overstated, so the "
            "plan may promise more than these centers can produce.",
            "Fix the shift entries in BC (Shop Calendar Working Days) for these centers so "
            "each day's shifts don't overlap, then re-sync.",
            len(impossible_cal),
            len(wcs_with_cal),
            [f"{w.id} ({w.daily_hours:g}h/day x {w.days_week}d)" for w in impossible_cal],
        )
    if wcs_with_cal:
        deviating = [
            w
            for w in wcs_with_cal
            if abs((w.daily_hours or 0) - cal.shift_hours) > 0.5
            or (w.days_week or 0) != len(cal.work_days)
        ]
        if deviating:
            add(
                "plant_calendar",
                "info",
                "model",
                "Work-center calendars deviate from plant median",
                f"BC shop calendars are synced for {len(wcs_with_cal)} work centers; the plant "
                f"timeline uses the synced median ({cal.shift_hours:g}h/day x {len(cal.work_days)} "
                f"days) and each deviating center's capacity is scaled to its own calendar "
                f"({len(deviating)} centers differ).",
                "Hour-of-day placement still follows the plant timeline; review centers with "
                "unusual calendars (Bottlenecks tab, Cal. h/wk column) if their times look off.",
                len(deviating),
                len(wcs_with_cal),
                [f"{w.id} ({w.daily_hours:g}h x {w.days_week}d)" for w in deviating],
            )
        else:
            add(
                "plant_calendar",
                "info",
                "model",
                "Shop calendars synced from BC",
                f"BC shop calendars are synced for {len(wcs_with_cal)} work centers and the "
                f"plant timeline matches them ({cal.shift_hours:g}h/day x {len(cal.work_days)} "
                "days/week). Capacity reflects real working hours.",
                "Keep BC shop calendars current; the nightly sync picks up changes "
                "automatically.",
            )
    else:
        add(
            "plant_calendar",
            "info",
            "model",
            "Single plant-wide calendar",
            f"The model assumes every work center runs {cal.shift_hours:g}h/day, "
            f"{len(cal.work_days)} days/week. Per-center shop calendars, second shifts, "
            "holidays, and planned downtime are not yet synced from BC.",
            "Sync BC Shop Calendar / Capacity entries per work center to make start and end "
            "times trustworthy at the hour level.",
        )

    all_ops = [op for o in orders for op in o.operations]
    ops_with_queue = [
        op for op in all_ops if op.move_minutes or op.wait_minutes or op.queue_minutes
    ]
    ops_with_scrap = [op for op in all_ops if op.scrap_pct]
    ops_overlap = [op for op in all_ops if op.send_ahead_qty or op.concurrent_capacities > 1]
    if ops_with_queue or ops_with_scrap:
        add(
            "queue_scrap_times",
            "info",
            "model",
            "Queue, move, wait, and scrap are modeled",
            f"Work-center queue time and routing move/wait times are applied as gaps around "
            f"operations ({len(ops_with_queue)} of {len(all_ops)} operations carry queue time), "
            f"scrap inflates run time ({len(ops_with_scrap)} operations carry scrap), and "
            f"send-ahead / concurrent capacities are honored "
            f"({len(ops_overlap)} operations overlap or occupy multiple machines).",
            "Keep queue/move/wait, scrap %, send-ahead, and concurrent capacities current on "
            "BC routings; operations without them are assumed to flow instantly with "
            "perfect yield.",
            len(ops_with_queue),
            len(all_ops),
        )
    else:
        add(
            "queue_scrap_times",
            "info",
            "model",
            "Queue, move, wait, and scrap not modeled",
            "No work-center queue times, routing move/wait times, or scrap percentages were "
            "found on open orders, so back-to-back operations are assumed to flow instantly "
            "with perfect yield.",
            "Capture queue/move/wait time and scrap % on routings if the shop sees meaningful "
            "queue time between operations.",
        )

    add(
        "nav_infinite_planning",
        "info",
        "model",
        "BC dates assume infinite capacity",
        "Business Central schedules operations against the shop calendar without checking load "
        "unless a work center is registered as a Capacity-Constrained Resource — its "
        "start/end/due dates were never capacity-checked. This scheduler enforces finite "
        "capacity on every center, which is why its completion dates can differ sharply "
        "from BC's.",
        "Treat gaps vs BC dates as expected, not as errors. If a center genuinely has no "
        "capacity limit (e.g. outside services), mark it infinite in the Bottlenecks tab.",
    )

    order_rank = {"high": 0, "medium": 1, "info": 2}
    suggestions.sort(key=lambda s: (order_rank[s["severity"]], -s["count"]))

    score = 100
    for s in suggestions:
        penalty = _SEVERITY_PENALTY[s["severity"]]
        if s["total"]:
            penalty = penalty * min(s["pct"] / 50.0, 1.0)  # scale by how widespread
        score -= penalty
    score = max(int(round(score)), 5)

    counts = {
        sev: sum(1 for s in suggestions if s["severity"] == sev)
        for sev in ("high", "medium", "info")
    }
    return {
        "generated_at": datetime.now().isoformat(),
        "health_score": score,
        "summary": counts,
        "suggestions": suggestions,
    }
