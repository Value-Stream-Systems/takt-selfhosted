"""BC's own plan as a ScheduleResult — no solver, no capacity limits.

Shows the board exactly as Business Central believes it (infinite capacity, routing
Starting/Ending dates), so the planner can see the fantasy before one click
of Solve reveals the finite-capacity reality.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta

from ..models import (
    OrderResult,
    ScheduledOperation,
    ScheduleResult,
    SchedulingProblem,
)


def _day_start(d: datetime) -> datetime:
    return datetime.combine(d.date(), time(6, 0))


def nav_baseline(problem: SchedulingProblem) -> ScheduleResult:
    """Build a schedule straight from NAV routing dates (fallback: naive
    back-scheduling from the due date for ops missing them)."""
    scheduled: list[ScheduledOperation] = []
    order_results: list[OrderResult] = []
    busy: dict[str, float] = {}
    makespan_end: datetime | None = None
    # overdue work (NAV dates entirely in the past) piles up at today so the
    # backlog is visible on the board instead of hiding off-screen left
    anchor = max(problem.horizon_start, _day_start(problem.horizon_start))

    for order in problem.orders:
        ops = sorted(order.operations, key=lambda o: o.sequence)
        # naive back-schedule anchor for ops NAV gave no dates
        remaining = sum(round(max(o.total_minutes, 30.0)) for o in ops)
        cursor = _day_start(order.due_date) - timedelta(minutes=remaining)
        cursor = max(cursor, problem.horizon_start)
        completion = problem.horizon_start

        for op in ops:
            dur = timedelta(minutes=round(max(op.total_minutes, 30.0)))
            if op.nav_start is not None:
                s = op.nav_start
                if s.time() == time(0, 0):  # NAV date-only → start of shift
                    s = _day_start(s)
                e = op.nav_end if op.nav_end is not None else s + dur
                if e.time() == time(0, 0):
                    e = _day_start(e) + timedelta(hours=10)  # end of shift
                if e <= s:
                    e = s + dur
            else:
                s = cursor
                e = s + dur
            cursor = e
            completion = max(completion, e)
            busy[op.work_center_id] = busy.get(op.work_center_id, 0.0) + op.total_minutes
            scheduled.append(
                ScheduledOperation(
                    operation_id=op.id,
                    order_id=order.id,
                    work_center_id=op.work_center_id,
                    description=op.description,
                    start=s,
                    end=e,
                    setup_minutes=op.setup_minutes,
                    run_minutes=op.run_minutes,
                )
            )

        if ops and completion < anchor:
            # NAV plan is entirely in the past — slide it to today, late by the same amount
            shift = anchor - min(so.start for so in scheduled[-len(ops):])
            for so in scheduled[-len(ops):]:
                so.start += shift
                so.end += shift
            completion += shift

        if ops:
            makespan_end = completion if makespan_end is None else max(makespan_end, completion)
        # NAV date-only due date = any time that day is on time
        due_eff = order.due_date
        if due_eff.time() == time(0, 0):
            due_eff += timedelta(days=1)
        tard_min = max((completion - due_eff).total_seconds() / 60.0, 0.0) if ops else 0.0
        order_results.append(
            OrderResult(
                order_id=order.id,
                item_no=order.item_no,
                description=order.description,
                due_date=order.due_date,
                completion=completion,
                tardiness_minutes=tard_min,
                late=tard_min > 0,
                weight=order.weight,
            )
        )

    scheduled.sort(key=lambda so: so.start)
    order_results.sort(key=lambda r: (not r.late, r.due_date))
    span_min = (
        (makespan_end - problem.horizon_start).total_seconds() / 60.0 if makespan_end else 0.0
    )
    machines = {wc.id: max(wc.machines, 1) for wc in problem.work_centers}
    kpis = {
        "mode": "nav",
        "orders_total": len(order_results),
        "orders_late": sum(1 for r in order_results if r.late),
        "total_tardiness_hours": round(sum(r.tardiness_minutes for r in order_results) / 60.0, 1),
        "makespan_end": makespan_end.isoformat() if makespan_end else None,
        "work_center_busy_hours": {k: round(v / 60.0, 1) for k, v in sorted(busy.items())},
        "work_center_utilization_pct": {
            k: round(100.0 * v / (span_min * machines.get(k, 1)), 1) if span_min else 0.0
            for k, v in sorted(busy.items())
        },
    }
    return ScheduleResult(
        status="BC",
        objective=0.0,
        solve_seconds=0.0,
        horizon_start=problem.horizon_start,
        operations=scheduled,
        orders=order_results,
        kpis=kpis,
    )
