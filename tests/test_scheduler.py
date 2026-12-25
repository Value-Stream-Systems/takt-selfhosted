from datetime import datetime, timedelta

import pytest

from takt.data.sample_loader import load_sample_problem
from takt.engine.calendar import (
    datetime_to_working_minutes,
    working_minutes_to_datetime,
)
from takt.engine.scheduler import solve
from takt.models import (
    Operation,
    PlantCalendar,
    ProductionOrder,
    SchedulingProblem,
    WorkCenter,
)


@pytest.fixture(scope="module")
def sample_result():
    problem = load_sample_problem()
    return problem, solve(problem, time_limit_seconds=20)


def test_sample_problem_solves(sample_result):
    _, result = sample_result
    assert result.status in ("OPTIMAL", "FEASIBLE")
    assert len(result.operations) == 17
    assert len(result.orders) == 9


def test_routing_sequence_respected(sample_result):
    _, result = sample_result
    by_order: dict[str, list] = {}
    for so in result.operations:
        by_order.setdefault(so.order_id, []).append(so)
    for ops in by_order.values():
        ops.sort(key=lambda so: so.operation_id)
        for a, b in zip(ops, ops[1:]):
            assert b.start >= a.end


def test_multilevel_order_precedence(sample_result):
    problem, result = sample_result
    completion = {r.order_id: r.completion for r in result.orders}
    first_start = {}
    for so in result.operations:
        if so.order_id not in first_start or so.start < first_start[so.order_id]:
            first_start[so.order_id] = so.start
    for order in problem.orders:
        for pred in order.predecessor_order_ids:
            assert first_start[order.id] >= completion[pred], (
                f"{order.id} started before prerequisite {pred} finished"
            )


def test_finite_capacity_not_exceeded(sample_result):
    problem, result = sample_result
    machines = {wc.id: wc.machines for wc in problem.work_centers}
    for wc_id, cap in machines.items():
        ops = [so for so in result.operations if so.work_center_id == wc_id]
        events = sorted(
            [(so.start, 1) for so in ops] + [(so.end, -1) for so in ops],
            key=lambda e: (e[0], e[1]),
        )
        running = 0
        for _, delta in events:
            running += delta
            assert running <= cap, f"{wc_id} exceeded capacity {cap}"


def test_release_date_respected(sample_result):
    problem, result = sample_result
    order = next(o for o in problem.orders if o.release_date)
    first = min(so.start for so in result.operations if so.order_id == order.id)
    assert first >= order.release_date


def test_greedy_fallback_when_solver_times_out(monkeypatch):
    from ortools.sat.python import cp_model

    monkeypatch.setattr(cp_model.CpSolver, "Solve", lambda self, model: cp_model.UNKNOWN)
    problem = load_sample_problem()
    result = solve(problem, time_limit_seconds=1)
    assert result.status == "HEURISTIC"
    assert len(result.operations) == 17
    test_routing_sequence_respected((problem, result))
    test_multilevel_order_precedence((problem, result))
    test_finite_capacity_not_exceeded((problem, result))
    test_release_date_respected((problem, result))


def test_calendar_roundtrip():
    cal = PlantCalendar(shift_start_hour=6, shift_hours=10.0, work_days=[0, 1, 2, 3, 4])
    start = datetime(2026, 10, 26, 6, 0)  # Monday 06:00
    # 600 working minutes = exactly end of shift; starts roll to next morning
    assert working_minutes_to_datetime(cal, start, 600) == datetime(2026, 10, 26, 16, 0)
    assert working_minutes_to_datetime(cal, start, 600, roll_forward=True) == datetime(2026, 10, 27, 6, 0)
    # Past Friday's shift end -> Monday morning continuation
    assert working_minutes_to_datetime(cal, start, 5 * 600 + 30) == datetime(2026, 11, 2, 6, 30)
    dt = datetime(2026, 10, 28, 9, 30)
    wm = datetime_to_working_minutes(cal, start, dt)
    assert working_minutes_to_datetime(cal, start, wm) == dt


def test_overloaded_single_machine_forces_lateness():
    cal = PlantCalendar(shift_hours=8.0)
    start = datetime(2026, 10, 26, 6, 0)
    orders = [
        ProductionOrder(
            id=f"O{i}",
            due_date=datetime(2026, 10, 26, 14, 0),  # all due end of day one
            operations=[
                Operation(
                    id=f"O{i}:10", order_id=f"O{i}", sequence=10,
                    work_center_id="M1", run_minutes=300,
                )
            ],
        )
        for i in range(3)  # 900 min of work, 480 min/day capacity
    ]
    problem = SchedulingProblem(
        horizon_start=start,
        calendar=cal,
        work_centers=[WorkCenter(id="M1", machines=1)],
        orders=orders,
    )
    result = solve(problem, time_limit_seconds=10)
    assert result.status in ("OPTIMAL", "FEASIBLE")
    assert sum(1 for r in result.orders if r.late) >= 1


def test_infinite_work_center_lifts_capacity_limit():
    cal = PlantCalendar(shift_hours=8.0)
    start = datetime(2026, 10, 26, 6, 0)
    orders = [
        ProductionOrder(
            id=f"O{i}",
            due_date=datetime(2026, 10, 26, 14, 0),
            operations=[
                Operation(
                    id=f"O{i}:10", order_id=f"O{i}", sequence=10,
                    work_center_id="M1", run_minutes=300,
                )
            ],
        )
        for i in range(3)  # 900 min of work vs 480 min/day on one machine
    ]
    problem = SchedulingProblem(
        horizon_start=start,
        calendar=cal,
        work_centers=[WorkCenter(id="M1", machines=1, infinite=True)],
        orders=orders,
    )
    result = solve(problem, time_limit_seconds=10)
    assert result.status in ("OPTIMAL", "FEASIBLE")
    # unconstrained: all three run in parallel and nothing is late
    assert all(not r.late for r in result.orders)
    # overlap proves the cumulative constraint is gone
    starts = sorted(so.start for so in result.operations)
    ends = sorted(so.end for so in result.operations)
    assert starts[-1] < ends[0]


def test_move_wait_time_delays_successor_operation():
    cal = PlantCalendar(shift_hours=8.0)
    start = datetime(2026, 10, 26, 6, 0)
    order = ProductionOrder(
        id="O1",
        due_date=datetime(2026, 10, 30, 14, 0),
        operations=[
            Operation(
                id="O1:10", order_id="O1", sequence=10,
                work_center_id="M1", run_minutes=60,
                move_minutes=30, wait_minutes=90,
            ),
            Operation(
                id="O1:20", order_id="O1", sequence=20,
                work_center_id="M2", run_minutes=60,
            ),
        ],
    )
    problem = SchedulingProblem(
        horizon_start=start,
        calendar=cal,
        work_centers=[WorkCenter(id="M1"), WorkCenter(id="M2")],
        orders=[order],
    )
    result = solve(problem, time_limit_seconds=10)
    assert result.status in ("OPTIMAL", "FEASIBLE")
    ops = {so.operation_id: so for so in result.operations}
    gap = ops["O1:20"].start - ops["O1:10"].end
    # 30 min move + 90 min wait = 2 working hours between the ops
    assert gap >= timedelta(minutes=120)


def test_wc_calendar_scales_capacity():
    cal = PlantCalendar(shift_hours=8.0)
    start = datetime(2026, 10, 26, 6, 0)
    orders = [
        ProductionOrder(
            id=f"O{i}",
            due_date=datetime(2026, 10, 26, 14, 0),
            operations=[
                Operation(
                    id=f"O{i}:10", order_id=f"O{i}", sequence=10,
                    work_center_id="M1", run_minutes=300,
                )
            ],
        )
        for i in range(2)
    ]
    # one machine, but its calendar runs 2x the plant hours -> behaves like 2 machines
    wc = WorkCenter(id="M1", machines=1, daily_hours=16.0, days_week=5)
    problem = SchedulingProblem(
        horizon_start=start, calendar=cal, work_centers=[wc], orders=orders,
    )
    result = solve(problem, time_limit_seconds=10)
    assert result.status in ("OPTIMAL", "FEASIBLE")
    starts = sorted(so.start for so in result.operations)
    ends = sorted(so.end for so in result.operations)
    assert starts[-1] < ends[0]  # overlap proves the scaled capacity
    assert all(not r.late for r in result.orders)


def test_derive_plant_calendar_from_wc_profiles():
    from takt.data.semantics import derive_plant_calendar

    wcs = [
        WorkCenter(id="A", daily_hours=15.7, days_week=5),
        WorkCenter(id="B", daily_hours=15.7, days_week=5),
        WorkCenter(id="C", daily_hours=8.0, days_week=6),
    ]
    cal = derive_plant_calendar(wcs)
    assert cal.shift_hours == 15.7
    assert cal.work_days == [0, 1, 2, 3, 4]
    # no synced data -> defaults
    fallback = derive_plant_calendar([WorkCenter(id="D")])
    assert fallback.shift_hours == 10.0
    assert fallback.work_days == [0, 1, 2, 3, 4]


def test_queue_time_delays_operation_start():
    cal = PlantCalendar(shift_hours=8.0)
    start = datetime(2026, 10, 26, 6, 0)
    order = ProductionOrder(
        id="O1",
        due_date=datetime(2026, 10, 30, 14, 0),
        operations=[
            Operation(
                id="O1:10", order_id="O1", sequence=10,
                work_center_id="M1", run_minutes=60, queue_minutes=60,
            ),
            Operation(
                id="O1:20", order_id="O1", sequence=20,
                work_center_id="M2", run_minutes=60, queue_minutes=30,
            ),
        ],
    )
    problem = SchedulingProblem(
        horizon_start=start,
        calendar=cal,
        work_centers=[WorkCenter(id="M1"), WorkCenter(id="M2")],
        orders=[order],
    )
    result = solve(problem, time_limit_seconds=10)
    assert result.status in ("OPTIMAL", "FEASIBLE")
    ops = {so.operation_id: so for so in result.operations}
    # first op queues 60 min from the horizon start
    assert ops["O1:10"].start >= start + timedelta(minutes=60)
    # successor queues 30 min after the feeder ends
    assert ops["O1:20"].start - ops["O1:10"].end >= timedelta(minutes=30)


def test_send_ahead_allows_operation_overlap():
    cal = PlantCalendar(shift_hours=8.0)
    start = datetime(2026, 10, 26, 6, 0)
    order = ProductionOrder(
        id="O1",
        quantity=100,
        due_date=datetime(2026, 10, 26, 14, 0),
        operations=[
            Operation(
                id="O1:10", order_id="O1", sequence=10,
                work_center_id="M1", run_minutes=300, send_ahead_qty=10,
            ),
            Operation(
                id="O1:20", order_id="O1", sequence=20,
                work_center_id="M2", run_minutes=300,
            ),
        ],
    )
    problem = SchedulingProblem(
        horizon_start=start,
        calendar=cal,
        work_centers=[WorkCenter(id="M1"), WorkCenter(id="M2")],
        orders=[order],
    )
    result = solve(problem, time_limit_seconds=10)
    assert result.status in ("OPTIMAL", "FEASIBLE")
    ops = {so.operation_id: so for so in result.operations}
    # successor starts once the first 10% batch clears (30 min), before the feeder ends
    assert ops["O1:20"].start < ops["O1:10"].end
    assert ops["O1:20"].start >= ops["O1:10"].start + timedelta(minutes=30)
    # but it can never finish before the feeder finishes feeding it
    assert ops["O1:20"].end >= ops["O1:10"].end
    # 600 min strictly serial would spill into day 2; overlap fits in one 480-min shift
    assert all(not r.late for r in result.orders)


def test_concurrent_capacities_shorten_elapsed_but_occupy_machines():
    cal = PlantCalendar(shift_hours=8.0)
    start = datetime(2026, 10, 26, 6, 0)
    orders = [
        ProductionOrder(
            id="O1",
            due_date=datetime(2026, 10, 30, 14, 0),
            operations=[
                Operation(
                    id="O1:10", order_id="O1", sequence=10,
                    work_center_id="M1", run_minutes=200, concurrent_capacities=2,
                )
            ],
        ),
        ProductionOrder(
            id="O2",
            due_date=datetime(2026, 10, 30, 14, 0),
            operations=[
                Operation(
                    id="O2:10", order_id="O2", sequence=10,
                    work_center_id="M1", run_minutes=100,
                )
            ],
        ),
    ]
    problem = SchedulingProblem(
        horizon_start=start,
        calendar=cal,
        work_centers=[WorkCenter(id="M1", machines=2)],
        orders=orders,
    )
    result = solve(problem, time_limit_seconds=10)
    assert result.status in ("OPTIMAL", "FEASIBLE")
    ops = {so.operation_id: so for so in result.operations}
    # elapsed = 200 run / 2 concurrent = 100 min
    assert ops["O1:10"].end - ops["O1:10"].start == timedelta(minutes=100)
    # O1 occupies both machines, so O2 cannot overlap it
    a, b = ops["O1:10"], ops["O2:10"]
    assert a.end <= b.start or b.end <= a.start


def test_lot_size_accumulated_scrap():
    from takt.data.semantics import cap_to_hours as _cap_to_hours, lot_size as _lot_size

    # accumulated columns absent -> single-op scrap % fallback
    assert _lot_size(100, None, None, None, 10.0) == pytest.approx(110.0)
    # NAV semantics: accumulated is a FRACTION, line scrap a %, plus fixed scrap
    assert _lot_size(100, 0.05, 2.0, 7.0, 10.0) == pytest.approx(100 * 1.05 * 1.02 + 7)
    # capacity UoM conversion for Capacity (Effective)
    assert _cap_to_hours(942.0, "MINUTES") == pytest.approx(15.7)
    assert _cap_to_hours(15.7, "HOURS") == pytest.approx(15.7)
    assert _cap_to_hours(50.0, "100/HOUR") == 0.0  # rate UoM -> unusable
    assert _cap_to_hours(10.0, "") == 0.0  # unknown -> caller falls back
