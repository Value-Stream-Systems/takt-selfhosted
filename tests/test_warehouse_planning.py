"""Takt Warehouse planning engines on small hand-built warehouses."""
from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest

from takt.warehouse.availability import allocate
from takt.warehouse.cartonize import cartonize_order
from takt.warehouse.context import Ctx
from takt.warehouse.counting import count_plan
from takt.warehouse.crossdock import crossdock_plan
from takt.warehouse.demo import build_demo_snapshot
from takt.warehouse.dock import schedule_dock
from takt.warehouse.health import health_report
from takt.warehouse.labor import labor_plan
from takt.warehouse.layout import Layout, parse_code, rack_shape
from takt.warehouse.models import (
    Bin,
    BinContent,
    BinType,
    Door,
    HistoryLine,
    InboundLine,
    Index,
    Item,
    OutboundLine,
    Snapshot,
    Worker,
)
from takt.warehouse.picking import build_batches
from takt.warehouse.replenishment import replenishment_plan
from takt.warehouse.settings import WarehouseSettings
from takt.warehouse.setup import BinSpec, generate_bins
from takt.warehouse.slotting import slotting_plan
from takt.warehouse.waves import plan_waves

NOW = datetime(2026, 12, 14, 8, 0)  # a Monday
TODAY = NOW.date()


def warehouse(aisles: int = 3, bays: int = 4) -> Snapshot:
    """Aisles of pick faces (level 1) with reserve above (level 2), plus staging bins."""
    snap = Snapshot(
        as_of=NOW, location="T", receipt_bin="RECEIVE", shipment_bin="SHIP", adjustment_bin="ADJUST",
        cross_dock_bin="XDOCK", to_production_bin="PROD",
        bin_types=[BinType(code="RECEIVE", receive=True), BinType(code="SHIP", ship=True),
                   BinType(code="PUTAWAY", put_away=True), BinType(code="PUTPICK", put_away=True, pick=True),
                   BinType(code="QC")],
        doors=[Door(code="D1", direction="in"), Door(code="D2", direction="out")],
        workers=[Worker(badge="1", name="Sup", role="supervisor"), Worker(badge="2", name="A"),
                 Worker(badge="3", name="B")],
    )
    for a in range(1, aisles + 1):
        for b in range(1, bays + 1):
            snap.bins.append(Bin(code=f"{a:02d}-{b:02d}-1", zone="PICK", bin_type="PUTPICK", ranking=100,
                                 max_cubage=100, max_weight=100))
            snap.bins.append(Bin(code=f"{a:02d}-{b:02d}-2", zone="BULK", bin_type="PUTAWAY", ranking=50,
                                 max_cubage=400, max_weight=400))
    snap.bins += [Bin(code="RECEIVE", zone="RCV", bin_type="RECEIVE"), Bin(code="SHIP", zone="SHP", bin_type="SHIP"),
                  Bin(code="QC", zone="QC", bin_type="QC"), Bin(code="ADJUST", zone="QC", bin_type="QC"),
                  Bin(code="XDOCK", zone="RCV", bin_type="PUTPICK"), Bin(code="PROD", zone="PRD", bin_type="PUTPICK")]
    return snap


def item(snap: Snapshot, no: str, cubage: float = 1.0, weight: float = 1.0, cost: float = 10.0) -> None:
    snap.items.append(Item(no=no, description=no, unit_cubage=cubage, unit_weight=weight, unit_cost=cost,
                           put_away_template="STD", counting_period="A-MONTHLY", last_counted=TODAY))


def stock(snap: Snapshot, bin_code: str, item_no: str, qty: float, **kw) -> BinContent:
    c = BinContent(bin=bin_code, item_no=item_no, qty=qty, **kw)
    snap.contents.append(c)
    return c


def order(snap: Snapshot, doc: str, item_no: str, qty: float, line: int = 10000, **kw) -> OutboundLine:
    o = OutboundLine(document_no=doc, line_no=line, item_no=item_no, qty=qty,
                     ship_date=kw.pop("ship_date", TODAY), carrier=kw.pop("carrier", "UPS"),
                     customer=kw.pop("customer", "Cust"), to_bin="SHIP", **kw)
    snap.outbound.append(o)
    return o


# ---- layout -----------------------------------------------------------------------

def test_bin_codes_parse_and_staging_bins_do_not():
    abl = ["aisle", "bay", "level"]
    assert parse_code("03-12-2", abl) == {"aisle": "03", "bay": 12, "level": 2, "position": 1}
    assert parse_code("B-07-C", abl) == {"aisle": "B", "bay": 7, "level": 3, "position": 1}
    assert parse_code("12-A-04", ["bay", "level", "aisle"]) == {"aisle": "04", "bay": 12, "level": 1, "position": 1}
    assert parse_code("RECEIVE", abl) is None
    assert parse_code("A-B ROW", abl) is None  # a name, not aisle A bay B


@pytest.mark.parametrize("codes, floor", [
    (["A-01-A1", "A-01-B3", "Q-20-F2", "C-07-A2"], ["RECEIVE", "SHIP-DOCK", "A-B ROW", "C1", "MILLER PKWY WH"]),
    (["A 1 A1", "A 1 B3", "G 9 C2", "C 7 A2"], ["RECEIVE", "Z 1", "BULK"]),
    (["S01A01", "S01B03", "S13G02", "S07A02"], ["_SHIP DOCK", "S01E", "ADJUST"]),
])
def test_rack_is_read_from_the_shape_most_bin_codes_share(codes, floor):
    snap = warehouse(aisles=0, bays=0)
    snap.bins = [Bin(code=c) for c in codes + floor]
    lay = Layout(snap)
    bins = {b.code: b for b in snap.bins}
    assert lay.token_order == ["aisle", "bay", "level", "position"]
    assert [bins[c].racked for c in codes] == [True] * len(codes)
    assert [bins[c].racked for c in floor] == [False] * len(floor)
    b = bins[codes[1]]  # "…B3": level B is the second level, third position along the bay
    assert (b.level, b.position) == (2, 3)
    # positions sit side by side along the aisle, so a bay is three positions long
    assert bins[codes[1]].y - bins[codes[0]].y == pytest.approx(2 * lay.cfg.bay_pitch)
    assert lay.reach_penalty(bins[codes[2]]) > lay.reach_penalty(bins[codes[0]]) == 0


def test_a_location_of_named_bins_has_no_rack():
    assert rack_shape(["A TOP", "A BOTTOM", "B TOP", "B BOTTOM", "ADJUST"]) == ("", [])
    assert rack_shape(["RECEIVE", "SHIP", "ADJUST", "LOOP11"]) == ("", [])


def test_travel_follows_aisles_and_takes_the_nearer_cross_aisle():
    snap = warehouse(aisles=3, bays=10)
    lay = Layout(snap)
    # same aisle: straight along it
    assert lay.distance("01-01-1", "01-04-1") == pytest.approx(3 * lay.cfg.bay_pitch)
    # two bins deep in neighbouring aisles go round the back, not back to the dock wall
    deep = lay.distance("01-10-1", "02-10-1")
    shallow = lay.distance("01-01-1", "02-01-1")
    assert deep == pytest.approx(shallow)
    assert deep < lay.cfg.aisle_pitch + 2 * (lay.cfg.front_gap + 9.5 * lay.cfg.bay_pitch)


def test_best_route_is_no_longer_than_the_order_given():
    snap = warehouse(aisles=3, bays=10)
    lay = Layout(snap)
    stops = ["03-09-1", "01-02-1", "03-01-1", "01-09-1", "02-05-1"]
    assert lay.route_length(lay.best_route(stops)) <= lay.route_length(stops)
    assert sorted(lay.best_route(stops)) == sorted(stops)


# ---- availability ---------------------------------------------------------------------

def test_stock_outside_pick_bins_is_not_allocated_and_the_reason_names_the_fix():
    snap = warehouse()
    for no in ("RCV", "BLK", "QCI", "BLO"):
        item(snap, no)
        order(snap, f"SO-{no}", no, 5)
    stock(snap, "RECEIVE", "RCV", 50)
    stock(snap, "01-01-2", "BLK", 50)
    stock(snap, "QC", "QCI", 50)
    stock(snap, "02-01-1", "BLO", 50)
    Index(snap).bins["02-01-1"].block = "outbound"
    alloc = allocate(snap)
    codes = {o.document_no: [r.code for ls in o.lines for r in ls.reasons] for o in alloc.orders}
    assert codes == {"SO-RCV": ["receive"], "SO-BLK": ["bulk"], "SO-QCI": ["qc"], "SO-BLO": ["blocked"]}
    assert all(o.status == "blocked" for o in alloc.orders)
    fixes = {r.action for o in alloc.orders for ls in o.lines for r in ls.reasons}
    assert fixes == {"putaway", "replenish", "release_qc", "unblock"}


def test_earlier_ship_date_wins_and_quantity_on_open_picks_is_not_given_twice():
    snap = warehouse()
    item(snap, "A")
    stock(snap, "01-01-1", "A", 10, pick_qty=4)  # 6 free
    order(snap, "SO-LATE", "A", 5, ship_date=TODAY + timedelta(days=1))
    order(snap, "SO-NOW", "A", 5)
    alloc = allocate(snap)
    now, late = alloc.order("SO-NOW"), alloc.order("SO-LATE")
    assert (now.lines[0].alloc, now.status) == (5, "ready")
    assert (late.lines[0].alloc, late.lines[0].short, late.status) == (1, 4, "partial")
    assert late.lines[0].reasons[0].code == "allocated"


def test_ship_complete_order_that_cannot_ship_hands_its_stock_to_the_next_order():
    snap = warehouse()
    item(snap, "A")
    item(snap, "B")
    stock(snap, "01-01-1", "A", 10)
    # SO-1 ships complete, needs A and B; B does not exist
    order(snap, "SO-1", "A", 10, ship_complete=True, priority=1)
    order(snap, "SO-1", "B", 1, line=20000, ship_complete=True, priority=1)
    order(snap, "SO-2", "A", 10, priority=5)
    alloc = allocate(snap)
    assert alloc.order("SO-1").status == "blocked"
    assert alloc.order("SO-1").lines[0].reasons[0].code == "ship_complete"
    assert alloc.order("SO-2").status == "ready"


def test_no_stock_reason_points_at_the_purchase_order_and_whether_it_is_in_time():
    snap = warehouse()
    item(snap, "A")
    order(snap, "SO-1", "A", 5)
    snap.inbound.append(InboundLine(document_no="PO-9", item_no="A", qty=100, expected=TODAY + timedelta(days=2)))
    reason = allocate(snap).order("SO-1").lines[0].reasons[0]
    assert (reason.code, reason.ref) == ("inbound", "PO-9")
    assert "after the" in reason.text and reason.fix.startswith("Expedite")


# ---- waves and picking ------------------------------------------------------------------

def _ready_orders(n: int, carrier: str = "UPS") -> Snapshot:
    snap = warehouse(aisles=3, bays=4)
    faces = [b.code for b in snap.bins if b.zone == "PICK"]
    for i in range(n):
        item(snap, f"I{i}")
        stock(snap, faces[i % len(faces)], f"I{i}", 100, fixed=True, min_qty=10, max_qty=100)
        order(snap, f"SO-{i:02d}", f"I{i}", 2, carrier=carrier)
    return snap


def test_waves_group_by_carrier_and_are_timed_back_from_the_cut_off():
    snap = _ready_orders(4)
    order(snap, "SO-LTL", "I0", 1, carrier="LTL")
    ctx = Ctx(snap)
    waves = {w.id: w for w in plan_waves(ctx)}
    assert set(waves) == {"W1214-UPS-1", "W1214-LTL-1"}
    ups = waves["W1214-UPS-1"]
    assert ups.cutoff == datetime(2026, 12, 14, 15, 0)
    assert ups.deadline == datetime(2026, 12, 14, 14, 30)  # UPS packs 30 minutes ahead
    assert ups.documents == ["SO-00", "SO-01", "SO-02", "SO-03"]
    # LTL leaves first, so it is picked first
    assert waves["W1214-LTL-1"].finish <= ups.start
    assert ups.status(TODAY) == "ok"


def test_waves_split_at_the_line_limit_without_breaking_an_order():
    snap = _ready_orders(6)
    order(snap, "SO-00", "I1", 1, line=20000)  # SO-00 now has two lines
    ctx = Ctx(snap, WarehouseSettings(wave_max_lines=3))
    waves = [w for w in plan_waves(ctx)]
    assert [len(w.lines) for w in waves] == [3, 3, 1]
    assert waves[0].documents == ["SO-00", "SO-01"]


def test_waves_by_customer_keep_a_customer_together_and_put_the_largest_first():
    snap = warehouse()
    for no in ("A", "B"):
        item(snap, no)
        stock(snap, f"01-0{1 if no == 'A' else 2}-1", no, 500)
    order(snap, "SO-1", "A", 5, customer="Acme", customer_no="C100", carrier="UPS", amount=200)
    order(snap, "SO-2", "B", 5, customer="Acme", customer_no="C100", carrier="LTL", amount=300)
    order(snap, "SO-3", "A", 5, customer="Big Box", customer_no="C200", carrier="UPS", amount=900)
    order(snap, "SO-4", "A", 5, customer="Walk-in", carrier="", amount=50)  # no customer number: named by name
    waves = plan_waves(Ctx(snap, WarehouseSettings(wave_group="customer")))
    assert [(w.id, w.label, sorted(w.documents), w.amount) for w in waves] == [
        # Acme's LTL order leaves at 13:00, so both of its orders must be picked for that
        ("W1214-C100-1", "Acme · wave 1", ["SO-1", "SO-2"], 500),
        ("W1214-C200-1", "Big Box · wave 1", ["SO-3"], 900),
        ("W1214-WALKIN-1", "Walk-in · wave 1", ["SO-4"], 50),
    ]
    assert waves[0].cutoff.strftime("%H:%M") == "13:00" and waves[1].cutoff.strftime("%H:%M") == "15:00"
    # by carrier the same orders are three waves: LTL, UPS and the ones with no carrier
    assert [w.id for w in plan_waves(Ctx(snap))] == ["W1214-LTL-1", "W1214-UPS-1", "W1214-OTHER-1"]


def test_a_wave_that_cannot_finish_before_its_deadline_is_late():
    snap = _ready_orders(3)
    snap.as_of = datetime(2026, 12, 14, 14, 45)  # after the 14:30 pick deadline
    wave = plan_waves(Ctx(snap))[0]
    assert wave.status(TODAY) == "late"
    assert wave.slack_minutes < 0


def test_batch_picking_walks_less_than_picking_each_order_alone():
    snap = _ready_orders(12)
    ctx = Ctx(snap)
    lines = [ls for o in ctx.alloc.orders for ls in o.lines]
    plan = build_batches(ctx, lines)
    assert plan["distance_m"] < plan["discrete_distance_m"]
    assert plan["saved_pct"] > 30
    assert sum(len(b["orders"]) for b in plan["batches"]) == 12
    assert max(len(b["orders"]) for b in plan["batches"]) <= ctx.settings.batch_max_orders
    for b in plan["batches"]:  # stops follow the route, and each order keeps one tote
        assert [s["bin"] for s in b["stops"]] == sorted((s["bin"] for s in b["stops"]), key=b["route"].index)
        assert len({o["tote"] for o in b["orders"]}) == len(b["orders"])


# ---- slotting -----------------------------------------------------------------------------

def test_slotting_moves_the_fast_mover_to_the_cheapest_free_face():
    snap = warehouse(aisles=3, bays=6)
    item(snap, "FAST")
    item(snap, "SLOW")
    ctx0 = Ctx(snap)
    faces = sorted((b.code for b in snap.bins if b.zone == "PICK"), key=ctx0.layout.pick_cost)
    best, worst = faces[0], faces[-1]
    stock(snap, worst, "FAST", 20, fixed=True, min_qty=5, max_qty=40)
    stock(snap, faces[len(faces) // 2], "SLOW", 20, fixed=True, min_qty=5, max_qty=40)
    snap.history += [HistoryLine(day=TODAY - timedelta(days=1), kind="pick", item_no="FAST", bin=worst, qty=-1)] * 50
    snap.history += [HistoryLine(day=TODAY - timedelta(days=1), kind="pick", item_no="SLOW", bin=worst, qty=-1)] * 2
    plan = slotting_plan(Ctx(snap))
    first = plan["moves"][0]
    assert (first["item_no"], first["from_bin"], first["to_bin"]) == ("FAST", worst, best)
    assert plan["summary"]["saved_pct"] > 50
    # every target is free when its move runs: empty now, or vacated by an earlier move
    occupied = {c.bin for c in snap.contents}
    vacated: set[str] = set()
    for m in plan["moves"]:
        assert m["to_bin"] not in occupied or m["to_bin"] in vacated
        vacated.add(m["from_bin"])


def test_proposed_rankings_fall_with_distance_from_the_dock():
    snap = warehouse(aisles=3, bays=6)
    ctx = Ctx(snap)
    plan = slotting_plan(ctx)
    rank = {r["bin"]: r["proposed"] for r in plan["rankings"]}
    by_cost = sorted(rank, key=ctx.layout.pick_cost)
    assert [rank[b] for b in by_cost] == sorted(rank.values(), reverse=True)
    assert min(rank.values()) > 50  # every pick face outranks reserve storage


# ---- replenishment -------------------------------------------------------------------------

def test_replenishment_is_urgent_when_demand_exceeds_the_face_and_fills_to_max():
    snap = warehouse()
    item(snap, "A")
    stock(snap, "01-01-1", "A", 2, fixed=True, min_qty=5, max_qty=30)
    stock(snap, "01-01-2", "A", 20)
    stock(snap, "01-02-2", "A", 100)
    order(snap, "SO-1", "A", 12)
    plan = replenishment_plan(Ctx(snap))
    assert [(m["from_bin"], m["qty"], m["urgency"]) for m in plan["moves"]] == [
        ("01-01-2", 20.0, "urgent"), ("01-02-2", 8.0, "urgent")]  # 28 to reach Max. Qty. 30
    assert plan["moves"][0]["needed_by"] == "2026-12-14T15:00:00"
    assert plan["summary"]["orders_unlocked"] == 1


def test_reserve_held_in_cases_comes_down_in_whole_cases():
    snap = warehouse()
    for no in ("ROOM", "ORDER", "TIGHT"):
        item(snap, no)
    # 53 fit under the maximum: four cases of 12, not four and five twelfths
    stock(snap, "01-01-1", "ROOM", 7, fixed=True, min_qty=15, max_qty=60)
    stock(snap, "01-01-2", "ROOM", 480, uom="BOX", per=12)
    # the waiting order needs more than fits: enough cases for the order
    stock(snap, "01-02-1", "ORDER", 0, fixed=True, min_qty=6, max_qty=20)
    stock(snap, "01-02-2", "ORDER", 240, uom="BOX", per=12)
    order(snap, "SO-1", "ORDER", 30)
    # below minimum with room for less than a case: one case all the same
    stock(snap, "01-03-1", "TIGHT", 2, fixed=True, min_qty=6, max_qty=10)
    stock(snap, "01-03-2", "TIGHT", 120, uom="BOX", per=12)
    stock(snap, "02-03-2", "TIGHT", 120, uom="BOX", per=12)  # and not another from the next bin
    stock(snap, "02-01-2", "ROOM", 480, uom="BOX", per=12)
    plan = replenishment_plan(Ctx(snap))
    assert [(m["item_no"], m["qty"]) for m in plan["moves"]] == [("ORDER", 36.0), ("ROOM", 48.0), ("TIGHT", 12.0)]


def test_replenishment_already_on_its_way_is_not_proposed_again():
    snap = warehouse()
    item(snap, "A")
    stock(snap, "01-01-1", "A", 2, fixed=True, min_qty=5, max_qty=30)
    stock(snap, "01-01-2", "A", 100)
    ctx = Ctx(snap)
    assert len(replenishment_plan(ctx)["moves"]) == 1
    ctx.incoming[("01-01-1", "A")] = 28.0
    assert replenishment_plan(ctx)["moves"] == []


def test_face_with_demand_but_no_reserve_is_reported_not_moved():
    snap = warehouse()
    item(snap, "A")
    stock(snap, "01-01-1", "A", 1, fixed=True, min_qty=5, max_qty=30)
    order(snap, "SO-1", "A", 10)
    plan = replenishment_plan(Ctx(snap))
    assert plan["moves"] == []
    assert [r["item_no"] for r in plan["no_reserve"]] == ["A"]


def test_items_without_a_fixed_pick_bin_get_a_whole_reserve_bin_brought_down():
    snap = warehouse()
    for no in ("HERE", "WAS", "NEW", "FINE"):
        item(snap, no)
    stock(snap, "01-02-1", "HERE", 3)  # floating: in a pick bin, not fixed
    stock(snap, "01-01-2", "HERE", 50)
    stock(snap, "02-01-2", "WAS", 50)  # pick zone empty; last picked from 02-03-1
    snap.history.append(HistoryLine(day=TODAY - timedelta(days=2), kind="pick", item_no="WAS", bin="02-03-1", qty=-4))
    stock(snap, "03-01-2", "NEW", 50)  # never picked here
    stock(snap, "03-04-1", "FINE", 40)
    stock(snap, "03-04-2", "FINE", 40)
    order(snap, "SO-1", "HERE", 10)
    order(snap, "SO-2", "WAS", 6)
    order(snap, "SO-3", "NEW", 5)
    order(snap, "SO-4", "FINE", 8)  # the pick bin covers it: nothing to move
    plan = replenishment_plan(Ctx(snap))
    # the whole reserve bin each time, although the orders are short of only 7, 6 and 5
    assert {m["item_no"]: (m["from_bin"], m["to_bin"], m["qty"], m["why"]) for m in plan["moves"]} == {
        "HERE": ("01-01-2", "01-02-1", 50.0, "already in this pick bin"),
        "WAS": ("02-01-2", "02-03-1", 50.0, "last picked from this bin"),
        "NEW": ("03-01-2", "03-01-1", 50.0, "nearest free pick bin"),  # the free face closest to the ship bin
    }
    assert {m["urgency"] for m in plan["moves"]} == {"urgent"}
    assert plan["summary"]["orders_unlocked"] == 3


def test_reserve_comes_down_bottom_up_the_rack_over_the_pick_bin_first():
    snap = warehouse()
    snap.bins += [Bin(code=f"01-01-{lv}", zone="BULK", bin_type="PUTAWAY") for lv in (3, 4)]
    item(snap, "A", cubage=0)  # no dimensions, so no bin capacity to go by
    stock(snap, "01-01-1", "A", 10)
    for b in ("02-01-2", "01-03-2", "01-01-4", "01-01-3", "01-01-2"):
        stock(snap, b, "A", 50)
    snap.bins.append(Bin(code="OFFSITE", zone="BULK", bin_type="PUTAWAY"))
    stock(snap, "OFFSITE", "A", 50)  # reserve outside the racks is used last
    stock(snap, "XDOCK", "A", 5)  # a floor bin that happens to hold the item is not a pick face to fill
    order(snap, "SO-1", "A", 185)  # 170 short of what can be picked: four reserve bins
    moves = replenishment_plan(Ctx(snap))["moves"]
    assert [(m["from_bin"], m["source"]) for m in moves] == [
        ("01-01-2", "same rack"), ("01-01-3", "same rack"), ("01-01-4", "same rack"),  # up the rack first
        ("01-03-2", "same aisle")]  # then the lowest level elsewhere; the other aisle is not needed
    assert {m["qty"] for m in moves} == {50.0}
    # one pallet's worth to a pick bin: the item's own bin first, then free floor bins beside it
    assert [m["to_bin"] for m in moves] == ["01-01-1", "01-02-1", "01-03-1", "01-04-1"]


def test_min_max_proposal_follows_pick_history_and_respects_bin_capacity():
    snap = warehouse()
    item(snap, "A", cubage=10.0)  # face holds 100 cubage -> 10 units at most
    stock(snap, "01-01-1", "A", 5, fixed=True, min_qty=0, max_qty=0)
    snap.history += [HistoryLine(day=TODAY - timedelta(days=d + 1), kind="pick", item_no="A", bin="01-01-1", qty=-8)
                     for d in range(10)]  # 8 a day
    row = replenishment_plan(Ctx(snap))["tuning"][0]
    assert (row["new_min"], row["new_max"]) == (5.0, 10.0)  # 5 days = 40 wanted, capacity caps at 10
    assert "capacity" in row["reason"]


# ---- dock ---------------------------------------------------------------------------------------

def _dock_snapshot() -> Snapshot:
    snap = warehouse()
    item(snap, "A")
    for n in range(3):
        snap.inbound.append(InboundLine(document_no=f"PO-{n}", item_no="A", qty=10, expected=TODAY))
    order(snap, "SO-1", "A", 1, carrier="UPS")
    return snap


def test_dock_plan_never_double_books_a_door_and_respects_direction():
    plan = schedule_dock(Ctx(_dock_snapshot()))
    appts = [a for a in plan["appointments"] if a["day"] == TODAY.isoformat()]
    assert len(appts) == 4 and all(a["door"] for a in appts)
    assert {a["door"] for a in appts if a["direction"] == "in"} == {"D1"}
    assert {a["door"] for a in appts if a["direction"] == "out"} == {"D2"}
    d1 = sorted((a["start"], a["end"]) for a in appts if a["door"] == "D1")
    assert all(prev_end <= start for (_, prev_end), (start, _) in zip(d1, d1[1:]))
    out = next(a for a in appts if a["direction"] == "out")
    assert out["end"] == "2026-12-14T15:00:00" and not out["issue"]  # loaded by the UPS cut-off


def test_delivery_that_orders_wait_on_unloads_first_and_pins_are_kept():
    snap = _dock_snapshot()
    stock(snap, "01-01-1", "A", 100)  # A is on the shelf: nobody waits for PO-0 or PO-1
    item(snap, "B")
    order(snap, "SO-B", "B", 5)  # short: B only arrives on PO-2
    snap.inbound.append(InboundLine(document_no="PO-2", line_no=2, item_no="B", qty=10, expected=TODAY))
    ctx = Ctx(snap)
    plan = schedule_dock(ctx)
    inbound = sorted((a for a in plan["appointments"] if a["direction"] == "in"), key=lambda a: a["start"])
    assert inbound[0]["label"] == "PO-2" and inbound[0]["waiting_orders"] == ["SO-B"]

    pinned = schedule_dock(ctx, pins={"IN-PO-0-1214": {"door": "D1", "start_ts": "2026-12-14T13:00:00"}})
    po0 = next(a for a in pinned["appointments"] if a["id"] == "IN-PO-0-1214")
    assert (po0["door"], po0["start"], po0["pinned"]) == ("D1", "2026-12-14T13:00:00", True)


# ---- cartons, counts, cross-dock --------------------------------------------------------------------

def test_cartons_use_the_smallest_box_split_when_full_and_palletise_large_orders():
    snap = warehouse()
    item(snap, "SMALL", cubage=1.0, weight=0.5)
    item(snap, "BIG", cubage=40.0, weight=10.0)
    item(snap, "NODIM", cubage=0.0, weight=0.0)
    ctx = Ctx(snap)

    def line(item_no: str, qty: float) -> OutboundLine:
        return OutboundLine(document_no="SO", item_no=item_no, qty=qty, ship_date=TODAY)

    small = cartonize_order(ctx, [line("SMALL", 5)])
    assert [c["type"] for c in small["cartons"]] == ["S"]  # 5 of 7.65 usable
    two = cartonize_order(ctx, [line("BIG", 3)])  # 81.6 usable in L: two fit, the third needs its own
    assert sorted(c["type"] for c in two["cartons"]) == ["L", "L"]
    assert [sum(i["qty"] for i in c["items"]) for c in two["cartons"]] == [2, 1]
    pallet = cartonize_order(ctx, [line("BIG", 20)])
    assert pallet["pallets"] == 1 and pallet["cartons"][0]["type"] == "PALLET"
    assert cartonize_order(ctx, [line("NODIM", 4)]) == {
        "cartons": [], "pallets": 0, "cube": 0.0, "weight": 0.0, "unsized": ["NODIM"]}


def test_count_list_puts_holds_first_then_bins_with_a_history_of_adjustments():
    snap = warehouse()
    for no in ("HOLD", "ADJ", "CALM"):
        item(snap, no)
    stock(snap, "01-01-1", "HOLD", 5, fixed=True, max_qty=50, hold="short pick")
    stock(snap, "01-02-1", "ADJ", 5, fixed=True, max_qty=50)
    stock(snap, "01-03-1", "CALM", 5, fixed=True, max_qty=50)
    snap.history += [HistoryLine(day=TODAY - timedelta(days=3), kind="adjustment", item_no="ADJ",
                                 bin="01-02-1", qty=-2)] * 3
    plan = count_plan(Ctx(snap), queued={("01-02-1", "ADJ")})
    ranked = sorted(plan["today"], key=lambda r: -r["score"])
    assert [r["item_no"] for r in ranked] == ["HOLD", "ADJ", "CALM"]
    assert ranked[0]["hold"] and ranked[1]["queued"] and not ranked[2]["queued"]
    assert plan["summary"]["repeat_offenders"] == 1


def test_cross_dock_matches_arrivals_to_short_orders_inside_the_window_only():
    snap = warehouse()
    item(snap, "A")
    order(snap, "SO-TODAY", "A", 30)
    order(snap, "SO-LATER", "A", 30, ship_date=TODAY + timedelta(days=5))
    snap.inbound.append(InboundLine(document_no="PO-1", item_no="A", qty=100, expected=TODAY))
    plan = crossdock_plan(Ctx(snap))
    (opp,) = plan["opportunities"]
    assert (opp["source"], opp["qty_cross_dock"], opp["qty_put_away"]) == ("PO-1", 30, 70)
    assert [m["document_no"] for m in opp["orders"]] == ["SO-TODAY"]


# ---- health, labour, setup ---------------------------------------------------------------------------

def test_health_flags_missing_master_data_and_scores_a_clean_warehouse_higher():
    snap = warehouse()
    item(snap, "A")
    stock(snap, "01-01-1", "A", 5, fixed=True, min_qty=1, max_qty=10, last_inbound=TODAY)
    clean = health_report(Ctx(snap))
    item(snap, "NODIM", cubage=0, weight=0)
    stock(snap, "01-02-1", "NODIM", 5, fixed=True)  # no Min./Max.
    stock(snap, "RECEIVE", "A", 5, last_inbound=TODAY - timedelta(days=3))
    dirty = health_report(Ctx(snap))
    ids = {c["id"] for c in dirty["checks"]}
    assert {"item_dims", "face_minmax", "receive_aged"} <= ids
    assert not ({"item_dims", "face_minmax", "receive_aged"} & {c["id"] for c in clean["checks"]})
    assert dirty["score"] < clean["score"]


def test_an_item_in_a_floating_pick_bin_has_a_pick_face():
    snap = warehouse()
    item(snap, "FLOAT")
    item(snap, "BULKONLY")
    stock(snap, "01-01-1", "FLOAT", 5)  # in a pick bin, not fixed
    stock(snap, "01-01-2", "FLOAT", 50)
    stock(snap, "01-02-2", "BULKONLY", 50)
    (check,) = [c for c in health_report(Ctx(snap))["checks"] if c["id"] == "no_face"]
    assert check["examples"] == ["BULKONLY"]


def test_labour_plan_prices_work_per_day_and_reports_the_shortfall():
    snap = warehouse()
    item(snap, "A")
    stock(snap, "01-01-1", "A", 1000)
    for n in range(400):  # a container day tomorrow
        snap.inbound.append(InboundLine(document_no="PO-1", line_no=n, item_no="A", qty=100,
                                        expected=TODAY + timedelta(days=1)))
    order(snap, "SO-1", "A", 10)
    plan = labor_plan(Ctx(snap, WarehouseSettings(counts_per_day=0)))
    today, tomorrow = plan["days"][0], plan["days"][1]
    assert today["lines"]["pick"] == 1 and today["gap"] < 0
    assert tomorrow["lines"]["receive"] == 400
    assert tomorrow["hours"]["receive"] == pytest.approx((400 * 3.0 + 400 * 100 * 0.02) / 60, abs=0.1)
    assert tomorrow["capacity"] == pytest.approx(2 * 8 * 0.85)  # two operators, supervisor excluded
    assert tomorrow["gap"] > 0 and tomorrow["people_short"] > 0
    assert "short" in plan["headline"]
    # confirmed task times replace the standard
    observed = labor_plan(Ctx(snap, WarehouseSettings(counts_per_day=0)),
                          observed={"receive": {"minutes_per_task": 1.0, "samples": 40}})
    assert observed["days"][1]["hours"]["receive"] == pytest.approx(400 / 60, abs=0.1)


def test_setup_assistant_generates_ranked_bins_and_skips_existing_codes():
    out = generate_bins(BinSpec(location="MAIN", aisle_from=1, aisle_to=2, bays=3, levels=2),
                        existing={"01-01-1"})
    assert len(out["bins"]) == 11 and out["skipped"] == ["01-01-1"]
    rank = {b["code"]: b["ranking"] for b in out["bins"]}
    assert rank["01-01-2"] > rank["01-03-2"]  # nearer the dock ranks higher
    assert out["csv"].splitlines()[0].startswith("Location Code,Code,Zone Code")
    assert generate_bins(BinSpec(code_format="{aisle}-{nope}"))["error"]


def test_demo_warehouse_exercises_every_engine():
    """The demo is the product's first impression: each feature must have something to show."""
    ctx = Ctx(build_demo_snapshot(as_of=NOW))
    statuses = {o.status for o in ctx.alloc.orders}
    assert {"ready", "partial", "blocked"} <= statuses
    reasons = {r.code for o in ctx.alloc.orders for ls in o.lines for r in ls.reasons}
    assert {"receive", "bulk", "qc", "inbound", "no_stock", "ship_complete"} <= reasons
    assert plan_waves(ctx)
    assert replenishment_plan(ctx)["summary"]["urgent"] > 0
    assert slotting_plan(ctx)["summary"]["saved_pct"] > 10
    assert crossdock_plan(ctx)["opportunities"]
    assert health_report(ctx)["counts"]["high"] > 0
    assert any(d["gap"] > 0 for d in labor_plan(ctx)["days"])
    assert build_demo_snapshot(as_of=NOW).model_dump() == build_demo_snapshot(as_of=NOW).model_dump()
