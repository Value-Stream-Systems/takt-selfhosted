"""Warehouse snapshot: the slice of Business Central that Takt plans on.

Quantities are in the item's base unit of measure. Cubage and weight use
whatever units the tenant entered on Item Unit of Measure / Bin; Takt only
compares them with each other.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Optional

from pydantic import BaseModel, Field


class BinType(BaseModel):
    """BC Bin Type: which activities a bin may take part in."""

    code: str
    receive: bool = False
    ship: bool = False
    put_away: bool = False
    pick: bool = False


class Zone(BaseModel):
    code: str
    description: str = ""


class Bin(BaseModel):
    code: str
    zone: str = ""
    bin_type: str = ""
    description: str = ""
    ranking: int = 0
    max_cubage: float = 0.0
    max_weight: float = 0.0
    block: str = ""  # "" | "inbound" | "outbound" | "all"  (BC Block Movement)
    dedicated: bool = False
    cross_dock: bool = False
    # layout, filled by layout.Layout
    aisle: str = ""
    bay: int = 0
    level: int = 0
    position: int = 0  # place within the bay, for codes like A-01-B3
    x: float = 0.0
    y: float = 0.0
    racked: bool = False  # False = floor/staging bin placed along the dock wall


class BinContent(BaseModel):
    bin: str
    item_no: str
    qty: float = 0.0
    fixed: bool = False
    default: bool = False
    min_qty: float = 0.0
    max_qty: float = 0.0
    pick_qty: float = 0.0  # on open pick/movement take lines
    uom: str = ""  # the unit the stock is held in here, when it is not the base unit (CA, BOX…)
    per: float = 1.0  # base units in one of those: 12 pieces to the case
    loose: float = 0.0  # of qty, what is held as single base units rather than in packs
    last_inbound: Optional[date] = None  # newest receipt into this bin (stock age)
    hold: str = ""  # set after a short pick: the quantity is suspect until counted


class Item(BaseModel):
    no: str
    description: str = ""
    base_uom: str = "PCS"
    unit_cubage: float = 0.0
    unit_weight: float = 0.0
    unit_cost: float = 0.0
    put_away_template: str = ""
    counting_period: str = ""
    last_counted: Optional[date] = None
    # item tracking that Business Central enforces on warehouse documents (the item's tracking
    # code has Lot / SN Warehouse Tracking on)
    lot_tracked: bool = False
    serial_tracked: bool = False
    expiry_dates: bool = False
    strict_expiry: bool = False  # an expired lot cannot be posted
    # what must be given when the item is received: a tracking code can ask for a lot on the
    # purchase receipt without tracking it bin by bin afterwards
    lot_receipt: bool = False
    serial_receipt: bool = False
    # the same for stock a customer sends back on a sales return order
    lot_return: bool = False
    serial_return: bool = False
    expiry_entry: bool = False  # the expiration date of a new lot must be entered by hand

    @property
    def tracking(self) -> str:
        return "+".join(k for k, on in (("lot", self.lot_tracked), ("serial", self.serial_tracked)) if on)

    @property
    def receipt_tracking(self) -> str:
        return "+".join(k for k, on in (("lot", self.lot_receipt or self.lot_tracked),
                                        ("serial", self.serial_receipt or self.serial_tracked)) if on)

    @property
    def return_tracking(self) -> str:
        return "+".join(k for k, on in (("lot", self.lot_return or self.lot_tracked),
                                        ("serial", self.serial_return or self.serial_tracked)) if on)


class LotStock(BaseModel):
    """Stock of one lot or serial number in one bin. Business Central has no such table;
    it is the warehouse entries added up."""

    bin: str
    item_no: str
    lot_no: str = ""
    serial_no: str = ""
    qty: float = 0.0
    expiry: Optional[date] = None
    blocked: bool = False  # on its Lot / Serial No. Information card


class OutboundLine(BaseModel):
    """Demand the warehouse must pick: shipment lines and production components."""

    source_type: str = "sales"  # "sales" | "transfer" | "production"
    document_no: str
    line_no: int = 0
    customer: str = ""
    item_no: str
    qty: float = 0.0  # outstanding to ship/consume
    qty_picked: float = 0.0  # already picked to the ship / production bin
    qty_on_pick: float = 0.0  # on open pick documents or released Takt tasks
    ship_date: date
    due: Optional[datetime] = None  # production: when the operation starts
    carrier: str = ""
    priority: int = 5  # 1 = most urgent
    ship_complete: bool = False  # BC Shipping Advice = Complete
    shipment_no: str = ""  # BC warehouse shipment, when released to the warehouse
    to_bin: str = ""
    amount: float = 0.0
    pending: bool = False  # a released sales line not yet on a warehouse shipment
    customer_no: str = ""
    ship_to_code: str = ""
    ship_to_name: str = ""
    ship_to_city: str = ""
    ship_to_region: str = ""
    external_no: str = ""  # the customer's own order number

    @property
    def key(self) -> str:
        return f"{self.document_no}:{self.line_no}"

    @property
    def to_plan(self) -> float:
        return max(self.qty - self.qty_picked - self.qty_on_pick, 0.0)


class ExpectedLot(BaseModel):
    """A lot or serial number already entered on a document line that brings stock in."""

    lot_no: str = ""
    serial_no: str = ""
    qty: float = 0.0
    expiry: Optional[date] = None


class InboundLine(BaseModel):
    """Stock on its way in: a purchase order line, an inbound transfer line or a sales return."""

    source_type: str = "purchase"  # "purchase" | "transfer" | "return"
    document_no: str
    line_no: int = 0
    vendor: str = ""  # who it comes from: the vendor, the location that ships, or the customer
    item_no: str
    qty: float = 0.0  # still to arrive, base units
    # a transfer can only be received for what the other location has shipped; None = all of qty
    receivable: Optional[float] = None
    expected: date
    vendor_name: str = ""
    # lot and serial numbers Business Central already has on the line: entered on the order
    # ahead of the delivery, or (a transfer) posted when the other location shipped
    expected_lots: list[ExpectedLot] = Field(default_factory=list)
    description: str = ""
    uom: str = ""  # the unit the order line is written in, when it is not the base unit
    per: float = 1.0  # base units in one of those
    released: bool = True  # only a released order can be received
    receipt_no: str = ""  # its warehouse receipt, when one has been created
    receipt_line: int = 0

    @property
    def key(self) -> str:
        return f"{self.document_no}:{self.line_no}"

    @property
    def to_receive(self) -> float:
        return self.qty if self.receivable is None else min(self.receivable, self.qty)

    @property
    def supply(self) -> bool:
        """Stock a planner may promise against. A return is not: nobody knows its condition yet."""
        return self.source_type != "return"


class ActivityLine(BaseModel):
    """Open BC warehouse activity line (pick / put-away / movement)."""

    activity_type: str  # "pick" | "put-away" | "movement"
    no: str
    line_no: int = 0
    action: str = "take"  # "take" | "place"
    item_no: str = ""
    bin: str = ""
    qty: float = 0.0
    source_no: str = ""
    source_line: int = 0
    assigned_to: str = ""
    pack_uom: str = ""  # the unit the picker actually handles (a case), when BC wrote the line in pieces
    pack_qty: float = 0.0  # base units per pack
    uom: str = ""  # the unit the line itself is written in
    breakbulk: bool = False  # a case is opened in the bin for this line
    lot_no: str = ""  # chosen by Business Central when it created the document, or blank
    serial_no: str = ""
    expiry: Optional[date] = None


class HistoryLine(BaseModel):
    """One registered warehouse movement, from BC Warehouse Entry."""

    day: date
    kind: str  # "pick" | "put-away" | "movement" | "adjustment" | "receipt" | "shipment"
    item_no: str
    bin: str = ""
    qty: float = 0.0  # signed, as posted to the bin
    document_no: str = ""


class Worker(BaseModel):
    badge: str
    name: str
    role: str = "operator"  # "operator" | "supervisor"


class Door(BaseModel):
    code: str
    direction: str = "both"  # "in" | "out" | "both"


class Snapshot(BaseModel):
    as_of: datetime
    location: str = ""
    source: str = "demo"  # "demo" | "bc"
    directed: bool = True
    receipt_bin: str = ""
    shipment_bin: str = ""
    adjustment_bin: str = ""
    cross_dock_bin: str = ""
    to_production_bin: str = ""
    bin_types: list[BinType] = Field(default_factory=list)
    zones: list[Zone] = Field(default_factory=list)
    bins: list[Bin] = Field(default_factory=list)
    contents: list[BinContent] = Field(default_factory=list)
    lots: list[LotStock] = Field(default_factory=list)  # tracked items only
    items: list[Item] = Field(default_factory=list)
    outbound: list[OutboundLine] = Field(default_factory=list)
    pending: list[OutboundLine] = Field(default_factory=list)  # released orders awaiting a warehouse shipment
    sandbox: bool = False  # Business Central says this environment is a sandbox
    inbound: list[InboundLine] = Field(default_factory=list)
    activities: list[ActivityLine] = Field(default_factory=list)
    history: list[HistoryLine] = Field(default_factory=list)
    workers: list[Worker] = Field(default_factory=list)
    doors: list[Door] = Field(default_factory=list)


class Index:
    """Lookups over a snapshot. Rebuild after adding bins or bin contents."""

    def __init__(self, snap: Snapshot) -> None:
        self.snap = snap
        self.bins: dict[str, Bin] = {b.code: b for b in snap.bins}
        self.items: dict[str, Item] = {i.no: i for i in snap.items}
        self.bin_types: dict[str, BinType] = {t.code: t for t in snap.bin_types}
        self.by_item: dict[str, list[BinContent]] = {}
        self.by_bin: dict[str, list[BinContent]] = {}
        for c in snap.contents:
            self.by_item.setdefault(c.item_no, []).append(c)
            self.by_bin.setdefault(c.bin, []).append(c)
        self.lots: dict[tuple[str, str], list[LotStock]] = {}
        for s in snap.lots:
            self.lots.setdefault((s.bin, s.item_no), []).append(s)
        for rows in self.lots.values():  # first expired, first out
            rows.sort(key=lambda s: (s.expiry or date.max, s.lot_no, s.serial_no))

    def role(self, bin_code: str) -> str:
        """What a bin's stock can be used for:
        pick | bulk | receive | ship | qc | adjust | blocked | dedicated | production."""
        b = self.bins.get(bin_code)
        if b is None:
            return "qc"
        s = self.snap
        if bin_code == s.adjustment_bin:
            return "adjust"
        if bin_code == s.to_production_bin:
            return "production"
        t = self.bin_types.get(b.bin_type)
        if t is None:
            # locations without bin types: only the named staging bins are special
            if bin_code == s.receipt_bin:
                return "receive"
            if bin_code == s.shipment_bin:
                return "ship"
            picks, puts = True, True
        else:
            if t.receive and not t.pick:
                return "receive"
            if t.ship and not t.pick:
                return "ship"
            picks, puts = t.pick, t.put_away
        if not picks and not puts:
            return "qc"
        if not picks:
            return "bulk"
        if b.block in ("outbound", "all"):
            return "blocked"
        if b.dedicated:
            return "dedicated"
        return "pick"

    def content(self, bin_code: str, item_no: str) -> Optional[BinContent]:
        for c in self.by_bin.get(bin_code, []):
            if c.item_no == item_no:
                return c
        return None

    def lots_at(self, bin_code: str, item_no: str) -> list[LotStock]:
        return self.lots.get((bin_code, item_no), [])

    def item_desc(self, item_no: str) -> str:
        it = self.items.get(item_no)
        return it.description if it else ""

    def pack(self, bin_code: str, item_no: str) -> tuple[str, float]:
        """The unit an item is held in in a bin and how many base units it holds, or ("", 0)."""
        c = self.content(bin_code, item_no)
        return (c.uom, c.per) if c is not None and c.uom and c.per > 1 else ("", 0.0)
