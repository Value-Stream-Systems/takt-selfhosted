"""Work-center focus view: machine lanes + card payload."""
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from takt.api import app as api
from takt.engine.lanes import assign_lanes
from takt.models import ScheduledOperation

client = TestClient(api.app)
T0 = datetime(2026, 11, 2, 6)


def _op(oid: str, start_h: float, end_h: float) -> ScheduledOperation:
    return ScheduledOperation(
        operation_id=oid, order_id=oid.split(":")[0], work_center_id="WC",
        start=T0 + timedelta(hours=start_h), end=T0 + timedelta(hours=end_h),
    )


def _no_overlap(ops, lanes):
    by_lane: dict[int, list] = {}
    for op in ops:
        by_lane.setdefault(lanes[op.operation_id], []).append(op)
    for lane_ops in by_lane.values():
        lane_ops.sort(key=lambda o: o.start)
        for a, b in zip(lane_ops, lane_ops[1:]):
            assert b.start >= a.end


def test_lanes_never_overlap_and_reuse_freed_lanes():
    ops = [_op("A:10", 0, 4), _op("B:10", 1, 3), _op("C:10", 3, 6), _op("D:10", 4, 5)]
    lanes = assign_lanes(ops)
    _no_overlap(ops, lanes)
    assert max(lanes.values()) == 1  # two machines suffice


def test_lanes_stable_across_resolve():
    ops = [_op("A:10", 0, 4), _op("B:10", 1, 3)]
    first = assign_lanes(ops)
    # re-solve shifts times; previous lanes still free -> kept
    moved = [_op("A:10", 2, 6), _op("B:10", 2.5, 4)]
    second = assign_lanes(moved, first)
    assert second == first
    _no_overlap(moved, second)


def test_focus_endpoints_return_lanes_and_cards():
    r = client.post("/api/schedule/run?source=sample&strategy=due")
    assert r.status_code == 200
    centers = client.get("/api/focus/workcenters").json()["workCenters"]
    assert centers and centers[0]["hours"] >= centers[-1]["hours"]

    picks = [c["id"] for c in centers[:2]]
    body = client.get("/api/focus", params=[("wc", w) for w in picks]).json()
    resources = body["resources"]["rows"]
    assert {r["wcId"] for r in resources} == set(picks)
    events = {e["id"]: e for e in body["events"]["rows"]}
    assigns = body["assignments"]["rows"]
    assert len(assigns) == len(events) > 0
    for e in events.values():
        assert e["workCenter"] in picks
        for key in ("customer", "tier", "quantity", "navStatus", "material", "dueDate"):
            assert key in e

    assert client.get("/api/focus", params={"wc": "NOPE"}).status_code == 404


def test_pin_by_sequence_keeps_a_hand_placed_start_time():
    assert client.post("/api/schedule/run?source=sample&strategy=due").status_code == 200
    wc = client.get("/api/focus/workcenters").json()["workCenters"][0]["id"]
    client.delete("/api/focus/pins", params={"wc": wc})
    body = client.get("/api/focus", params={"wc": wc}).json()
    cards = body["events"]["rows"]
    assert len(cards) >= 2
    hand = cards[0]
    lane = int(next(a["resource"] for a in body["assignments"]["rows"] if a["event"] == hand["id"]).split("::")[1])
    r = client.put("/api/focus/pins", json={"pins": [{"op_id": hand["id"], "lane": lane, "start": hand["startDate"], "mode": "time"}]})
    assert r.status_code == 200

    assert client.post("/api/focus/pins/lock", json={"wc": wc, "mode": "order"}).status_code == 200
    modes = {e["id"]: e["pinMode"] for e in client.get("/api/focus", params={"wc": wc}).json()["events"]["rows"]}
    assert modes.pop(hand["id"]) == "time"
    assert set(modes.values()) == {"order"}

    # and it stays a time pin through a later Pin by time / Pin by sequence round trip
    client.post("/api/focus/pins/lock", json={"wc": wc, "mode": "time"})
    client.post("/api/focus/pins/lock", json={"wc": wc, "mode": "order"})
    modes = {e["id"]: e["pinMode"] for e in client.get("/api/focus", params={"wc": wc}).json()["events"]["rows"]}
    assert modes[hand["id"]] == "time" and sum(m == "order" for m in modes.values()) == len(modes) - 1
    client.delete("/api/focus/pins", params={"wc": wc})


def test_app_page_is_revalidated_on_every_visit():
    # a cached page would keep loading the previous UI bundle after a deployment
    assert client.get("/").headers["cache-control"] == "no-cache"
