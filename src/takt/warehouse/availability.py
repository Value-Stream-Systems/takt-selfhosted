"""Availability: what can be picked right now, which orders it covers, and —
for every order it does not cover — why, and what would fix it.

Business Central answers "Nothing to handle" when a pick cannot be created.
Takt walks the same rules (bin type, blocked and dedicated bins, quantity
already on picks) across the whole order book and names the cause.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Optional

from .models import Index, OutboundLine, Snapshot

_EPS = 1e-6

# where stock that is not pickable sits, in the order a supervisor can fix it
_FIXABLE_ROLES = ("count", "receive", "bulk", "qc", "blocked", "dedicated")


@dataclass
class Take:
    bin: str
    qty: float


@dataclass
class Reason:
    code: str  # count | receive | bulk | qc | blocked | dedicated | allocated | inbound | no_stock | ship_complete
    qty: float
    text: str
    fix: str = ""  # what to do about it
    action: str = ""  # machine-readable fix: putaway | replenish | release_qc | unblock | expedite | buy
    ref: str = ""  # bin / document the fix refers to
    fixable_now: bool = False


@dataclass
class LineStatus:
    line: OutboundLine
    alloc: float = 0.0
    short: float = 0.0
    takes: list[Take] = field(default_factory=list)
    reasons: list[Reason] = field(default_factory=list)

    @property
    def ready(self) -> bool:
        return self.short <= _EPS


@dataclass
class OrderStatus:
    document_no: str
    source_type: str
    customer: str
    ship_date: date
    due: Optional[datetime]
    carrier: str
    priority: int
    ship_complete: bool
    lines: list[LineStatus] = field(default_factory=list)
    held: bool = False  # ship-complete order that cannot ship in full
    held_for: list[str] = field(default_factory=list)  # the items it could not get

    @property
    def status(self) -> str:
        """ready | partial | blocked | released (nothing left to plan)."""
        need = [ls for ls in self.lines if ls.line.to_plan > _EPS]
        if not need:
            return "released"
        if all(ls.ready for ls in need):
            return "ready"
        if self.held or all(ls.alloc <= _EPS for ls in need):
            return "blocked"
        return "partial"

    @property
    def amount(self) -> float:
        return sum(ls.line.amount for ls in self.lines)


@dataclass
class ItemStock:
    item_no: str
    by_role: dict[str, float] = field(default_factory=dict)
    on_picks: float = 0.0

    @property
    def pickable(self) -> float:
        return max(self.by_role.get("pick", 0.0) - self.on_picks, 0.0)

    @property
    def total(self) -> float:
        return sum(self.by_role.values())


@dataclass
class Allocation:
    orders: list[OrderStatus]
    stock: dict[str, ItemStock]

    def order(self, document_no: str) -> Optional[OrderStatus]:
        for o in self.orders:
            if o.document_no == document_no:
                return o
        return None

    def line_status(self) -> dict[str, LineStatus]:
        return {ls.line.key: ls for o in self.orders for ls in o.lines}


def content_role(idx: Index, c) -> str:
    """Bin role, except that a pick face under a count hold is not pickable."""
    role = idx.role(c.bin)
    return "count" if c.hold and role == "pick" else role


def stock_position(snap: Snapshot, idx: Optional[Index] = None) -> dict[str, ItemStock]:
    idx = idx or Index(snap)
    out: dict[str, ItemStock] = {}
    for c in snap.contents:
        if c.qty <= _EPS:
            continue
        st = out.setdefault(c.item_no, ItemStock(item_no=c.item_no))
        role = content_role(idx, c)
        st.by_role[role] = st.by_role.get(role, 0.0) + c.qty
        if role == "pick":
            st.on_picks += min(c.pick_qty, c.qty)
    return out


def _sort_key(line: OutboundLine) -> tuple:
    # production feeds a running line: it goes ahead of same-day shipments
    when = line.due or datetime.combine(line.ship_date, datetime.max.time())
    return (line.ship_date, line.priority, when, line.document_no, line.line_no)


def allocate(snap: Snapshot, idx: Optional[Index] = None) -> Allocation:
    """Give pickable stock to demand in ship-date / priority order, bin by bin.

    Ship-complete orders that cannot ship in full hand their stock back, so it
    is not parked on an order that is going nowhere.
    """
    idx = idx or Index(snap)
    stock = stock_position(snap, idx)
    held: dict[str, list[str]] = {}  # order -> items it was short of
    result = _allocate_once(snap, idx, stock, held)
    for o in result:
        need = [ls for ls in o.lines if ls.line.to_plan > _EPS]
        if o.ship_complete and need and not all(ls.ready for ls in need):
            held[o.document_no] = sorted({ls.line.item_no for ls in need if not ls.ready})
    if held:
        result = _allocate_once(snap, idx, stock, held)
    return Allocation(orders=result, stock=stock)


def _allocate_once(
    snap: Snapshot, idx: Index, stock: dict[str, ItemStock], held: dict[str, list[str]],
) -> list[OrderStatus]:
    # free quantity per pickable bin content, best-ranked bin first (as BC picks)
    pool: dict[str, list[list]] = {}
    for c in snap.contents:
        free = c.qty - c.pick_qty
        if free > _EPS and content_role(idx, c) == "pick":
            pool.setdefault(c.item_no, []).append([c.bin, free])
    for rows in pool.values():
        rows.sort(key=lambda r: (-(idx.bins[r[0]].ranking), r[0]))

    orders: dict[str, OrderStatus] = {}
    consumers: dict[str, dict[str, float]] = {}  # item -> document -> pickable qty it took
    for line in sorted(snap.outbound, key=_sort_key):
        o = orders.get(line.document_no)
        if o is None:
            o = orders[line.document_no] = OrderStatus(
                document_no=line.document_no, source_type=line.source_type, customer=line.customer,
                ship_date=line.ship_date, due=line.due, carrier=line.carrier, priority=line.priority,
                ship_complete=line.ship_complete, held=line.document_no in held,
                held_for=held.get(line.document_no, []),
            )
        ls = LineStatus(line=line)
        o.lines.append(ls)
        need = line.to_plan
        if need <= _EPS:
            continue
        if not o.held:
            for row in pool.get(line.item_no, []):
                if need <= _EPS:
                    break
                take = min(row[1], need)
                if take > _EPS:
                    row[1] -= take
                    need -= take
                    ls.takes.append(Take(bin=row[0], qty=take))
            ls.alloc = line.to_plan - need
            if ls.alloc > _EPS:
                took = consumers.setdefault(line.item_no, {})
                took[line.document_no] = took.get(line.document_no, 0.0) + ls.alloc
        ls.short = need

    out = list(orders.values())
    for o in out:
        for ls in o.lines:
            if ls.short > _EPS:
                ls.reasons = _explain(snap, idx, stock, ls, o, consumers)
    return out


def _explain(
    snap: Snapshot, idx: Index, stock: dict[str, ItemStock], ls: LineStatus, o: OrderStatus,
    consumers: dict[str, dict[str, float]],
) -> list[Reason]:
    line = ls.line
    st = stock.get(line.item_no) or ItemStock(item_no=line.item_no)
    left = ls.short
    reasons: list[Reason] = []

    def add(code: str, qty: float, text: str, **kw) -> None:
        nonlocal left
        q = min(qty, left)
        if q > _EPS:
            reasons.append(Reason(code=code, qty=q, text=text, **kw))
            left -= q

    if o.held and line.item_no not in o.held_for:
        # this line could be picked; the order waits for the lines that could not
        add("ship_complete", left, f"Order ships complete and is waiting on {', '.join(o.held_for)}",
            fix="Fix the short lines, or change Shipping Advice to Partial in Business Central")
        return reasons

    rows = idx.by_item.get(line.item_no, [])
    for role in _FIXABLE_ROLES:
        here = [c for c in rows if c.qty > _EPS and content_role(idx, c) == role]
        qty = sum(c.qty for c in here)
        if qty <= _EPS:
            continue
        bins = ", ".join(sorted({c.bin for c in here})[:3])
        if role == "count":
            add("count", qty, f"{qty:g} in {bins} is on hold after a short pick",
                fix="Count the bin — a count task is in the queue", action="count", ref=bins,
                fixable_now=True)
        elif role == "receive":
            doc = next((a.no for a in snap.activities
                        if a.activity_type == "put-away" and a.item_no == line.item_no), "")
            add("receive", qty, f"{qty:g} received but not put away (bin {bins})",
                fix=f"Register put-away {doc}" if doc else "Create and register the put-away",
                action="putaway", ref=doc or bins, fixable_now=True)
        elif role == "bulk":
            add("bulk", qty, f"{qty:g} in reserve storage ({bins}), pick face is empty",
                fix="Replenish the pick face", action="replenish", ref=bins, fixable_now=True)
        elif role == "qc":
            add("qc", qty, f"{qty:g} on quality hold (bin {bins})",
                fix="Release from QC with a movement to a pick bin", action="release_qc", ref=bins)
        elif role == "blocked":
            add("blocked", qty, f"{qty:g} in a bin blocked for outbound movement ({bins})",
                fix="Clear Block Movement on the bin, or move the stock", action="unblock", ref=bins,
                fixable_now=True)
        else:
            add("dedicated", qty, f"{qty:g} in a dedicated bin ({bins})",
                fix="Dedicated bins are reserved for their work center", ref=bins)

    if left > _EPS:
        others = [(d, q) for d, q in consumers.get(line.item_no, {}).items() if d != line.document_no]
        if others:
            names = ", ".join(d for d, _ in others[:3]) + ("…" if len(others) > 3 else "")
            add("allocated", sum(q for _, q in others),
                f"Pickable stock went to orders shipping earlier ({names})",
                fix="Re-prioritise, or wait for supply")
        if left > _EPS and st.on_picks > _EPS:
            add("allocated", st.on_picks, f"{st.on_picks:g} of the pick face is already on open picks",
                fix="Wait for the open pick, or replenish")

    if left > _EPS:
        arrivals = sorted((i for i in snap.inbound if i.item_no == line.item_no and i.supply),
                          key=lambda i: i.expected)
        lead = "No stock" if st.total <= _EPS else f"{left:g} short"
        if arrivals:
            first = arrivals[0]
            on_time = first.expected <= line.ship_date
            when = "today" if first.expected == snap.as_of.date() else first.expected.strftime("%a %d %b")
            add("inbound", left,
                f"{lead} — {first.qty:g} arriving {when} on {first.document_no}"
                + ("" if on_time else f", after the {line.ship_date:%d %b} ship date"),
                fix="Cross-dock on arrival" if on_time else (
                    "Expedite the transfer or move the ship date" if first.source_type == "transfer"
                    else "Expedite the purchase order or move the ship date"),
                action="expedite", ref=first.document_no)
        else:
            add("no_stock", left, f"{lead} and nothing on order",
                fix="Buy or make the item", action="buy")
    return reasons



def order_rows(alloc: Allocation, idx: Index) -> list[dict]:
    """API shape: one row per order with its lines and reasons."""
    rows: list[dict] = []
    for o in alloc.orders:
        need = [ls for ls in o.lines if ls.line.to_plan > _EPS]
        reasons = [r for ls in o.lines for r in ls.reasons]
        top = max(reasons, key=lambda r: r.qty) if reasons else None
        rows.append({
            "document_no": o.document_no,
            "source_type": o.source_type,
            "customer": o.customer,
            "ship_date": o.ship_date.isoformat(),
            "due": o.due.isoformat() if o.due else None,
            "carrier": o.carrier,
            "priority": o.priority,
            "ship_complete": o.ship_complete,
            "status": o.status,
            "lines": len(o.lines),
            "lines_ready": sum(1 for ls in need if ls.ready),
            "lines_to_plan": len(need),
            "units": sum(ls.line.to_plan for ls in need),
            "amount": round(o.amount, 2),
            "top_reason": top.text if top else "",
            "fixable_now": bool(reasons) and all(r.fixable_now for r in reasons),
            "detail": [
                {
                    "line_no": ls.line.line_no,
                    "item_no": ls.line.item_no,
                    "description": idx.item_desc(ls.line.item_no),
                    "qty": ls.line.to_plan,
                    "alloc": ls.alloc,
                    "short": ls.short,
                    "on_pick": ls.line.qty_on_pick,
                    "picked": ls.line.qty_picked,
                    "takes": [{"bin": t.bin, "qty": t.qty} for t in ls.takes],
                    "reasons": [
                        {"code": r.code, "qty": r.qty, "text": r.text, "fix": r.fix,
                         "action": r.action, "ref": r.ref, "fixable_now": r.fixable_now}
                        for r in ls.reasons
                    ],
                }
                for ls in o.lines
            ],
        })
    order = {"blocked": 0, "partial": 1, "ready": 2, "released": 3}
    rows.sort(key=lambda r: (order[r["status"]], r["ship_date"], r["priority"], r["document_no"]))
    return rows
