"""Release planning: turn pickable demand into waves that make the truck.

Orders are grouped by ship date and carrier (or, where the carrier says little,
by customer), cut into waves the floor can handle, and timed backwards from the
carrier cut-off. Production component
picks form their own waves, timed to the operation start. The result tells
the supervisor what to release now and what is already at risk.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Optional

from .availability import LineStatus
from .context import Ctx, at
from .picking import build_batches

_AT_RISK_MINUTES = 30


@dataclass
class Wave:
    id: str
    kind: str  # "ship" | "production"
    ship_date: date
    carrier: str
    label: str
    deadline: datetime  # picks must be finished by this time
    cutoff: datetime
    lines: list[LineStatus] = field(default_factory=list)
    overdue: bool = False
    picking: dict = field(default_factory=dict)
    pickers: int = 1
    start: Optional[datetime] = None
    finish: Optional[datetime] = None
    seq: int = 0  # the n in "wave n"
    rank: tuple = ()  # where its group stands among groups with the same deadline

    @property
    def documents(self) -> list[str]:
        return sorted({ls.line.document_no for ls in self.lines})

    @property
    def minutes(self) -> float:
        return float(self.picking.get("minutes", 0.0))

    @property
    def amount(self) -> float:
        return sum(ls.line.amount for ls in self.lines)


    @property
    def duration(self) -> timedelta:
        return timedelta(minutes=self.minutes / max(self.pickers, 1))

    @property
    def slack_minutes(self) -> float:
        if self.finish is None:
            return 0.0
        return (self.deadline - self.finish).total_seconds() / 60.0

    def status(self, today: date) -> str:
        if self.slack_minutes < 0:
            return "late"
        if self.slack_minutes < _AT_RISK_MINUTES:
            return "at_risk"
        return "ok" if self.ship_date <= today else "future"

    def to_dict(self, ctx: Ctx, detail: bool = False) -> dict:
        orders = ctx.alloc
        docs = self.documents
        partial = sum(1 for d in docs if (o := orders.order(d)) and o.status == "partial")
        out = {
            "id": self.id,
            "kind": self.kind,
            "state": "planned",
            "ship_date": self.ship_date.isoformat(),
            "carrier": self.carrier,
            "label": self.label,
            "cutoff": self.cutoff.isoformat(),
            "deadline": self.deadline.isoformat(),
            "overdue": self.overdue,
            "orders": docs,
            "order_count": len(docs),
            "partial_orders": partial,
            "lines": self.picking.get("lines", 0),
            "amount": round(self.amount, 2),
            "units": self.picking.get("units", 0),
            "batches": len(self.picking.get("batches", [])),
            "distance_m": self.picking.get("distance_m", 0),
            "saved_pct": self.picking.get("saved_pct", 0),
            "minutes": round(self.minutes, 1),
            "pickers": self.pickers,
            "start_by": (self.deadline - self.duration).isoformat(),
            "start": self.start.isoformat() if self.start else None,
            "finish": self.finish.isoformat() if self.finish else None,
            "slack_minutes": round(self.slack_minutes),
            "status": self.status(ctx.today),
        }
        if detail:
            out["picking"] = self.picking
        return out


def pickers_available(ctx: Ctx) -> int:
    operators = sum(1 for w in ctx.snap.workers if w.role != "supervisor") or 1
    return max(1, round(operators * ctx.settings.picking_share))


def _customer(ls: LineStatus) -> tuple[str, str]:
    """A customer as a wave group: a short code for the wave id, and the name to show."""
    name = ls.line.customer or ls.line.customer_no or "Other"
    return re.sub(r"[^A-Z0-9]", "", (ls.line.customer_no or name).upper())[:12] or "OTHER", name


def _unit(ls: LineStatus) -> str:
    """What is released as one piece: the warehouse shipment, or the order when it has none."""
    return ls.line.shipment_no or ls.line.document_no


def plan_waves(ctx: Ctx, released: Optional[dict[str, int]] = None) -> list[Wave]:
    """`released` counts waves already released per group, so new ids do not collide."""
    released = released or {}
    s = ctx.settings
    today = ctx.today
    by_customer = s.wave_group == "customer"
    names: dict[str, str] = {}  # customer code -> name

    def group(o, ls: LineStatus) -> str:
        if not by_customer:
            return o.carrier or "OTHER"
        code, name = _customer(ls)
        names.setdefault(code, name)
        return code

    # Business Central creates one pick for a whole warehouse shipment, so orders combined on a
    # shipment are released together: all of them go with the earliest ship date among them
    unit_key: dict[str, tuple] = {}
    for o in ctx.alloc.orders:
        if o.held or o.source_type == "production":
            continue
        for ls in o.lines:
            if ls.alloc > 0:
                key = (max(o.ship_date, today), group(o, ls))
                unit = _unit(ls)
                unit_key[unit] = min(unit_key.get(unit, key), key)
    groups: dict[tuple, list[LineStatus]] = {}
    for o in ctx.alloc.orders:
        if o.held:
            continue
        for ls in o.lines:
            if ls.alloc <= 0:
                continue
            if o.source_type == "production":
                key = ("production", o.ship_date, o.document_no)
            else:
                key = ("ship", *unit_key[_unit(ls)])
            groups.setdefault(key, []).append(ls)

    waves: list[Wave] = []
    for (kind, ship, name), lines in sorted(groups.items(), key=lambda kv: (kv[0][1], kv[0][0], kv[0][2])):
        if kind == "production":
            due = min((ls.line.due for ls in lines if ls.line.due), default=at(ship, s.shift_start))
            deadline = due - timedelta(minutes=s.staging_lead_minutes)
            wid = f"P{ship:%m%d}-{name}"
            waves.append(Wave(id=wid, kind=kind, ship_date=ship, carrier="PRODUCTION",
                              label=f"{name} · {lines[0].line.customer}".strip(" ·"),
                              deadline=deadline, cutoff=due, lines=lines))
            continue
        if by_customer:
            # a customer's orders go together whatever they ship with: the earliest cut-off rules
            carrier = min((s.carrier(ls.line.carrier) for ls in lines), key=lambda c: (c.cutoff, -c.pack_minutes))
            code, title = name, names.get(name, name)
        else:
            carrier = s.carrier(name)
            code, title = carrier.code, carrier.name or carrier.code
        cutoff = at(ship, carrier.cutoff)
        deadline = cutoff - timedelta(minutes=carrier.pack_minutes)
        # keep orders and warehouse shipments whole; most urgent customers go in the first wave
        by_doc: dict[str, list[LineStatus]] = {}
        for ls in sorted(lines, key=lambda x: (x.line.priority, x.line.document_no, x.line.line_no)):
            by_doc.setdefault(_unit(ls), []).append(ls)
        chunk: list[LineStatus] = []
        n = released.get(f"{ship:%m%d}-{code}", 0)
        # waves by customer share their cut-offs: the most urgent customer goes first, then the
        # one with the most to ship, and a customer's waves stay together
        rank = (min(ls.line.priority for ls in lines), -sum(ls.line.amount for ls in lines), code) if by_customer else ()

        def close() -> None:
            nonlocal chunk, n
            if not chunk:
                return
            n += 1
            waves.append(Wave(
                id=f"W{ship:%m%d}-{code}-{n}", kind=kind, ship_date=ship, carrier=code,
                label=f"{title} · wave {n}", deadline=deadline, cutoff=cutoff,
                lines=chunk, overdue=any(ls.line.ship_date < today for ls in chunk), seq=n, rank=rank,
            ))
            chunk = []

        for doc_lines in by_doc.values():
            if chunk and len(chunk) + len(doc_lines) > s.wave_max_lines:
                close()
            chunk += doc_lines
        close()

    pool = pickers_available(ctx)
    for w in waves:
        w.picking = build_batches(ctx, w.lines, prefix=f"{w.id}/")
        w.pickers = max(1, min(pool, len(w.picking["batches"])))

    # walk the day: every wave starts when the previous one is done
    def order(w: Wave) -> tuple:
        return (w.deadline, w.rank, w.seq, w.id) if w.rank else (w.deadline, (), 0, w.id)

    clock: dict[date, datetime] = {}
    for w in sorted(waves, key=order):
        day = w.deadline.date()
        begin = clock.get(day) or (max(ctx.now, at(day, s.shift_start)) if day <= today else at(day, s.shift_start))
        w.start = begin
        w.finish = begin + w.duration
        clock[day] = w.finish
    waves.sort(key=order)
    return waves


def summary(ctx: Ctx, waves: list[Wave]) -> dict:
    todays = [w for w in waves if w.deadline.date() <= ctx.today]
    return {
        "waves": len(waves),
        "today": len(todays),
        "late": sum(1 for w in todays if w.status(ctx.today) == "late"),
        "at_risk": sum(1 for w in todays if w.status(ctx.today) == "at_risk"),
        "lines_today": sum(w.picking.get("lines", 0) for w in todays),
        "minutes_today": round(sum(w.minutes for w in todays)),
        "pickers": pickers_available(ctx),
        "saved_pct": round(
            100 * (1 - sum(w.picking["distance_m"] for w in waves)
                   / max(sum(w.picking["discrete_distance_m"] for w in waves), 1e-9)), 1
        ) if waves else 0.0,
    }
