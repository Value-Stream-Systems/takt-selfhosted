"""Takt Floor Phase 1: capture store, dispatch list, and /api/floor endpoints."""
from pathlib import Path

import pytest
from fastapi import HTTPException

from takt.data.sample_loader import load_sample_problem
from takt.engine.scheduler import solve
from takt.floor import api as floor_api
from takt.floor import service
from takt.floor.store import FloorStore


@pytest.fixture()
def store(tmp_path: Path) -> FloorStore:
    return FloorStore(tmp_path / "floor.db")


@pytest.fixture()
def schedule():
    problem = load_sample_problem()
    result = solve(problem, time_limit_seconds=20)
    return problem, result


@pytest.fixture()
def floor(store, schedule):
    problem, result = schedule
    floor_api.configure(lambda: (problem, result), store=store)
    yield problem, result, store
    floor_api.configure(lambda: (None, None), store=None)
    floor_api._store = None


def test_clock_in_out_and_status(floor):
    _, _, store = floor
    floor_api.upsert_employee(floor_api.EmployeeRequest(badge_id="101", name="Pat"))
    assert store.clock_status("101")["clocked_in"] is False

    floor_api.clock(floor_api.ClockRequest(badge_id="101", action="in"))
    assert floor_api.clock_status("101")["clocked_in"] is True
    with pytest.raises(HTTPException) as exc:  # double clock-in rejected
        floor_api.clock(floor_api.ClockRequest(badge_id="101", action="in"))
    assert exc.value.status_code == 409

    floor_api.clock(floor_api.ClockRequest(badge_id="101", action="out"))
    assert floor_api.clock_status("101")["clocked_in"] is False

    with pytest.raises(HTTPException) as exc:  # unknown badge rejected
        floor_api.clock(floor_api.ClockRequest(badge_id="999", action="in"))
    assert exc.value.status_code == 404


def test_job_lifecycle_updates_dispatch_status(floor):
    problem, result, store = floor
    floor_api.upsert_employee(floor_api.EmployeeRequest(badge_id="101", name="Pat"))
    sop = result.operations[0]
    wc = sop.work_center_id

    rows = floor_api.dispatch(wc)["operations"]
    row = next(r for r in rows if r["operation_id"] == sop.operation_id)
    assert row["status"] == "pending"
    assert row["std_minutes"] > 0
    assert rows == sorted(rows, key=lambda r: r["planned_start"])  # solver sequence

    job = floor_api.start_job(
        floor_api.StartJobRequest(
            badge_id="101", order_id=sop.order_id, operation_id=sop.operation_id, work_center_id=wc
        )
    )
    row = next(
        r for r in floor_api.dispatch(wc)["operations"] if r["operation_id"] == sop.operation_id
    )
    assert row["status"] == "running"
    assert row["active_badges"] == ["101"]

    # one open job per badge
    with pytest.raises(HTTPException) as exc:
        floor_api.start_job(
            floor_api.StartJobRequest(
                badge_id="101", order_id="X", operation_id="X-10", work_center_id=wc
            )
        )
    assert exc.value.status_code == 409

    # scrap without a reason rejected
    with pytest.raises(HTTPException):
        floor_api.stop_job(floor_api.StopJobRequest(job_id=job["id"], qty_scrap=2))

    done = floor_api.stop_job(
        floor_api.StopJobRequest(
            job_id=job["id"], qty_good=10, qty_scrap=1, scrap_reason="Setup scrap", complete=True
        )
    )
    assert done["complete"] is True and done["minutes"] is not None
    row = next(
        r for r in floor_api.dispatch(wc)["operations"] if r["operation_id"] == sop.operation_id
    )
    assert row["status"] == "done"
    assert row["qty_good"] == 10 and row["qty_scrap"] == 1

    # stopping twice → 404
    with pytest.raises(HTTPException) as exc:
        floor_api.stop_job(floor_api.StopJobRequest(job_id=job["id"]))
    assert exc.value.status_code == 404


def test_workcenters_and_summary(floor):
    problem, result, store = floor
    store.upsert_employee("7", "Sam")
    wcs = floor_api.floor_workcenters()["work_centers"]
    assert {w["id"] for w in wcs} == {s.work_center_id for s in result.operations}
    assert sum(w["queued_ops"] for w in wcs) == len(result.operations)

    sop = result.operations[0]
    job = store.start_job("7", sop.order_id, sop.operation_id, sop.work_center_id)
    store.stop_job(job["id"], qty_good=5, complete=True)
    floor_api.add_downtime(
        floor_api.DowntimeRequest(work_center_id=sop.work_center_id, reason="Machine down", minutes=15)
    )

    s = floor_api.summary()
    assert s["totals"]["jobs"] == 1
    assert s["totals"]["qty_good"] == 5
    assert s["totals"]["downtime_minutes"] == 15
    assert s["variances"], "completed op with a standard should produce a variance row"
    v = s["variances"][0]
    assert v["operation_id"] == sop.operation_id and v["std_minutes"] > 0


def test_summary_without_schedule(store):
    floor_api.configure(lambda: (None, None), store=store)
    try:
        s = floor_api.summary()
        assert s["totals"]["jobs"] == 0 and s["variances"] == []
        with pytest.raises(HTTPException) as exc:
            floor_api.floor_workcenters()
        assert exc.value.status_code == 404
    finally:
        floor_api._store = None


def test_dispatch_requires_schedule(store):
    floor_api.configure(lambda: (None, None), store=store)
    try:
        with pytest.raises(HTTPException) as exc:
            floor_api.dispatch("ANY")
        assert exc.value.status_code == 404
    finally:
        floor_api._store = None


# ---- Phase 2 ----------------------------------------------------------------


def test_roles_void_and_deactivate(floor):
    problem, result, store = floor
    floor_api.upsert_employee(floor_api.EmployeeRequest(badge_id="101", name="Pat"))
    floor_api.upsert_employee(
        floor_api.EmployeeRequest(badge_id="500", name="Sup", role="supervisor")
    )
    with pytest.raises(HTTPException) as exc:  # bad role rejected
        floor_api.upsert_employee(floor_api.EmployeeRequest(badge_id="9", name="X", role="admin"))
    assert exc.value.status_code == 400

    sop = result.operations[0]
    job = store.start_job("101", sop.order_id, sop.operation_id, sop.work_center_id)
    store.stop_job(job["id"], qty_good=5, complete=True)
    assert floor_api.summary()["totals"]["jobs"] == 1

    # operators cannot void
    with pytest.raises(HTTPException) as exc:
        floor_api.void_record(floor_api.VoidRequest(kind="job", id=job["id"], badge_id="101"))
    assert exc.value.status_code == 403

    # supervisor void removes the job from every rollup
    out = floor_api.void_record(floor_api.VoidRequest(kind="job", id=job["id"], badge_id="500"))
    assert out["voided"] is True
    assert floor_api.summary()["totals"]["jobs"] == 0
    with pytest.raises(HTTPException) as exc:  # double void → 404
        floor_api.void_record(floor_api.VoidRequest(kind="job", id=job["id"], badge_id="500"))
    assert exc.value.status_code == 404

    # punches: visible, then voided
    floor_api.clock(floor_api.ClockRequest(badge_id="101", action="in"))
    punches = floor_api.punches()["punches"]
    assert len(punches) == 1 and punches[0]["name"] == "Pat"
    floor_api.void_record(
        floor_api.VoidRequest(kind="clock", id=punches[0]["id"], badge_id="500")
    )
    assert floor_api.punches()["punches"] == []
    assert store.clock_status("101")["clocked_in"] is False  # void undoes the punch

    # badge deactivation is supervisor-only
    with pytest.raises(HTTPException) as exc:
        floor_api.deactivate_employee("101", by="101")
    assert exc.value.status_code == 403
    floor_api.deactivate_employee("101", by="500")
    assert all(e["badge_id"] != "101" for e in store.list_employees())


def test_analytics_payload(floor):
    problem, result, store = floor
    store.upsert_employee("7", "Sam")
    sop = result.operations[0]
    job = store.start_job("7", sop.order_id, sop.operation_id, sop.work_center_id)
    store.stop_job(job["id"], qty_good=8, qty_scrap=2, scrap_reason="Tooling", complete=True)
    store.add_downtime(sop.work_center_id, "Machine down", 30, badge_id="7")

    a = floor_api.floor_analytics(days=7)
    assert a["days"] == 7 and a["from_day"] <= a["to_day"]
    wc_row = next(w for w in a["oee"] if w["work_center_id"] == sop.work_center_id)
    assert wc_row["qty_good"] == 8 and wc_row["qty_scrap"] == 2
    assert wc_row["quality"] == 0.8
    assert wc_row["availability"] is not None and wc_row["availability"] < 1
    assert a["downtime_pareto"][0]["reason"] == "Machine down"
    assert a["downtime_pareto"][0]["minutes"] == 30
    assert a["scrap_pareto"][0]["reason"] == "Tooling" and a["scrap_pareto"][0]["qty"] == 2
    assert any(t["jobs"] == 1 for t in a["trend"])


def test_apply_floor_progress_pins_and_feedback(floor):
    problem, result, store = floor
    store.upsert_employee("7", "Sam")

    # complete the first op of one order; leave another running
    order = problem.orders[0]
    ops = sorted(order.operations, key=lambda o: o.sequence)
    first = ops[0]
    job = store.start_job("7", order.id, first.id, first.work_center_id)
    store.stop_job(job["id"], qty_good=5, complete=True)

    order2 = problem.orders[1]
    ops2 = sorted(order2.operations, key=lambda o: o.sequence)
    running = ops2[0]
    store.upsert_employee("8", "Lee")
    store.start_job("8", order2.id, running.id, running.work_center_id)

    counts = service.apply_floor_progress(problem, store)
    assert counts["done"] == 1 and counts["running"] == 1
    assert first.floor_status == "done" and first.floor_remaining_minutes == 0.0
    assert running.floor_status == "running" and running.floor_remaining_minutes >= 1.0
    assert first.run_minutes > 0  # standards untouched (non-destructive overlay)

    res2 = solve(problem, time_limit_seconds=20)
    assert res2.status in ("OPTIMAL", "FEASIBLE")
    sched = {s.operation_id: s for s in res2.operations}
    assert sched[running.id].start == res2.horizon_start  # pinned to "now"

    # floor feedback for the planner Standards tab
    rows = service.standards_feedback(problem, store)
    assert rows and rows[0]["operation_id"] == first.id
    assert rows[0]["std_minutes"] > 0 and rows[0]["actual_minutes"] >= 0

    service.clear_floor_progress(problem)
    assert all(op.floor_status == "" for o in problem.orders for op in o.operations)


def test_postable_grouping_and_mark_posted(floor):
    """Ended jobs with quantities group per order+op for BC posting; posting
    marks them so they never double-post."""
    problem, result, store = floor
    floor_api.upsert_employee(floor_api.EmployeeRequest(badge_id="101", name="Pat"))
    sop = result.operations[0]
    j1 = store.start_job("101", sop.order_id, sop.operation_id, sop.work_center_id)
    store.stop_job(j1["id"], qty_good=5, qty_scrap=1, scrap_reason="Setup scrap", complete=False)
    j2 = store.start_job("101", sop.order_id, sop.operation_id, sop.work_center_id)
    store.stop_job(j2["id"], qty_good=3, qty_scrap=0, complete=True)

    groups = service.postable_output(problem, store)
    assert len(groups) == 1
    g = groups[0]
    assert g["order_id"] == sop.order_id
    assert g["operation_no"] == sop.operation_id.rsplit(":", 1)[-1]
    assert g["qty_good"] == 8
    assert g["qty_scrap"] == 1
    assert set(g["job_ids"]) == {j1["id"], j2["id"]}

    assert store.mark_posted(g["job_ids"]) == 2
    assert service.postable_output(problem, store) == []
    assert store.mark_posted(g["job_ids"]) == 0  # idempotent


def test_apply_routing_times_converts_uom(monkeypatch):
    """Minutes -> each routing line's own UoM; unknown items reported, not sent."""
    from takt.writeback import bc_writeback

    calls = []

    class FakeResp:
        ok = True
        text = "ok"

    class FakeBC:
        def iter_rows(self, entity_set, select=None, filter_=None):
            if entity_set == "taktItems":
                return iter([{"no": "608 OR", "routingNo": "R608"}])
            if entity_set == "taktRoutingLines":
                return iter([
                    {"systemId": "sid-1", "routingNo": "R608", "versionCode": "",
                     "operationNo": "10", "setupTime": 0, "runTime": 2, "lotSize": 2,
                     "setupTimeUnitOfMeasCode": "MINUTES", "runTimeUnitOfMeasCode": "HOURS"},
                ])
            return iter([])

        def invoke_bound_action(self, entity_set, system_id, action, payload):
            calls.append((entity_set, system_id, action, payload))
            return FakeResp()

    monkeypatch.setattr(bc_writeback, "BCClient", FakeBC)
    results = bc_writeback.apply_routing_times([
        {"item_no": "608 OR", "operation_no": "10", "new_run_minutes": 90.0, "new_setup_minutes": None},
        {"item_no": "NOPE", "operation_no": "10", "new_run_minutes": 5.0},
    ])
    assert results[0]["sent"] is True
    # 90 min/unit x Lot Size 2 = 180 min per cycle -> 3.0 HOURS
    assert calls[0][3] == {"newSetupTime": -1, "newRunTime": 3.0}
    assert results[1]["sent"] is False and "no routing" in results[1]["response"]
