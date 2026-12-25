"""Capacity pass: schedule the production proposals before anyone approves them.

Production proposals get pseudo production orders built from their item's
master routing (times UoM-converted, Lot Size honored) and are solved
together with the current live schedule — same machines, same changeovers,
same calendars.

A proposal that would finish late when started a lead time before its due
date is started earlier and solved again, so the start date a planner sees is
the one the plant needs, not the one a fixed lead time assumes. What still
finishes late is late for a reason the schedule can name.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Optional

from ..data.bc_client import BCClient
from ..data.semantics import time_to_minutes
from ..engine.scheduler import solve
from ..models import Operation, ProductionOrder, SchedulingProblem
from .engine import PlanningInputs, Proposal, set_capacity_dates


def routing_lines(client: BCClient | None, routing_nos: set[str]) -> dict[str, list[dict]]:
    """Certified routing lines of the routings asked for, by routing."""
    bc = client or BCClient()
    out: dict[str, list[dict]] = {}
    for r in bc.get_all(
        "taktRoutingLines",
        select=(
            "routingNo,versionCode,operationNo,type,no,setupTime,runTime,lotSize,"
            "setupTimeUnitOfMeasCode,runTimeUnitOfMeasCode"
        ),
    ):
        if (r.get("versionCode") or "").strip():
            continue
        rn = (r.get("routingNo") or "").strip()
        if rn in routing_nos:
            out.setdefault(rn, []).append(r)
    return out


def _operations(p: Proposal, rlines: list[dict], problem: SchedulingProblem) -> list[Operation]:
    mc_to_wc = {m: wc.id for wc in problem.work_centers for m in wc.machine_ids}
    wc_ids = {wc.id for wc in problem.work_centers}
    ops: list[Operation] = []
    for r in sorted(rlines, key=lambda r: (r.get("operationNo") or "")):
        center = (r.get("no") or "").strip()
        wc_id = center if center in wc_ids else mc_to_wc.get(center, center)
        lot = max(float(r.get("lotSize") or 0), 1.0)
        run = time_to_minutes(float(r.get("runTime") or 0),
                              r.get("runTimeUnitOfMeasCode") or "") * p.quantity / lot
        setup = time_to_minutes(float(r.get("setupTime") or 0),
                                r.get("setupTimeUnitOfMeasCode") or "")
        op_no = (r.get("operationNo") or "").strip()
        try:
            seq = int(op_no)
        except ValueError:
            seq = len(ops) * 10 + 10
        ops.append(Operation(
            id=f"PLAN-{p.id}:{op_no}",
            order_id=f"PLAN-{p.id}",
            sequence=seq,
            work_center_id=wc_id,
            description=f"proposal {p.item_no}",
            setup_minutes=setup,
            run_minutes=max(run, 1.0),
        ))
    return ops


def capacity_check(
    proposals: list[Proposal],
    inputs: PlanningInputs,
    problem: SchedulingProblem,
    client: BCClient | None = None,
    time_limit_seconds: int = 25,
    baseline_late: frozenset[str] | set[str] = frozenset(),
    pins: dict[str, dict] | None = None,
    known: Optional[dict[str, tuple[date, date]]] = None,
    rounds: int = 3,
    lines: Optional[dict[str, list[dict]]] = None,
) -> dict:
    """Annotate production proposals with the start and completion of a joint solve.

    `known` are proposals an earlier pass already dated: they keep those dates and
    only load the plant. The answer's `dates` are the newly dated ones.
    """
    known = known or {}
    prod = [p for p in proposals if p.type == "prod"]
    routing_of = {p.id: (inputs.items[p.item_no].routing_no if p.item_no in inputs.items else "")
                  for p in prod}
    if inputs.by_location:
        for p in prod:
            sku = inputs.skus.get((p.item_no, p.location))
            if sku is not None and sku.routing_no:
                routing_of[p.id] = sku.routing_no
    needed = {rn for rn in routing_of.values() if rn}
    if not needed:
        return {"checked": 0, "dates": {}, "note": "no production proposals with routings"}
    if lines is None:
        lines = routing_lines(client, needed)

    floor = max(inputs.today, problem.horizon_start.date())
    ops_of: dict[str, list[Operation]] = {}
    release: dict[str, date] = {}
    for p in prod:
        ops = _operations(p, lines.get(routing_of.get(p.id, ""), []), problem)
        if not ops:
            if p.feasible is None and not any("certified routing" in w for w in p.warnings):
                p.warnings.append("no certified routing lines — skipped capacity check")
            continue
        ops_of[p.id] = ops
        release[p.id] = max(known[p.id][0] if p.id in known else p.order_date, floor)
    if not ops_of:
        return {"checked": 0, "dates": {}, "note": "no schedulable proposals"}

    by_id = {p.id: p for p in prod}
    wc_name = {wc.id: (wc.name or wc.id) for wc in problem.work_centers}
    result = None
    moved: set[str] = set()
    solves = 0
    for attempt in range(max(rounds, 1)):
        pseudo = [
            ProductionOrder(
                id=f"PLAN-{pid}", item_no=by_id[pid].item_no,
                description=f"PROPOSAL {by_id[pid].item_no}", nav_status=2,
                quantity=by_id[pid].quantity,
                due_date=datetime.combine(by_id[pid].due_date, time(23, 59)),
                release_date=max(datetime.combine(release[pid], time(0, 0)), problem.horizon_start),
                operations=ops,
            )
            for pid, ops in ops_of.items()
        ]
        combined = SchedulingProblem(
            horizon_start=problem.horizon_start,
            calendar=problem.calendar,
            work_centers=problem.work_centers,
            orders=[*problem.orders, *pseudo],
        )
        # the planner's locked lineup stays put: proposals have to fit around it
        result = solve(combined, time_limit_seconds=time_limit_seconds, pins=pins)
        solves += 1
        completion = {r.order_id: r.completion for r in result.orders}
        earlier: dict[str, date] = {}
        for pid in ops_of:
            done = completion.get(f"PLAN-{pid}")
            if pid in known or done is None:
                continue
            late = (done.date() - by_id[pid].due_date).days
            if late > 0 and release[pid] > floor:
                earlier[pid] = max(floor, release[pid] - timedelta(days=late + 1))
        if not earlier or attempt == max(rounds, 1) - 1:
            break
        release.update(earlier)
        moved |= set(earlier)

    completion = {r.order_id: r.completion for r in result.orders}
    spans: dict[str, list] = {}
    for op in result.operations:
        if op.order_id.startswith("PLAN-"):
            spans.setdefault(op.order_id[5:], []).append(op)
    dates: dict[str, tuple[date, date]] = {}
    checked = 0
    for pid in ops_of:
        done = completion.get(f"PLAN-{pid}")
        ops = sorted(spans.get(pid, []), key=lambda o: o.start)
        if done is None or not ops:
            continue
        checked += 1
        if pid in known:
            continue
        p = by_id[pid]
        waits = ""
        if done.date() > p.due_date:  # where the time goes: the longest wait for a work center
            ready = max(datetime.combine(release[pid], time(0, 0)), problem.horizon_start)
            longest, at = timedelta(0), ""
            for op in ops:
                if op.start - ready > longest:
                    longest, at = op.start - ready, op.work_center_id
                ready = op.end
            if longest >= timedelta(days=1):
                waits = f"waits {longest.days}d for {wc_name.get(at, at)}"
        dates[pid] = (ops[0].start.date(), done.date())
        set_capacity_dates(p, ops[0].start.date(), done.date(), waits)
    # live orders made NEWLY late by adding the proposals (orders already
    # late in the baseline schedule are the daily replan's problem, not ours)
    base_late = {r.order_id for r in result.orders
                 if r.late and not r.order_id.startswith("PLAN-")
                 and r.order_id not in baseline_late}
    return {
        "checked": checked,
        "dates": dates,
        "solves": solves,
        "started_earlier": len(moved),
        "solver_status": result.status,
        "existing_orders_made_late": sorted(base_late),
        "note": f"joint solve with {len(problem.orders)} live orders",
    }
