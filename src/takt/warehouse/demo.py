"""Demo warehouse: a directed put-away and pick location with realistic flaws.

Used when no Business Central warehouse is connected. Everything is derived
from a fixed seed and the snapshot date, so the same day always gives the same
warehouse. The flaws are deliberate — each one exercises a Takt feature:
stock stuck in receiving, empty pick faces with bulk behind them, a blocked
bin, fast movers slotted at the far end, missing master data.
"""
from __future__ import annotations

import random
from datetime import date, datetime, time, timedelta

from .models import (
    ActivityLine,
    Bin,
    BinContent,
    BinType,
    Door,
    HistoryLine,
    ExpectedLot,
    InboundLine,
    Item,
    LotStock,
    OutboundLine,
    Snapshot,
    Worker,
    Zone,
)

_AISLES, _BAYS, _LEVELS = 8, 14, 4
_BULK_AISLES = 2  # aisles 1-2 are reserve only; aisles 3-8 have pick faces on levels 1-2

_FAMILIES = [
    # name, sizes, cubage litres (lo, hi), weight kg (lo, hi), cost (lo, hi)
    ("Hex bolt", ["M6x30", "M8x40", "M10x60", "M12x80", "M16x100"], (0.6, 2.5), (0.4, 3.0), (4, 28)),
    ("Bearing", ["6204", "6205", "6206", "6305", "6308"], (0.3, 1.8), (0.1, 1.2), (6, 45)),
    ("Hydraulic hose", ["1/4in 1m", "3/8in 2m", "1/2in 3m", "3/4in 3m"], (2.0, 9.0), (0.6, 3.5), (18, 90)),
    ("V-belt", ["A42", "B55", "B68", "C75"], (1.0, 4.0), (0.2, 0.9), (9, 40)),
    ("Gear motor", ["0.25kW", "0.55kW", "1.1kW", "2.2kW"], (12.0, 48.0), (6.0, 24.0), (140, 620)),
    ("Filter element", ["10 micron", "25 micron", "air 200mm", "oil spin-on"], (2.5, 14.0), (0.3, 1.6), (12, 70)),
    ("Pneumatic cylinder", ["32x100", "40x160", "50x200", "63x250"], (3.0, 16.0), (0.9, 5.5), (45, 210)),
    ("Proximity sensor", ["M12 PNP", "M18 PNP", "M30 NPN"], (0.2, 0.6), (0.05, 0.2), (22, 85)),
    ("Conveyor roller", ["400mm", "600mm", "800mm", "1000mm"], (6.0, 22.0), (2.0, 7.5), (30, 110)),
    ("Safety glove", ["S", "M", "L", "XL"], (0.8, 1.6), (0.1, 0.3), (3, 12)),
    ("Lubricant", ["400g cartridge", "1L", "5L", "20L pail"], (0.6, 26.0), (0.4, 19.0), (5, 130)),
    ("Control relay", ["24VDC", "120VAC", "230VAC"], (0.15, 0.5), (0.05, 0.15), (8, 34)),
    ("Chain", ["08B 5m", "10B 5m", "12B 5m", "16B 5m"], (2.0, 8.0), (3.0, 14.0), (35, 160)),
    ("Coupling", ["L075", "L095", "L100", "L150"], (0.5, 3.0), (0.3, 2.4), (14, 75)),
]
_CUSTOMERS = [
    ("Northfield Packaging", 1), ("Harlan Foods", 1), ("Delmar Conveyor", 2), ("Ridgeway Tool", 2),
    ("Summit Bottling", 2), ("Kessler Automation", 3), ("Blue Mesa Mining", 3), ("Orchard Dairy", 3),
    ("Tri-County Ag", 3), ("Pioneer Plastics", 4), ("Lakeshore Marine", 4), ("Castle Rock Paper", 4),
    ("Evergreen Lumber", 4), ("Westbrook Machine", 5), ("Granite State Print", 5), ("Coastal Fabrication", 5),
]
_VENDORS = ["Atlas Industrial", "Meridian Bearings", "Kova Fluid Power", "Sentinel Electric", "Hartwell Supply"]
_CARRIERS = [("UPS", 0.45), ("FEDEX", 0.25), ("LTL", 0.20), ("WILLCALL", 0.10)]


def _bin_code(aisle: int, bay: int, level: int) -> str:
    return f"{aisle:02d}-{bay:02d}-{level}"


def _weekdays_back(day: date, n: int) -> list[date]:
    out: list[date] = []
    d = day
    while len(out) < n:
        d -= timedelta(days=1)
        if d.weekday() < 5:
            out.append(d)
    return out


def _workday(day: date, n: int) -> date:
    """The n-th working day after `day` (n=0 is the day itself)."""
    d = day
    while n > 0:
        d += timedelta(days=1)
        if d.weekday() < 5:
            n -= 1
    return d


def build_demo_snapshot(as_of: datetime | None = None, seed: int = 7) -> Snapshot:
    """Snapshot for `as_of` (default: today 08:30, so the day's cut-offs lie ahead)."""
    if as_of is None:
        as_of = datetime.combine(date.today(), time(8, 30))
    today = as_of.date()
    rng = random.Random(seed)

    snap = Snapshot(
        as_of=as_of, location="MAIN", source="demo", directed=True,
        receipt_bin="RECEIVE", shipment_bin="SHIP", adjustment_bin="ADJUST",
        cross_dock_bin="XDOCK", to_production_bin="PROD-IN",
    )
    snap.bin_types = [
        BinType(code="RECEIVE", receive=True),
        BinType(code="SHIP", ship=True),
        BinType(code="PUTAWAY", put_away=True),
        BinType(code="PUTPICK", put_away=True, pick=True),
        BinType(code="QC"),
    ]
    snap.zones = [
        Zone(code="RECEIVE", description="Receiving dock"),
        Zone(code="PICK", description="Forward pick faces"),
        Zone(code="BULK", description="Reserve storage"),
        Zone(code="QC", description="Quality hold"),
        Zone(code="PROD", description="Production supply"),
        Zone(code="SHIP", description="Shipping dock"),
    ]

    # ---- bins ------------------------------------------------------------
    pick_bins: list[str] = []
    bulk_bins: list[str] = []
    for a in range(1, _AISLES + 1):
        for b in range(1, _BAYS + 1):
            for lv in range(1, _LEVELS + 1):
                code = _bin_code(a, b, lv)
                face = a > _BULK_AISLES and lv <= 2
                snap.bins.append(Bin(
                    code=code, zone="PICK" if face else "BULK",
                    bin_type="PUTPICK" if face else "PUTAWAY",
                    ranking=100 if face else 50,  # flat, hand-set: says nothing about travel
                    max_cubage=420.0 if face else 1400.0,
                    max_weight=350.0 if face else 1000.0,
                ))
                (pick_bins if face else bulk_bins).append(code)
    snap.bins += [
        Bin(code="RECEIVE", zone="RECEIVE", bin_type="RECEIVE", description="Receiving dock"),
        Bin(code="XDOCK", zone="RECEIVE", bin_type="PUTPICK", description="Cross-dock staging",
            cross_dock=True, ranking=100),
        Bin(code="QC", zone="QC", bin_type="QC", description="Quality hold"),
        Bin(code="ADJUST", zone="QC", bin_type="QC", description="Adjustment bin"),
        Bin(code="PROD-IN", zone="PROD", bin_type="PUTPICK", description="To-production staging", ranking=100),
        Bin(code="SHIP", zone="SHIP", bin_type="SHIP", description="Shipping dock"),
    ]
    by_code = {b.code: b for b in snap.bins}
    for code in rng.sample(pick_bins, 10):
        by_code[code].ranking = 0  # never ranked
    for code in rng.sample(bulk_bins, 6):
        by_code[code].max_cubage = 0.0  # no capacity entered
        by_code[code].max_weight = 0.0

    # ---- items, most popular first ----------------------------------------
    names = [(fam, size, cub, wt, cost) for fam, sizes, cub, wt, cost in _FAMILIES for size in sizes]
    rng.shuffle(names)
    n_items = min(len(names) * 2, 110)
    for i in range(n_items):
        fam, size, cub, wt, cost = names[i % len(names)]
        grade = "" if i < len(names) else " HD"
        snap.items.append(Item(
            no=f"SKU-{1001 + i}", description=f"{fam} {size}{grade}",
            unit_cubage=round(rng.uniform(*cub), 2), unit_weight=round(rng.uniform(*wt), 2),
            unit_cost=round(rng.uniform(*cost), 2),
            put_away_template="STD",
            counting_period="A-MONTHLY" if i < 20 else "B-QUARTERLY" if i < 55 else "C-YEARLY",
            last_counted=today - timedelta(days=rng.randint(8, 190)),
        ))
    items = snap.items
    weight = [1.0 / ((i + 1) ** 0.85) for i in range(n_items)]
    for it in rng.sample(items[30:], 8):
        it.unit_cubage, it.unit_weight = 0.0, 0.0  # dimensions never entered
    for it in rng.sample(items[20:], 5):
        it.put_away_template = ""
    for it in rng.sample(items[40:], 6):
        it.counting_period, it.last_counted = "", None

    # the cast of problem items (fixed ranks so they are always in demand)
    stuck_in_receiving = [items[26], items[38]]
    in_qc = items[31]
    blocked = items[44]
    empty_face = [items[23], items[35], items[52]]
    arriving = items[29]
    no_supply = items[57]
    oversold = items[19]

    # ---- stock -------------------------------------------------------------
    faces = rng.sample(pick_bins, n_items)  # random slotting: fast movers land anywhere
    free_bulk = rng.sample(bulk_bins, len(bulk_bins))
    face_of: dict[str, str] = {}
    for i, it in enumerate(items):
        face = faces[i]
        face_of[it.no] = face
        cub = it.unit_cubage or 2.0
        max_qty = float(max(40, min(600, int(by_code[face].max_cubage * 0.8 / cub))))
        min_qty = float(int(max_qty * 0.2))
        qty = float(int(max_qty * rng.uniform(0.6 if i < 25 else 0.35, 1.0)))
        has_bulk = rng.random() < 0.65
        if it in stuck_in_receiving or it is arriving or it is no_supply:
            qty, has_bulk = 0.0, False
        elif it in empty_face:
            qty, has_bulk = 0.0, True
        elif it is in_qc:
            qty, has_bulk = 3.0, False
        elif it is oversold:
            qty, has_bulk = 18.0, False
        elif i >= 25 and rng.random() < 0.08:
            qty = float(int(min_qty * rng.uniform(0.4, 0.95)))  # below minimum
        snap.contents.append(BinContent(
            bin=face, item_no=it.no, qty=qty, fixed=True, default=True,
            min_qty=min_qty, max_qty=max_qty,
            last_inbound=today - timedelta(days=rng.randint(2, 40)),
        ))
        if has_bulk:
            for _ in range(rng.choice([1, 1, 2])):
                slow = i > 80 and rng.random() < 0.4
                snap.contents.append(BinContent(
                    bin=free_bulk.pop(), item_no=it.no,
                    qty=float(int(max_qty * rng.uniform(1.0, 3.0))),
                    last_inbound=today - timedelta(days=rng.randint(200, 420) if slow else rng.randint(5, 120)),
                ))
    contents = {(c.bin, c.item_no): c for c in snap.contents}
    for it in rng.sample(items[45:], 6):
        c = contents[(face_of[it.no], it.no)]
        c.min_qty, c.max_qty = 0.0, 0.0  # replenishment limits never entered
    by_code[face_of[blocked.no]].block = "outbound"
    for it in stuck_in_receiving:
        snap.contents.append(BinContent(bin="RECEIVE", item_no=it.no, qty=240.0,
                                        last_inbound=today - timedelta(days=1)))
    snap.contents.append(BinContent(bin="RECEIVE", item_no=items[48].no, qty=60.0,
                                    last_inbound=today - timedelta(days=3)))
    snap.contents.append(BinContent(bin="QC", item_no=in_qc.no, qty=80.0,
                                    last_inbound=today - timedelta(days=6)))
    snap.contents.append(BinContent(bin="QC", item_no=items[61].no, qty=25.0,
                                    last_inbound=today - timedelta(days=19)))

    # ---- open put-away for the stock on the receiving dock ------------------
    for n, it in enumerate([*stuck_in_receiving, items[48]], start=1):
        qty = 240.0 if it in stuck_in_receiving else 60.0
        snap.activities += [
            ActivityLine(activity_type="put-away", no="PA-000412", line_no=n * 20000 - 10000, action="take",
                         item_no=it.no, bin="RECEIVE", qty=qty, source_no="PO-106038"),
            ActivityLine(activity_type="put-away", no="PA-000412", line_no=n * 20000, action="place",
                         item_no=it.no, bin=face_of[it.no], qty=qty, source_no="PO-106038"),
        ]

    # ---- outbound: sales shipments ------------------------------------------
    def pick_item() -> Item:
        return rng.choices(items, weights=weight, k=1)[0]

    order_no = 20410
    for n in range(66):
        cust, tier = rng.choice(_CUSTOMERS)
        r = rng.random()
        ship = today - timedelta(days=1) if n < 3 else today if r < 0.58 else (
            _workday(today, 1) if r < 0.86 else _workday(today, 2))
        carrier = rng.choices([c for c, _ in _CARRIERS], weights=[w for _, w in _CARRIERS], k=1)[0]
        doc = f"SO-{order_no + n}"
        complete = rng.random() < 0.12
        seen: set[str] = set()
        for ln in range(1, rng.randint(1, 7) + 1):
            it = pick_item()
            if it.no in seen:
                continue
            seen.add(it.no)
            qty = float(rng.choice([1, 1, 2, 2, 3, 4, 5, 6, 10, 12]))
            snap.outbound.append(OutboundLine(
                source_type="sales", document_no=doc, line_no=ln * 10000, customer=cust,
                item_no=it.no, qty=qty, ship_date=ship, carrier=carrier, priority=tier,
                ship_complete=complete, shipment_no=f"WS-{3300 + n}", to_bin="SHIP",
                amount=round(qty * it.unit_cost * 1.6, 2),
            ))

    def add_line(doc_index: int, it: Item, qty: float, ship: date | None = None) -> None:
        docs = sorted({o.document_no for o in snap.outbound})
        doc = docs[doc_index % len(docs)]
        head = next(o for o in snap.outbound if o.document_no == doc)
        if any(o.item_no == it.no for o in snap.outbound if o.document_no == doc):
            return
        snap.outbound.append(head.model_copy(update={
            "line_no": 90000 + doc_index, "item_no": it.no, "qty": qty,
            "ship_date": ship or head.ship_date, "amount": round(qty * it.unit_cost * 1.6, 2),
            "qty_picked": 0.0, "qty_on_pick": 0.0,
        }))

    # make sure every problem item is wanted today
    todays = [i for i, d in enumerate(sorted({o.document_no for o in snap.outbound}))
              if next(o for o in snap.outbound if o.document_no == d).ship_date == today]
    plan = [*[(it, 24.0) for it in stuck_in_receiving], (in_qc, 30.0), (blocked, 12.0),
            *[(it, 16.0) for it in empty_face], (arriving, 40.0), (no_supply, 10.0),
            (oversold, 12.0), (oversold, 10.0), (oversold, 8.0)]
    for k, (it, qty) in enumerate(plan):
        add_line(todays[(k * 3) % len(todays)], it, qty, today)

    # ---- outbound: production components ------------------------------------
    for k, it in enumerate([items[5], items[14], items[21], items[33], empty_face[0], items[40]]):
        start = datetime.combine(today, time(10, 0)) + timedelta(minutes=75 * k)
        snap.outbound.append(OutboundLine(
            source_type="production", document_no=f"RPO-{10120 + k // 2}", line_no=(k % 2 + 1) * 10000,
            customer=["Assembly line 1", "Assembly line 2", "Packaging cell"][k // 2],
            item_no=it.no, qty=float(rng.choice([20, 40, 60])), ship_date=today, due=start,
            priority=2, to_bin="PROD-IN",
        ))

    # ---- inbound: purchase orders -------------------------------------------
    po = 106040
    for n in range(12):
        expected = _workday(today, [0, 0, 0, 1, 1, 1, 2, 2, 3, 3, 4, 4][n])
        vendor = _VENDORS[n % len(_VENDORS)]
        for ln in range(1, rng.randint(2, 6) + 1):
            it = pick_item()
            snap.inbound.append(InboundLine(
                document_no=f"PO-{po + n}", line_no=ln * 10000, vendor=vendor, item_no=it.no,
                qty=float(rng.choice([50, 100, 150, 200, 400])), expected=expected,
            ))
    snap.inbound.append(InboundLine(document_no="PO-106043", line_no=90000, vendor=_VENDORS[3],
                                    item_no=arriving.no, qty=300.0, expected=_workday(today, 1)))
    snap.inbound.append(InboundLine(document_no="PO-106040", line_no=90000, vendor=_VENDORS[0],
                                    item_no=oversold.no, qty=200.0, expected=today))

    # three full containers land on the same day: the week's labour peak
    for n, doc in enumerate(["PO-106060", "PO-106061", "PO-106062"]):
        for ln, it in enumerate(rng.sample([i for i in items if i is not no_supply], 48), start=1):
            snap.inbound.append(InboundLine(
                document_no=doc, line_no=ln * 10000, vendor=_VENDORS[n], item_no=it.no,
                qty=float(rng.choice([100, 200, 300])), expected=_workday(today, 2),
            ))

    # ---- history: 60 working days of registered movements --------------------
    days = _weekdays_back(today, 60)
    for i, it in enumerate(items):
        n_picks = int(round(weight[i] * 240))
        for _ in range(n_picks):
            snap.history.append(HistoryLine(
                day=rng.choice(days), kind="pick", item_no=it.no, bin=face_of[it.no],
                qty=-float(rng.choice([1, 1, 2, 2, 4, 6, 10])), document_no="",
            ))
    shaky = rng.sample(items[:70], 22)  # locations that keep needing corrections
    for it in shaky:
        for _ in range(rng.choice([1, 1, 2, 3, 5])):
            snap.history.append(HistoryLine(
                day=rng.choice(days), kind="adjustment", item_no=it.no, bin=face_of[it.no],
                qty=float(rng.choice([-8, -5, -3, -2, -1, 1, 2, 4])), document_no="WJNL",
            ))

    # ---- people and doors ---------------------------------------------------
    snap.workers = [
        Worker(badge="2001", name="Dana Whitfield", role="supervisor"),
        Worker(badge="2002", name="Marcus Lee"), Worker(badge="2003", name="Priya Nair"),
        Worker(badge="2004", name="Tomas Alvarez"), Worker(badge="2005", name="Jo Becker"),
    ]
    snap.doors = [
        Door(code="D1", direction="in"), Door(code="D2", direction="in"),
        Door(code="D3", direction="both"), Door(code="D4", direction="out"),
        Door(code="D5", direction="out"),
    ]
    # released sales orders the warehouse has not been given yet (own random stream: the rest
    # of the demo must not shift)
    more = random.Random(seed + 1000 + today.toordinal())
    sites = ["Plant", "DC East", "DC West"]
    cities = [("Columbus", "OH"), ("Reno", "NV"), ("Allentown", "PA"), ("Joliet", "IL")]
    for n in range(22):
        cust, tier = _CUSTOMERS[more.randrange(8)]
        site = more.randrange(len(sites))
        city, region = cities[(sum(map(ord, cust)) + site) % len(cities)]
        ship = _workday(today, more.choice([0, 0, 1, 1, 2, 3]))
        used: set[str] = set()
        for ln in range(1, more.randint(1, 6) + 1):
            it = more.choices(items, weights=weight, k=1)[0]
            if it.no in used:
                continue
            used.add(it.no)
            qty = float(more.choice([2, 4, 6, 10, 12, 24, 40]))
            snap.pending.append(OutboundLine(
                source_type="sales", document_no=f"SO-{20500 + n}", line_no=ln * 10000, customer=cust,
                customer_no=f"C{100 + _CUSTOMERS.index((cust, tier))}", item_no=it.no, qty=qty, ship_date=ship,
                carrier=more.choice([c for c, _ in _CARRIERS]), priority=tier, pending=True, to_bin="SHIP",
                amount=round(qty * it.unit_cost * 1.6, 2), ship_to_code=f"S{site + 1}",
                ship_to_name=f"{cust} {sites[site]}", ship_to_city=city, ship_to_region=region,
                external_no=f"PO{more.randint(40000, 49999)}",
            ))
    _track(snap, [items[3], items[8], items[11]])
    _arrivals(snap, [items[3], items[8], items[11]], [items[17], items[26], items[30]])
    return snap


def _arrivals(snap: Snapshot, tracked: list[Item], plain: list[Item]) -> None:
    """What a dock receives besides plain purchase orders: a transfer from another location
    whose lots are already in transit, a purchase line with the vendor's lot numbers entered
    ahead of the delivery, and a customer return. Added last and without the random generator."""
    today = snap.as_of.date()
    dated, lotted, serial = tracked
    # a transfer from the other distribution centre: two lines are on the road, one is not shipped yet
    snap.inbound += [
        InboundLine(source_type="transfer", document_no="TO-1042", line_no=10000, vendor="EAST", vendor_name="DC East",
                    item_no=dated.no, qty=120.0, receivable=120.0, expected=today, expected_lots=[
                        ExpectedLot(lot_no=f"E{today:%y}417", qty=72.0, expiry=today + timedelta(days=150)),
                        ExpectedLot(lot_no=f"E{today:%y}433", qty=48.0, expiry=today + timedelta(days=210))]),
        InboundLine(source_type="transfer", document_no="TO-1042", line_no=20000, vendor="EAST", vendor_name="DC East",
                    item_no=plain[0].no, qty=200.0, receivable=200.0, expected=today),
        InboundLine(source_type="transfer", document_no="TO-1042", line_no=30000, vendor="EAST", vendor_name="DC East",
                    item_no=plain[1].no, qty=100.0, receivable=0.0, expected=_workday(today, 2)),
    ]
    # purchasing entered the lot numbers from the vendor's packing list
    snap.inbound.append(InboundLine(
        document_no="PO-106040", line_no=95000, vendor=_VENDORS[0], item_no=lotted.no, qty=150.0, expected=today,
        expected_lots=[ExpectedLot(lot_no=f"V{today:%y}0812", qty=100.0), ExpectedLot(lot_no=f"V{today:%y}0813", qty=50.0)]))
    # a customer sends stock back
    customer = _CUSTOMERS[2][0]
    snap.inbound += [
        InboundLine(source_type="return", document_no="SR-3107", line_no=10000, vendor="C102", vendor_name=customer,
                    item_no=plain[2].no, qty=6.0, expected=today),
        InboundLine(source_type="return", document_no="SR-3107", line_no=20000, vendor="C102", vendor_name=customer,
                    item_no=serial.no, qty=2.0, expected=today),
    ]


def _track(snap: Snapshot, cast: list[Item]) -> None:
    """Three tracked items, so lots and serial numbers can be seen without Business Central:
    a lot with an expiration date that may not ship once expired, a lot without dates, and a
    serial number per unit. Done last and without the random generator, so the rest of the
    demo warehouse is the same as before."""
    today = snap.as_of.date()
    dated, plain, serial = cast
    dated.lot_tracked = dated.expiry_dates = dated.strict_expiry = True
    plain.lot_tracked = True
    serial.serial_tracked = True
    for n, c in enumerate(c for c in snap.contents if c.item_no in (dated.no, plain.no) and c.qty > 0):
        # two lots to a bin, the older one first out
        first = float(int(c.qty * 0.6))
        for k, qty in enumerate((first, c.qty - first)):
            if qty <= 0:
                continue
            snap.lots.append(LotStock(
                bin=c.bin, item_no=c.item_no, qty=qty, lot_no=f"L{today:%y}{(n * 2 + k + 11) * 37 % 900 + 100}",
                expiry=today + timedelta(days=25 + 70 * k + 40 * n) if c.item_no == dated.no else None,
            ))
    reserve = [s for s in snap.lots if s.item_no == dated.no][2:3]
    for s in reserve:
        s.expiry = today - timedelta(days=9)  # an expired lot still on the rack
    for s in [s for s in snap.lots if s.item_no == plain.no][3:4]:
        s.blocked = True  # held by quality on its Lot No. Information card
    number = 0
    for c in snap.contents:
        if c.item_no != serial.no:
            continue
        for _ in range(int(c.qty)):
            number += 1
            snap.lots.append(LotStock(bin=c.bin, item_no=c.item_no, qty=1.0, serial_no=f"SN{70000 + number}"))
