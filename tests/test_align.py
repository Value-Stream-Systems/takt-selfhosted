"""Auto-align (rank + place), pins and saved presets for work-center focus mode."""
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from takt.api import app as api
from takt.engine import align
from takt.engine.scheduler import solve
from takt.models import (
    DemandLink,
    Operation,
    PlantCalendar,
    ProductionOrder,
    SchedulingProblem,
    WorkCenter,
)

START = datetime(2026, 11, 2)  # Monday


def _problem() -> SchedulingProblem:
    cal = PlantCalendar(shift_start_hour=6, shift_hours=10, work_days=[0, 1, 2, 3, 4])

    def order(oid, due_days, tier="", item="I1", release=None, hours=4.0):
        links = [DemandLink(kind="sales", document_no=f"S-{oid}", customer=f"C{oid}", tier=tier, amount=100)] if tier else []
        return ProductionOrder(
            id=oid, item_no=item, due_date=START + timedelta(days=due_days), demand_links=links,
            release_date=release,
            operations=[Operation(id=f"{oid}:10", order_id=oid, sequence=10, work_center_id="PRESS", run_minutes=hours * 60)],
        )

    return SchedulingProblem(
        horizon_start=START,
        calendar=cal,
        work_centers=[WorkCenter(id="PRESS", name="Press", machines=1)],
        orders=[
            order("A", 10, tier="2"),            # tier B, latest due
            order("B", 3, tier="0", item="I2"),  # tier X
            order("C", 2),                       # no customer -> tier C
            order("D", 1, tier="4"),             # tier D, earliest due
            order("E", 5, tier="0", release=START + timedelta(days=2)),  # tier X, material later
        ],
    )


@pytest.fixture
def solved():
    problem = _problem()
    return problem, solve(problem, time_limit_seconds=5)


def test_rank_tier_then_due(solved):
    problem, result = solved
    ranked = align.rank_ops(problem, result, "PRESS", [{"key": "tier"}, {"key": "due"}])
    # X(B due 3, E due 5), B(A), C(C no-customer), D(D)
    assert ranked == ["B:10", "E:10", "A:10", "C:10", "D:10"]


def test_rank_rejects_unknown_key(solved):
    problem, result = solved
    with pytest.raises(ValueError):
        align.rank_ops(problem, result, "PRESS", [{"key": "nope"}])


def test_backfill_respects_material_and_fills_gap(solved):
    problem, result = solved
    ranked = align.rank_ops(problem, result, "PRESS", [{"key": "tier"}, {"key": "due"}])
    placed = {p.op_id: p for p in align.place(problem, result, "PRESS", ranked, 1, "backfill")}
    release_e = align._wm(problem, START + timedelta(days=2))
    assert placed["E:10"].start >= release_e
    # one lane: no overlaps
    spans = sorted((p.start, p.end) for p in placed.values())
    for a, b in zip(spans, spans[1:]):
        assert b[0] >= a[1]
    # E waits for material, so lower-ranked A backfills the gap ahead of it
    assert placed["A:10"].start < placed["E:10"].start


def test_strict_never_overtakes(solved):
    problem, result = solved
    ranked = align.rank_ops(problem, result, "PRESS", [{"key": "tier"}, {"key": "due"}])
    placed = {p.op_id: p for p in align.place(problem, result, "PRESS", ranked, 1, "strict")}
    starts = [placed[oid].start for oid in ranked]
    assert starts == sorted(starts)


def test_overdue_ops_keep_their_run_time(solved):
    problem, result = solved
    for so in result.operations:  # schedule says last week, i.e. before the horizon
        so.start, so.end = START - timedelta(days=6), START - timedelta(days=5)
    ranked = align.rank_ops(problem, result, "PRESS", [{"key": "due"}])
    placed = align.place(problem, result, "PRESS", ranked, 1, "backfill")
    assert all(p.end - p.start == pytest.approx(240.0) for p in placed)  # 4h run each


def test_waits_for_feeder_orders():
    problem = _problem()
    next(o for o in problem.orders if o.id == "A").predecessor_order_ids = ["B"]
    result = solve(problem, time_limit_seconds=5)
    b_end = align._wm(problem, next(so.end for so in result.operations if so.order_id == "B"))
    placed = {p.op_id: p for p in align.place(problem, result, "PRESS", ["A:10", "B:10", "C:10", "D:10", "E:10"], 2)}
    assert placed["A:10"].start >= b_end


def test_manual_pins_stay_put(solved):
    problem, result = solved
    ranked = align.rank_ops(problem, result, "PRESS", [{"key": "due"}])
    pin_at = START + timedelta(days=1, hours=8)
    placed = {p.op_id: p for p in align.place(problem, result, "PRESS", ranked, 1, "backfill", {"A:10": (0, pin_at)})}
    assert placed["A:10"].start == align._wm(problem, pin_at)
    spans = sorted((p.start, p.end) for p in placed.values())
    for a, b in zip(spans, spans[1:]):
        assert b[0] >= a[1]


@pytest.fixture
def client(tmp_path, monkeypatch, solved):
    monkeypatch.setenv("HOME", str(tmp_path))
    problem, result = solved
    api._state.update(problem=problem, result=result, pins={}, lanes={})
    return TestClient(api.app)


def test_align_apply_lock_clear_flow(client):
    r = client.post("/api/focus/align", json={"wc": "PRESS", "keys": [{"key": "tier"}, {"key": "due"}]})
    assert r.status_code == 200
    body = r.json()
    assert body["ranked"][0] == "B:10"
    assert {"late", "setups", "idle_hours", "first_slip"} <= set(body["metrics"]["proposed"])

    applied = client.post("/api/focus/apply", json={"wc": "PRESS", "source": "tier_due", "placements": [
        {**p, "locked": False} for p in body["placements"]
    ]})
    assert applied.json()["applied"] == 5
    events = client.get("/api/focus", params={"wc": "PRESS"}).json()["events"]["rows"]
    assert all(e["suggested"] and not e["pinned"] for e in events)

    assert client.post("/api/focus/pins/lock", json={"wc": "PRESS", "mode": "order"}).json()["count"] == 5
    events = client.get("/api/focus", params={"wc": "PRESS"}).json()["events"]["rows"]
    assert all(e["pinned"] and e["pinMode"] == "order" for e in events)

    assert client.delete("/api/focus/pins", params={"wc": "PRESS"}).json()["removed"] == 5


def test_manual_drag_pin_survives_realign(client):
    start = (START + timedelta(days=3, hours=7)).isoformat()
    r = client.put("/api/focus/pins", json={"pins": [{"op_id": "D:10", "lane": 0, "start": start}]})
    assert r.status_code == 200 and r.json()["pins"][0]["source"] == "manual"
    body = client.post("/api/focus/align", json={"wc": "PRESS", "keys": [{"key": "due"}]}).json()
    assert body["kept"] == ["D:10"]
    d = next(p for p in body["placements"] if p["op_id"] == "D:10")
    assert d["start"] == start


def test_hand_ordered_sequence(client):
    order = ["D:10", "C:10", "B:10", "A:10", "E:10"]
    body = client.post("/api/focus/align", json={"wc": "PRESS", "order": order, "mode": "strict"}).json()
    assert body["ranked"] == order
    bad = client.post("/api/focus/align", json={"wc": "PRESS", "order": ["NOPE:10"]})
    assert bad.status_code == 400


def test_presets_owner_and_sharing(client):
    me, other = {"X-Takt-User": "planner-a"}, {"X-Takt-User": "planner-b"}
    mine = client.post("/api/focus/presets", headers=me, json={"name": "Mine", "keys": [{"key": "due"}]}).json()
    shared = client.post("/api/focus/presets", headers=me, json={"name": "Team", "keys": [{"key": "tier"}], "shared": True}).json()

    seen_by_other = {p["id"] for p in client.get("/api/focus/keys", headers=other).json()["saved"]}
    assert shared["id"] in seen_by_other and mine["id"] not in seen_by_other

    assert client.delete(f"/api/focus/presets/{shared['id']}", headers=other).status_code == 403
    assert client.delete(f"/api/focus/presets/{shared['id']}", headers=me).status_code == 200
    assert client.post("/api/focus/presets", headers=me, json={"name": "Bad", "keys": [{"key": "zzz"}]}).status_code == 400
