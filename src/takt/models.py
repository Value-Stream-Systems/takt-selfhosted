"""Domain model for the scheduling problem and its solution."""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class PlantCalendar(BaseModel):
    """Plant-wide working calendar. Phase 2 replaces this with per-center
    NAV Calendar Entry data."""

    shift_start_hour: int = 6
    shift_hours: float = 10.0
    work_days: list[int] = Field(default=[0, 1, 2, 3, 4])  # Mon..Fri


class ChangeoverRule(BaseModel):
    """Sequence-dependent changeover policy for one work center.

    Roto-molding color campaigning: staying in the same color is free,
    moving lighter->darker needs only a quick wipe, darker->lighter needs
    a full purge/clean. Colors are derived from the produced item number.
    """

    attribute: str = "color"
    same_minutes: float = 0.0  # same color (or both unknown)
    darken_minutes: float = 10.0  # lighter -> darker: quick wipe
    lighten_minutes: float = 60.0  # darker -> lighter: full purge
    unknown_minutes: float = 10.0  # one side unknown: assume a wipe
    # palette overrides merged over the built-in guess: color code -> shade
    # rank (0 = lightest ... 10 = darkest). Lets a client correct or extend
    # the inferred colors without a code change.
    shades: dict[str, int] = Field(default_factory=dict)
    # mold/tool compatibility: item-number glob -> machine-center-id globs.
    # Items matching no pattern may run on any machine (fail open).
    mold_compat: dict[str, list[str]] = Field(default_factory=dict)


class WorkCenter(BaseModel):
    id: str
    name: str = ""
    machines: int = 1  # parallel capacity (machine centers under the work center)
    infinite: bool = False  # planner-marked: no capacity limit (e.g. outside services)
    daily_hours: Optional[float] = None  # from NAV shop calendar (avg working hours/day)
    days_week: Optional[int] = None  # from NAV shop calendar (working days/week)
    machine_ids: list[str] = Field(default_factory=list)  # machine centers under this WC
    changeover: Optional[ChangeoverRule] = None  # sequence-dependent setup (per-machine)
    dimensions: dict[str, str] = Field(default_factory=dict)  # BC default dimensions: code -> value code


class Operation(BaseModel):
    id: str
    order_id: str
    sequence: int
    work_center_id: str
    description: str = ""
    setup_minutes: float = 0.0
    run_minutes: float = 0.0  # total for the order quantity (scrap-inflated when known)
    move_minutes: float = 0.0  # delay after this op before the next may start
    wait_minutes: float = 0.0
    queue_minutes: float = 0.0  # NAV WC queue time: delay before setup, consumes no capacity
    send_ahead_qty: float = 0.0  # NAV Send-Ahead Quantity: successor may overlap after first batch
    concurrent_capacities: int = 1  # machines occupied at once; elapsed run = run/cc
    scrap_pct: float = 0.0  # routing Scrap Factor % (already folded into run_minutes)
    posted_output_qty: float = 0.0  # output already posted against this op (capacity ledger)
    nav_start: Optional[datetime] = None  # NAV's own planned dates (infinite-capacity baseline)
    nav_end: Optional[datetime] = None
    floor_status: str = ""  # live shop-floor capture: "" | "running" | "paused" | "done"
    floor_remaining_minutes: Optional[float] = None  # wall-clock minutes left when running/paused
    setup_family: Optional[str] = None  # for phase-3 changeover minimization

    @property
    def total_minutes(self) -> float:
        return self.setup_minutes + self.run_minutes


class MaterialGate(BaseModel):
    """Why an order's start is gated by a component."""

    item_no: str
    reason: str  # "po_receipt" (waiting on open PO) | "lead_time" (must order, lead-time estimate)
    ready: datetime
    qty_short: float = 0.0


class DemandLink(BaseModel):
    """What demand this order's output is reserved against (pegging)."""

    kind: str  # "sales" | "prod_order" | "transfer"
    document_no: str
    line_no: int = 0  # sales/transfer line no (writeback target)
    customer: str = ""
    quantity: float = 0.0
    ship_date: Optional[datetime] = None
    amount: float = 0.0  # qty * unit price (revenue at stake)
    tier: str = ""  # customer Tier custom field: X > A > B > C > D
    soft: bool = False  # inferred by item/date FIFO matching (no BC reservation)


class ComponentInfo(BaseModel):
    """Supply snapshot for one component of an order (planner visibility)."""

    item_no: str
    description: str = ""
    required_qty: float = 0.0
    on_hand: float = 0.0  # plant-wide, not allocation-aware
    on_po: float = 0.0  # total outstanding purchase qty
    next_receipt_date: Optional[datetime] = None
    next_receipt_qty: float = 0.0
    next_receipt_po: str = ""
    supplied_by_prod_order: bool = False
    lead_days: int = 0
    consumed_qty: float = 0.0  # posted consumption (item ledger) for this order×item


class ProductionOrder(BaseModel):
    id: str
    item_no: str = ""
    description: str = ""
    nav_status: int = 3  # NAV Production Order status: 1 Planned, 2 Firm Planned, 3 Released
    quantity: float = 0.0
    quantity_total: float = 0.0  # full line qty (quantity holds the REMAINING qty); 0 = unknown
    finished_qty: float = 0.0  # output already posted against the line
    due_date: datetime
    weight: int = 1  # tardiness penalty weight (priority)
    release_date: Optional[datetime] = None  # material availability
    material_gates: list[MaterialGate] = Field(default_factory=list)
    demand_links: list[DemandLink] = Field(default_factory=list)
    components: list[ComponentInfo] = Field(default_factory=list)
    predecessor_order_ids: list[str] = Field(default_factory=list)  # multi-level deps
    operations: list[Operation] = Field(default_factory=list)


class OpenSalesLine(BaseModel):
    """Any open sales order line — including ones NOT reserved against a
    production order (ship-from-stock), so the AI can answer about every SO."""

    document_no: str
    line_no: int = 0
    customer: str = ""
    item_no: str = ""
    description: str = ""
    outstanding_qty: float = 0.0
    ship_date: Optional[datetime] = None
    amount: float = 0.0
    tier: str = ""  # customer Takt Tier: X > A > B > C > D ("" = untiered)
    unsupplied_qty: float = 0.0  # qty not covered by stock, reservations, or any prod order


class SchedulingProblem(BaseModel):
    horizon_start: datetime
    calendar: PlantCalendar = Field(default_factory=PlantCalendar)
    work_centers: list[WorkCenter] = Field(default_factory=list)
    orders: list[ProductionOrder] = Field(default_factory=list)
    open_sales: list[OpenSalesLine] = Field(default_factory=list)


class ScheduledOperation(BaseModel):
    operation_id: str
    order_id: str
    work_center_id: str
    description: str = ""
    start: datetime
    end: datetime
    setup_minutes: float = 0.0
    run_minutes: float = 0.0
    machine_id: str = ""  # specific machine/arm when the WC uses a changeover matrix


class OrderResult(BaseModel):
    order_id: str
    item_no: str = ""
    description: str = ""
    due_date: datetime
    completion: datetime
    tardiness_minutes: float = 0.0
    late: bool = False
    weight: int = 1


class ScheduleResult(BaseModel):
    status: str
    objective: float = 0.0
    solve_seconds: float = 0.0
    horizon_start: datetime
    operations: list[ScheduledOperation] = Field(default_factory=list)
    orders: list[OrderResult] = Field(default_factory=list)
    kpis: dict = Field(default_factory=dict)
