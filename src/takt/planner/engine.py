"""Time-phased netting engine honoring standard BC reordering policies.

The planner reads what Business Central's planning worksheet reads — the item's
own reordering policy, quantities and periods — and goes further:

* every proposal carries pegging (which demand it serves, up to the sales
  orders at the top) and a human-readable trace, so nothing is a black box;
* existing purchase and production orders are balanced first: move one that
  arrives late, push out or reduce one that is not needed, cancel one nothing
  asks for — before proposing anything new;
* components of production orders that already exist are demand like any other;
* reorder-point items count what is already on order;
* stock that is on hold or expires before it is needed is not counted;
* lead times can come from what vendors actually delivered;
* planning can run per location, with transfers;
* problems are ranked by the sales orders and revenue they hold up;
* proposals can be capacity-checked by the CP-SAT scheduler before approval.

Pure data-in / data-out: no BC client in this module (see bc_source.py).
"""
from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Optional

from pydantic import BaseModel, Field

EPS = 1e-9


# ---------------------------------------------------------------------------
# inputs
# ---------------------------------------------------------------------------
@dataclass
class PlanItem:
    """Standard BC item (or stockkeeping unit) planning parameters, parsed."""

    no: str
    description: str = ""
    on_hand: float = 0.0
    unit_cost: float = 0.0
    replenishment: str = "purchase"  # "purchase" | "prod" | "transfer"
    policy: str = ""  # "" | lot-for-lot | order | fixed reorder qty | maximum qty
    manufacturing_policy: str = "make-to-stock"
    reorder_point: float = 0.0
    reorder_qty: float = 0.0
    maximum_inventory: float = 0.0
    safety_stock: float = 0.0
    safety_lead_days: int = 0
    lead_days: int = 0
    min_qty: float = 0.0
    max_qty: float = 0.0
    multiple: float = 0.0
    vendor_no: str = ""
    routing_no: str = ""
    bom_no: str = ""
    # the item's own planning periods; None = not set, the run's default applies
    lot_accum_days: Optional[int] = None
    reschedule_days: Optional[int] = None
    dampener_days: Optional[int] = None
    dampener_qty: float = 0.0
    overflow_level: float = 0.0
    # what receipts say the lead time really is
    actual_lead_days: Optional[int] = None
    lead_samples: int = 0
    lead_assumed: bool = False  # the card has no lead time: lead_days is a guess
    # planning by location
    location: str = ""
    transfer_from: str = ""


@dataclass
class Demand:
    item_no: str
    due: date
    quantity: float
    kind: str  # "sales" | "forecast" | "component" | "transfer"
    document_no: str = ""
    detail: str = ""
    location: str = ""
    amount: float = 0.0  # revenue on the sales line
    customer: str = ""
    # what creates this demand: "" (a customer), a proposal id, or "order:<production order no>"
    parent: str = ""


@dataclass
class Supply:
    item_no: str
    due: date
    quantity: float
    kind: str  # "purchase" | "prod_order" | "transfer"
    document_no: str = ""
    location: str = ""
    line_no: int = 0
    system_id: str = ""
    status: str = ""
    vendor_no: str = ""
    flexible: bool = True  # the planner may suggest moving it
    firm: bool = False  # already released to the floor: never reduce or cancel
    original_due: Optional[date] = None  # as the document says, before clamping to today


@dataclass
class StockLot:
    """A part of the stock on hand that is not simply available: it has an
    expiration date, or it is on hold."""

    item_no: str
    quantity: float
    location: str = ""
    lot_no: str = ""
    expires: Optional[date] = None
    hold: str = ""  # why it cannot be used ("lot blocked", "in a blocked bin")


@dataclass
class BomLine:
    bom_no: str
    component_no: str
    quantity_per: float
    scrap_pct: float = 0.0


@dataclass
class PlanningInputs:
    today: date
    items: dict[str, PlanItem] = field(default_factory=dict)
    demands: list[Demand] = field(default_factory=list)
    supplies: list[Supply] = field(default_factory=list)
    bom_lines: list[BomLine] = field(default_factory=list)
    horizon_days: int = 90
    bucket_days: int = 7  # lot accumulation period for items that do not set their own
    stock_lots: list[StockLot] = field(default_factory=list)
    # planning by location: stock per (item, location) and stockkeeping units
    by_location: bool = False
    stock: dict[tuple[str, str], float] = field(default_factory=dict)
    skus: dict[tuple[str, str], PlanItem] = field(default_factory=dict)
    # run defaults for items that do not set their own
    reschedule_days: Optional[int] = None  # None = the whole horizon
    dampener_days: int = 5  # do not bother pushing an order out by less than this
    lead_time_basis: str = "observed"  # "observed" | "card"
    # scheduled start and finish of production proposals, from the capacity pass
    prod_dates: dict[str, tuple[date, date]] = field(default_factory=dict)
    # when the live schedule finishes each production order that exists
    order_completion: dict[str, date] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)  # what the source could not provide


# ---------------------------------------------------------------------------
# output
# ---------------------------------------------------------------------------
class DemandPeg(BaseModel):
    kind: str
    document_no: str = ""
    due: Optional[date] = None
    quantity: float = 0.0
    detail: str = ""
    amount: float = 0.0
    customer: str = ""
    order_no: str = ""  # an existing production order this demand feeds
    parent: str = Field(default="", exclude=True)


class Impact(BaseModel):
    """What a line holds up, traced to the top of the bill of material."""

    orders: int = 0
    revenue: float = 0.0
    customers: list[str] = Field(default_factory=list)
    production_orders: list[str] = Field(default_factory=list)
    first_due: Optional[date] = None
    sales: dict[str, float] = Field(default_factory=dict)  # sales order -> its revenue


class Proposal(BaseModel):
    id: str = ""
    type: str  # "prod" | "purchase" | "transfer"
    item_no: str
    description: str = ""
    quantity: float
    due_date: date
    order_date: date  # start production / place PO / ship the transfer by
    vendor_no: str = ""
    unit_cost: float = 0.0
    value: float = 0.0
    level: int = 0  # BOM low-level code (0 = sold item)
    location: str = ""
    from_location: str = ""
    lead_days: int = 0
    late_days: int = 0  # days after the due date this supply can arrive at the earliest
    expected: Optional[date] = None  # when it can arrive, if not by the due date
    pegs: list[DemandPeg] = Field(default_factory=list)
    trace: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    alternatives: list[str] = Field(default_factory=list)
    impact: Impact = Field(default_factory=Impact)
    # capacity feasibility (filled by the scheduler pass)
    feasible: Optional[bool] = None
    projected_completion: Optional[date] = None


class Action(BaseModel):
    """A change to a purchase, production or transfer order that already exists."""

    id: str = ""
    action: str  # "reschedule" | "change_qty" | "reschedule_change" | "cancel"
    kind: str  # "purchase" | "prod_order" | "transfer"
    document_no: str = ""
    line_no: int = 0
    system_id: str = ""
    status: str = ""
    item_no: str = ""
    description: str = ""
    location: str = ""
    vendor_no: str = ""
    quantity: float = 0.0
    new_quantity: Optional[float] = None
    due_date: Optional[date] = None
    new_due_date: Optional[date] = None
    days: int = 0  # negative = earlier
    value: float = 0.0  # money the change frees (cancel, reduce) or moves
    pegs: list[DemandPeg] = Field(default_factory=list)
    trace: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    impact: Impact = Field(default_factory=Impact)
    feasible: Optional[bool] = None
    projected_completion: Optional[date] = None


class PlanException(BaseModel):
    """Something a person has to decide, ranked by what it holds up."""

    id: str = ""
    kind: str  # late | capacity | behind | expedite | overdue | stockout | setup | expiry | unusable
    severity: str = "medium"  # high | medium | low
    item_no: str = ""
    description: str = ""
    location: str = ""
    title: str = ""
    detail: str = ""
    suggestion: str = ""
    ref_type: str = ""  # "proposal" | "action" | ""
    ref_id: str = ""
    document_no: str = ""
    days: int = 0
    value: float = 0.0
    impact: Impact = Field(default_factory=Impact)


class PlanResult(BaseModel):
    proposals: list[Proposal] = Field(default_factory=list)
    actions: list[Action] = Field(default_factory=list)
    exceptions: list[PlanException] = Field(default_factory=list)
    stats: dict = Field(default_factory=dict)
    # found while netting stock; kept apart so the ranked list can be rebuilt
    findings: list[PlanException] = Field(default_factory=list, exclude=True)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _norm(text: str) -> str:
    """A reordering policy as the engine compares it: 'Fixed Reorder Qty.' and 'Lot-for-Lot'
    as Business Central captions them, or as OData encodes them, read the same."""
    text = re.sub(r"_x([0-9A-Fa-f]{4})_", lambda m: chr(int(m.group(1), 16)), text or "")
    return text.replace("-", " ").replace(".", "").strip().lower()


def _shape_qty(item: PlanItem, qty: float, trace: list[str]) -> float:
    """Apply minimum / multiple lot shaping (maximum handled by splitting)."""
    shaped = qty
    if item.min_qty and shaped < item.min_qty:
        shaped = item.min_qty
        trace.append(f"raised to minimum order qty {item.min_qty:g}")
    if item.multiple and item.multiple > 0:
        cycles = math.ceil(shaped / item.multiple - 1e-9)
        shaped2 = cycles * item.multiple
        if abs(shaped2 - shaped) > 1e-9:
            trace.append(
                f"rounded to order multiple {item.multiple:g} ({cycles} lots) = {shaped2:g}"
            )
        shaped = shaped2
    return shaped


def _keeps_a_level(item: PlanItem) -> bool:
    return bool(_norm(item.policy) in ("fixed reorder qty", "maximum qty") or item.reorder_point
                or item.safety_stock or item.maximum_inventory)


def _demand_only(item: PlanItem) -> PlanItem:
    """The item card without its stock levels. Business Central plans a location that has
    no stockkeeping unit this way: it covers what is asked of it and keeps nothing."""
    policy = "Lot-for-Lot" if _norm(item.policy) in ("fixed reorder qty", "maximum qty") else item.policy
    return replace(item, policy=policy, reorder_point=0.0, reorder_qty=0.0, maximum_inventory=0.0,
                   safety_stock=0.0, overflow_level=0.0)


def _low_level_codes(items: dict[str, PlanItem], bom_lines: list[BomLine]) -> dict[str, int]:
    """How deep an item sits in the bills of material (0 = no other item is made from it)."""
    comps: dict[str, list[str]] = {}
    for bl in bom_lines:
        comps.setdefault(bl.bom_no, []).append(bl.component_no)
    edges = {
        it.no: [c for c in comps.get(it.bom_no, []) if c in items]
        for it in items.values() if it.bom_no
    }
    return _depths(list(items), edges)


def _depths(nodes: list, edges: dict) -> dict:
    """Longest distance from the top for every node; nodes caught in a loop go last."""
    indeg = {n: 0 for n in nodes}
    for src, outs in edges.items():
        for t in outs:
            if t in indeg and src in indeg:
                indeg[t] += 1
    depth = {n: 0 for n in nodes}
    ready = [n for n in nodes if indeg[n] == 0]
    done = 0
    while ready:
        n = ready.pop()
        done += 1
        for t in edges.get(n, []):
            if t not in indeg:
                continue
            depth[t] = max(depth[t], depth[n] + 1)
            indeg[t] -= 1
            if indeg[t] == 0:
                ready.append(t)
    if done < len(nodes):  # a bill of material that contains itself
        last = max(depth.values(), default=0) + 1
        for n in nodes:
            if indeg[n] > 0:
                depth[n] = max(depth[n], last)
    return depth


def _pid(*parts) -> str:
    """The same proposal gets the same id on every run, so a plan can be compared with the
    one before it and a capacity pass can hand its dates to the next netting pass."""
    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:10]


def lead_time(item: PlanItem, basis: str = "observed") -> tuple[int, str]:
    """Days from ordering to having it, and where the number came from."""
    card = item.lead_days
    days, note = card, ""
    seen = (basis == "observed" and item.replenishment == "purchase"
            and item.actual_lead_days is not None and item.lead_samples >= 3)
    if seen and (item.lead_assumed or item.actual_lead_days > card):
        days = item.actual_lead_days
        note = (f"lead time {days}d from the last {item.lead_samples} receipts "
                + ("(the item card has none)" if item.lead_assumed
                   else f"(the item card says {card}d)"))
    elif item.lead_assumed:
        note = f"no lead time on the item card — {card} days assumed"
    return days + item.safety_lead_days, note


def set_capacity_dates(p: Proposal, start: date, finish: date, waits: str = "") -> None:
    """What the schedule says about a production proposal: when it starts with everything
    already on the floor, when it finishes, and whether that is in time."""
    p.warnings = [w for w in p.warnings
                  if "start/order immediately" not in w and not w.startswith("capacity:")]
    if start != p.order_date:
        p.trace.append(f"capacity: starts {start.isoformat()} "
                       f"(lead time alone says {p.order_date.isoformat()})")
        p.order_date = start
    p.projected_completion = finish
    p.feasible = finish <= p.due_date
    if p.feasible:
        p.late_days, p.expected = 0, None
    else:
        p.late_days = (finish - p.due_date).days
        p.expected = finish
        p.warnings.append(
            f"capacity: completes {finish.isoformat()}, {p.late_days}d past due"
            + (f" — {waits}" if waits else "")
            + " — approve with a later due date or expedite")


def impact_of(pegs: list[DemandPeg]) -> Impact:
    sales: dict[str, DemandPeg] = {}
    orders: list[str] = []
    for g in pegs:
        if g.kind == "sales" and g.document_no:
            seen = sales.get(g.document_no)
            if seen is None or g.amount > seen.amount:
                sales[g.document_no] = g
        if g.order_no and g.order_no not in orders:
            orders.append(g.order_no)
    customers: list[str] = []
    for g in sorted(sales.values(), key=lambda g: -g.amount):
        name = g.customer or g.detail.split(" · ")[0]
        if name and not name.startswith("via ") and name not in customers:
            customers.append(name)
    dues = [g.due for g in sales.values() if g.due]
    return Impact(
        orders=len(sales),
        revenue=round(sum(g.amount for g in sales.values()), 2),
        customers=customers[:5],
        production_orders=orders,
        first_due=min(dues) if dues else None,
        sales={doc: g.amount for doc, g in sales.items()},
    )


@dataclass
class _Inbound:
    due: date
    qty: float
    supply: Optional[Supply] = None
    proposal: Optional[Proposal] = None


@dataclass
class _Layer:
    """A quantity in the projected stock and where it came from, used first-in first-out."""

    qty: float
    kind: str  # "stock" | "lot" | "supply" | "new" | "pending"
    arrived: date
    expires: Optional[date] = None
    lot_no: str = ""
    supply: Optional[Supply] = None
    proposal: Optional[Proposal] = None
    pulled_from: Optional[date] = None
    first_use: Optional[date] = None
    pegs: list[DemandPeg] = field(default_factory=list)


# ---------------------------------------------------------------------------
# engine
# ---------------------------------------------------------------------------
def run_planning(inp: PlanningInputs) -> list[Proposal]:
    """The new supply a plan proposes. `plan` returns the whole picture."""
    return plan(inp).proposals


def plan(inp: PlanningInputs) -> PlanResult:
    today = inp.today
    horizon_end = today + timedelta(days=inp.horizon_days)
    by_loc = inp.by_location

    def loc(code: str) -> str:
        return (code or "").strip().upper() if by_loc else ""

    llc = _low_level_codes(inp.items, inp.bom_lines)
    bom_by_no: dict[str, list[BomLine]] = {}
    for bl in inp.bom_lines:
        bom_by_no.setdefault(bl.bom_no, []).append(bl)

    Key = tuple[str, str]
    units: dict[Key, PlanItem] = {}

    # An item card names no location, so its reorder point and safety stock can only mean
    # one place: where most of the item is kept, sold, used and received. Copied to every
    # location, a few left behind at a branch would be topped up to the full reorder point.
    home: dict[str, str] = {}
    away: dict[Key, str] = {}  # planned without the item card's stock levels -> where they apply
    if by_loc:
        weight: dict[str, dict[str, float]] = {}
        for (no, code), qty in inp.stock.items():
            at = weight.setdefault(no, {})
            at[loc(code)] = at.get(loc(code), 0.0) + max(qty, 0.0)
        for row in [*inp.demands, *inp.supplies]:
            at = weight.setdefault(row.item_no, {})
            at[loc(row.location)] = at.get(loc(row.location), 0.0) + max(row.quantity, 0.0)
        for (no, code), sku in inp.skus.items():
            weight.setdefault(no, {}).setdefault(loc(code), 0.0)
            if sku.transfer_from:
                weight[no].setdefault(loc(sku.transfer_from), 0.0)
        for no, at in weight.items():
            home[no] = min(at, key=lambda c: (-at[c], (no, c) in inp.skus, c))

    def unit(no: str, code: str) -> Optional[PlanItem]:
        key = (no, code)
        u = units.get(key)
        if u is None:
            base = inp.items.get(no)
            if base is None:
                return None
            if by_loc:
                sku = inp.skus.get(key)
                if sku is None and code != home.get(no, code):
                    if _keeps_a_level(base):
                        away[key] = home[no]
                    base = _demand_only(base)
                u = replace(sku or base, no=no, location=code, on_hand=inp.stock.get(key, 0.0))
            else:
                u = base
            units[key] = u
        return u

    demands_by_unit: dict[Key, list[Demand]] = {}
    for d in inp.demands:
        if d.quantity > EPS and unit(d.item_no, loc(d.location)) is not None:
            demands_by_unit.setdefault((d.item_no, loc(d.location)), []).append(d)
    supplies_by_unit: dict[Key, list[Supply]] = {}
    order_units: dict[str, set[Key]] = {}
    for s in inp.supplies:
        if s.quantity > EPS and unit(s.item_no, loc(s.location)) is not None:
            key = (s.item_no, loc(s.location))
            supplies_by_unit.setdefault(key, []).append(s)
            if s.kind == "prod_order":
                order_units.setdefault(s.document_no, set()).add(key)
    lots_by_unit: dict[Key, list[StockLot]] = {}
    for sl in inp.stock_lots:
        if sl.quantity > EPS:
            lots_by_unit.setdefault((sl.item_no, loc(sl.location)), []).append(sl)
    if by_loc:
        for key in list(inp.skus) + list(inp.stock):
            unit(key[0], loc(key[1]))
    else:
        for no in inp.items:
            unit(no, "")

    # ---- the order to plan in: whatever creates demand goes before what receives it ----
    def targets(key: Key) -> list[Key]:
        u = units[key]
        out: list[Key] = []
        if u.replenishment == "prod" and u.bom_no:
            out += [(bl.component_no, key[1]) for bl in bom_by_no.get(u.bom_no, [])
                    if bl.component_no in inp.items]
        if u.replenishment == "transfer" and u.transfer_from and by_loc:
            out.append((key[0], loc(u.transfer_from)))
        return out

    edges: dict[Key, list[Key]] = {}
    todo = list(units)
    while todo:
        key = todo.pop()
        outs = []
        for t in targets(key):
            if t not in units:
                if unit(*t) is None:
                    continue
                todo.append(t)
            outs.append(t)
        edges[key] = outs
    for key, dmds in demands_by_unit.items():
        for d in dmds:
            if d.parent.startswith("order:"):
                for src in order_units.get(d.parent[6:], ()):
                    if src != key:
                        edges.setdefault(src, []).append(key)
    depth = _depths(list(units), edges)

    proposals: list[Proposal] = []
    actions: list[Action] = []
    findings: list[PlanException] = []
    roots_of: dict[str, list[DemandPeg]] = {}  # proposal id or "order:<no>" -> what it serves
    label_of: dict[str, tuple[str, str]] = {}  # the same key -> (item, production order no)
    seq: dict[tuple, int] = {}
    free_stock: dict[Key, float] = {}
    lead_overrides = 0
    # what the plan says to do with a production order moves its components with it:
    # order no -> (days moved, share of the quantity kept)
    order_change: dict[str, tuple[int, float]] = {}

    def resolve(pegs: list[DemandPeg]) -> list[DemandPeg]:
        """Component pegs inherit what their parent serves, so a deep component's why?
        traces all the way up to the sales orders it holds up."""
        resolved: list[DemandPeg] = []
        seen: set[tuple[str, str]] = set()
        for g in pegs:
            roots = roots_of.get(g.parent) if g.parent else None
            if roots is None:
                if (g.kind, g.document_no) not in seen:
                    resolved.append(g)
                    seen.add((g.kind, g.document_no))
                continue
            item_no, order_no = label_of.get(g.parent, ("", ""))
            name = order_no or item_no
            key = ("component", name)
            if key not in seen:
                resolved.append(DemandPeg(
                    kind="component", document_no=name, due=g.due, quantity=g.quantity,
                    order_no=order_no,
                    detail=(f"feeds production order {order_no} ({item_no})" if order_no
                            else f"feeds proposed {item_no}")))
                seen.add(key)
            for pp in roots:
                if pp.kind == "component":
                    if pp.order_no and ("component", pp.order_no) not in seen:
                        resolved.append(pp)  # a production order further up waits on it too
                        seen.add(("component", pp.order_no))
                    continue
                rk = (pp.kind, pp.document_no)
                if rk in seen:
                    continue
                seen.add(rk)
                via = f"via {name}"
                if pp.detail and not pp.detail.startswith("via "):
                    via = f"{pp.detail} · {via}"
                elif pp.detail:
                    via = f"{via} · {pp.detail}"
                resolved.append(pp.model_copy(update={"detail": via}))
        return resolved

    def merge_pegs(into: list[DemandPeg], more: list[DemandPeg]) -> None:
        have = {(g.kind, g.document_no): g for g in into}
        for g in more:
            old = have.get((g.kind, g.document_no))
            if old is None:
                into.append(g)
                have[(g.kind, g.document_no)] = g
            elif g.kind != "component":
                old.quantity += g.quantity

    def plan_unit(key: Key) -> None:
        nonlocal lead_overrides
        item = units[key]
        no, code = key
        policy = _norm(item.policy)
        rop = policy in ("fixed reorder qty", "maximum qty")
        wanted: list[Demand] = []
        for d in demands_by_unit.get(key, []):
            moved = order_change.get(d.parent[6:]) if d.parent.startswith("order:") else None
            if moved is not None:
                shift, share = moved
                if share <= EPS:
                    continue  # its order is being called off
                d = replace(d, due=max(d.due + timedelta(days=shift), today), quantity=d.quantity * share,
                            detail=d.detail + (f" (moved {shift:+d}d with its order)" if shift else ""))
            wanted.append(d)
        dmds = sorted((d for d in wanted if d.due <= horizon_end), key=lambda d: d.due)
        sups = sorted((s for s in supplies_by_unit.get(key, []) if s.due <= horizon_end),
                      key=lambda s: s.due)
        idle = not dmds and not sups and not rop
        if idle and not by_loc:
            return

        lead, lead_note = lead_time(item, inp.lead_time_basis)
        if "receipts" in lead_note:
            lead_overrides += 1
        accum = item.lot_accum_days if item.lot_accum_days is not None else inp.bucket_days
        resched = item.reschedule_days if item.reschedule_days is not None else (
            inp.reschedule_days if inp.reschedule_days is not None else inp.horizon_days)
        damp_days = item.dampener_days if item.dampener_days is not None else inp.dampener_days
        trigger = item.safety_stock if (policy == "lot for lot" or rop) else 0.0
        level = llc.get(no, 0)
        made_here: list[Proposal] = []

        # ---- opening stock: what can really be used, first-expired first ----
        layers: list[_Layer] = []
        held = expired = dated = 0.0
        held_why: list[str] = []
        for sl in sorted(lots_by_unit.get(key, []), key=lambda x: x.expires or date.max):
            if sl.hold:
                held += sl.quantity
                held_why.append(f"{sl.quantity:g} {sl.hold}" + (f" (lot {sl.lot_no})" if sl.lot_no else ""))
            elif sl.expires and sl.expires < today:
                expired += sl.quantity
                held_why.append(f"{sl.quantity:g} expired {sl.expires.isoformat()}"
                                + (f" (lot {sl.lot_no})" if sl.lot_no else ""))
            elif sl.expires:
                dated += sl.quantity
                layers.append(_Layer(qty=sl.quantity, kind="lot", arrived=today,
                                     expires=sl.expires, lot_no=sl.lot_no))
        unusable = min(held + expired, max(item.on_hand, 0.0))
        plain = max(item.on_hand - unusable - dated, 0.0)
        if plain > EPS:
            layers.append(_Layer(qty=plain, kind="stock", arrived=today))
        if idle:  # nothing asks for it here: all of it is free for another location
            free_stock[key] = max(plain - trigger, 0.0)
            return
        stock_note = ""
        if unusable > EPS:
            stock_note = (f"{unusable:g} of {item.on_hand:g} on hand cannot be used: "
                          + "; ".join(held_why[:3]))

        pool: list[_Inbound] = [_Inbound(due=s.due, qty=s.quantity, supply=s) for s in sups]
        wasted: list[tuple[str, float, date]] = []

        def avail(at: date) -> float:
            return sum(x.qty for x in layers if x.expires is None or x.expires >= at)

        def retire(at: date) -> None:
            for x in layers:
                if x.expires and x.expires < at and x.qty > EPS:
                    wasted.append((x.lot_no, x.qty, x.expires))
                    x.qty = 0.0

        def receive(at: date) -> None:
            while pool and pool[0].due <= at:
                i = pool.pop(0)
                layers.append(_Layer(qty=i.qty, kind="new" if i.proposal else "supply",
                                     arrived=i.due, supply=i.supply, proposal=i.proposal))

        def peg(d: Demand, qty: float) -> DemandPeg:
            return DemandPeg(kind=d.kind, document_no=d.document_no, due=d.due, quantity=qty,
                             detail=d.detail, amount=d.amount, customer=d.customer, parent=d.parent,
                             order_no=d.parent[6:] if d.parent.startswith("order:") else "")

        def use(x: _Layer, d: Demand, qty: float) -> None:
            if x.first_use is None:
                x.first_use = d.due
            if x.kind == "supply":
                x.pegs.append(peg(d, qty))
            elif x.kind == "new" and x.proposal is not None:
                merge_pegs(x.proposal.pegs, resolve([peg(d, qty)]))

        def consume(d: Demand) -> float:
            need = d.quantity
            for x in layers:
                if need <= EPS:
                    break
                if x.qty <= EPS or x.kind == "pending" or (x.expires and x.expires < d.due):
                    continue
                take = min(x.qty, need)
                x.qty -= take
                need -= take
                use(x, d, take)
            return need

        def new_proposal(qty: float, due: date, pegs: list[DemandPeg], trace: list[str],
                         order_on: Optional[date] = None) -> Proposal:
            warnings: list[str] = []
            trace = list(trace)
            if item.max_qty and qty > item.max_qty + EPS:
                trace.append(f"capped at maximum order qty {item.max_qty:g} (remainder re-planned)")
            ptype = item.replenishment if item.replenishment in ("prod", "transfer") else "purchase"
            late_days, expected = 0, None
            if order_on is not None:  # reorder point: ordered when it is reached, arrives a lead time later
                order_date = max(order_on, today)
                due = order_date + timedelta(days=lead)
            else:
                order_date = due - timedelta(days=lead)
                if order_date < today:
                    expected = today + timedelta(days=lead)
                    late_days = (expected - due).days
                    warnings.append(
                        f"needs {lead} days lead but is due {due.isoformat()} — start/order immediately"
                    )
                    order_date = today
            if lead_note:
                trace.append(lead_note)
            if stock_note and not made_here:
                trace.append(stock_note)
            if key in away and not made_here:
                trace.append(f"no stockkeeping unit at {code or 'the blank location'}: the item card's "
                             f"stock levels apply at {away[key] or 'the blank location'}, here only "
                             "what is asked for is covered")
            if ptype == "prod" and not item.routing_no:
                warnings.append("no routing on item — cannot capacity-check")
            if ptype == "purchase" and not item.vendor_no:
                warnings.append("no default vendor on item card")
            if ptype == "transfer" and not item.transfer_from:
                warnings.append("no transfer-from location on the stockkeeping unit")
            n = seq.get((no, code, due), 0)
            seq[(no, code, due)] = n + 1
            p = Proposal(
                id=_pid(no, code, due.isoformat(), n),
                type=ptype,
                item_no=no,
                description=item.description,
                quantity=qty,
                due_date=due,
                order_date=order_date,
                vendor_no=item.vendor_no if ptype == "purchase" else "",
                unit_cost=item.unit_cost,
                value=round(qty * item.unit_cost, 2),
                level=level,
                location=code,
                from_location=loc(item.transfer_from) if ptype == "transfer" else "",
                lead_days=lead,
                late_days=late_days,
                expected=expected,
                pegs=resolve(pegs),
                trace=trace,
                warnings=warnings,
            )
            dates = inp.prod_dates.get(p.id) if ptype == "prod" else None
            if dates is not None:
                set_capacity_dates(p, dates[0], dates[1])
            proposals.append(p)
            made_here.append(p)
            roots_of[p.id] = p.pegs
            label_of[p.id] = (no, "")
            # what this proposal needs in turn
            if ptype == "prod":
                for bl in bom_by_no.get(item.bom_no, []):
                    if unit(bl.component_no, code) is None:
                        continue
                    need = qty * bl.quantity_per * (1.0 + (bl.scrap_pct or 0.0) / 100.0)
                    demands_by_unit.setdefault((bl.component_no, code), []).append(Demand(
                        item_no=bl.component_no, due=p.order_date, quantity=need, kind="component",
                        document_no=p.id, detail=f"for {no}", location=code, parent=p.id))
            elif ptype == "transfer" and item.transfer_from and by_loc:
                src = loc(item.transfer_from)
                if unit(no, src) is not None:
                    demands_by_unit.setdefault((no, src), []).append(Demand(
                        item_no=no, due=p.order_date, quantity=qty, kind="transfer",
                        document_no=p.id, detail=f"to {code or 'the main location'}",
                        location=src, parent=p.id))
            return p

        def split_and_make(qty: float, due: date, pegs: list[DemandPeg], trace: list[str],
                           order_on: Optional[date] = None) -> list[Proposal]:
            out: list[Proposal] = []
            while item.max_qty and qty - item.max_qty > EPS:
                out.append(new_proposal(item.max_qty, due, list(pegs),
                                        trace + [f"split: maximum order qty {item.max_qty:g}"], order_on))
                qty -= item.max_qty
            out.append(new_proposal(qty, due, list(pegs), trace, order_on))
            return out

        # ---- reorder point: stock plus everything on order against the reorder point ----
        position = avail(today) + sum(i.qty for i in pool)

        def rop_check(at: date, cause: Optional[Demand]) -> None:
            nonlocal position
            if not rop:
                return
            point = item.reorder_point
            for _ in range(20):
                if not (position < point - EPS or (point > 0 and position <= point + EPS)):
                    return
                trace: list[str] = []
                on_order = sum(i.qty for i in pool)
                where = (f"stock plus on order {position:g}" if on_order > EPS
                         else f"projected stock {position:g}")
                if policy == "fixed reorder qty" and item.reorder_qty > 0:
                    lots = int(math.floor((point - position) / item.reorder_qty + 1e-9)) + 1
                    qty = lots * item.reorder_qty
                    trace.append(f"Fixed Reorder Qty: {where} is at or below reorder point "
                                 f"{point:g} → {lots} × {item.reorder_qty:g}")
                elif policy == "maximum qty" and item.maximum_inventory > point:
                    qty = item.maximum_inventory - position
                    trace.append(f"Maximum Qty: {where} is at or below reorder point {point:g} "
                                 f"→ refill to {item.maximum_inventory:g}")
                else:
                    qty = max(point - position, item.min_qty)
                    trace.append(f"{where} is below reorder point {point:g} and the item has no "
                                 "reorder quantity — ordering the shortfall")
                if qty <= EPS:
                    return
                qty = _shape_qty(item, qty, trace)
                detail = f"{where} at or below reorder point {point:g}"
                if cause is not None and cause.document_no:
                    detail += f" after {cause.document_no}"
                made = split_and_make(
                    qty, at, [DemandPeg(kind="reorder point", due=at, quantity=qty, detail=detail)],
                    trace, order_on=at)
                for p in made:
                    pool.append(_Inbound(due=p.due_date, qty=p.quantity, proposal=p))
                pool.sort(key=lambda i: i.due)
                position += qty

        rop_check(today, None)

        # ---- the walk: every demand in date order against the projected stock ----
        pend: Optional[dict] = None

        def flush() -> None:
            nonlocal pend, position
            if pend is None:
                return
            short, lay, due, pegs = pend["short"], pend["layer"], pend["due"], pend["pegs"]
            pend = None
            if short <= EPS:
                layers.remove(lay)
                return
            trace: list[str] = []
            if policy == "fixed reorder qty" and item.reorder_qty > 0:
                lots = math.ceil(short / item.reorder_qty - 1e-9)
                qty = lots * item.reorder_qty
                trace.append(f"Fixed Reorder Qty: {short:g} short on {due.isoformat()} before any "
                             f"reorder can arrive → {lots} × {item.reorder_qty:g}")
            elif policy == "maximum qty" and item.maximum_inventory > 0:
                qty = max(item.maximum_inventory - position, short)
                trace.append(f"Maximum Qty: {short:g} short on {due.isoformat()} → refill to "
                             f"{item.maximum_inventory:g}")
            elif policy == "order":
                qty = short
                first = pegs[0] if pegs else None
                trace.append(f"Order policy (make/buy to order): demand "
                             f"{(first.document_no or first.kind) if first else ''} "
                             f"{short:g} due {due.isoformat()}")
            else:
                qty = short
                label = "Lot-for-Lot" if policy == "lot for lot" else "demand-driven (no policy)"
                ss = (f" (keeps safety stock {item.safety_stock:g})"
                      if item.safety_stock and policy == "lot for lot" else "")
                trace.append(f"{label}: accumulated shortfall {short:g}{ss}")
            qty = _shape_qty(item, qty, trace)
            made = split_and_make(qty, due, pegs, trace)
            lay.qty += qty - short  # lot-shaping surplus raises the projection
            lay.kind = "new"
            lay.proposal = made[-1]
            if rop:
                position += qty

        for d in dmds:
            receive(d.due)
            if pend is not None and d.due > pend["end"]:
                flush()
            retire(d.due)
            uncovered = consume(d)
            if rop:
                position -= d.quantity
            short = uncovered + max(trigger - avail(d.due), 0.0)
            # a later order that can be moved up comes before anything new
            while short > EPS:
                i = next((i for i in pool if i.supply is not None and i.supply.flexible
                          and (i.due - d.due).days <= resched), None)
                if i is None:
                    break
                pool.remove(i)
                lay = _Layer(qty=i.qty, kind="supply", arrived=d.due, supply=i.supply,
                             pulled_from=i.due, first_use=d.due)
                layers.append(lay)
                take = min(lay.qty, uncovered)
                lay.qty -= take
                uncovered -= take
                lay.pegs.append(peg(d, take if take > EPS else min(d.quantity, short)))
                short = uncovered + max(trigger - avail(d.due), 0.0)
            # a reorder already proposed is the supply; the stock-out until it lands is the problem
            while short > EPS and rop:
                i = next((i for i in pool if i.proposal is not None), None)
                if i is None:
                    break
                pool.remove(i)
                p = i.proposal
                soonest = max(today, d.due - timedelta(days=lead))
                if soonest < p.order_date:
                    p.trace.append(f"ordered {(p.order_date - soonest).days}d ahead of the reorder "
                                   f"point: {d.document_no or d.kind} needs it {d.due.isoformat()}")
                    p.order_date = soonest
                    p.due_date = soonest + timedelta(days=lead)
                if p.due_date > d.due:
                    gap = (p.due_date - d.due).days
                    p.late_days = max(p.late_days, gap)
                    p.expected = p.due_date
                    p.warnings.append(f"stock runs out {d.due.isoformat()}, {gap}d before this "
                                      "can arrive")
                lay = _Layer(qty=i.qty, kind="new", arrived=d.due, proposal=p, first_use=d.due)
                layers.append(lay)
                take = min(lay.qty, uncovered)
                lay.qty -= take
                uncovered -= take
                merge_pegs(p.pegs, resolve([peg(d, take if take > EPS else min(d.quantity, short))]))
                short = uncovered + max(trigger - avail(d.due), 0.0)
            if short > EPS:
                if pend is None:
                    lay = _Layer(qty=0.0, kind="pending", arrived=d.due)
                    layers.append(lay)
                    pend = {"short": 0.0, "layer": lay, "pegs": [], "due": d.due,
                            "end": d.due + timedelta(days=max(accum - 1, 0))}
                pend["short"] += short
                pend["layer"].qty += short - uncovered  # the part that restores the trigger
                pend["pegs"].append(peg(d, min(d.quantity, short)))
                if policy == "order" or rop:
                    flush()
            rop_check(d.due, d)
        flush()
        receive(horizon_end)
        retire(horizon_end)

        # ---- what the orders that already exist should do ----
        supply_layers = [x for x in layers if x.kind == "supply" and x.supply is not None]
        for x in supply_layers:
            if x.supply.kind == "prod_order":
                ref = f"order:{x.supply.document_no}"
                merge_pegs(roots_of.setdefault(ref, []), resolve(x.pegs))
                label_of[ref] = (no, x.supply.document_no)
        change: dict[int, dict] = {}
        if policy in ("lot for lot", "order") or rop:
            if rop:
                over = item.overflow_level or (
                    item.maximum_inventory if policy == "maximum qty"
                    else (item.reorder_point + item.reorder_qty if item.reorder_qty else 0.0))
                excess = (avail(horizon_end) - over) if over > 0 else 0.0
            else:
                excess = avail(horizon_end) - trigger
            for x in reversed(layers):
                if excess <= EPS:
                    break
                if x.expires is not None:
                    continue
                unused = min(x.qty, excess)
                excess -= unused
                s = x.supply
                if x.kind != "supply" or s is None or not s.flexible or s.firm or unused <= EPS:
                    continue
                if (s.due - today).days <= damp_days:
                    continue  # about to land: too late to call it off
                if unused >= s.quantity - EPS:
                    change[id(x)] = {"cancel": True, "unused": unused}
                else:
                    keep = _shape_qty(item, s.quantity - unused, [])
                    if s.quantity - keep > max(item.dampener_qty, EPS):
                        change[id(x)] = {"cancel": False, "keep": keep, "unused": s.quantity - keep}
        for x in supply_layers:
            s = x.supply
            was = s.original_due or s.due
            what = {"purchase": "purchase order", "prod_order": "production order",
                    "transfer": "transfer order"}.get(s.kind, s.kind)
            pegs = resolve(x.pegs)
            ch = change.get(id(x))
            new_due: Optional[date] = None
            trace: list[str] = []
            warnings: list[str] = []
            if ch and ch["cancel"]:
                trace.append(f"nothing in the next {inp.horizon_days} days needs this {what}: "
                             "stock and earlier orders cover all demand")
                kind = "cancel"
            else:
                if x.pulled_from is not None:
                    new_due = x.arrived
                    first = x.pegs[0] if x.pegs else None
                    trace.append(
                        f"due {was.isoformat()} but "
                        f"{(first.document_no or first.kind) if first else 'demand'} needs it "
                        f"{new_due.isoformat()} — moving this {what} beats raising a new one")
                    if s.kind == "purchase" and (new_due - today).days < lead:
                        warnings.append(f"inside the {lead}d lead time — the vendor has to agree")
                    done = inp.order_completion.get(s.document_no) if s.kind == "prod_order" else None
                    if done is not None and done > new_due:
                        warnings.append(f"the schedule finishes it {done.isoformat()}, "
                                        f"{(done - new_due).days}d after it is needed")
                elif (s.flexible and policy in ("lot for lot", "order") and was >= today
                      and x.first_use is not None
                      and damp_days < (x.first_use - s.due).days <= resched
                      # an order the plant finishes after it is needed is late, not early
                      and not (s.kind == "prod_order"
                               and inp.order_completion.get(s.document_no, x.first_use) > x.first_use)):
                    new_due = x.first_use
                    trace.append(f"not needed until {new_due.isoformat()}: nothing uses it before then")
                if ch:
                    trace.append(f"{ch['unused']:g} of {s.quantity:g} is not needed in the next "
                                 f"{inp.horizon_days} days")
                kind = ("reschedule_change" if ch and new_due else "change_qty" if ch
                        else "reschedule" if new_due else "")
            if kind:
                a = Action(
                    id=_pid("act", s.kind, s.document_no, s.line_no, no, code),
                    action=kind, kind=s.kind, document_no=s.document_no, line_no=s.line_no,
                    system_id=s.system_id, status=s.status, item_no=no,
                    description=item.description, location=code, vendor_no=s.vendor_no,
                    quantity=s.quantity,
                    new_quantity=(0.0 if kind == "cancel" else ch["keep"] if ch else None),
                    due_date=was, new_due_date=new_due,
                    days=(new_due - was).days if new_due else 0,
                    value=round((ch["unused"] if ch else s.quantity) * item.unit_cost, 2),
                    pegs=pegs, trace=trace, warnings=warnings,
                )
                if s.kind == "prod_order":
                    done = inp.order_completion.get(s.document_no)
                    a.projected_completion = done
                    if done is not None and new_due is not None:
                        a.feasible = done <= new_due
                    order_change[s.document_no] = (
                        a.days, 0.0 if kind == "cancel" else (ch["keep"] / s.quantity if ch else 1.0))
                actions.append(a)
            done = inp.order_completion.get(s.document_no) if s.kind == "prod_order" else None
            if (done is not None and x.pulled_from is None and x.first_use is not None
                    and done > x.first_use and not (ch and ch["cancel"])):
                findings.append(PlanException(
                    id=_pid("behind", s.document_no, no, code),
                    kind="behind", item_no=no, description=item.description, location=code,
                    document_no=s.document_no, days=(done - x.first_use).days,
                    title=(f"Production order {s.document_no} finishes "
                           f"{(done - x.first_use).days}d after it is needed"),
                    detail=(f"{s.quantity:g} of {no} is needed {x.first_use.isoformat()}; the schedule "
                            f"finishes it {done.isoformat()}"),
                    suggestion="Move it up in the schedule, add capacity (what-if), or move the promise date",
                    impact=impact_of(pegs)))
            if s.original_due and s.original_due < today and s.kind in ("purchase", "transfer"):
                findings.append(PlanException(
                    id=_pid("overdue", s.document_no, s.line_no, no),
                    kind="overdue", item_no=no, description=item.description, location=code,
                    document_no=s.document_no, days=(today - s.original_due).days,
                    value=round(s.quantity * item.unit_cost, 2),
                    title=f"{what.capitalize()} {s.document_no} is {(today - s.original_due).days}d overdue",
                    detail=(f"{s.quantity:g} of {no} was expected {s.original_due.isoformat()} "
                            "and has not been received"),
                    suggestion=("Chase " + (f"vendor {s.vendor_no}" if s.vendor_no else "the supplier")
                                + " for a firm date and put it on the order"),
                    impact=impact_of(pegs)))

        # ---- stock that will not serve anyone ----
        for lot_no, qty, when in wasted:
            findings.append(PlanException(
                id=_pid("expiry", no, code, lot_no, when.isoformat()),
                kind="expiry", severity="low", item_no=no, description=item.description,
                location=code, value=round(qty * item.unit_cost, 2), days=(when - today).days,
                title=f"{qty:g} of {no} expires {when.isoformat()} with nothing to use it",
                detail=(f"Lot {lot_no or '(no lot number)'} expires in {(when - today).days} days and "
                        "no demand before then takes it"),
                suggestion="Sell it, move it to where it is needed, or plan to write it off"))
        if unusable > EPS and made_here:
            findings.append(PlanException(
                id=_pid("unusable", no, code),
                kind="unusable", severity="low", item_no=no, description=item.description,
                location=code, value=round(unusable * item.unit_cost, 2),
                title=f"{unusable:g} of {no} is on hand but cannot be used",
                detail="; ".join(held_why[:4]),
                suggestion="Release it if it is good — the plan orders more because of it",
                impact=impact_of([g for p in made_here for g in p.pegs])))
        free_stock[key] = max(
            sum(x.qty for x in layers if x.kind in ("stock", "lot") and x.expires is None)
            - max(trigger, item.reorder_point if rop else 0.0), 0.0)

    for key in sorted(units, key=lambda k: (depth.get(k, 0), k)):
        plan_unit(key)

    # stock sitting at another location that nothing there needs
    if by_loc:
        for p in proposals:
            if p.type == "transfer":
                continue
            for (no, code), free in sorted(free_stock.items()):
                if no == p.item_no and code != p.location and free > EPS:
                    p.alternatives.append(
                        f"{free:g} at {code or 'the main location'} is not needed there in the "
                        f"horizon — a transfer would cover {min(free, p.quantity):g}")

    notes = list(inp.notes)
    if away:
        spread = len({no for no, _ in away})
        notes.append(
            f"{spread} item{'s' if spread != 1 else ''} with a reorder point or safety stock on the item "
            "card sit at more than one location without stockkeeping units: the levels are kept where "
            "most of the item is, and other locations cover only what is asked of them")

    proposals.sort(key=lambda p: (p.order_date, p.level, p.item_no))
    actions.sort(key=lambda a: (a.new_due_date or a.due_date or today, a.item_no))
    result = PlanResult(
        proposals=proposals, actions=actions, findings=findings,
        stats={
            "units_planned": len(units),
            "demand_lines": sum(len(v) for v in demands_by_unit.values()),
            "supply_lines": sum(len(v) for v in supplies_by_unit.values()),
            "by_location": by_loc,
            "lead_times_from_receipts": lead_overrides,
            "notes": notes,
        },
    )
    rank_exceptions(result)
    return result


# ---------------------------------------------------------------------------
# what needs a person, most costly first
# ---------------------------------------------------------------------------
_ACTION_WORD = {"purchase": "purchase order", "prod_order": "production order",
                "transfer": "transfer order"}


def rank_exceptions(result: PlanResult) -> PlanResult:
    """(Re)build the ranked list from the proposals, the actions and the stock findings.
    Called again after the capacity pass has dated the production proposals."""
    out: list[PlanException] = []
    for p in result.proposals:
        p.impact = impact_of(p.pegs)
        verb = {"prod": "Make", "purchase": "Buy", "transfer": "Transfer"}[p.type]
        base = dict(item_no=p.item_no, description=p.description, location=p.location,
                    ref_type="proposal", ref_id=p.id, value=p.value, impact=p.impact)
        if p.feasible is False:
            out.append(PlanException(
                id=_pid("x-cap", p.id), kind="capacity", days=p.late_days,
                title=f"{verb} {p.quantity:g} {p.item_no}: the plant finishes it {p.late_days}d late",
                detail=(f"Due {p.due_date.isoformat()}, the schedule completes it "
                        f"{p.projected_completion.isoformat() if p.projected_completion else 'later'} "
                        "with everything already on the floor"),
                suggestion="Add capacity (what-if), move the promise date, or approve and expedite",
                **base))
        elif p.late_days > 0:
            stock_out = any("stock runs out" in w for w in p.warnings)
            out.append(PlanException(
                id=_pid("x-late", p.id), kind="stockout" if stock_out else "late", days=p.late_days,
                title=(f"{verb} {p.quantity:g} {p.item_no}: arrives {p.late_days}d after it is needed"),
                detail=(f"Needed {(p.expected - timedelta(days=p.late_days)).isoformat() if p.expected else p.due_date.isoformat()}; "
                        f"with {p.lead_days}d lead time the earliest is "
                        f"{p.expected.isoformat() if p.expected else '?'} even if ordered today"),
                suggestion=("Order today and ask for a rush" if p.type == "purchase"
                            else "Start today or move the promise date"),
                **base))
        setup = [w for w in p.warnings if w.startswith("no ")]
        if setup:
            out.append(PlanException(
                id=_pid("x-setup", p.id), kind="setup", severity="medium",
                title=f"{p.item_no}: {setup[0]}",
                detail=f"{verb} {p.quantity:g} due {p.due_date.isoformat()} cannot be turned into "
                       "an order as it stands",
                suggestion="Complete the item card, then re-plan", **base))
    for a in result.actions:
        a.impact = impact_of(a.pegs)
        word = _ACTION_WORD.get(a.kind, a.kind)
        if a.new_due_date and a.days < 0:
            hard = bool(a.warnings) or a.feasible is False
            out.append(PlanException(
                id=_pid("x-exp", a.id), kind="expedite", severity="high" if hard else "medium",
                item_no=a.item_no, description=a.description, location=a.location,
                ref_type="action", ref_id=a.id, document_no=a.document_no, days=-a.days,
                value=a.value, impact=a.impact,
                title=f"{word.capitalize()} {a.document_no} is needed {-a.days}d sooner",
                detail=(f"{a.quantity:g} of {a.item_no} is due "
                        f"{a.due_date.isoformat() if a.due_date else '?'} and is needed "
                        f"{a.new_due_date.isoformat()}"
                        + (f" — {a.warnings[0]}" if a.warnings else "")),
                suggestion=("Ask " + (f"vendor {a.vendor_no}" if a.vendor_no else "the supplier")
                            + " to pull it in" if a.kind == "purchase"
                            else "Move it up in the schedule")))
    out += [f.model_copy() for f in result.findings]

    for x in out:
        im = x.impact
        held = im.revenue > 0 or im.orders > 0 or bool(im.production_orders)
        if x.kind in ("expiry", "unusable") or (x.kind == "overdue" and not held):
            x.severity = "low"  # worth knowing; nobody is waiting on it
        elif held:
            x.severity = "high"
        elif x.severity != "high":
            x.severity = "medium"
    rank = {"high": 0, "medium": 1, "low": 2}
    out.sort(key=lambda x: (rank.get(x.severity, 1), -x.impact.revenue, -x.impact.orders,
                            -len(x.impact.production_orders), -x.days, -x.value, x.item_no))
    result.exceptions = out
    return result
