"""Shared NAV/Business Central semantics: unit conversions, lot sizing,
calendar derivation and planned-order pruning.

BC inherits NAV's manufacturing data model, so these rules apply unchanged
whether rows arrive from the BC API or any other source.
"""
from __future__ import annotations

from datetime import datetime

from ..models import DemandLink, OpenSalesLine, PlantCalendar, ProductionOrder, WorkCenter

MS_PER_MINUTE = 60_000.0
SRC_SALES_LINE = 37
SRC_PROD_ORDER_LINE = 5406
SRC_PROD_ORDER_COMPONENT = 5407
SRC_TRANSFER_LINE = 5741


def time_to_minutes(value: float, uom_code: str, shift_hours: float = 10.0) -> float:
    """Routing time -> minutes using the line's unit-of-measure code."""
    code = (uom_code or "").strip().upper()
    if not value:
        return 0.0
    if "MIN" in code:
        return value
    if "DAY" in code:
        return value * shift_hours * 60.0
    return value * 60.0  # hours (BC default when blank)


def minutes_to_time(minutes: float, uom_code: str, shift_hours: float = 10.0) -> float:
    """Inverse of time_to_minutes: minutes -> the routing line's own UoM."""
    code = (uom_code or "").strip().upper()
    if not minutes:
        return 0.0
    if "MIN" in code:
        return minutes
    if "DAY" in code:
        return minutes / (shift_hours * 60.0)
    return minutes / 60.0  # hours (BC default when blank)


def cap_to_hours(value: float, uom_code: str) -> float:
    """Capacity (Effective) is stored in the WC's capacity UoM; 0 if unknown."""
    code = (uom_code or "").strip().upper()
    if not value or code.startswith("100"):  # "100/Hour" is a rate, not a time
        return 0.0
    if "MIN" in code:
        return value / 60.0
    if "DAY" in code:
        return value * 24.0
    if "HOUR" in code or "HR" in code:
        return value
    return 0.0


def lot_size(
    qty: float,
    acc_scrap_frac: float | None,
    line_scrap_pct: float | None,
    fixed_scrap: float | None,
    op_scrap_pct: float,
) -> float:
    """MaxLotSize: qty x (1 + accumulated routing scrap, a FRACTION) x
    (1 + order-line scrap %) + accumulated fixed scrap. Falls back to the
    single-op scrap factor when the accumulated values are unavailable."""
    if acc_scrap_frac is None and fixed_scrap is None:
        return qty * (1.0 + max(op_scrap_pct, 0.0) / 100.0)
    return (
        qty
        * (1.0 + max(float(acc_scrap_frac or 0), 0.0))
        * (1.0 + max(float(line_scrap_pct or 0), 0.0) / 100.0)
        + max(float(fixed_scrap or 0), 0.0)
    )


def clean_date(value) -> datetime | None:
    """Date column -> datetime, dropping the 1753-01-01 'zero date' sentinel."""
    if isinstance(value, datetime) and value.year > 1900:
        return value
    return None


def prune_unpegged_planned(orders: dict[str, ProductionOrder]) -> None:
    """Keep Planned (status 1) orders only if pegged to sales/transfer demand or
    feeding (transitively) an order that stays; MRP noise is dropped."""
    keep = [
        o.id for o in orders.values()
        if o.nav_status != 1 or any(l.kind != "prod_order" for l in o.demand_links)
    ]
    kept = set(keep)
    while keep:
        for pred in orders[keep.pop()].predecessor_order_ids:
            if pred in orders and pred not in kept:
                kept.add(pred)
                keep.append(pred)
    for oid in [oid for oid in orders if oid not in kept]:
        del orders[oid]
    for o in orders.values():
        o.demand_links = [
            l for l in o.demand_links if l.kind != "prod_order" or l.document_no in orders
        ]


def soft_peg_sales(
    orders: dict[str, ProductionOrder],
    open_sales: list[OpenSalesLine],
    on_hand: dict[str, float] | None = None,
    reserved_sales: dict[tuple[str, int], float] | None = None,
) -> int:
    """Fallback pegging for plants that don't use BC reservations.

    Matches open sales lines to production orders of the same item, FIFO
    (earliest ship date -> earliest-due order). Line quantities are first
    netted against free on-hand stock (ship-from-stock) and any quantity
    already hard-pegged via reservations, so soft links only cover demand
    that production genuinely has to satisfy. Links are flagged soft=True.
    Any remainder with no stock and no production behind it is recorded on
    the line as unsupplied_qty. Returns the number of links added.
    """
    free_stock = dict(on_hand or {})
    reserved = reserved_sales or {}

    # supply side: unpegged remaining output per order, grouped by item
    far_future = datetime.max
    open_supply: dict[str, list[list]] = {}
    for o in sorted(orders.values(), key=lambda o: o.due_date or far_future):
        pegged = sum(d.quantity for d in o.demand_links if d.kind != "prod_order")
        avail = o.quantity - pegged
        if avail > 1e-9 and o.item_no:
            open_supply.setdefault(o.item_no, []).append([o, avail])

    added = 0
    for line in sorted(
        open_sales, key=lambda l: (l.ship_date or far_future, l.document_no, l.line_no)
    ):
        line.unsupplied_qty = 0.0
        qty = line.outstanding_qty - reserved.get((line.document_no, line.line_no), 0.0)
        if qty <= 1e-9:
            continue
        stock = free_stock.get(line.item_no, 0.0)
        if stock > 0:  # earliest demand ships from stock first
            take = min(stock, qty)
            free_stock[line.item_no] = stock - take
            qty -= take
        if qty <= 1e-9:
            continue
        unit_amount = line.amount / line.outstanding_qty if line.outstanding_qty else 0.0
        for slot in open_supply.get(line.item_no, ()):
            if qty <= 1e-9:
                break
            order, avail = slot[0], slot[1]
            if avail <= 1e-9:
                continue
            alloc = min(avail, qty)
            order.demand_links.append(
                DemandLink(
                    kind="sales",
                    document_no=line.document_no,
                    line_no=line.line_no,
                    customer=line.customer,
                    quantity=alloc,
                    ship_date=line.ship_date,
                    amount=round(unit_amount * alloc, 2),
                    tier=line.tier,
                    soft=True,
                )
            )
            slot[1] -= alloc
            qty -= alloc
            added += 1
        line.unsupplied_qty = round(max(qty, 0.0), 4)
    return added


def apply_wc_dimensions(work_centers: list[WorkCenter], rows) -> None:
    """Attach (work center no, dimension code, value code) rows to the work centers."""
    by_id = {w.id: w for w in work_centers}
    for wc_no, code, value in rows:
        wc = by_id.get((wc_no or "").strip())
        code, value = (code or "").strip(), (value or "").strip()
        if wc is not None and code and value:
            wc.dimensions[code] = value


def derive_plant_calendar(work_centers: list[WorkCenter]) -> PlantCalendar:
    """Plant timeline from the median synced WC calendar (falls back to defaults)."""
    hours = sorted(w.daily_hours for w in work_centers if w.daily_hours and w.days_week)
    days = sorted(w.days_week for w in work_centers if w.daily_hours and w.days_week)
    if not hours:
        return PlantCalendar()
    shift_hours = min(max(round(hours[len(hours) // 2], 1), 4.0), 17.0)  # fits after 06:00 start
    days_week = min(max(days[len(days) // 2], 1), 7)
    return PlantCalendar(shift_hours=shift_hours, work_days=list(range(days_week)))
