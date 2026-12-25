"""Takt Warehouse directed work, API wiring, and the Business Central loader / write-back."""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi import HTTPException

from takt.models import (
    ComponentInfo,
    Operation,
    ProductionOrder,
    ScheduledOperation,
    ScheduleResult,
    SchedulingProblem,
    WorkCenter,
)
from takt.warehouse import api, inquiry, receiving, service, writeback
from takt.warehouse.availability import allocate
from takt.warehouse import parts as part_engine
from takt.warehouse import tasks as task_engine
from takt.warehouse.bc_source import load_bc_snapshot
from takt.warehouse.context import Ctx
from takt.warehouse.models import ActivityLine, ExpectedLot, InboundLine, LotStock, OutboundLine
from takt.warehouse.production import apply_schedule, material_reality, staging_plan
from takt.warehouse.replenishment import replenishment_plan
from takt.warehouse.settings import WarehouseSettings
from takt.warehouse.shipments import shipment_plan
from takt.warehouse.store import WarehouseStore
from takt.warehouse.waves import plan_waves

from test_warehouse_planning import NOW, TODAY, item, order, stock, warehouse


@pytest.fixture()
def store(tmp_path: Path) -> WarehouseStore:
    s = WarehouseStore(tmp_path / "wh.db")
    s.upsert_worker("2", "Ana")
    s.upsert_worker("3", "Ben")
    return s


def _two_order_warehouse():
    """Two orders on one pick face, reserve above it, a far-away second item."""
    snap = warehouse(aisles=3, bays=8)
    item(snap, "A")
    item(snap, "B")
    stock(snap, "03-01-1", "A", 20, fixed=True, min_qty=5, max_qty=40)
    stock(snap, "01-08-1", "B", 20, fixed=True, min_qty=5, max_qty=40)
    order(snap, "SO-1", "A", 4)
    order(snap, "SO-1", "B", 2, line=20000)
    order(snap, "SO-2", "A", 6)
    return snap


def _release_first_wave(ctx: Ctx, store: WarehouseStore) -> list[dict]:
    return task_engine.release_wave(ctx, store, plan_waves(ctx)[0], by="1")


# ---- releasing and confirming ----------------------------------------------------------

def test_release_reserves_stock_and_takes_the_lines_out_of_planning(store):
    ctx = Ctx(_two_order_warehouse())
    tasks = _release_first_wave(ctx, store)
    assert len(tasks) == 3 and {t["kind"] for t in tasks} == {"pick"}
    assert ctx.idx.content("03-01-1", "A").pick_qty == 10
    assert all(o.status == "released" for o in ctx.alloc.orders)
    assert plan_waves(ctx) == []  # nothing left to release
    assert store.wave_counts() == {"1214-UPS": 1}


def test_confirming_a_pick_moves_the_stock_and_wrong_scans_are_rejected(store):
    ctx = Ctx(_two_order_warehouse())
    _release_first_wave(ctx, store)
    t = task_engine.next_task(ctx, store, "2")
    with pytest.raises(task_engine.TaskError) as wrong_bin:
        task_engine.confirm_task(ctx, store, t["id"], "2", t["qty"], bin_code="99-99-9")
    assert wrong_bin.value.status == 400 and "Wrong bin" in wrong_bin.value.message
    with pytest.raises(task_engine.TaskError) as too_many:
        task_engine.confirm_task(ctx, store, t["id"], "2", t["qty"] + 1, bin_code=t["from_bin"])
    assert too_many.value.status == 400

    before = ctx.idx.content(t["from_bin"], t["item_no"]).qty
    done = task_engine.confirm_task(ctx, store, t["id"], "2", t["qty"], bin_code=t["from_bin"].lower())
    assert done["status"] == "done"
    assert ctx.idx.content(t["from_bin"], t["item_no"]).qty == before - t["qty"]
    assert ctx.idx.content("SHIP", t["item_no"]).qty == t["qty"]
    line = next(o for o in ctx.snap.outbound if o.document_no == t["document_no"] and o.line_no == t["line_no"])
    assert (line.qty_picked, line.qty_on_pick) == (t["qty"], 0)
    with pytest.raises(task_engine.TaskError) as again:  # already closed
        task_engine.confirm_task(ctx, store, t["id"], "2", t["qty"])
    assert again.value.status == 409


def test_short_pick_holds_the_face_queues_an_urgent_count_and_the_count_releases_it(store):
    ctx = Ctx(_two_order_warehouse())
    _release_first_wave(ctx, store)
    pick_a = next(t for t in store.tasks(states=("open",)) if t["item_no"] == "A" and t["qty"] == 6)
    done = task_engine.confirm_task(ctx, store, pick_a["id"], "2", 2, bin_code="03-01-1")  # found 2 of 6
    assert done["status"] == "short"
    face = ctx.idx.content("03-01-1", "A")
    assert face.hold == "short pick"
    assert [e["kind"] for e in store.exceptions()] == ["short_pick"]

    # the 4 that were not picked are back in planning, but the face is not offered again
    so2 = ctx.alloc.order("SO-2")
    assert so2.lines[0].line.to_plan == 4 and so2.lines[0].alloc == 0
    assert so2.lines[0].reasons[0].code == "count"

    nxt = task_engine.next_task(ctx, store, "3")  # a different worker gets the count first
    assert (nxt["kind"], nxt["from_bin"], nxt["priority"]) == ("count", "03-01-1", task_engine.P_URGENT)
    task_engine.confirm_task(ctx, store, nxt["id"], "3", 9, bin_code="03-01-1")  # system said 18
    assert (face.qty, face.hold) == (9, "")
    kinds = {e["kind"]: e for e in store.exceptions()}
    assert set(kinds) == {"count_variance"} and kinds["count_variance"]["qty"] == -9
    assert ctx.alloc.order("SO-2").lines[0].alloc == 4  # pickable again


def test_urgent_replenishment_comes_before_picks_and_tops_up_the_face(store):
    snap = warehouse()
    item(snap, "A")
    stock(snap, "01-01-1", "A", 1, fixed=True, min_qty=5, max_qty=30)
    stock(snap, "01-01-2", "A", 100)
    order(snap, "SO-1", "A", 10)
    ctx = Ctx(snap)
    assert ctx.alloc.order("SO-1").status == "partial"
    created = task_engine.add_moves(ctx, store, replenishment_plan(ctx)["moves"])
    assert len(created) == 1 and created[0]["priority"] == task_engine.P_URGENT
    assert task_engine.add_moves(ctx, store, replenishment_plan(ctx)["moves"]) == []  # not queued twice

    t = task_engine.next_task(ctx, store, "2")
    assert (t["kind"], t["why"]) == ("replen", "A pick is waiting on this")
    task_engine.confirm_task(ctx, store, t["id"], "2", t["qty"], bin_code="01-01-2", to_bin="01-01-1")
    assert ctx.idx.content("01-01-1", "A").qty == 30
    assert ctx.alloc.order("SO-1").status == "ready"
    assert ctx.incoming[("01-01-1", "A")] == 0


def test_a_task_on_the_way_is_interleaved_only_when_the_wave_has_time(store):
    snap = _two_order_warehouse()
    item(snap, "C")
    stock(snap, "03-02-2", "C", 50)
    ctx = Ctx(snap)
    _release_first_wave(ctx, store)
    # a low-priority top-up whose source is next to the first pick (03-01-1)
    task_engine.add_moves(ctx, store, [{"item_no": "C", "from_bin": "03-02-2", "to_bin": "03-03-1", "qty": 5}])
    first = task_engine.next_task(ctx, store, "2")
    assert (first["kind"], first["interleaved"], first["why"]) == ("replen", 1, "On your way to the next pick")
    # one side task between picks: with a second one just as close, the pick still comes next
    task_engine.add_moves(ctx, store, [{"item_no": "C", "from_bin": "03-02-2", "to_bin": "03-04-1", "qty": 5}])
    task_engine.confirm_task(ctx, store, first["id"], "2", 5, bin_code="03-02-2", to_bin="03-03-1")
    assert task_engine.next_task(ctx, store, "2")["kind"] == "pick"

    # same situation, but the pick deadline is minutes away: picks only
    late = Ctx(_two_order_warehouse_with_c(), WarehouseSettings())
    late.snap.as_of = datetime(2026, 12, 14, 14, 25)
    store2 = WarehouseStore(Path(store.db_path).with_name("late.db"))
    store2.upsert_worker("2", "Ana")
    _release_first_wave(late, store2)
    task_engine.add_moves(late, store2, [{"item_no": "C", "from_bin": "03-02-2", "to_bin": "03-03-1", "qty": 5}])
    assert task_engine.next_task(late, store2, "2")["kind"] == "pick"


def _two_order_warehouse_with_c():
    snap = _two_order_warehouse()
    item(snap, "C")
    stock(snap, "03-02-2", "C", 50)
    return snap


def test_a_pick_walk_belongs_to_one_worker_and_a_skipped_task_goes_to_someone_else(store):
    ctx = Ctx(_two_order_warehouse())
    _release_first_wave(ctx, store)
    first = task_engine.next_task(ctx, store, "2")
    task_engine.start_task(store, first["id"], "2")
    assert task_engine.next_task(ctx, store, "2")["id"] == first["id"]  # finish what is in hand
    assert task_engine.next_task(ctx, store, "3") is None  # the only walk is claimed
    with pytest.raises(task_engine.TaskError) as taken:
        task_engine.start_task(store, first["id"], "3")
    assert taken.value.status == 409

    task_engine.skip_task(store, first["id"], "2", "aisle blocked")
    assert task_engine.next_task(ctx, store, "2")["id"] != first["id"]
    assert task_engine.next_task(ctx, store, "3")["id"] == first["id"]
    assert [e["kind"] for e in store.exceptions()] == ["skipped"]


def test_reloading_the_demo_replays_confirmed_work(store, monkeypatch, tmp_path):
    monkeypatch.setenv("TAKT_WAREHOUSE_SETTINGS", str(tmp_path / "settings.json"))
    service.configure(store=store)
    try:
        today = datetime.now().replace(hour=8, minute=30, second=0, microsecond=0)
        ctx = service.load("demo", as_of=today)
        task_engine.add_moves(ctx, store, service.replenishment_view(ctx)["moves"])
        wave = next(w for w in service.planned_waves(ctx) if w.kind == "ship")
        service.release(ctx, wave.id, by="2001")
        for n in range(25):  # work part of the queue, one pick short
            t = task_engine.next_task(ctx, store, "2002")
            qty = t["qty"] - 1 if (n == 20 and t["kind"] == "pick") else t["qty"]
            task_engine.confirm_task(ctx, store, t["id"], "2002", qty, bin_code=t["from_bin"])
        live = {(c.bin, c.item_no): (c.qty, c.pick_qty, c.hold) for c in ctx.snap.contents if c.qty or c.pick_qty}
        live_lines = {o.key: (o.qty_picked, o.qty_on_pick) for o in ctx.snap.outbound}

        fresh = service.load("demo", as_of=today)
        again = {(c.bin, c.item_no): (c.qty, c.pick_qty, c.hold) for c in fresh.snap.contents if c.qty or c.pick_qty}
        assert again == live
        assert {o.key: (o.qty_picked, o.qty_on_pick) for o in fresh.snap.outbound} == live_lines
    finally:
        service.configure(store=None)


# ---- production link -----------------------------------------------------------------------

def _problem() -> SchedulingProblem:
    return SchedulingProblem(
        horizon_start=NOW,
        work_centers=[WorkCenter(id="WC1", name="Assembly")],
        orders=[
            ProductionOrder(
                id="RPO-1", item_no="FG", due_date=NOW + timedelta(days=2), nav_status=3,
                operations=[Operation(id="RPO-1/10", order_id="RPO-1", sequence=10, work_center_id="WC1")],
                components=[
                    ComponentInfo(item_no="A", required_qty=50, consumed_qty=10, on_hand=200),
                    ComponentInfo(item_no="SUB", required_qty=5, supplied_by_prod_order=True),
                ],
            ),
            ProductionOrder(id="FPO-2", item_no="FG", due_date=NOW, nav_status=2,
                            components=[ComponentInfo(item_no="A", required_qty=99, on_hand=200)]),
        ],
    )


def _component_line() -> OutboundLine:
    return OutboundLine(source_type="production", document_no="RPO-1", line_no=10000, item_no="A", qty=40,
                        ship_date=TODAY + timedelta(days=2), due=NOW + timedelta(days=2), to_bin="PROD")


def test_component_demand_is_retimed_to_the_first_scheduled_operation():
    start = NOW + timedelta(hours=3)
    result = ScheduleResult(status="OPTIMAL", horizon_start=NOW, operations=[
        ScheduledOperation(operation_id="RPO-1/20", order_id="RPO-1", work_center_id="WC1",
                           start=start + timedelta(hours=4), end=start + timedelta(hours=5)),
        ScheduledOperation(operation_id="RPO-1/10", order_id="RPO-1", work_center_id="WC1",
                           start=start, end=start + timedelta(hours=1)),
    ])
    line, sale = _component_line(), OutboundLine(document_no="RPO-1", item_no="A", qty=1, ship_date=TODAY)
    assert apply_schedule([line, sale], _problem(), result) == 1
    assert (line.due, line.ship_date, line.customer) == (start, TODAY, "Assembly")
    assert sale.due is None  # a sales document that happens to share the number is left alone


def test_material_reality_shows_on_hand_the_warehouse_cannot_pick():
    snap = warehouse()
    item(snap, "A")
    stock(snap, "01-01-1", "A", 15)  # pickable
    stock(snap, "RECEIVE", "A", 120)
    stock(snap, "QC", "A", 65)
    snap.outbound.append(_component_line())
    ctx = Ctx(snap)
    (row,) = material_reality(_problem(), ctx)
    assert (row["item_no"], row["schedule_on_hand"], row["pickable"]) == ("A", 200, 15)
    assert row["where"] == {"receive": 120, "qc": 65}
    (staging,) = staging_plan(ctx)["orders"]
    assert staging["state"] == "short" and staging["lines"][0]["short"] == 25


# ---- API wiring --------------------------------------------------------------------------------

@pytest.fixture()
def demo_api(monkeypatch, tmp_path):
    monkeypatch.setenv("TAKT_WAREHOUSE_SETTINGS", str(tmp_path / "settings.json"))
    store = WarehouseStore(tmp_path / "demo.db")  # empty: the demo roster is seeded on load
    service.configure(store=store)
    service.load("demo", as_of=datetime.now().replace(hour=8, minute=30, second=0, microsecond=0))
    yield store
    service.configure(store=None)


def test_api_release_work_and_apply_in_demo_mode(demo_api):
    assert api.status()["source"] == "demo"
    before = api.overview()
    assert before["alerts"] and before["orders"]["due"] > 0

    assert api.replenishment_tasks()["tasks"] > 0
    wave_id = next(w["id"] for w in api.waves()["waves"] if w["kind"] == "ship")
    assert api.release_wave(wave_id, api.ReleaseRequest(by="2001"))["tasks"] > 0
    with pytest.raises(HTTPException) as gone:
        api.release_wave(wave_id)
    assert gone.value.status_code == 404
    released = next(w for w in api.waves()["waves"] if w["id"] == wave_id)
    assert released["state"] == "released" and released["tasks_done"] == 0
    assert api.wave(wave_id)["picking"]["batches"]

    nxt = api.next_task("2002")
    assert nxt["task"] is not None and nxt["remaining"] > 0
    with pytest.raises(HTTPException) as unknown:
        api.next_task("nobody")
    assert unknown.value.status_code == 404
    with pytest.raises(HTTPException) as wrong:
        api.confirm_task(nxt["task"]["id"], api.ConfirmRequest(badge="2002", qty=1, bin="NOPE"))
    assert wrong.value.status_code == 400

    # rankings and limits apply straight to the demo warehouse and survive a reload
    assert api.slotting_rankings()["applied"] > 0
    assert api.replenishment_limits()["applied"] > 0
    service.load("demo", as_of=service.ctx().now)
    assert api.slotting()["rankings"] == []
    assert api.health()["score"] > before["health"]["score"]
    assert api.post_tasks()["dry_run"] is True


def test_dock_pins_through_the_api_and_unknown_doors_are_refused(demo_api):
    first = api.dock()["appointments"][0]
    start = first["start"][:11] + "13:00:00"
    moved = api.pin_appointment(first["id"], api.PinRequest(door=first["door"], start=start))
    assert next(a for a in moved["appointments"] if a["id"] == first["id"])["start"] == start
    with pytest.raises(HTTPException) as bad:
        api.pin_appointment(first["id"], api.PinRequest(door="D99", start=start))
    assert bad.value.status_code == 400
    back = api.unpin_appointment(first["id"])
    assert not next(a for a in back["appointments"] if a["id"] == first["id"])["pinned"]


# ---- Business Central loader and write-back -------------------------------------------------------

class FakeBC:
    """Stands in for BCClient: canned Takt warehouse API rows, records writes."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.rows = {
            "taktWhseLocations": [
                {"code": "BLUE", "directedPutAwayAndPick": False, "binMandatory": False},
                {"code": "WHITE", "directedPutAwayAndPick": True, "binMandatory": True,
                 "receiptBinCode": "W-08-0001", "shipmentBinCode": "W-09-0001",
                 "adjustmentBinCode": "W-11-0001", "crossDockBinCode": "W-14-0001",
                 "toProductionBinCode": "W-07-0002"},
            ],
            "taktWhseBinTypes": [
                {"code": "RECEIVE", "receive": True}, {"code": "SHIP", "ship": True},
                {"code": "PUTPICK", "putAway": True, "pick": True}, {"code": "QC"},
            ],
            "taktWhseZones": [{"code": "PICK", "description": "Picking"}],
            "taktWhseBins": [
                {"systemId": "b1", "code": "W-01-0001", "zoneCode": "PICK", "binTypeCode": "PUTPICK",
                 "binRanking": 100, "maximumCubage": 500, "maximumWeight": 0, "blockMovement": "_x0020_"},
                {"systemId": "b2", "code": "W-01-0002", "zoneCode": "PICK", "binTypeCode": "PUTPICK",
                 "binRanking": 100, "blockMovement": "Outbound"},
                {"systemId": "b3", "code": "W-08-0001", "zoneCode": "RECEIVE", "binTypeCode": "RECEIVE"},
                {"systemId": "b4", "code": "W-09-0001", "zoneCode": "SHIP", "binTypeCode": "SHIP"},
                {"systemId": "b5", "code": "W-11-0001", "zoneCode": "QC", "binTypeCode": "QC"},
            ],
            "taktWhseEntries": [
                {"registeringDate": "2026-12-10", "binCode": "W-01-0001", "itemNo": "LS-75", "qtyBase": -4,
                 "entryType": "Movement", "whseDocumentType": "Shipment", "referenceDocument": "Pick"},
                {"registeringDate": "2026-12-10", "binCode": "W-09-0001", "itemNo": "LS-75", "qtyBase": 4,
                 "entryType": "Movement", "whseDocumentType": "Shipment", "referenceDocument": "Pick"},
                {"registeringDate": "2026-12-09", "binCode": "W-01-0001", "itemNo": "LS-75", "qtyBase": 48,
                 "entryType": "Movement", "whseDocumentType": "Receipt", "referenceDocument": "Put_x002D_away"},
                {"registeringDate": "2026-12-11", "binCode": "W-01-0001", "itemNo": "LS-75", "qtyBase": -2,
                 "entryType": "Negative_x0020_Adjmt_x002E_", "whseDocumentType": "Whse_x002E__x0020_Journal",
                 "referenceDocument": "_x0020_"},
                {"registeringDate": "2026-12-11", "binCode": "W-11-0001", "itemNo": "LS-75", "qtyBase": 2,
                 "entryType": "Positive_x0020_Adjmt_x002E_", "whseDocumentType": "Whse_x002E__x0020_Journal",
                 "referenceDocument": "_x0020_"},
            ],
            "taktWhseBinContents": [
                {"systemId": "c1", "binCode": "W-01-0001", "itemNo": "LS-75", "quantityBase": 42, "fixed": True,
                 "default": True, "minQty": 1, "maxQty": 4, "qtyPerUnitOfMeasure": 12, "pickQuantityBase": 6},
                {"systemId": "c2", "binCode": "W-08-0001", "itemNo": "LS-75", "quantityBase": 24, "fixed": False,
                 "qtyPerUnitOfMeasure": 1},
                {"systemId": "c3", "binCode": "W-01-0002", "itemNo": "OLD", "quantityBase": 0, "fixed": False},
                {"systemId": "c4", "binCode": "W-01-0001", "itemNo": "LS-75", "quantityBase": 6, "fixed": False,
                 "qtyPerUnitOfMeasure": 1, "pickQuantityBase": 0},  # same bin and item, loose pieces
            ],
            "taktWhseShipments": [{"systemId": "s1", "no": "SH000001", "shippingAgentCode": "UPS"}],
            "taktWhseShipmentLines": [
                {"no": "SH000001", "lineNo": 10000, "sourceDocument": "Sales_x0020_Order", "sourceNo": "S-1001",
                 "sourceLineNo": 10000, "itemNo": "LS-75", "qtyOutstandingBase": 20, "qtyPickedBase": 5,
                 "qtyShippedBase": 2, "pickQtyBase": 6, "shipmentDate": "2026-12-14",
                 "destinationNo": "10000", "destinationName": "Adatum", "shippingAdvice": "Complete",
                 "binCode": "W-09-0001"},
                {"no": "SH000001", "lineNo": 20000, "sourceNo": "S-1001", "sourceLineNo": 20000,
                 "itemNo": "LS-75", "qtyOutstandingBase": 0, "shipmentDate": "2026-12-14"},
            ],
            "taktProdOrderComponents": [
                {"status": "Released", "prodOrderNo": "RPO-7", "lineNo": 10000, "itemNo": "LS-75",
                 "remainingQtyBase": 30, "expectedQtyBase": 40, "qtyPickedBase": 25, "pickQtyBase": 0,
                 "dueDate": "2026-12-15", "binCode": ""},
                {"status": "Firm_x0020_Planned", "prodOrderNo": "FPO-8", "lineNo": 10000, "itemNo": "LS-75",
                 "remainingQtyBase": 9, "dueDate": "2026-12-16"},
            ],
            "taktPurchaseLines": [
                {"documentNo": "PO-1", "lineNo": 10000, "no": "LS-75", "outstandingQtyBase": 96,
                 "expectedReceiptDate": "2026-12-16", "buyFromVendorNo": "V-10"},
                {"documentNo": "PO-2", "lineNo": 10000, "no": "LS-75", "outstandingQtyBase": 0,
                 "expectedReceiptDate": "2026-12-16"},
            ],
            "taktWhseActivities": [{"systemId": "a1", "no": "PI000007", "type": "Pick"}],
            "taktWhseActivityLines": [
                {"systemId": "l1", "activityType": "Pick", "no": "PI000007", "lineNo": 10000, "actionType": "Take",
                 "itemNo": "LS-75", "binCode": "W-01-0001", "qtyOutstandingBase": 6, "qtyPerUnitOfMeasure": 1,
                 "qtyToHandle": 6, "sourceNo": "S-1001", "sourceLineNo": 10000},
                {"systemId": "l2", "activityType": "Pick", "no": "PI000007", "lineNo": 20000, "actionType": "Place",
                 "itemNo": "LS-75", "binCode": "W-09-0001", "qtyOutstandingBase": 6, "qtyPerUnitOfMeasure": 1,
                 "qtyToHandle": 6, "sourceNo": "S-1001", "sourceLineNo": 10000},
                {"systemId": "l3", "activityType": "Pick", "no": "PI000007", "lineNo": 30000, "actionType": "Take",
                 "itemNo": "OTHER", "binCode": "W-01-0002", "qtyOutstandingBase": 3, "qtyPerUnitOfMeasure": 1,
                 "qtyToHandle": 3, "sourceNo": "S-1002", "sourceLineNo": 10000},
                {"systemId": "l4", "activityType": "Pick", "no": "PI000007", "lineNo": 40000, "actionType": "Place",
                 "itemNo": "OTHER", "binCode": "W-09-0001", "qtyOutstandingBase": 3, "qtyPerUnitOfMeasure": 1,
                 "qtyToHandle": 3, "sourceNo": "S-1002", "sourceLineNo": 10000},
            ],
            "taktWhseItemUnits": [{"itemNo": "LS-75", "code": "PCS", "cubage": 2.5, "weight": 1.2},
                                  {"itemNo": "LS-75", "code": "BOX", "cubage": 30, "weight": 15}],
            "taktWhseItems": [
                {"no": "LS-75", "description": "Loudspeaker", "baseUnitOfMeasure": "PCS", "unitCost": 36,
                 "putAwayTemplateCode": "STD", "physInvtCountingPeriodCode": "FAST",
                 "lastCountingPeriodUpdate": "2026-11-01"},
                {"no": "UNUSED", "description": "Not at this location", "baseUnitOfMeasure": "PCS"},
            ],
            "taktWhseEmployees": [{"userId": "ANNA"}],
        }

    def get_all(self, entity, select=None, filter_=None, page_size=5000):
        return [dict(r) for r in self.rows.get(entity, [])]

    def iter_rows(self, entity, select=None, filter_=None, page_size=5000):
        yield from self.get_all(entity)

    def patch_entity(self, entity, system_id, body):
        self.calls.append(("PATCH", entity, system_id, body))
        return _Resp()

    def invoke_bound_action(self, entity, system_id, action, body):
        self.calls.append((action, entity, system_id, body))
        return _Resp()


class _Resp:
    ok = True
    text = "ok"


def test_bc_loader_builds_a_snapshot_from_the_connector_rows():
    snap = load_bc_snapshot(client=FakeBC(), as_of=NOW)
    assert (snap.location, snap.directed, snap.source) == ("WHITE", True, "bc")  # first directed location
    assert (snap.receipt_bin, snap.shipment_bin, snap.adjustment_bin) == ("W-08-0001", "W-09-0001", "W-11-0001")
    assert {b.code: b.block for b in snap.bins}["W-01-0002"] == "outbound"

    face = next(c for c in snap.contents if c.bin == "W-01-0001")
    assert (face.qty, face.pick_qty, face.fixed) == (48, 6, True)  # boxes and loose pieces in one row
    assert (face.min_qty, face.max_qty) == (12, 48)  # Min./Max. are in boxes of 12
    assert face.last_inbound.isoformat() == "2026-12-09"
    assert len(snap.contents) == 2  # the empty, non-fixed content row is dropped

    (sale,) = [o for o in snap.outbound if o.source_type == "sales"]
    assert (sale.document_no, sale.customer, sale.carrier, sale.ship_complete) == ("S-1001", "Adatum", "UPS", True)
    assert (sale.qty, sale.qty_picked, sale.qty_on_pick, sale.to_plan) == (20, 3, 6, 11)
    (comp,) = [o for o in snap.outbound if o.source_type == "production"]  # released orders only
    assert (comp.document_no, comp.qty, comp.qty_picked, comp.to_bin) == ("RPO-7", 30, 15, "W-07-0002")

    assert [(i.document_no, i.qty, i.vendor) for i in snap.inbound] == [("PO-1", 96, "V-10")]
    assert [(h.kind, h.qty) for h in snap.history] == [("pick", -4), ("put-away", 48), ("adjustment", -2)]
    (it,) = snap.items  # only items in use here, sized from the base unit of measure
    assert (it.no, it.unit_cubage, it.unit_weight, it.counting_period) == ("LS-75", 2.5, 1.2, "FAST")

    ctx = Ctx(snap)
    assert ctx.idx.role("W-08-0001") == "receive" and ctx.idx.role("W-11-0001") == "adjust"
    assert ctx.alloc.stock["LS-75"].pickable == 42


def test_breakbulk_lines_and_picks_without_a_bin_are_not_given_to_workers(store):
    bc = FakeBC()
    line = {"activityType": "Pick", "no": "PI000008", "itemNo": "LS-75", "qtyOutstandingBase": 12,
            "sourceNo": "S-1003", "sourceLineNo": 10000}
    bc.rows["taktWhseActivityLines"] = [
        # one case broken into pieces inside the bin, then the pieces picked to the ship bin
        {**line, "lineNo": 10000, "actionType": "Take", "binCode": "W-01-0001", "breakbulkNo": 1},
        {**line, "lineNo": 20000, "actionType": "Place", "binCode": "W-01-0001", "breakbulkNo": 1},
        {**line, "lineNo": 30000, "actionType": "Take", "binCode": "W-01-0001", "breakbulkNo": 0},
        {**line, "lineNo": 40000, "actionType": "Place", "binCode": "W-09-0001", "breakbulkNo": 0},
        # Always Create Pick Line: BC made the line although it found no stock
        {**line, "lineNo": 50000, "actionType": "Take", "binCode": "", "sourceLineNo": 20000},
        {**line, "lineNo": 60000, "actionType": "Place", "binCode": "W-09-0001", "sourceLineNo": 20000},
        # somebody deleted the place line of this one
        {**line, "lineNo": 70000, "actionType": "Take", "binCode": "W-01-0001", "sourceLineNo": 30000},
    ]
    ctx = Ctx(load_bc_snapshot(client=bc, as_of=NOW))
    assert task_engine.sync_activities(ctx, store) == 1
    (pick,) = store.tasks()
    assert (pick["from_bin"], pick["to_bin"], pick["bc_line"], pick["bc_place_line"]) == (
        "W-01-0001", "W-09-0001", 30000, 40000)
    assert task_engine.undirectable(ctx) == {"no_bin": 1, "no_place": 1, "documents": 1}


def test_a_pick_in_pieces_from_a_case_bin_is_one_task_in_cases(store):
    bc = FakeBC()
    bc.rows["taktWhseBinContents"] = [
        {"systemId": "c1", "binCode": "W-01-0001", "itemNo": "LS-75", "quantityBase": 120, "unitOfMeasureCode": "CA",
         "qtyPerUnitOfMeasure": 12},
        {"systemId": "c2", "binCode": "W-01-0001", "itemNo": "LS-75", "quantityBase": 5, "unitOfMeasureCode": "PCS",
         "qtyPerUnitOfMeasure": 1},
    ]
    line = {"activityType": "Pick", "no": "PI000009", "itemNo": "LS-75", "sourceNo": "S-1004", "sourceLineNo": 10000}
    bc.rows["taktWhseActivities"] = [{"systemId": "a9", "no": "PI000009", "type": "Pick"}]
    bc.rows["taktWhseActivityLines"] = [
        # the customer ordered 24 pieces; the bin holds cases of 12
        {**line, "systemId": "k1", "lineNo": 10000, "actionType": "Take", "binCode": "W-01-0001", "breakbulkNo": 1,
         "unitOfMeasureCode": "CA", "qtyPerUnitOfMeasure": 12, "qtyOutstandingBase": 24, "qtyToHandle": 2},
        {**line, "systemId": "k2", "lineNo": 20000, "actionType": "Place", "binCode": "W-01-0001", "breakbulkNo": 1,
         "unitOfMeasureCode": "PCS", "qtyPerUnitOfMeasure": 1, "qtyOutstandingBase": 24, "qtyToHandle": 24},
        {**line, "systemId": "k3", "lineNo": 30000, "actionType": "Take", "binCode": "W-01-0001",
         "unitOfMeasureCode": "PCS", "qtyPerUnitOfMeasure": 1, "qtyOutstandingBase": 24, "qtyToHandle": 24},
        {**line, "systemId": "k4", "lineNo": 40000, "actionType": "Place", "binCode": "W-09-0001",
         "unitOfMeasureCode": "PCS", "qtyPerUnitOfMeasure": 1, "qtyOutstandingBase": 24, "qtyToHandle": 24},
    ]
    ctx = Ctx(load_bc_snapshot(client=bc, as_of=NOW))
    assert ctx.idx.pack("W-01-0001", "LS-75") == ("CA", 12)  # cases and loose pieces: a case bin
    assert task_engine.sync_activities(ctx, store) == 1
    (pick,) = store.tasks()
    assert (pick["qty"], pick["uom"], pick["pack_uom"], pick["pack_qty"]) == (24, "PCS", "CA", 12)

    # one case picked of two: Takt sets the pick lines and leaves the breakbulk pair to the connector
    task_engine.confirm_task(ctx, store, pick["id"], "2", 12, bin_code="W-01-0001")
    actions = writeback.task_actions([t for t in store.tasks(states=("done", "short")) if not t["posted"]])
    writeback.execute(actions, "WHITE", client=bc)
    assert bc.calls == [
        ("PATCH", "taktWhseActivityLines", "k3", {"qtyToHandle": 12.0}),
        ("PATCH", "taktWhseActivityLines", "k4", {"qtyToHandle": 12.0}),
        ("register", "taktWhseActivities", "a9", {}),
    ]


def test_task_store_gains_the_unit_columns_on_an_existing_database(tmp_path):
    import sqlite3

    from takt.warehouse.store import WarehouseStore

    db = tmp_path / "old.db"
    WarehouseStore(db)
    with sqlite3.connect(db) as cx:  # a database from before case picking
        for col in ("uom", "pack_uom", "pack_qty"):
            cx.execute(f"ALTER TABLE wh_task DROP COLUMN {col}")
    task = WarehouseStore(db).add_task(item_no="A", qty=24, uom="EA", pack_uom="CA", pack_qty=12)
    assert WarehouseStore(db).task(task["id"])["pack_qty"] == 12


def test_let_downs_are_created_as_open_movements_in_the_unit_the_bin_holds():
    bc = FakeBC()
    bc.rows["taktWhseBinContents"] = [
        {"systemId": "r1", "binCode": "W-01-0002", "itemNo": "LS-75", "quantityBase": 432, "pickQuantityBase": 0,
         "unitOfMeasureCode": "CA", "qtyPerUnitOfMeasure": 12},
        {"systemId": "r2", "binCode": "W-01-0002", "itemNo": "LS-75", "quantityBase": 5, "pickQuantityBase": 0,
         "unitOfMeasureCode": "PCS", "qtyPerUnitOfMeasure": 1},
    ]
    actions = writeback.movement_actions([
        {"from_bin": "W-01-0002", "to_bin": "W-01-0001", "item_no": "LS-75", "qty": 437.0, "whole_bin": True},
        {"from_bin": "W-99-9999", "to_bin": "W-01-0001", "item_no": "LS-75", "qty": 10.0},
    ])
    writeback.execute(actions, "WHITE", client=bc)
    assert bc.calls == [  # 36 cases and 5 loose pieces: two movements, neither registered
        ("createMovement", "taktWhseBinContents", "r1", {"toBinCode": "W-01-0001", "quantity": 36.0}),
        ("createMovement", "taktWhseBinContents", "r2", {"toBinCode": "W-01-0001", "quantity": 5.0}),
    ]
    assert [(a.sent, a.response) for a in actions] == [
        (True, "movement created"), (False, "record not found in Business Central")]


def test_release_holds_a_shipment_until_its_stock_is_out_of_reserve(store):
    snap = warehouse()
    item(snap, "FLOOR")
    item(snap, "UP")
    stock(snap, "01-01-1", "FLOOR", 40)
    stock(snap, "02-01-2", "UP", 50)  # only in reserve
    order(snap, "SO-1", "FLOOR", 10, shipment_no="SH1")
    order(snap, "SO-2", "FLOOR", 5, shipment_no="SH2")
    order(snap, "SO-2", "UP", 12, line=20000, shipment_no="SH2")
    service.configure(store=store)
    try:
        ctx = Ctx(snap)
        plan = service.release_plan(ctx, ["SO-1", "SO-2"])
        assert plan["shipments"] == ["SH1"]  # pickable now: its pick is created
        assert plan["held"] == [{"shipment": "SH2", "order": "SO-2", "waiting_on": ["UP"], "letdowns_open": []}]
        assert [(m["from_bin"], m["qty"]) for m in plan["letdowns"]] == [("02-01-2", 50.0)]

        # the let-down is done: the shipment is no longer held and nothing more comes down
        task_engine.add_moves(ctx, store, plan["letdowns"])
        (move,) = store.tasks(kind="replen")
        task_engine.confirm_task(ctx, store, move["id"], "2", move["qty"], bin_code=move["from_bin"],
                                 to_bin=move["to_bin"])
        after = service.release_plan(Ctx(snap), ["SO-1", "SO-2"])
        assert (after["shipments"], after["held"], after["letdowns"]) == (["SH1", "SH2"], [], [])
    finally:
        service.configure(store=None)


def test_orders_combined_on_one_shipment_are_planned_held_and_released_together(store):
    snap = warehouse()
    item(snap, "FLOOR")
    item(snap, "UP")
    stock(snap, "01-01-1", "FLOOR", 40)
    stock(snap, "02-01-2", "UP", 50)  # only in reserve
    order(snap, "SO-1", "FLOOR", 10, shipment_no="SH1")
    order(snap, "SO-2", "FLOOR", 5, shipment_no="SH1", ship_date=TODAY + timedelta(days=3))
    order(snap, "SO-3", "FLOOR", 5, shipment_no="SH2")
    order(snap, "SO-4", "UP", 12, shipment_no="SH2")
    service.configure(store=store)
    try:
        ctx = Ctx(snap)
        # Business Central picks SH1 whole, so the later order goes in the wave of the earlier one
        assert [sorted({ls.line.document_no for ls in w.lines}) for w in plan_waves(ctx)] == [["SO-1", "SO-2", "SO-3"]]
        # SO-4 only shares SH2 with SO-3, but its stock is in reserve: the shipment waits for it
        plan = service.release_plan(ctx, ["SO-1", "SO-3"])
        assert (plan["shipments"], plan["documents"], plan["also"]) == (["SH1"], ["SO-1", "SO-2"], ["SO-2"])
        assert [(h["shipment"], h["order"], h["waiting_on"]) for h in plan["held"]] == [("SH2", "SO-3", ["UP"])]
    finally:
        service.configure(store=None)


def test_shipment_plan_says_what_ships_now_what_needs_reserve_and_what_is_short():
    snap = warehouse()
    for no in ("FLOOR", "UP", "GONE"):
        item(snap, no)
    stock(snap, "01-01-1", "FLOOR", 22)
    stock(snap, "02-01-2", "UP", 50)  # reserve only
    order(snap, "SO-1", "FLOOR", 15, shipment_no="SH1")  # already with the warehouse: it comes first
    waiting = dict(pending=True, customer="Acme", customer_no="C1")
    east = dict(ship_to_code="EAST", ship_to_name="Acme East", ship_to_city="Columbus", ship_to_region="OH")
    snap.pending = [
        OutboundLine(document_no="SO-2", line_no=10000, item_no="FLOOR", qty=5, ship_date=TODAY, amount=50,
                     **waiting, **east),
        OutboundLine(document_no="SO-3", line_no=10000, item_no="UP", qty=12, ship_date=TODAY, amount=900,
                     **waiting, **east),
        OutboundLine(document_no="SO-4", line_no=10000, item_no="FLOOR", qty=4, ship_date=TODAY, amount=40,
                     **waiting, ship_to_code="WEST"),
        OutboundLine(document_no="SO-4", line_no=20000, item_no="GONE", qty=6, ship_date=TODAY, amount=60,
                     **waiting, ship_to_code="WEST"),
    ]
    plan = shipment_plan(Ctx(snap))
    rows = {r["document_no"]: r for r in plan["orders"]}
    assert [r["document_no"] for r in plan["orders"]] == ["SO-3", "SO-4", "SO-2"]  # highest value first
    assert (rows["SO-2"]["status"], rows["SO-2"]["fill_now"]) == ("ready", 100)  # 7 left after SO-1 took 15
    assert (rows["SO-3"]["status"], rows["SO-3"]["fill_now"], rows["SO-3"]["fill_after_letdown"]) == ("letdown", 0, 100)
    assert (rows["SO-4"]["status"], rows["SO-4"]["fill_now"]) == ("partial", 20)  # the last 2 of FLOOR, no GONE
    assert rows["SO-2"]["ship_to"] == rows["SO-3"]["ship_to"] != rows["SO-4"]["ship_to"]  # same customer, two ship-tos
    assert rows["SO-3"]["ship_to_place"] == "Columbus, OH"
    assert plan["summary"]["ship_tos"] == 2 and plan["summary"]["amount_ready"] == 50


def test_orders_awaiting_shipment_are_read_and_combined_onto_one_shipment():
    bc = FakeBC()
    head = {"status": "Released", "sellToCustomerNo": "C1", "sellToCustomerName": "Acme", "shipToCode": "EAST",
            "shipToName": "Acme East", "shipToCity": "Columbus", "shipToCounty": "OH", "shippingAdvice": "Partial"}
    bc.rows["taktWhseLocations"][1]["sandbox"] = True
    bc.rows["taktWhseLocations"][1]["systemId"] = "loc-white"
    bc.rows["taktWhseSalesLines"] = [
        {**head, "documentNo": "S-2001", "lineNo": 10000, "itemNo": "LS-75", "outstandingQtyBase": 24,
         "whseOutstandingQtyBase": 0, "outstandingAmountLCY": 480, "shipmentDate": "2026-12-15"},
        {**head, "documentNo": "S-2002", "lineNo": 10000, "itemNo": "LS-75", "outstandingQtyBase": 12,
         "whseOutstandingQtyBase": 4, "outstandingAmountLCY": 240, "shipmentDate": "2026-12-15"},
        # all of it is already on a warehouse shipment, and this one is not released
        {**head, "documentNo": "S-1001", "lineNo": 10000, "itemNo": "LS-75", "outstandingQtyBase": 20,
         "whseOutstandingQtyBase": 20, "outstandingAmountLCY": 400},
        {**head, "status": "Open", "documentNo": "S-2003", "lineNo": 10000, "itemNo": "LS-75",
         "outstandingQtyBase": 5, "whseOutstandingQtyBase": 0},
    ]
    snap = load_bc_snapshot(client=bc, as_of=NOW)
    assert snap.sandbox
    assert [(o.document_no, o.qty, o.amount, o.ship_to_name) for o in snap.pending] == [
        ("S-2001", 24, 480.0, "Acme East"), ("S-2002", 8, 160.0, "Acme East")]  # only what is not on a shipment

    actions = writeback.shipment_actions("WHITE", [["S-2001", "S-2002"]]) + writeback.delete_actions(
        "picks", ["PI000007"]) + writeback.delete_actions("shipments", ["SH000001", "SH999999"])
    writeback.execute(actions, "WHITE", client=bc)
    assert bc.calls == [
        ("createShipment", "taktWhseLocations", "loc-white", {"sourceNos": "S-2001|S-2002"}),
        ("deleteActivity", "taktWhseActivities", "a1", {}),
        ("deleteShipment", "taktWhseShipments", "s1", {}),
    ]
    assert actions[-1].response == "record not found in Business Central"


def test_order_value_comes_from_the_sales_line_shared_across_its_shipments():
    bc = FakeBC()
    bc.rows["taktSalesLines"] = [{"documentNo": "S-1001", "lineNo": 10000, "outstandingAmount": 900.0}]
    bc.rows["taktWhseShipmentLines"].append(
        {"no": "SH000002", "lineNo": 10000, "sourceDocument": "Sales_x0020_Order", "sourceNo": "S-1001",
         "sourceLineNo": 10000, "itemNo": "LS-75", "qtyOutstandingBase": 10, "shipmentDate": "2026-12-15"})
    snap = load_bc_snapshot(client=bc, as_of=NOW)
    assert sorted(o.amount for o in snap.outbound if o.source_type == "sales") == [300.0, 600.0]


def test_bc_loader_names_the_problem_when_no_location_uses_bins():
    bc = FakeBC()
    bc.rows["taktWhseLocations"] = [{"code": "BLUE"}]
    with pytest.raises(RuntimeError, match="bin-mandatory"):
        load_bc_snapshot(client=bc, as_of=NOW)
    with pytest.raises(RuntimeError, match="'NOPE' not found"):
        load_bc_snapshot(settings=WarehouseSettings(location="NOPE"), client=FakeBC(), as_of=NOW)


def test_bc_activities_become_tasks_once_and_register_only_what_was_confirmed(store):
    bc = FakeBC()
    ctx = Ctx(load_bc_snapshot(client=bc, as_of=NOW))
    assert task_engine.sync_activities(ctx, store) == 2
    assert task_engine.sync_activities(ctx, store) == 0  # already adopted
    pick = next(t for t in store.tasks() if t["item_no"] == "LS-75")
    assert (pick["kind"], pick["from_bin"], pick["to_bin"]) == ("pick", "W-01-0001", "W-09-0001")
    assert (pick["bc_no"], pick["bc_line"], pick["bc_place_line"]) == ("PI000007", 10000, 20000)
    # BC's own Pick Quantity already reserves the stock: adopting must not reserve it again
    assert ctx.idx.content("W-01-0001", "LS-75").pick_qty == 6

    # releasing the wave in BC created this pick: Takt groups it into one walk, bins untouched.
    # The pick is one warehouse shipment, so S-1002 comes along though only S-1001 was named.
    assert task_engine.adopt_wave(ctx, store, "W1214-UPS-1", "1214-UPS", "2026-12-14T14:30:00",
                                  ["S-1001"], {"id": "W1214-UPS-1"}, by="1") == 2
    walk = store.tasks(kind="pick")
    assert {t["batch_id"] for t in walk} == {"W1214-UPS-1/1"} and {t["tote"] for t in walk} == {"A", "B"}
    assert sorted(t["seq"] for t in walk) == [1, 2] and {t["from_bin"] for t in walk} == {"W-01-0001", "W-01-0002"}
    assert store.wave_counts() == {"1214-UPS": 1}
    pick = store.task(pick["id"])
    assert task_engine.adopt_wave(ctx, store, "W1214-UPS-1", "1214-UPS", "2026-12-14T14:30:00",
                                  ["S-1001"], {"id": "W1214-UPS-1"}) == 0  # nothing new to collect
    assert next(w for w in store.waves() if w["id"] == "W1214-UPS-1")["payload"]["orders"] == ["S-1001", "S-1002"]

    task_engine.confirm_task(ctx, store, pick["id"], "2", 4, bin_code="W-01-0001")  # short: 4 of 6
    actions = writeback.task_actions([t for t in store.tasks(states=("done", "short")) if not t["posted"]])
    assert [(a.kind, a.target) for a in actions] == [("register", "PI000007")]
    assert as_dict(actions[0].lines) == {10000: 4, 20000: 4}

    writeback.execute(actions, "WHITE", client=bc)
    assert actions[0].sent
    assert bc.calls == [
        ("PATCH", "taktWhseActivityLines", "l1", {"qtyToHandle": 4.0}),
        ("PATCH", "taktWhseActivityLines", "l2", {"qtyToHandle": 4.0}),
        ("PATCH", "taktWhseActivityLines", "l3", {"qtyToHandle": 0.0}),  # not confirmed: must not register
        ("PATCH", "taktWhseActivityLines", "l4", {"qtyToHandle": 0.0}),
        ("register", "taktWhseActivities", "a1", {}),
    ]

    # the document is then gone from Business Central: the leftover task is closed, not offered again
    bc.rows["taktWhseActivityLines"] = []
    later = Ctx(load_bc_snapshot(client=bc, as_of=NOW))
    task_engine.sync_activities(later, store)
    other = next(t for t in store.tasks() if t["item_no"] == "OTHER")
    assert (other["status"], other["note"]) == ("cancelled", "no longer open in Business Central")
    assert store.task(pick["id"])["posted"] == 1


def as_dict(lines: list[dict]) -> dict:
    return {ln["line_no"]: ln["qty_base"] for ln in lines}


def test_writeback_converts_base_quantities_and_reports_missing_records():
    bc = FakeBC()
    actions = writeback.limit_actions([
        {"bin": "W-01-0001", "item_no": "LS-75", "min_qty": 12, "max_qty": 48, "new_min": 24, "new_max": 96},
        {"bin": "W-99-9999", "item_no": "LS-75", "min_qty": 0, "max_qty": 0, "new_min": 1, "new_max": 2},
    ]) + writeback.ranking_actions([{"bin": "W-01-0001", "current": 100, "proposed": 480}]) \
        + writeback.create_pick_actions(["SH000001"])
    writeback.execute(actions, "WHITE", client=bc)
    assert bc.calls == [
        ("PATCH", "taktWhseBinContents", "c1", {"minQty": 2.0, "maxQty": 8.0}),  # boxes of 12
        ("PATCH", "taktWhseBins", "b1", {"binRanking": 480}),
        ("createPick", "taktWhseShipments", "s1", {}),
    ]
    assert [a.sent for a in actions] == [True, False, True, True]
    assert actions[1].response == "record not found in Business Central"


def test_a_refused_action_carries_the_sentence_business_central_gave():
    class Refuses(FakeBC):
        def invoke_bound_action(self, entity, system_id, action, body):
            resp = _Resp()
            resp.ok = False
            resp.text = ('{"error":{"code":"Internal_RecordNotFound","message":"Assigned User ID TAKT cannot be '
                         'found in Warehouse Employee.  CorrelationId:  3f1c-77."}}')
            return resp

    actions = writeback.create_pick_actions(["SH000001"])
    writeback.execute(actions, "WHITE", client=Refuses())
    assert (actions[0].sent, actions[0].response) == (
        False, "Assigned User ID TAKT cannot be found in Warehouse Employee.")


def test_a_warehouse_employee_added_in_business_central_joins_the_roster(store):
    from takt.warehouse.models import Worker

    snap = warehouse()
    snap.source = "bc"
    snap.workers = [Worker(badge="KEVIN", name="Kevin")]
    assert service.sync_roster(store, snap) == 1
    store.upsert_worker("KEVIN", "Kevin A.", "supervisor")   # renamed and promoted in Takt
    store.upsert_worker("OLD", "Left us", active=False)
    snap.workers += [Worker(badge="DANA", name="Dana"), Worker(badge="OLD", name="Left us")]
    assert service.sync_roster(store, snap) == 1
    mine = [(w["badge"], w["name"], w["role"]) for w in store.workers() if w["badge"] in ("KEVIN", "DANA", "OLD")]
    assert mine == [("DANA", "Dana", "operator"), ("KEVIN", "Kevin A.", "supervisor")]
    # the demo's roster is dealt once and then left alone
    snap.source = "demo"
    snap.workers.append(Worker(badge="X", name="Extra"))
    assert service.sync_roster(store, snap) == 0


def test_open_bc_put_away_is_adopted_with_its_place_bin(store):
    snap = warehouse()
    item(snap, "A")
    stock(snap, "RECEIVE", "A", 10)
    snap.activities = [
        ActivityLine(activity_type="put-away", no="PA1", line_no=10000, action="take", item_no="A",
                     bin="RECEIVE", qty=10),
        ActivityLine(activity_type="put-away", no="PA1", line_no=20000, action="place", item_no="A",
                     bin="02-03-1", qty=10),
    ]
    ctx = Ctx(snap)
    task_engine.sync_activities(ctx, store)
    (t,) = store.tasks()
    assert (t["kind"], t["from_bin"], t["to_bin"], t["bc_place_line"]) == ("putaway", "RECEIVE", "02-03-1", 20000)
    task_engine.confirm_task(ctx, store, t["id"], "2", 10, bin_code="RECEIVE", to_bin="02-03-1")
    assert ctx.idx.content("02-03-1", "A").qty == 10 and ctx.idx.content("RECEIVE", "A").qty == 0
    assert ctx.idx.role("02-03-1") == "pick" and ctx.alloc.stock["A"].pickable == 10
    assert TODAY == ctx.idx.content("02-03-1", "A").last_inbound


# ---- lots, serial numbers and work done differently from the line ---------------------

def _lot(snap, bin_code: str, item_no: str, qty: float, lot_no: str = "", serial_no: str = "", **kw) -> None:
    snap.lots.append(LotStock(bin=bin_code, item_no=item_no, qty=qty, lot_no=lot_no, serial_no=serial_no, **kw))


def _pick_line(snap, no: str, line: int, item_no: str, bin_code: str, qty: float, doc: str = "SO-1", **kw) -> None:
    """A Business Central pick line pair: take from the bin, place in SHIP."""
    for n, (action, where) in enumerate((("take", bin_code), ("place", "SHIP"))):
        snap.activities.append(ActivityLine(activity_type="pick", no=no, line_no=line + n * 10000, action=action,
                                            item_no=item_no, bin=where, qty=qty, source_no=doc, source_line=10000,
                                            uom="PCS", **kw))


def _lot_warehouse():
    """A lot-tracked item that may not ship expired: one pick bin with a usable lot Business
    Central chose, a later one, an expired one and one blocked by quality."""
    snap = warehouse()
    item(snap, "A")
    a = snap.items[-1]
    a.lot_tracked = a.expiry_dates = a.strict_expiry = True
    stock(snap, "01-01-1", "A", 40)
    _lot(snap, "01-01-1", "A", 10, "L1", expiry=TODAY + timedelta(days=30))
    _lot(snap, "01-01-1", "A", 20, "L2", expiry=TODAY + timedelta(days=90))
    _lot(snap, "01-01-1", "A", 5, "L0", expiry=TODAY - timedelta(days=1))
    _lot(snap, "01-01-1", "A", 5, "LB", expiry=TODAY + timedelta(days=60), blocked=True)
    order(snap, "SO-1", "A", 6, shipment_no="SH1")
    _pick_line(snap, "PI1", 10000, "A", "01-01-1", 6, lot_no="L1", expiry=TODAY + timedelta(days=30))
    return snap


def test_a_scanned_lot_replaces_the_one_on_the_line_and_is_what_gets_registered(store):
    ctx = Ctx(_lot_warehouse())
    task_engine.sync_activities(ctx, store)
    (t,) = store.tasks(kind="pick")
    assert (t["tracking"], t["lot_no"], t["expiry"]) == ("lot", "L1", (TODAY + timedelta(days=30)).isoformat())

    def scan(lot_no: str):
        return task_engine.confirm_task(ctx, store, t["id"], "2", 0, parts=[{"qty": 6, "lot": lot_no}])

    for lot_no, why in (("L9", r"Lot L9 is not in 01-01-1\. In this bin: L0, L1, L2, LB"), ("LB", "is blocked"),
                        ("L0", "expired on"), ("L0x", "is not in")):
        with pytest.raises(task_engine.TaskError, match=why):
            scan(lot_no)
    assert scan("l2")["status"] == "done"  # as the scanner sends it, any case

    done = store.task(t["id"])
    assert part_engine.changes(done) == ["lot L2 instead of L1"]
    at = {(s.bin, s.lot_no): s.qty for s in ctx.snap.lots}
    assert (at[("01-01-1", "L2")], at[("SHIP", "L2")], at[("01-01-1", "L1")]) == (14, 6, 10)
    (a,) = writeback.task_actions([done])
    assert (a.action, a.detail) == ("registerParts", "Register pick PI1: 1 line, 6 units — A lot L2 instead of L1")
    assert json.loads(a.body["parts"]) == [{"take": 10000, "place": 20000, "parts": [
        {"qtyBase": 6.0, "bin": "", "toBin": "", "lot": "L2", "serial": "", "uom": ""}]}]

    bc = FakeBC()  # the connector changes the line and registers in one call: nothing is patched first
    bc.rows["taktWhseActivities"] = [{"systemId": "p1", "no": "PI1", "type": "Pick"}]
    writeback.execute([a], "WHITE", client=bc)
    assert bc.calls == [("registerParts", "taktWhseActivities", "p1", a.body)] and a.sent


def test_the_lot_on_the_line_confirmed_as_it_is_registers_the_ordinary_way(store):
    ctx = Ctx(_lot_warehouse())
    task_engine.sync_activities(ctx, store)
    (t,) = store.tasks(kind="pick")
    with pytest.raises(task_engine.TaskError, match="more than the task quantity"):
        task_engine.confirm_task(ctx, store, t["id"], "2", 0, parts=[{"qty": 4, "lot": "L1"}, {"qty": 4, "lot": "L2"}])
    # two lots for one line: Business Central's line is split to match
    task_engine.confirm_task(ctx, store, t["id"], "2", 0, parts=[{"qty": 4, "lot": "L1"}, {"qty": 2, "lot": "L2"}])
    split = store.task(t["id"])
    assert part_engine.changes(split) == ["2 lot L2 instead of L1"]
    assert [p["qtyBase"] for p in part_engine.handle(split)["parts"]] == [4, 2]

    other = WarehouseStore(store.db_path.with_name("plain.db"))
    other.upsert_worker("2", "Ana")
    ctx = Ctx(_lot_warehouse())
    task_engine.sync_activities(ctx, other)
    (t,) = other.tasks(kind="pick")
    task_engine.confirm_task(ctx, other, t["id"], "2", 6, bin_code="01-01-1")  # no scanner: the line's lot stands
    (a,) = writeback.task_actions([other.task(t["id"])])
    assert (a.action, as_dict(a.lines)) == ("register", {10000: 6, 20000: 6})


def test_an_item_with_no_lot_on_the_line_cannot_be_confirmed_without_one(store):
    snap = _lot_warehouse()
    for a in snap.activities:
        a.lot_no, a.expiry = "", None  # no FEFO at this location: the worker chooses
    ctx = Ctx(snap)
    task_engine.sync_activities(ctx, store)
    (t,) = store.tasks(kind="pick")
    with pytest.raises(task_engine.TaskError, match="Scan the lot number"):
        task_engine.confirm_task(ctx, store, t["id"], "2", 6, bin_code="01-01-1")
    task_engine.confirm_task(ctx, store, t["id"], "2", 0, parts=[{"qty": 6, "lot": "L1"}])
    assert part_engine.changes(store.task(t["id"])) == ["lot L1"]


def test_part_of_a_pick_from_another_bin_in_the_unit_that_bin_holds(store):
    snap = warehouse()
    item(snap, "B")
    stock(snap, "01-01-1", "B", 4)  # four loose pieces where the pick expects sixteen
    stock(snap, "01-02-1", "B", 24, uom="BOX", per=12)  # the next face holds boxes of twelve
    stock(snap, "RECEIVE", "B", 50)
    order(snap, "SO-1", "B", 16, shipment_no="SH1")
    _pick_line(snap, "PI1", 10000, "B", "01-01-1", 16)
    ctx = Ctx(snap)
    task_engine.sync_activities(ctx, store)
    (t,) = store.tasks(kind="pick")
    assert part_engine.source_view(ctx, t, "01-02-1")["units"] == [{"uom": "BOX", "per": 12}]
    for part, why in (({"qty": 12, "bin": "RECEIVE"}, "is a receive bin"), ({"qty": 12, "bin": "NOWHERE"}, "is not a bin"),
                      ({"qty": 6, "bin": "01-02-1"}, "not a whole number of BOX"),
                      ({"qty": 36, "bin": "01-02-1"}, "Only 24 free in 01-02-1")):
        with pytest.raises(task_engine.TaskError, match=why):
            task_engine.confirm_task(ctx, store, t["id"], "2", 0, parts=[{"qty": 4}, part])

    done = task_engine.confirm_task(ctx, store, t["id"], "2", 0, parts=[{"qty": 4}, {"qty": 12, "bin": "01-02-1"}])
    assert done["status"] == "done" and not store.exceptions()  # all sixteen were picked: nothing is short
    assert {c.bin: c.qty for c in ctx.snap.contents if c.item_no == "B"} == {
        "01-01-1": 0, "01-02-1": 12, "RECEIVE": 50, "SHIP": 16}
    stored = store.task(t["id"])
    assert part_engine.changes(stored) == ["12 from 01-02-1", "12 taken in BOX"]
    assert part_engine.handle(stored)["parts"] == [
        {"qtyBase": 4.0, "bin": "", "toBin": "", "lot": "", "serial": "", "uom": ""},
        {"qtyBase": 12.0, "bin": "01-02-1", "toBin": "", "lot": "", "serial": "", "uom": "BOX"}]


def test_a_serial_number_is_one_unit_and_cannot_be_picked_twice(store):
    snap = warehouse()
    item(snap, "S")
    snap.items[-1].serial_tracked = True
    stock(snap, "01-01-1", "S", 3)
    for sn in ("SN1", "SN2", "SN3"):
        _lot(snap, "01-01-1", "S", 1, serial_no=sn)
    order(snap, "SO-1", "S", 2, shipment_no="SH1")
    _pick_line(snap, "PI1", 10000, "S", "01-01-1", 1, serial_no="SN1")
    _pick_line(snap, "PI1", 30000, "S", "01-01-1", 1, serial_no="SN2")
    ctx = Ctx(snap)
    task_engine.sync_activities(ctx, store)
    first, second = sorted(store.tasks(kind="pick"), key=lambda t: t["bc_line"])
    assert [(t["serial_no"], t["bc_place_line"]) for t in (first, second)] == [("SN1", 20000), ("SN2", 40000)]
    task_engine.confirm_task(ctx, store, first["id"], "2", 0, parts=[{"qty": 1, "serial": "SN3"}])  # the one in hand
    with pytest.raises(task_engine.TaskError, match="Serial SN3 is not in 01-01-1"):
        task_engine.confirm_task(ctx, store, second["id"], "2", 0, parts=[{"qty": 1, "serial": "SN3"}])
    task_engine.confirm_task(ctx, store, second["id"], "2", 1, bin_code="01-01-1")
    assert [part_engine.changes(store.task(t["id"])) for t in (first, second)] == [["serial SN3 instead of SN1"], []]


def test_demo_picks_carry_the_first_lot_to_expire_and_one_task_for_each_serial_number(store):
    snap = warehouse()
    item(snap, "A")
    item(snap, "S")
    a, s = snap.items[-2:]
    a.lot_tracked = a.expiry_dates = a.strict_expiry = True
    s.serial_tracked = True
    stock(snap, "01-01-1", "A", 35)
    stock(snap, "01-02-1", "S", 3)
    _lot(snap, "01-01-1", "A", 5, "OLD", expiry=TODAY - timedelta(days=3))
    _lot(snap, "01-01-1", "A", 20, "LATER", expiry=TODAY + timedelta(days=80))
    _lot(snap, "01-01-1", "A", 10, "SOON", expiry=TODAY + timedelta(days=9))
    for sn in ("SN1", "SN2", "SN3"):
        _lot(snap, "01-02-1", "S", 1, serial_no=sn)
    order(snap, "SO-1", "A", 4)
    order(snap, "SO-1", "S", 2, line=20000)
    ctx = Ctx(snap)
    tasks = task_engine.release_wave(ctx, store, plan_waves(ctx)[0])
    assert sorted((t["item_no"], t["qty"], t["lot_no"], t["serial_no"]) for t in tasks) == [
        ("A", 4, "SOON", ""), ("S", 1, "", "SN1"), ("S", 1, "", "SN2")]


def test_bc_loader_reads_tracking_and_adds_up_lots_by_bin():
    bc = FakeBC()
    next(r for r in bc.rows["taktWhseItems"] if r["no"] == "LS-75")["itemTrackingCode"] = "LOTEXP"
    bc.rows["taktWhseItemTrackingCodes"] = [
        {"code": "LOTEXP", "lotWarehouseTracking": True, "useExpirationDates": True, "strictExpirationPosting": True},
        {"code": "SNSALES", "snWarehouseTracking": False}]
    bc.rows["taktWhseLotBins"] = [
        # entries of one lot that disagree on the date come back as separate rows
        {"binCode": "W-01-0001", "itemNo": "LS-75", "lotNo": "L1", "qtyBase": 20, "expirationDate": "2027-03-01"},
        {"binCode": "W-01-0001", "itemNo": "LS-75", "lotNo": "L1", "qtyBase": -8, "expirationDate": "0001-01-01"},
        {"binCode": "W-01-0001", "itemNo": "LS-75", "lotNo": "L2", "qtyBase": 6, "expirationDate": "2027-06-01"},
        {"binCode": "W-01-0002", "itemNo": "OTHER", "lotNo": "X", "qtyBase": 9},  # not a tracked item
    ]
    bc.rows["taktWhseLotInfos"] = [{"itemNo": "LS-75", "lotNo": "L2", "blocked": True}]
    bc.rows["taktWhseActivityLines"][0].update({"lotNo": "L1", "expirationDate": "2027-03-01", "unitOfMeasureCode": "PCS"})
    snap = load_bc_snapshot(client=bc, as_of=NOW)
    ls75 = next(i for i in snap.items if i.no == "LS-75")
    assert (ls75.tracking, ls75.strict_expiry) == ("lot", True)
    assert sorted((s.bin, s.lot_no, s.qty, s.expiry.isoformat(), s.blocked) for s in snap.lots) == [
        ("W-01-0001", "L1", 12, "2027-03-01", False), ("W-01-0001", "L2", 6, "2027-06-01", True)]
    take = next(a for a in snap.activities if a.line_no == 10000)
    assert (take.lot_no, take.expiry.isoformat(), take.uom) == ("L1", "2027-03-01", "PCS")


def test_an_open_task_follows_its_business_central_line_when_the_lot_is_changed_there(store):
    snap = _lot_warehouse()
    snap.source = "bc"
    ctx = Ctx(snap)
    task_engine.sync_activities(ctx, store)
    for a in snap.activities:
        a.lot_no, a.expiry = "L2", TODAY + timedelta(days=90)  # changed on the pick in Business Central
    assert task_engine.sync_activities(Ctx(snap), store) == 0
    (t,) = store.tasks(kind="pick")
    assert (t["lot_no"], t["expiry"]) == ("L2", (TODAY + timedelta(days=90)).isoformat())


def test_a_case_opened_for_a_pick_is_claimed_once_not_twice():
    bc = FakeBC()
    # one pick line of 12 pieces fed by opening one case of 12: Business Central reports 24 on
    # the bin content, the case and its pieces, because the field is not filtered by unit
    bc.rows["taktWhseBinContents"] = [
        {"binCode": "W-01-0001", "itemNo": "LS-75", "quantityBase": 60, "pickQuantityBase": 24,
         "unitOfMeasureCode": "BOX", "qtyPerUnitOfMeasure": 12}]
    bc.rows["taktWhseActivityLines"] = [
        {"activityType": "Pick", "no": "PI1", "lineNo": 10000, "actionType": "Take", "itemNo": "LS-75",
         "binCode": "W-01-0001", "qtyOutstandingBase": 12, "qtyPerUnitOfMeasure": 12, "breakbulkNo": 1,
         "sourceNo": "S-1001", "sourceLineNo": 10000},
        {"activityType": "Pick", "no": "PI1", "lineNo": 20000, "actionType": "Place", "itemNo": "LS-75",
         "binCode": "W-01-0001", "qtyOutstandingBase": 12, "qtyPerUnitOfMeasure": 1, "breakbulkNo": 1,
         "sourceNo": "S-1001", "sourceLineNo": 10000},
        {"activityType": "Pick", "no": "PI1", "lineNo": 30000, "actionType": "Take", "itemNo": "LS-75",
         "binCode": "W-01-0001", "qtyOutstandingBase": 12, "qtyPerUnitOfMeasure": 1,
         "sourceNo": "S-1001", "sourceLineNo": 10000},
        {"activityType": "Pick", "no": "PI1", "lineNo": 40000, "actionType": "Place", "itemNo": "LS-75",
         "binCode": "W-09-0001", "qtyOutstandingBase": 12, "qtyPerUnitOfMeasure": 1,
         "sourceNo": "S-1001", "sourceLineNo": 10000},
    ]
    snap = load_bc_snapshot(client=bc, as_of=NOW)
    face = next(c for c in snap.contents if c.bin == "W-01-0001")
    assert (face.qty, face.pick_qty) == (60, 12)  # 48 still free, not 36


def test_a_scan_looks_up_a_bin_an_item_or_a_lot(store):
    snap = _lot_warehouse()  # item A, lot-tracked, 40 in 01-01-1 with a pick of 6 open on it
    item(snap, "B")
    stock(snap, "01-01-1", "B", 29, uom="BOX", per=12, loose=5)
    stock(snap, "02-01-2", "A", 100)
    ctx = Ctx(snap)
    task_engine.sync_activities(ctx, store)

    found = inquiry.lookup(ctx, store, "01-01-1 ".lower())
    assert (found["kind"], found["role_label"], found["tasks_total"]) == ("bin", "Pick bin", 1)
    a, b = found["contents"]
    assert (a["item_no"], a["qty"], a["on_pick"], a["free"], [x["lot"] for x in a["lots"]]) == (
        "A", 40, 6, 34, ["L0", "L1", "LB", "L2"])  # first to expire first
    assert (b["packs"], b["pack_uom"], b["loose"]) == (2, "BOX", 5)  # 29 pieces: two boxes and five loose

    found = inquiry.lookup(ctx, store, "a")
    assert (found["kind"], found["total"], found["free"]) == ("item", 140, 34)  # reserve is not free to pick
    assert [(r["bin"], r["role_label"]) for r in found["bins"]] == [("01-01-1", "Pick bin"), ("02-01-2", "Reserve")]

    found = inquiry.lookup(ctx, store, "lb")
    assert (found["kind"], found["item_no"], found["blocked"], found["bins"][0]["bin"]) == ("lot", "A", True, "01-01-1")
    assert inquiry.lookup(ctx, store, "NOPE") is None


# ---- receiving -------------------------------------------------------------------------

def _inbound_warehouse():
    """A purchase order with a plain item in cases of twelve, a lot-tracked item whose new lots
    need an expiration date, and a serial-tracked one."""
    snap = warehouse()
    for no in ("PLAIN", "LOT", "SER"):
        item(snap, no)
    plain, lot, ser = snap.items[-3:]
    lot.lot_receipt = lot.lot_tracked = lot.expiry_dates = lot.expiry_entry = True
    ser.serial_receipt = True
    stock(snap, "01-01-1", "PLAIN", 5, fixed=True)
    stock(snap, "01-02-1", "LOT", 5)
    _lot(snap, "01-02-1", "LOT", 5, "OLD", expiry=TODAY + timedelta(days=40))
    for n, (no, qty, kw) in enumerate((("PLAIN", 48, {"uom": "BOX", "per": 12}), ("LOT", 30, {}), ("SER", 2, {})), start=1):
        snap.inbound.append(InboundLine(document_no="PO-1", line_no=n * 10000, vendor="V10", vendor_name="Acme Supply",
                                        item_no=no, qty=qty, expected=TODAY, description=f"{no} as ordered", **kw))
    return snap


def test_counting_a_delivery_checks_it_against_the_order_and_the_item_tracking(store):
    ctx = Ctx(_inbound_warehouse())

    def count(qty, **kw):
        return receiving.add_count(ctx, store, "2", "po-1", qty, **kw)

    for kw, why in (({"item_no": "NOPE"}, "is not on purchase order PO-1"),
                    ({"item_no": "PLAIN", "qty": 60}, "only 48 of PLAIN is outstanding"),
                    ({"item_no": "LOT", "qty": 10}, "Scan or enter the lot number"),
                    ({"item_no": "LOT", "qty": 10, "lot": "NEW"}, "Enter the expiration date"),
                    ({"item_no": "LOT", "qty": 10, "lot": "NEW", "expiry": "soon"}, "must be a date"),
                    ({"item_no": "SER", "qty": 2, "serial": "S1"}, "A serial number is one unit")):
        with pytest.raises(receiving.ReceivingError, match=why):
            count(kw.pop("qty", 1), **kw)
    with pytest.raises(receiving.ReceivingError, match="nothing to receive here"):
        receiving.add_count(ctx, store, "2", "PO-9", 1, item_no="PLAIN")

    count(36, item_no="plain")  # three boxes; found from the item scanned
    count(10, line_no=20000, lot="new", expiry="2027-08-01")
    count(5, item_no="LOT", lot="OLD")  # a lot already in stock brings its own date
    count(1, item_no="SER", serial="s1")
    with pytest.raises(receiving.ReceivingError, match="Serial S1 was already counted"):
        count(1, item_no="SER", serial="S1")
    with pytest.raises(receiving.ReceivingError, match="only 12 of PLAIN is outstanding"):
        count(24, item_no="PLAIN")

    doc = receiving.document(ctx, store, "PO-1")
    assert (doc["vendor"], doc["counted_lines"], doc["lines"]) == ("Acme Supply", 3, 3)
    assert [(r["item_no"], r["expected"], r["counted"], r["remaining"], r["pack_uom"], r["tracking"]) for r in doc["rows"]] == [
        ("PLAIN", 48, 36, 12, "BOX", ""), ("LOT", 30, 15, 15, "", "lot"), ("SER", 2, 1, 1, "", "serial")]
    (po,) = receiving.waiting(ctx, store)
    assert [(ln["line_no"], ln["qty"], [(t["lot"], t["serial"], t["expiry"], t["qtyBase"]) for t in ln["tracking"]])
            for ln in po["lines"]] == [
        (10000, 36, []), (20000, 15, [("NEW", "", "2027-08-01", 10), ("OLD", "", "", 5)]), (30000, 1, [("", "S1", "", 1)])]
    (a,) = writeback.receipt_actions([po])
    assert a.detail == ("Receive purchase order PO-1 (Acme Supply): 3 lines, 52 units, 3 lot or serial numbers"
                        " — the warehouse receipt is created first")


def test_posting_a_receipt_creates_the_warehouse_receipt_when_the_order_has_none(store):
    ctx = Ctx(_inbound_warehouse())
    receiving.add_count(ctx, store, "2", "PO-1", 36, item_no="PLAIN")
    receiving.add_count(ctx, store, "2", "PO-1", 10, item_no="LOT", lot="NEW", expiry="2027-08-01")
    (a,) = writeback.receipt_actions(receiving.waiting(ctx, store))

    class Dock(FakeBC):
        def invoke_bound_action(self, entity, system_id, action, body):
            if action == "createReceipt":  # Business Central writes the receipt lines for the order
                self.rows["taktWhseReceipts"] = [{"systemId": "h1", "no": "RE0001"}]
                self.rows["taktWhseReceiptLines"] = [
                    {"no": "RE0001", "lineNo": n, "sourceDocument": "Purchase_x0020_Order", "sourceNo": "PO-1",
                     "sourceLineNo": n, "qtyOutstandingBase": qty} for n, qty in ((10000, 48), (20000, 30))]
            return super().invoke_bound_action(entity, system_id, action, body)

    bc = Dock()
    bc.rows["taktWhseReceiptLines"] = []
    next(r for r in bc.rows["taktWhseLocations"] if r["code"] == "WHITE")["systemId"] = "loc1"
    writeback.execute([a], "WHITE", client=bc)
    assert (a.sent, a.response) == (True, "receipt RE0001 posted")
    create, post = bc.calls
    assert create[:3] == ("createReceipt", "taktWhseLocations", "loc1") and create[3] == {"sourceNos": "PO-1"}
    assert (post[0], post[1], post[2]) == ("postReceipt", "taktWhseReceipts", "h1")
    assert json.loads(post[3]["lines"]) == [
        {"line": 10000, "qtyBase": 36.0, "tracking": []},
        {"line": 20000, "qtyBase": 10.0, "tracking": [{"lot": "NEW", "serial": "", "expiry": "2027-08-01", "qtyBase": 10.0}]}]


def test_in_the_demo_a_posted_receipt_lands_on_the_dock_and_queues_its_put_away(store):
    snap = _inbound_warehouse()
    ctx = Ctx(snap)
    receiving.add_count(ctx, store, "2", "PO-1", 48, item_no="PLAIN")
    receiving.add_count(ctx, store, "2", "PO-1", 10, item_no="LOT", lot="NEW", expiry="2027-08-01")
    assert receiving.post_demo(ctx, store) == {"documents": 1, "lines": 2, "tasks": 2}
    assert {c.item_no: c.qty for c in ctx.snap.contents if c.bin == "RECEIVE"} == {"PLAIN": 48, "LOT": 10}
    assert [(i.item_no, i.qty) for i in ctx.snap.inbound] == [("LOT", 20), ("SER", 2)]  # the plain line is done
    tasks = {t["item_no"]: t for t in store.tasks(kind="putaway")}
    assert (tasks["PLAIN"]["to_bin"], tasks["LOT"]["to_bin"], tasks["LOT"]["lot_no"], tasks["LOT"]["expiry"]) == (
        "01-01-1", "01-02-1", "NEW", "2027-08-01")
    assert receiving.waiting(ctx, store) == []

    # the demo warehouse is rebuilt on every load: what was received today is put back
    again = Ctx(_inbound_warehouse())
    receiving.apply_posted(again, store)
    assert {c.item_no: c.qty for c in again.snap.contents if c.bin == "RECEIVE"} == {"PLAIN": 48, "LOT": 10}
    assert [s.lot_no for s in again.snap.lots if s.bin == "RECEIVE"] == ["NEW"]


def test_bc_loader_reads_transfers_returns_and_the_lots_already_on_the_lines():
    bc = FakeBC()
    bc.rows["taktWhseTransferLines"] = [
        {"documentNo": "TO-7", "lineNo": 10000, "itemNo": "LS-75", "description": "Loudspeaker",
         "unitOfMeasureCode": "BOX", "qtyPerUnitOfMeasure": 12, "transferFromCode": "BLUE",
         "transferFromName": "Blue Warehouse", "outstandingQtyBase": 24, "qtyInTransitBase": 36,
         "receiptDate": "2026-12-15", "status": "Released"},
        {"documentNo": "TO-7", "lineNo": 20000, "itemNo": "LS-75", "outstandingQtyBase": 0, "qtyInTransitBase": 0},
    ]
    bc.rows["taktWhseReturnLines"] = [
        {"documentNo": "SR-3", "lineNo": 10000, "itemNo": "LS-75", "qtyPerUnitOfMeasure": 1, "outstandingQtyBase": 4,
         "shipmentDate": "0001-01-01", "status": "Released", "sellToCustomerNo": "10000", "sellToCustomerName": "Adatum"}]
    bc.rows["taktWhseReceiptLines"] = [
        {"no": "RE0009", "lineNo": 10000, "sourceDocument": "Inbound_x0020_Transfer", "sourceNo": "TO-7",
         "sourceLineNo": 10000, "qtyOutstandingBase": 36}]
    bc.rows["taktWhseSourceTrackings"] = [
        # entered on the purchase line ahead of the delivery, in two entries of one lot
        {"sourceType": 39, "sourceSubtype": 1, "sourceId": "PO-1", "sourceRefNo": 10000, "sourceProdOrderLine": 0,
         "lotNo": "V1", "quantityBase": 30, "expirationDate": "2027-05-01"},
        {"sourceType": 39, "sourceSubtype": 1, "sourceId": "PO-1", "sourceRefNo": 10000, "sourceProdOrderLine": 0,
         "lotNo": "V1", "quantityBase": 10, "expirationDate": "0001-01-01"},
        # shipped: on a derived line, which names the transfer line it belongs to
        {"sourceType": 5741, "sourceSubtype": 1, "sourceId": "TO-7", "sourceRefNo": 10001, "sourceProdOrderLine": 10000,
         "lotNo": "T1", "quantityBase": 36},
        # the same transfer line, not shipped yet: nothing the dock can expect today
        {"sourceType": 5741, "sourceSubtype": 1, "sourceId": "TO-7", "sourceRefNo": 10000, "sourceProdOrderLine": 0,
         "lotNo": "T2", "quantityBase": 24},
        {"sourceType": 37, "sourceSubtype": 5, "sourceId": "SR-3", "sourceRefNo": 10000, "serialNo": "S9", "quantityBase": 1},
        {"sourceType": 37, "sourceSubtype": 1, "sourceId": "S-1001", "sourceRefNo": 10000, "lotNo": "X", "quantityBase": 5},
    ]
    snap = load_bc_snapshot(client=bc, as_of=NOW)
    po, to, sr = snap.inbound
    assert [(i.source_type, i.document_no, i.qty, i.to_receive, i.vendor_name) for i in snap.inbound] == [
        ("purchase", "PO-1", 96, 96, ""), ("transfer", "TO-7", 60, 36, "Blue Warehouse"), ("return", "SR-3", 4, 4, "Adatum")]
    assert (to.uom, to.per, to.expected.isoformat(), to.receipt_no, sr.expected) == ("BOX", 12, "2026-12-15", "RE0009", NOW.date())
    assert [(e.lot_no, e.qty, e.expiry.isoformat()) for e in po.expected_lots] == [("V1", 40, "2027-05-01")]
    assert [(e.lot_no, e.qty) for e in to.expected_lots] == [("T1", 36)]
    assert [(e.serial_no, e.qty) for e in sr.expected_lots] == [("S9", 1)]


def test_a_lot_entered_on_the_order_is_expected_and_another_one_takes_a_second_say_so(store):
    snap = _inbound_warehouse()
    line = next(i for i in snap.inbound if i.item_no == "LOT")
    line.expected_lots = [ExpectedLot(lot_no="V1", qty=20, expiry=TODAY + timedelta(days=200)), ExpectedLot(lot_no="V2", qty=10)]
    ctx = Ctx(snap)

    def count(qty, lot, **kw):
        return receiving.add_count(ctx, store, "2", "PO-1", qty, item_no="LOT", lot=lot, **kw)

    count(12, "v1")  # confirmed: the date Business Central has for it comes along, none is asked for
    with pytest.raises(receiving.ReceivingError, match=r"Lot DOCK is not what purchase order PO-1 expects \(lot V1, lot V2\)"):
        count(8, "DOCK", expiry="2027-09-01")
    count(8, "DOCK", expiry="2027-09-01", other_lot=True)

    row = next(r for r in receiving.document(ctx, store, "PO-1")["rows"] if r["item_no"] == "LOT")
    assert [(e["lot"], e["qty"], e["counted"]) for e in row["expected_lots"]] == [("V1", 20, 12), ("V2", 10, 0)]
    assert [(c["lot"], c["expiry"], c["unexpected"]) for c in row["counts"]] == [
        ("V1", (TODAY + timedelta(days=200)).isoformat(), False), ("DOCK", "2027-09-01", True)]
    assert not row["lots_fixed"]
    (po,) = receiving.waiting(ctx, store)
    assert po["notes"] == ["LOT: lot DOCK × 8 not expected (the order has lot V2 × 10)"]  # V1 did arrive
    (a,) = writeback.receipt_actions([po])
    assert a.detail.endswith("— LOT: lot DOCK × 8 not expected (the order has lot V2 × 10)")

    # the demo posts it the way the connector does: what was expected and did not come gives way
    receiving.post_demo(ctx, store)
    assert (line.qty, [(e.lot_no, e.qty) for e in line.expected_lots]) == (10, [("V1", 8), ("V2", 2)])


def _transfer_warehouse():
    """A transfer order from another location: a lot-tracked line in transit with its two lots,
    a plain line partly shipped, and a line nothing of which has left yet."""
    snap = warehouse()
    for no in ("LOT", "PLAIN", "LATER"):
        item(snap, no)
    snap.items[-3].lot_tracked = snap.items[-3].expiry_dates = snap.items[-3].expiry_entry = True
    for n, (no, qty, shipped) in enumerate((("LOT", 30, 30), ("PLAIN", 50, 20), ("LATER", 10, 0)), start=1):
        snap.inbound.append(InboundLine(source_type="transfer", document_no="TO-7", line_no=n * 10000, vendor="EAST",
                                        vendor_name="DC East", item_no=no, qty=qty, receivable=shipped, expected=TODAY))
    snap.inbound[0].expected_lots = [ExpectedLot(lot_no="T1", qty=18, expiry=TODAY + timedelta(days=90)),
                                     ExpectedLot(lot_no="T2", qty=12, expiry=TODAY + timedelta(days=120))]
    return snap


def test_a_transfer_is_received_for_what_was_shipped_and_only_in_the_lots_that_were_shipped(store):
    ctx = Ctx(_transfer_warehouse())
    (doc,) = receiving.documents(ctx, store)
    assert (doc["document_no"], doc["source"], doc["source_label"], doc["vendor"], doc["lines"], doc["qty"]) == (
        "TO-7", "transfer", "Transfer order", "DC East", 2, 50)  # the line not shipped yet is not on the dock

    def count(qty, **kw):
        return receiving.add_count(ctx, store, "2", "TO-7", qty, **kw)

    for kw, why in (({"item_no": "LATER"}, "is not on transfer order TO-7"),
                    ({"item_no": "PLAIN", "qty": 21}, "only 20 of PLAIN is in transit"),
                    ({"item_no": "LOT", "qty": 5}, "Scan or enter the lot number"),
                    # another lot cannot have been on the truck, whatever the worker says
                    ({"item_no": "LOT", "qty": 5, "lot": "T9", "other_lot": True},
                     "Lot T9 was not shipped on transfer order TO-7. In transit: lot T1, lot T2"),
                    ({"item_no": "LOT", "qty": 19, "lot": "T1"}, "Only 18 of lot T1 is in transit")):
        with pytest.raises(receiving.ReceivingError, match=why):
            count(kw.pop("qty", 1), **kw)
    count(10, item_no="LOT", lot="t1")  # no date asked for: the lot already has one
    count(8, item_no="LOT", lot="T1")
    with pytest.raises(receiving.ReceivingError, match="Only 0 of lot T1 is in transit"):
        count(1, item_no="LOT", lot="T1")
    count(20, item_no="PLAIN")

    row = receiving.document(ctx, store, "to-7")["rows"][0]
    assert (row["tracking"], row["lots_fixed"], row["expiry_entry"], row["remaining"]) == ("lot", True, False, 12)
    (to,) = receiving.waiting(ctx, store)
    assert (to["source"], to["notes"], to["qty"]) == ("transfer", [], 38)
    (a,) = writeback.receipt_actions([to])
    assert a.detail.startswith("Receive transfer order TO-7 (DC East): 2 lines, 38 units, 1 lot or serial number")
    assert a.body["source"] == "transfer"

    class Dock(FakeBC):
        def invoke_bound_action(self, entity, system_id, action, body):
            if action == "createReceiptFrom":
                self.rows["taktWhseReceipts"] = [{"systemId": "h2", "no": "RE0002"}]
                self.rows["taktWhseReceiptLines"] += [
                    {"no": "RE0002", "lineNo": n, "sourceDocument": "Inbound_x0020_Transfer", "sourceNo": "TO-7",
                     "sourceLineNo": n, "qtyOutstandingBase": qty} for n, qty in ((10000, 30), (20000, 20))]
            return super().invoke_bound_action(entity, system_id, action, body)

    bc = Dock()
    # a purchase order that happens to carry the same number is on a receipt already: not ours
    bc.rows["taktWhseReceiptLines"] = [{"no": "RE0001", "lineNo": 10000, "sourceDocument": "Purchase_x0020_Order",
                                        "sourceNo": "TO-7", "sourceLineNo": 10000, "qtyOutstandingBase": 99}]
    next(r for r in bc.rows["taktWhseLocations"] if r["code"] == "WHITE")["systemId"] = "loc1"
    writeback.execute([a], "WHITE", client=bc)
    assert (a.sent, a.response) == (True, "receipt RE0002 posted")
    create, post = bc.calls
    assert create[0] == "createReceiptFrom" and create[3] == {"sourceDocument": "transfer", "sourceNos": "TO-7"}
    assert (post[0], post[2]) == ("postReceipt", "h2")
    assert json.loads(post[3]["lines"])[0] == {
        "line": 10000, "qtyBase": 18.0,
        "tracking": [{"lot": "T1", "serial": "", "expiry": (TODAY + timedelta(days=90)).isoformat(), "qtyBase": 18.0}]}


def test_a_sales_return_asks_for_what_the_tracking_code_wants_on_a_return_and_is_not_promised_to_orders(store):
    snap = warehouse()
    for no in ("BACK", "SER"):
        item(snap, no)
    snap.items[-1].serial_return = True  # a serial number on sales documents only, not when it was bought
    snap.inbound += [
        InboundLine(document_no="X-1", line_no=10000, vendor="V10", item_no="SER", qty=3, expected=TODAY),
        InboundLine(source_type="return", document_no="X-1", line_no=10000, vendor="C1", vendor_name="Adatum",
                    item_no="SER", qty=2, expected=TODAY),
        InboundLine(source_type="return", document_no="X-1", line_no=20000, vendor="C1", item_no="BACK", qty=6, expected=TODAY)]
    order(snap, "SO-1", "BACK", 6)
    ctx = Ctx(snap)

    # a purchase order and a return with the same number: the kind tells them apart
    assert [(d["source"], d["lines"]) for d in receiving.documents(ctx, store)] == [("purchase", 1), ("return", 2)]
    assert receiving.document(ctx, store, "X-1")["source"] == "purchase"
    assert receiving.document(ctx, store, "X-1", "return")["vendor"] == "Adatum"
    receiving.add_count(ctx, store, "2", "X-1", 3, item_no="SER")  # bought: no serial number asked for
    with pytest.raises(receiving.ReceivingError, match="Scan the serial number"):
        receiving.add_count(ctx, store, "2", "X-1", 1, item_no="SER", source="return")
    receiving.add_count(ctx, store, "2", "X-1", 1, item_no="SER", serial="S1", source="return")
    assert [(d["source"], d["qty"]) for d in receiving.waiting(ctx, store)] == [("purchase", 3), ("return", 1)]

    # nobody knows what state a return is in: it is not offered as stock on its way
    reasons = [r.code for o in allocate(ctx.snap, ctx.idx).orders for ls in o.lines for r in ls.reasons]
    assert reasons == ["no_stock"]


# ---- counting tracked items --------------------------------------------------------------

def test_a_lot_tracked_item_is_counted_lot_by_lot(store):
    ctx = Ctx(_lot_warehouse())  # 01-01-1 holds lots L1 x10, L2 x20, L0 x5 (expired) and LB x5 (blocked)
    (t,) = task_engine.add_counts(ctx, store, [{"bin": "01-01-1", "item_no": "A"}])
    assert t["tracking"] == "lot"
    with pytest.raises(task_engine.TaskError, match="Count this item by lot"):
        task_engine.confirm_task(ctx, store, t["id"], "2", 40)  # one total says nothing about the lots
    with pytest.raises(task_engine.TaskError, match="Scan the lot number"):
        task_engine.confirm_task(ctx, store, t["id"], "2", 0, parts=[{"qty": 8}])

    # found: L1 short by two, L2 as expected in two stacks, a lot Takt did not know was here; L0 and LB are gone
    task_engine.confirm_task(ctx, store, t["id"], "2", 0, parts=[
        {"qty": 8, "lot": "l1"}, {"qty": 12, "lot": "L2"}, {"qty": 8, "lot": "L2"}, {"qty": 6, "lot": "L7"}])
    done = store.task(t["id"])
    assert (done["status"], done["qty_done"]) == ("done", 34)
    assert sorted((s.lot_no, s.qty) for s in ctx.snap.lots if s.bin == "01-01-1") == [("L1", 8), ("L2", 20), ("L7", 6)]
    assert ctx.idx.content("01-01-1", "A").qty == 34
    assert sorted(e["note"] for e in store.exceptions() if e["kind"] == "count_variance") == [
        "lot L0: expected 5, counted 0", "lot L1: expected 10, counted 8",
        "lot L7: expected 0, counted 6", "lot LB: expected 5, counted 0"]
    (a,) = writeback.task_actions([done])
    assert a.kind == "manual" and "34 counted (lot L1 × 8, lot L2 × 20, lot L7 × 6)" in a.detail


def test_a_serial_tracked_item_is_counted_one_scan_a_unit(store):
    snap = warehouse()
    item(snap, "S")
    snap.items[-1].serial_tracked = True
    stock(snap, "01-01-1", "S", 3)
    for sn in ("SN1", "SN2", "SN3"):
        _lot(snap, "01-01-1", "S", 1, serial_no=sn)
    ctx = Ctx(snap)
    (t,) = task_engine.add_counts(ctx, store, [{"bin": "01-01-1", "item_no": "S"}])
    with pytest.raises(task_engine.TaskError, match="Serial SN1 was scanned twice"):
        task_engine.confirm_task(ctx, store, t["id"], "2", 0, parts=[{"qty": 1, "serial": "SN1"}, {"qty": 1, "serial": "sn1"}])
    with pytest.raises(task_engine.TaskError, match="A serial number is one unit"):
        task_engine.confirm_task(ctx, store, t["id"], "2", 0, parts=[{"qty": 2, "serial": "SN1"}])
    task_engine.confirm_task(ctx, store, t["id"], "2", 0, parts=[{"qty": 1, "serial": "SN1"}, {"qty": 1, "serial": "SN9"}])
    assert sorted(s.serial_no for s in ctx.snap.lots if s.bin == "01-01-1") == ["SN1", "SN9"]
    assert sorted(e["note"] for e in store.exceptions()) == [
        "serial SN2: expected 1, counted 0", "serial SN3: expected 1, counted 0", "serial SN9: expected 0, counted 1"]

    # an empty bin is still one answer: nothing there
    (again,) = task_engine.add_counts(ctx, store, [{"bin": "01-01-1", "item_no": "S"}])
    task_engine.confirm_task(ctx, store, again["id"], "2", 0)
    assert [s for s in ctx.snap.lots if s.bin == "01-01-1"] == [] and ctx.idx.content("01-01-1", "S").qty == 0
