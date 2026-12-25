"""License plates: numbers, receiving onto a plate, one-scan put-away and moves, taking from and
picking into plates, counting by plate, and the mirror in Business Central."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from takt.warehouse import inquiry, plate_work, receiving, writeback
from takt.warehouse import plates as plate_engine
from takt.warehouse import tasks as task_engine
from takt.warehouse.context import Ctx
from takt.warehouse.models import ActivityLine, InboundLine, LotStock
from takt.warehouse.settings import WarehouseSettings
from takt.warehouse.store import WarehouseStore

from test_warehouse_planning import TODAY, item, order, stock, warehouse


@pytest.fixture
def store(tmp_path: Path) -> WarehouseStore:
    s = WarehouseStore(tmp_path / "wh.db")
    s.upsert_worker("2", "Ana")
    return s


def _plate(ctx, store, bin_code, *lines, status="stored", kind="pallet"):
    """A plate standing in a bin with (item, qty[, lot]) lines."""
    plate = plate_engine.create(ctx, store, kind=kind)
    for item_no, qty, *lot in lines:
        plate_engine.add(store, plate["no"], item_no, qty, *lot)
    plate_engine.set_bin(store, plate["no"], bin_code, status=status)
    return plate["no"]


def _pick(ctx, store, item_no, bin_code, qty, doc="SO-1", line=10000):
    t = store.add_task(kind="pick", item_no=item_no, from_bin=bin_code, to_bin="SHIP", qty=qty,
                       document_no=doc, line_no=line)
    task_engine.reserve(ctx, t)
    return t


def _status(store, no):
    p = store.plate(no)
    return (p["status"], p["bin"])


# ---- numbers ----------------------------------------------------------------------------

def test_plate_numbers_are_takts_own_series_or_an_sscc_for_shipping(store):
    ctx = Ctx(warehouse())
    assert [plate_engine.create(ctx, store)["no"] for _ in range(2)] == ["LP000001", "LP000002"]
    assert plate_engine.create(ctx, store, shipping=True)["no"] == "LP000003"  # no company prefix: no SSCC

    ctx = Ctx(warehouse(), WarehouseSettings(gs1_company_prefix="0614141"))
    no = plate_engine.create(ctx, store, kind="carton", shipping=True)["no"]
    assert (no, plate_engine.is_sscc(no)) == ("006141410000000012", True)
    assert plate_engine.check_digit("00614141123456789") == "0"  # the GS1 worked example
    assert plate_engine.create(ctx, store)["no"] == "LP000004"  # a storage pallet keeps the plain series
    # a GS1-128 label reads application identifier 00 in front of the number
    for scan in ("(00)006141410000000012", "00006141410000000012", "]C100006141410000000012", " 006141410000000012 "):
        assert plate_engine.get(store, scan)["no"] == no
    assert plate_engine.get(store, "lp000001")["no"] == "LP000001"
    assert plate_engine.gs1_prefix(Ctx(warehouse(), WarehouseSettings(gs1_company_prefix="123"))) == ""


# ---- receiving onto a plate and putting it away ---------------------------------------------

def _dock():
    snap = warehouse()
    for no in ("A", "B"):
        item(snap, no)
    stock(snap, "01-01-1", "A", 5, fixed=True)
    stock(snap, "01-02-1", "B", 5, fixed=True)
    for n, (no, qty) in enumerate((("A", 100), ("B", 30)), start=1):
        snap.inbound.append(InboundLine(document_no="PO-1", line_no=n * 10000, vendor="V", item_no=no, qty=qty,
                                        expected=TODAY))
    return snap


def test_a_delivery_is_counted_onto_pallets_and_each_pallet_is_put_away_in_one_go(store):
    ctx = Ctx(_dock())
    one, two = (plate_engine.create(ctx, store, badge="2")["no"] for _ in range(2))
    receiving.add_count(ctx, store, "2", "PO-1", 60, item_no="A", plate_no=one)
    receiving.add_count(ctx, store, "2", "PO-1", 30, item_no="B", plate_no=one.lower())  # a mixed pallet
    extra = receiving.add_count(ctx, store, "2", "PO-1", 10, item_no="A", plate_no=two)
    assert _status(store, one) == ("open", "RECEIVE") and store.plate(one)["document_no"] == "PO-1"
    assert [p["no"] for p in receiving.document(ctx, store, "PO-1")["plates"]] == [one, two]
    with pytest.raises(plate_engine.PlateError, match="receipt for plate LP000001 has not been posted"):
        plate_work.move(ctx, store, one, "02-01-2", "2")

    # a count taken back comes off its pallet again; the pallet is free for something else
    receiving.remove_count(store, extra["id"])
    assert _status(store, two) == ("new", "") and plate_engine.lines(store, two) == []
    receiving.add_count(ctx, store, "2", "PO-1", 40, item_no="A", plate_no=two)
    with pytest.raises(receiving.ReceivingError, match="Plate LP000001 is being filled for PO-1"):
        other = InboundLine(document_no="PO-2", line_no=10000, vendor="V", item_no="A", qty=5, expected=TODAY)
        ctx.snap.inbound.append(other)
        receiving.add_count(ctx, store, "2", "PO-2", 5, item_no="A", plate_no=one)

    assert receiving.post_demo(ctx, store)["tasks"] == 3  # one put-away for each count
    assert _status(store, one) == ("stored", "RECEIVE") and _status(store, two) == ("stored", "RECEIVE")
    assert ctx.idx.content("RECEIVE", "A").qty == 100

    hint = plate_work.hints(ctx, store, next(t for t in store.tasks(kind="putaway") if t["item_no"] == "B"))
    assert (hint["putaway"]["no"], hint["putaway"]["lines"], hint["putaway"]["qty"]) == (one, 2, 90)

    # a mixed pallet is not offered one item's pick bin, and is refused there
    assert plate_work.suggest_bin(ctx, store, store.plate(one)) == ""
    with pytest.raises(plate_engine.PlateError, match="01-01-1 is a pick bin and plate LP000001 holds 2 items"):
        plate_work.move(ctx, store, one, "01-01-1", "2")
    assert plate_work.suggest_bin(ctx, store, store.plate(two)) == "01-01-1"  # one item: its pick bin is fine

    out = plate_work.move(ctx, store, one, "02-01-2", "2")  # plate, then bin: both items in one go
    assert (out["put_aways"], out["moves"], out["broken_down"]) == (2, 0, False)
    assert _status(store, one) == ("stored", "02-01-2")
    assert (ctx.idx.content("02-01-2", "A").qty, ctx.idx.content("02-01-2", "B").qty) == (60, 30)
    assert ctx.idx.content("RECEIVE", "A").qty == 40  # the second pallet is still on the dock
    done = [t for t in store.tasks(states=("done",), kind="putaway")]
    assert sorted((t["item_no"], t["qty_done"], json.loads(t["parts"])[0]["to_bin"]) for t in done) == [
        ("A", 60, "02-01-2"), ("B", 30, "02-01-2")]
    assert [e["kind"] for e in store.plate_events(one)][0] == "moved"

    # a pallet put into a pick bin is broken down there: its stock is loose, the plate is closed
    out = plate_work.move(ctx, store, two, "01-01-1", "2")
    assert out["broken_down"] and _status(store, two) == ("closed", "")
    assert ctx.idx.content("01-01-1", "A").qty == 45 and not store.tasks(states=("open",), kind="putaway")
    with pytest.raises(plate_engine.PlateError, match="Plate LP000002 is closed"):
        plate_work.move(ctx, store, two, "02-02-2", "2")


def test_two_pallets_of_one_put_away_line_go_to_two_bins_and_register_as_one_line(store):
    """Business Central writes one put-away line for 100; the dock built two pallets of it."""
    snap = warehouse()
    item(snap, "A")
    snap.source = "bc"
    stock(snap, "RECEIVE", "A", 100, pick_qty=100)
    for n, (action, where) in enumerate((("take", "RECEIVE"), ("place", "01-01-1"))):
        snap.activities.append(ActivityLine(activity_type="put-away", no="PU1", line_no=10000 + n * 10000, action=action,
                                            item_no="A", bin=where, qty=100, source_no="PO-1", source_line=10000))
    ctx = Ctx(snap)
    task_engine.sync_activities(ctx, store)
    one = _plate(ctx, store, "RECEIVE", ("A", 60))
    two = _plate(ctx, store, "RECEIVE", ("A", 40))

    plate_work.move(ctx, store, one, "02-01-2", "2")
    rest = store.tasks(states=("open",), kind="putaway")
    assert [(t["qty"], t["bc_no"], t["bc_line"], t["bc_place_line"]) for t in rest] == [(40, "PU1", 10000, 20000)]
    plate_work.move(ctx, store, two, "02-02-2", "2")
    assert not store.tasks(states=("open",)) and (_status(store, one), _status(store, two)) == (
        ("stored", "02-01-2"), ("stored", "02-02-2"))

    (a,) = writeback.task_actions([t for t in store.tasks(states=("done",)) if not t["posted"]])
    assert (a.action, a.target, len(a.task_ids)) == ("registerParts", "PU1", 2)
    (handle,) = json.loads(a.body["parts"])  # both halves in one handle for the one line
    assert (handle["take"], handle["place"]) == (10000, 20000)
    assert sorted((p["qtyBase"], p["toBin"]) for p in handle["parts"]) == [(40, "02-02-2"), (60, "02-01-2")]

    # registered in part and re-read: the place line of what is left has a new number
    store2 = WarehouseStore(store.db_path.parent / "again.db")
    snap.activities.clear()
    for line, action, where, qty in ((10000, "take", "RECEIVE", 100), (20000, "place", "01-01-1", 100)):
        snap.activities.append(ActivityLine(activity_type="put-away", no="PU2", line_no=line, action=action, item_no="A",
                                            bin=where, qty=qty, source_no="PO-1", source_line=10000))
    ctx2 = Ctx(snap)
    task_engine.sync_activities(ctx2, store2)
    snap.activities[1].line_no = 25000
    task_engine.sync_activities(Ctx(snap), store2)
    assert [t["bc_place_line"] for t in store2.tasks(kind="putaway")] == [25000]


def test_a_put_away_business_central_split_over_two_bins_is_a_task_for_each_bin(store):
    """The pick face takes 50 up to its maximum and reserve the other 46: one take line, two
    place lines."""
    snap = warehouse()
    item(snap, "A")
    snap.source = "bc"
    stock(snap, "RECEIVE", "A", 96, pick_qty=96)
    for line, action, where, qty in ((10000, "take", "RECEIVE", 96), (20000, "place", "01-01-1", 50),
                                     (30000, "place", "02-01-2", 46)):
        snap.activities.append(ActivityLine(activity_type="put-away", no="PU1", line_no=line, action=action,
                                            item_no="A", bin=where, qty=qty, source_no="PO-1", source_line=10000))
    ctx = Ctx(snap)
    task_engine.sync_activities(ctx, store)
    tasks = sorted(store.tasks(kind="putaway"), key=lambda t: t["bc_place_line"])
    assert [(t["qty"], t["to_bin"], t["bc_line"], t["bc_place_line"]) for t in tasks] == [
        (50, "01-01-1", 10000, 20000), (46, "02-01-2", 10000, 30000)]
    task_engine.sync_activities(Ctx(snap), store)  # read again: nothing is adopted twice
    assert len(store.tasks(kind="putaway")) == 2

    # put away as Business Central asked: the take is handled for both, each place for its own
    for t in tasks:
        task_engine.confirm_task(ctx, store, t["id"], "2", t["qty"], bin_code="RECEIVE", to_bin=t["to_bin"])
    (a,) = writeback.task_actions([t for t in store.tasks(states=("done",)) if not t["posted"]])
    assert (a.action, a.lines) == ("register", [
        {"line_no": 10000, "qty_base": 96}, {"line_no": 20000, "qty_base": 50}, {"line_no": 30000, "qty_base": 46}])


def test_a_pallet_of_a_split_put_away_goes_to_one_bin_in_one_scan(store):
    snap = warehouse()
    item(snap, "A")
    snap.source = "bc"
    stock(snap, "RECEIVE", "A", 96, pick_qty=96)
    for line, action, where, qty in ((10000, "take", "RECEIVE", 96), (20000, "place", "01-01-1", 50),
                                     (30000, "place", "02-01-2", 46)):
        snap.activities.append(ActivityLine(activity_type="put-away", no="PU1", line_no=line, action=action,
                                            item_no="A", bin=where, qty=qty, source_no="PO-1", source_line=10000))
    ctx = Ctx(snap)
    task_engine.sync_activities(ctx, store)
    pallet = _plate(ctx, store, "RECEIVE", ("A", 96))
    plate_work.move(ctx, store, pallet, "02-02-2", "2")
    assert not store.tasks(states=("open",)) and _status(store, pallet) == ("stored", "02-02-2")
    (a,) = writeback.task_actions([t for t in store.tasks(states=("done",)) if not t["posted"]])
    handles = sorted(json.loads(a.body["parts"]), key=lambda h: h["place"])
    # one handle for each place line, both on the one take line: the connector adds them up
    assert [(h["take"], h["place"], [(p["qtyBase"], p["toBin"]) for p in h["parts"]]) for h in handles] == [
        (10000, 20000, [(50, "02-02-2")]), (10000, 30000, [(46, "02-02-2")])]


def test_a_task_adopted_whole_before_the_split_was_known_shrinks_to_its_bin(store):
    snap = warehouse()
    item(snap, "A")
    snap.source = "bc"
    stock(snap, "RECEIVE", "A", 96, pick_qty=96)
    for line, action, where, qty in ((10000, "take", "RECEIVE", 96), (20000, "place", "01-01-1", 50),
                                     (30000, "place", "02-01-2", 46)):
        snap.activities.append(ActivityLine(activity_type="put-away", no="PU1", line_no=line, action=action,
                                            item_no="A", bin=where, qty=qty, source_no="PO-1", source_line=10000))
    store.add_task(kind="putaway", priority=task_engine.P_PUTAWAY, item_no="A", from_bin="RECEIVE",
                   to_bin="01-01-1", qty=96, document_no="PO-1", line_no=10000, bc_no="PU1", bc_line=10000,
                   bc_place_line=20000)
    task_engine.sync_activities(Ctx(snap), store)
    tasks = sorted(store.tasks(kind="putaway"), key=lambda t: t["bc_place_line"])
    assert [(t["qty"], t["to_bin"], t["bc_place_line"]) for t in tasks] == [(50, "01-01-1", 20000), (46, "02-01-2", 30000)]


def test_a_plate_with_stock_that_is_on_no_put_away_moves_as_takt_moves_and_takes_what_stands_on_it(store):
    snap = warehouse()
    for no in ("A", "B"):
        item(snap, no)
    stock(snap, "02-01-2", "A", 48)
    stock(snap, "02-01-2", "B", 12)
    ctx = Ctx(snap)
    pallet = _plate(ctx, store, "02-01-2", ("A", 48))
    carton = _plate(ctx, store, "02-01-2", ("B", 12), kind="carton")
    plate_engine.nest(store, carton, pallet, badge="2")
    with pytest.raises(plate_engine.PlateError, match="already stands on"):
        plate_engine.nest(store, pallet, carton)
    with pytest.raises(plate_engine.PlateError, match="stands on LP000001: move that one"):
        plate_work.move(ctx, store, carton, "02-02-2", "2")
    for where, why in (("02-01-2", "already in 02-01-2"), ("NOWHERE", "NOWHERE is not a bin")):
        with pytest.raises(plate_engine.PlateError, match=why):
            plate_work.move(ctx, store, pallet, where, "2")

    out = plate_work.move(ctx, store, pallet, "03-04-2", "2")
    assert (out["put_aways"], out["moves"]) == (0, 2)
    assert (_status(store, pallet), _status(store, carton)) == (("stored", "03-04-2"), ("stored", "03-04-2"))
    assert (ctx.idx.content("03-04-2", "A").qty, ctx.idx.content("03-04-2", "B").qty) == (48, 12)
    moves = writeback.task_actions([t for t in store.tasks(states=("done",))])
    assert sorted(a.target for a in moves) == ["02-01-2>03-04-2>A", "02-01-2>03-04-2>B"]  # Business Central movements
    view = plate_engine.view(ctx, store, pallet)
    assert (view["lines"], view["qty"], view["plates_on_it"], view["children"][0]["no"]) == (2, 60, 1, carton)

    # stock an open pick has claimed cannot leave on the pallet
    _pick(ctx, store, "A", "03-04-2", 40)
    with pytest.raises(plate_engine.PlateError, match="48 of A on plate LP000001 is not free to move in 03-04-2"):
        plate_work.move(ctx, store, pallet, "02-01-2", "2")


# ---- taking from plates ----------------------------------------------------------------------

def test_stock_comes_off_loose_first_then_off_the_only_plate_and_two_plates_need_a_scan(store):
    snap = warehouse()
    item(snap, "A")
    stock(snap, "02-01-2", "A", 100)
    order(snap, "SO-1", "A", 90)
    ctx = Ctx(snap)
    one = _plate(ctx, store, "02-01-2", ("A", 40))  # 60 stand loose beside it

    t = _pick(ctx, store, "A", "02-01-2", 50)
    task_engine.confirm_task(ctx, store, t["id"], "2", 50)
    assert plate_engine.lines(store, one)[0]["qty"] == 40  # the loose stock covered it

    t = _pick(ctx, store, "A", "02-01-2", 20)
    task_engine.confirm_task(ctx, store, t["id"], "2", 20)
    assert plate_engine.lines(store, one)[0]["qty"] == 30  # 10 loose, 10 off the only plate there

    two = _plate(ctx, store, "02-01-2", ("A", 0))
    plate_engine.add(store, two, "A", 5)  # Takt now has two plates of A in the bin and no loose stock
    plate_engine.take(store, one, "A", 5)
    t = _pick(ctx, store, "A", "02-01-2", 10)
    with pytest.raises(task_engine.TaskError, match="10 of A in 02-01-2 is on plates LP000001, LP000002: scan the plate"):
        task_engine.confirm_task(ctx, store, t["id"], "2", 10)
    for wrong, why in (("LP999", "not a license plate"), (_plate(ctx, store, "03-01-2", ("A", 9)), "is in 03-01-2")):
        with pytest.raises(task_engine.TaskError, match=why):
            task_engine.confirm_task(ctx, store, t["id"], "2", 0, parts=[{"qty": 10, "bin": "02-01-2", "plate": wrong}])
    with pytest.raises(task_engine.TaskError, match="Plate LP000002 holds only 5 of A"):
        task_engine.confirm_task(ctx, store, t["id"], "2", 0, parts=[{"qty": 10, "plate": two}])
    done = task_engine.confirm_task(ctx, store, t["id"], "2", 0, parts=[{"qty": 10, "plate": one.lower()}])
    assert json.loads(done["parts"])[0]["plate"] == one and plate_engine.lines(store, one)[0]["qty"] == 15
    # the plate invented above for a bin with no stock is the only one that disagrees with its bin
    assert [(d["bin"], d["on_plates"], d["in_bin"]) for d in plate_engine.drift(ctx, store)] == [("03-01-2", 9, 0)]


def test_a_whole_pallet_is_picked_as_it_stands_and_picks_are_put_into_shipping_plates(store):
    snap = warehouse()
    for no in ("A", "B"):
        item(snap, no)
    stock(snap, "01-01-1", "A", 20, fixed=True)
    stock(snap, "02-01-2", "A", 48)
    stock(snap, "01-02-1", "B", 30, fixed=True)
    order(snap, "SO-1", "A", 48)
    order(snap, "SO-1", "B", 6, line=20000)
    order(snap, "SO-2", "B", 4)
    ctx = Ctx(snap, WarehouseSettings(gs1_company_prefix="0614141"))
    pallet = _plate(ctx, store, "02-01-2", ("A", 48))

    t = _pick(ctx, store, "A", "01-01-1", 48)
    hint = plate_work.hints(ctx, store, t)
    assert [(p["no"], p["bin"], p["qty"]) for p in hint["whole"]] == [(pallet, "02-01-2", 48)]
    # the plate scanned says which bin it is in; all of it is the whole pallet, which goes as it is
    task_engine.confirm_task(ctx, store, t["id"], "2", 0, parts=[{"qty": 48, "plate": pallet}])
    assert _status(store, pallet) == ("staged", "SHIP") and store.plate(pallet)["document_no"] == "SO-1"
    assert (ctx.idx.content("02-01-2", "A").qty, ctx.idx.content("SHIP", "A").qty) == (0, 48)

    carton = plate_engine.create(ctx, store, kind="carton", document_no="SO-1", shipping=True)["no"]
    assert plate_engine.is_sscc(carton)
    t = _pick(ctx, store, "B", "01-02-1", 6, line=20000)
    done = task_engine.confirm_task(ctx, store, t["id"], "2", 6, into_plate=f"(00){carton}")
    assert (done["tote"], _status(store, carton)) == (carton, ("staged", "SHIP"))
    assert [(r["item_no"], r["qty"]) for r in plate_engine.lines(store, carton)] == [("B", 6)]
    other = _pick(ctx, store, "B", "01-02-1", 4, doc="SO-2")
    with pytest.raises(task_engine.TaskError, match=f"Plate {carton} is for order SO-1, this pick for SO-2"):
        task_engine.confirm_task(ctx, store, other["id"], "2", 4, into_plate=carton)
    with pytest.raises(task_engine.TaskError, match="pick into an empty plate"):
        task_engine.confirm_task(ctx, store, other["id"], "2", 4, into_plate=_plate(ctx, store, "02-02-2", ("B", 0)))

    plate_engine.nest(store, carton, pallet, badge="2")  # the carton rides on the pallet
    label = plate_engine.label(ctx, store, carton)
    assert (label["barcode"], label["human"]) == (f"(00){carton}", f"(00) 0 0614141000000001 {carton[-1]}")
    assert plate_engine.label(ctx, store, pallet)["barcode"] == pallet and plate_engine.label(ctx, store, pallet)["qty"] == 54

    # Business Central has posted the shipment: nothing of the order stands in the shipping bin
    snap.source = "bc"
    for o in snap.outbound:
        o.qty_picked = 0.0 if o.document_no == "SO-1" else o.qty_picked
    plate_work.after_load(ctx, store)
    assert (_status(store, pallet), _status(store, carton)) == (("shipped", ""), ("shipped", ""))


def test_a_let_down_of_the_whole_pallet_into_a_pick_bin_closes_the_plate(store):
    snap = warehouse()
    item(snap, "A")
    stock(snap, "01-01-1", "A", 2, fixed=True, min_qty=10, max_qty=60)
    stock(snap, "02-01-2", "A", 48)
    ctx = Ctx(snap)
    pallet = _plate(ctx, store, "02-01-2", ("A", 48))
    (t,) = task_engine.add_moves(ctx, store, [{"item_no": "A", "from_bin": "02-01-2", "to_bin": "01-01-1", "qty": 48}])
    assert [(p["no"], p["qty"], p["single"]) for p in plate_work.hints(ctx, store, t)["plates"]] == [(pallet, 48, True)]
    task_engine.confirm_task(ctx, store, t["id"], "2", 48)  # no plate scanned: it is the only one there
    assert _status(store, pallet) == ("closed", "") and ctx.idx.content("01-01-1", "A").qty == 50


# ---- counting ---------------------------------------------------------------------------------

def test_a_bin_is_counted_by_the_plates_seen_in_it_plus_what_stands_loose(store):
    snap = warehouse()
    item(snap, "A")
    stock(snap, "02-01-2", "A", 110)
    stock(snap, "02-02-2", "A", 30)
    ctx = Ctx(snap)
    here = _plate(ctx, store, "02-01-2", ("A", 48))
    gone = _plate(ctx, store, "02-01-2", ("A", 48))
    stray = _plate(ctx, store, "02-02-2", ("A", 30))
    (t,) = task_engine.add_counts(ctx, store, [{"bin": "02-01-2", "item_no": "A"}])
    with pytest.raises(task_engine.TaskError, match="not a license plate"):
        task_engine.confirm_task(ctx, store, t["id"], "2", 14, plates=["NOPE"])

    done = task_engine.confirm_task(ctx, store, t["id"], "2", 14, plates=[here, stray.lower()])
    assert done["qty_done"] == 92 and ctx.idx.content("02-01-2", "A").qty == 92  # two plates and 14 loose
    assert (_status(store, here), _status(store, gone), _status(store, stray)) == (
        ("stored", "02-01-2"), ("missing", "02-01-2"), ("stored", "02-01-2"))
    kinds = sorted((e["kind"], e["note"]) for e in store.exceptions())
    assert kinds == [("count_variance", "expected 110, counted 92"),
                     ("plate_found", "plate LP000003 found in 02-01-2, Takt had it in 02-02-2"),
                     ("plate_missing", "plate LP000002 was not in 02-01-2")]

    # a count without a word about plates is the old kind: one total for the bin
    (t,) = task_engine.add_counts(ctx, store, [{"bin": "02-01-2", "item_no": "A"}])
    assert task_engine.confirm_task(ctx, store, t["id"], "2", 92)["qty_done"] == 92

    # the missing pallet turns up at a later count: it is in stock again, where it was found
    (t,) = task_engine.add_counts(ctx, store, [{"bin": "02-02-2", "item_no": "A"}])
    task_engine.confirm_task(ctx, store, t["id"], "2", 0, plates=[gone])
    assert _status(store, gone) == ("stored", "02-02-2")


def test_a_tracked_item_is_counted_by_plate_with_the_lots_the_plates_hold(store):
    snap = warehouse()
    item(snap, "A")
    snap.items[-1].lot_tracked = True
    stock(snap, "02-01-2", "A", 60)
    for lot, qty in (("L1", 40), ("L2", 20)):
        snap.lots.append(LotStock(bin="02-01-2", item_no="A", lot_no=lot, qty=qty))
    ctx = Ctx(snap)
    pallet = _plate(ctx, store, "02-01-2", ("A", 40, "L1"))
    (t,) = task_engine.add_counts(ctx, store, [{"bin": "02-01-2", "item_no": "A"}])
    done = task_engine.confirm_task(ctx, store, t["id"], "2", 0, plates=[pallet], parts=[{"qty": 18, "lot": "l2"}])
    assert sorted((p["lot"], p["qty"]) for p in json.loads(done["parts"])) == [("L1", 40), ("L2", 18)]


# ---- keeping plates honest, and the screens ----------------------------------------------------

def test_plates_that_hold_more_than_their_bin_are_reported_and_a_scan_finds_a_plate(store):
    snap = warehouse()
    for no in ("A", "B"):
        item(snap, no)
    stock(snap, "02-01-2", "A", 48)
    stock(snap, "02-01-2", "B", 12)
    ctx = Ctx(snap)
    pallet = _plate(ctx, store, "02-01-2", ("A", 48), ("B", 12))
    assert plate_engine.drift(ctx, store) == []
    ctx.idx.content("02-01-2", "A").qty = 30  # somebody moved 18 in Business Central without the plate
    (d,) = plate_engine.drift(ctx, store)
    assert (d["bin"], d["item_no"], d["on_plates"], d["in_bin"], d["plates"]) == ("02-01-2", "A", 48, 30, [pallet])

    found = inquiry.lookup(ctx, store, pallet.lower())
    assert (found["kind"], found["plate_kind"], found["bin"], found["role_label"], found["qty"]) == (
        "plate", "pallet", "02-01-2", "Reserve", 60)
    assert [(r["item_no"], r["qty"]) for r in found["rows"]] == [("A", 48), ("B", 12)]
    assert [p["no"] for p in inquiry.lookup(ctx, store, "02-01-2")["plates"]] == [pallet]
    assert [(p["no"], p["qty"]) for p in inquiry.lookup(ctx, store, "A")["plates"]] == [(pallet, 48)]

    view = plate_work.overview(ctx, store)
    assert (view["total"], view["counts"], len(view["drift"]), view["unsynced"]) == (1, {"stored": 1}, 1, 1)
    assert plate_work.overview(ctx, store, q="nope")["plates"] == []


def test_the_demo_warehouse_has_pallets_that_agree_with_its_bins(store):
    from takt.warehouse.demo import build_demo_snapshot

    ctx = Ctx(build_demo_snapshot())
    plate_work.after_load(ctx, store)
    live = store.plates(statuses=("stored",))
    assert len(live) == 18 and plate_engine.drift(ctx, store) == []
    assert all(ctx.idx.role(p["bin"]) == "bulk" for p in live)
    plate_work.after_load(ctx, store)
    assert store.plate_count() == 18  # seeded once
    assert plate_engine.create(ctx, store)["no"] == "LP000019"


# ---- Business Central ---------------------------------------------------------------------------

class _BC:
    def __init__(self, ok=True):
        self.calls, self.ok = [], ok

    def get_all(self, entity, select=None, filter_=None, page_size=5000):
        return [{"code": "T", "systemId": "loc1"}] if entity == "taktWhseLocations" else []

    def invoke_bound_action(self, entity, system_id, action, body):
        self.calls.append((entity, system_id, action, json.loads(body["plates"])))

        class R:
            ok, text = self.ok, '{"error": {"message": "No HTTP resource was found that matches syncPlates"}}'
        return R()


def test_changed_plates_are_mirrored_to_business_central_and_taken_back_into_an_empty_store(store, tmp_path):
    snap = warehouse()
    item(snap, "A")
    stock(snap, "02-01-2", "A", 48)
    ctx = Ctx(snap)
    pallet = _plate(ctx, store, "02-01-2", ("A", 30, "L1"), ("A", 18, "L2"))
    plate_engine.create(ctx, store, kind="tote")

    old = _BC(ok=False)
    out = writeback.sync_plates(store, "T", client=old)
    assert (out["sent"], out["left"]) == (0, 2) and out["error"].startswith("needs Takt Connector 1.0.0.19")

    bc = _BC()
    assert writeback.sync_plates(store, "T", client=bc) == {"sent": 2, "left": 0, "error": ""}
    (entity, loc, action, sent), = bc.calls
    assert (entity, loc, action) == ("taktWhseLocations", "loc1", "syncPlates")
    first = next(p for p in sent if p["no"] == pallet)
    assert (first["kind"], first["status"], first["bin"]) == ("pallet", "stored", "02-01-2")
    assert [(ln["item"], ln["lot"], ln["qtyBase"]) for ln in first["lines"]] == [("A", "L1", 30), ("A", "L2", 18)]
    assert writeback.sync_plates(store, "T", client=bc)["sent"] == 0 and len(bc.calls) == 1  # nothing new to say
    plate_engine.take(store, pallet, "A", 6, "L1")
    assert writeback.sync_plates(store, "T", client=bc)["sent"] == 1  # only the plate that changed

    fresh = WarehouseStore(tmp_path / "restored.db")
    rows = [{"no": pallet, "kind": "Pallet", "status": "Stored", "binCode": "02-01-2", "sourceNo": ""},
            {"no": "LP000007", "kind": "Carton", "status": "Staged", "binCode": "SHIP", "parentNo": pallet, "sourceNo": "SO-9"}]
    lines = [{"plateNo": pallet, "itemNo": "A", "lotNo": "L1", "quantityBase": 24, "expirationDate": "0001-01-01"},
             {"plateNo": pallet, "itemNo": "A", "lotNo": "L2", "quantityBase": 18, "expirationDate": "2027-03-01"}]
    assert plate_work.import_rows(fresh, rows, lines) == 2
    assert [(r["lot_no"], r["qty"], r["expiry"]) for r in fresh.plate_lines(pallet)] == [
        ("L1", 24, ""), ("L2", 18, "2027-03-01")]
    assert (fresh.plate("LP000007")["parent"], fresh.plate("LP000007")["status"], fresh.plates(dirty=True)) == (
        pallet, "staged", [])
    assert plate_engine.create(ctx, fresh)["no"] == "LP000008"  # the series goes on from the last number
    assert plate_work.import_rows(fresh, rows, lines) == 0  # a store that has plates is left alone
