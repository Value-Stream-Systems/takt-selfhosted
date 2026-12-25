"""Solver honors work-center pins (time + sequence), feeds them just in time,
and reports pins it cannot honor."""
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from takt.api import app as api
from takt.engine.calendar import datetime_to_working_minutes
from takt.engine.scheduler import solve
from takt.models import Operation, PlantCalendar, ProductionOrder, SchedulingProblem, WorkCenter

START = datetime(2026, 11, 2)  # Monday
CAL = PlantCalendar(shift_start_hour=6, shift_hours=10, work_days=[0, 1, 2, 3, 4])


def _op(order: str, seq: int, wc: str, hours: float) -> Operation:
    return Operation(id=f"{order}:{seq}", order_id=order, sequence=seq, work_center_id=wc, run_minutes=hours * 60)


def _problem(**release) -> SchedulingProblem:
    def order(oid, due_days, ops):
        return ProductionOrder(id=oid, due_date=START + timedelta(days=due_days), operations=ops, release_date=release.get(oid))

    return SchedulingProblem(
        horizon_start=START,
        calendar=CAL,
        work_centers=[WorkCenter(id="CUT", machines=1), WorkCenter(id="PRESS", machines=1)],
        orders=[
            order("A", 10, [_op("A", 10, "CUT", 2), _op("A", 20, "PRESS", 4)]),
            order("B", 10, [_op("B", 10, "PRESS", 4)]),
            order("C", 10, [_op("C", 10, "PRESS", 4)]),
        ],
    )


def _start(result, op_id):
    return next(o.start for o in result.operations if o.operation_id == op_id)


def _end(result, op_id):
    return next(o.end for o in result.operations if o.operation_id == op_id)


def test_time_pin_is_honored():
    target = START + timedelta(days=2, hours=8)  # Wed 08:00
    result = solve(_problem(), 10, pins={"B:10": {"mode": "time", "start": target, "lane": 0}})
    assert _start(result, "B:10") == target
    assert result.kpis["pins"] == {"total": 1, "honored": 1, "conflicts": [], "skipped": []}


def test_feeders_arrive_just_in_time():
    target = START + timedelta(days=3, hours=6)  # Thu 06:00
    result = solve(_problem(), 10, pins={"A:20": {"mode": "time", "start": target}})
    assert _start(result, "A:20") == target
    # CUT feeds the pinned PRESS op: it finishes right before, not on Monday
    gap = datetime_to_working_minutes(CAL, START, target) - datetime_to_working_minutes(CAL, START, _end(result, "A:10"))
    assert 0 <= gap <= 1


def test_impossible_pin_is_reported_with_reason():
    release = START + timedelta(days=3)
    target = START + timedelta(hours=8)  # Monday, before material arrives Thursday
    result = solve(_problem(B=release), 10, pins={"B:10": {"mode": "time", "start": target}})
    assert result.status in ("OPTIMAL", "FEASIBLE")
    assert _start(result, "B:10") >= release
    (conflict,) = result.kpis["pins"]["conflicts"]
    assert conflict["op_id"] == "B:10" and "material" in conflict["reason"]
    # the earliest start reads as Thursday's shift start, not Wednesday's close
    assert conflict["reason"].endswith("until Nov 05 06:00")
    assert result.kpis["pins"]["honored"] == 0


def test_sequence_pins_keep_order_but_let_times_slide():
    # planner wants C before B on the press; times are only a sequence hint
    pins = {
        "C:10": {"mode": "order", "start": START + timedelta(days=1), "lane": 0},
        "B:10": {"mode": "order", "start": START + timedelta(days=1, hours=1), "lane": 0},
    }
    result = solve(_problem(), 10, pins=pins)
    assert _end(result, "C:10") <= _start(result, "B:10")
    assert result.kpis["pins"]["conflicts"] == []


def test_run_endpoint_honors_locked_pins_only():
    client = TestClient(api.app)
    api._state["pins"] = {}
    base = client.post("/api/schedule/run?source=sample&strategy=due").json()
    op = base["operations"][-1]
    target = (datetime.fromisoformat(op["start"]) + timedelta(days=3)).replace(hour=8, minute=0)
    while target.weekday() >= 5:
        target += timedelta(days=1)
    api._state["pins"] = {
        op["operation_id"]: {"op_id": op["operation_id"], "wc": op["work_center_id"], "lane": 0, "mode": "time",
                             "start": target.isoformat(), "end": target.isoformat(), "locked": True, "source": "manual"},
    }
    result = client.post("/api/schedule/run?source=sample&strategy=due").json()
    moved = next(o for o in result["operations"] if o["operation_id"] == op["operation_id"])
    assert moved["start"] == target.isoformat()
    assert result["kpis"]["pins"]["honored"] == 1
    assert api._state["pins"][op["operation_id"]]["planned"] is True

    api._state["pins"][op["operation_id"]]["locked"] = False  # suggestion: solver ignores it
    result = client.post("/api/schedule/run?source=sample&strategy=due").json()
    assert "pins" not in result["kpis"]
    api._state["pins"] = {}
