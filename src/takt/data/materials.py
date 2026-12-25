"""Material availability: compute per-order release dates from component
supply (on-hand inventory, open purchase receipts, item lead times).

Greedy allocation in order due-date priority:
  1. components fed by another production order are skipped here
     (order-to-order precedence constraints already cover them)
  2. on-hand inventory is consumed first
  3. shortfall is allocated to open purchase lines by Expected Receipt Date
  4. anything still short falls back to the item's Lead Time Calculation

The resulting release date = max over the order's components of when its
allocation is complete. Orders with material on hand get release = start
(highest effective priority); orders waiting on POs are pushed out.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from ..models import MaterialGate, ProductionOrder

_DEFAULT_LEAD_DAYS = 14


@dataclass
class ComponentDemand:
    order_id: str
    item_no: str
    qty: float
    supplied_by_prod_order: bool = False


@dataclass
class SupplySchedule:
    """Per-item supply: on-hand now plus dated incoming receipts."""

    on_hand: float = 0.0
    receipts: list[tuple[datetime, float]] = field(default_factory=list)  # sorted by date
    lead_days: int = _DEFAULT_LEAD_DAYS


def parse_lead_time_days(formula: str | None) -> int:
    """NAV DateFormula like '39D' / '2W' / '1M' (SQL stores unit as control char)."""
    if not formula:
        return _DEFAULT_LEAD_DAYS
    m = re.search(r"(\d+)\s*([DWMdwm\x01-\x07]?)", formula)
    if not m:
        return _DEFAULT_LEAD_DAYS
    n = int(m.group(1))
    unit = m.group(2).upper() if m.group(2) else "D"
    # NAV SQL encoding follows the unit alphabet C,D,WD,W,M,Q,Y = chr(1)..chr(7)
    # (verified against receipt history: chr(4) items average ~7 days/unit)
    if unit in ("W", "\x04"):
        return n * 7
    if unit in ("M", "\x05"):
        return n * 30
    if unit == "\x06":  # quarters
        return n * 91
    if unit == "\x07":  # years
        return n * 365
    return n  # D (chr 2), WD (chr 3), C (chr 1) ≈ days


def compute_release_dates(
    orders: list[ProductionOrder],
    demands: list[ComponentDemand],
    supply: dict[str, SupplySchedule],
    horizon_start: datetime,
) -> None:
    """Set order.release_date in place. Orders are prioritized by due date."""
    demands_by_order: dict[str, list[ComponentDemand]] = {}
    for d in demands:
        demands_by_order.setdefault(d.order_id, []).append(d)

    remaining_on_hand = {item: s.on_hand for item, s in supply.items()}
    remaining_receipts = {
        item: [[dt, qty] for dt, qty in sorted(s.receipts)] for item, s in supply.items()
    }

    for order in sorted(orders, key=lambda o: (o.due_date, o.id)):
        ready = horizon_start
        for d in demands_by_order.get(order.id, []):
            if d.supplied_by_prod_order or d.qty <= 0:
                continue
            need = d.qty
            sched = supply.get(d.item_no)

            on_hand = remaining_on_hand.get(d.item_no, 0.0)
            take = min(on_hand, need)
            remaining_on_hand[d.item_no] = on_hand - take
            need -= take
            if need <= 1e-9:
                continue  # covered from stock, available immediately

            comp_ready = horizon_start
            comp_reason = None
            po_short = need
            for receipt in remaining_receipts.get(d.item_no, []):
                if need <= 1e-9:
                    break
                rec_date, rec_qty = receipt
                if rec_qty <= 0:
                    continue
                take = min(rec_qty, need)
                receipt[1] = rec_qty - take
                need -= take
                if rec_date > comp_ready:
                    comp_ready = rec_date
                    comp_reason = "po_receipt"

            if need > 1e-9:
                lead = sched.lead_days if sched else _DEFAULT_LEAD_DAYS
                est = horizon_start + timedelta(days=lead)
                if est > comp_ready:
                    comp_ready = est
                    comp_reason = "lead_time"
                po_short = need

            if comp_ready > horizon_start and comp_reason:
                order.material_gates.append(
                    MaterialGate(
                        item_no=d.item_no,
                        reason=comp_reason,
                        ready=comp_ready,
                        qty_short=round(po_short, 2),
                    )
                )
            if comp_ready > ready:
                ready = comp_ready

        if ready > horizon_start:
            if order.release_date is None or ready > order.release_date:
                order.release_date = ready
