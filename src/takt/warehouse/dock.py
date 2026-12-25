"""Dock scheduling: which truck at which door, when.

Business Central has expected receipt dates and shipment dates, but no doors
and no times. Takt builds one appointment per inbound purchase order and one
per outbound carrier load, then assigns doors and start times with CP-SAT:

  * a door handles one truck at a time and only its own direction;
  * inbound trucks unload inside receiving hours, the ones carrying stock
    that orders are waiting for go first;
  * outbound loads are timed to finish at the carrier cut-off.

A planner can pin an appointment to a door and time; the solver works
around pins.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Optional

from ortools.sat.python import cp_model

from .context import Ctx

_SLOT = 5  # minutes per solver time unit
_DAY_END = 21 * 60


@dataclass
class Appointment:
    id: str
    day: date
    direction: str  # "in" | "out"
    label: str
    party: str
    documents: list[str]
    lines: int
    units: float
    duration: int  # minutes
    target: Optional[int] = None  # outbound: ideal start (minute of day)
    weight: int = 1
    why: str = ""
    door: str = ""
    start: Optional[datetime] = None
    pinned: bool = False
    issue: str = ""
    waiting_orders: list[str] = field(default_factory=list)

    @property
    def end(self) -> Optional[datetime]:
        return self.start + timedelta(minutes=self.duration) if self.start else None


def _slots(minutes: int) -> int:
    """Round a duration up to whole solver slots, so appointments land on tidy times."""
    return -(-minutes // _SLOT) * _SLOT


def _minute(hhmm: str) -> int:
    h, _, m = hhmm.partition(":")
    return int(h or 0) * 60 + int(m or 0)


def build_appointments(ctx: Ctx, days: int = 5) -> list[Appointment]:
    snap, s = ctx.snap, ctx.settings
    today = ctx.today
    last = today + timedelta(days=days - 1)
    # orders that are short and waiting on a specific purchase order
    waiting: dict[str, set[str]] = {}
    for o in ctx.alloc.orders:
        for ls in o.lines:
            for r in ls.reasons:
                if r.code == "inbound" and r.ref:
                    waiting.setdefault(r.ref, set()).add(o.document_no)

    appts: list[Appointment] = []
    inbound: dict[tuple, list] = {}
    for line in snap.inbound:
        day = max(line.expected, today)
        if day <= last:
            inbound.setdefault((day, line.document_no), []).append(line)
    for (day, doc), lines in sorted(inbound.items()):
        wait = sorted(waiting.get(doc, set()))
        appts.append(Appointment(
            id=f"IN-{doc}-{day:%m%d}", day=day, direction="in", label=doc,
            party=lines[0].vendor_name or lines[0].vendor,
            documents=[doc], lines=len(lines), units=sum(x.qty for x in lines),
            duration=_slots(min(90, 20 + 5 * len(lines))), weight=4 if wait else 1,
            why=f"{len(wait)} order{'s' if len(wait) != 1 else ''} waiting on this delivery" if wait else "",
            waiting_orders=wait,
        ))

    outbound: dict[tuple, dict] = {}
    for line in snap.outbound:
        if line.source_type == "production" or line.qty <= 0:
            continue
        day = max(line.ship_date, today)
        if day > last:
            continue
        g = outbound.setdefault((day, line.carrier or "OTHER"), {"docs": set(), "lines": 0, "units": 0.0})
        g["docs"].add(line.document_no)
        g["lines"] += 1
        g["units"] += line.qty
    for (day, code), g in sorted(outbound.items()):
        carrier = s.carrier(code)
        duration = _slots(min(90, 30 + 2 * len(g["docs"])))
        appts.append(Appointment(
            id=f"OUT-{carrier.code}-{day:%m%d}", day=day, direction="out",
            label=carrier.name or carrier.code, party=carrier.code, documents=sorted(g["docs"]),
            lines=g["lines"], units=g["units"], duration=duration,
            target=_minute(carrier.cutoff) - duration, weight=3,
            why=f"Departs {carrier.cutoff}",
        ))
    return appts


def schedule_dock(ctx: Ctx, pins: Optional[dict[str, dict]] = None, days: int = 5,
                  time_limit: float = 5.0) -> dict:
    pins = pins or {}
    s = ctx.settings
    appts = build_appointments(ctx, days)
    doors = ctx.snap.doors
    recv_start, recv_end = _minute(s.receiving_start), _minute(s.receiving_end)
    now_min = ctx.now.hour * 60 + ctx.now.minute

    for day in sorted({a.day for a in appts}):
        todays = [a for a in appts if a.day == day]
        _solve_day(ctx, day, todays, doors, pins, recv_start, recv_end,
                   now_min if day == ctx.today else 0, time_limit)

    rows = []
    for a in sorted(appts, key=lambda a: (a.day, a.start or datetime.max, a.id)):
        rows.append({
            "id": a.id, "day": a.day.isoformat(), "direction": a.direction, "label": a.label,
            "party": a.party, "documents": a.documents, "lines": a.lines, "units": a.units,
            "duration": a.duration, "door": a.door,
            "start": a.start.isoformat() if a.start else None,
            "end": a.end.isoformat() if a.end else None,
            "pinned": a.pinned, "why": a.why, "issue": a.issue, "waiting_orders": a.waiting_orders,
        })
    return {
        "doors": [{"code": d.code, "direction": d.direction} for d in doors],
        "appointments": rows,
        "hours": {"receiving_start": s.receiving_start, "receiving_end": s.receiving_end},
        "summary": {
            "today": sum(1 for a in appts if a.day == ctx.today),
            "inbound_today": sum(1 for a in appts if a.day == ctx.today and a.direction == "in"),
            "outbound_today": sum(1 for a in appts if a.day == ctx.today and a.direction == "out"),
            "issues": sum(1 for a in appts if a.issue),
            "unassigned": sum(1 for a in appts if not a.door),
        },
    }


def _solve_day(ctx: Ctx, day: date, appts: list[Appointment], doors: list, pins: dict,
               recv_start: int, recv_end: int, now_min: int, time_limit: float) -> None:
    if not appts or not doors:
        for a in appts:
            a.issue = "No dock doors defined"
        return
    model = cp_model.CpModel()
    horizon = _DAY_END // _SLOT
    earliest = -(-now_min // _SLOT)  # trucks cannot be scheduled in the past
    per_door: dict[str, list] = {d.code: [] for d in doors}
    starts: dict[str, cp_model.IntVar] = {}
    choice: dict[tuple[str, str], cp_model.IntVar] = {}
    cost = []

    for a in appts:
        dur = -(-a.duration // _SLOT)
        pin = pins.get(a.id)
        lo = max(earliest, 0)
        if a.direction == "in":
            lo = max(lo, recv_start // _SLOT)
        start = model.NewIntVar(min(lo, horizon - dur), horizon - dur, f"s_{a.id}")
        starts[a.id] = start
        end = model.NewIntVar(0, horizon, f"e_{a.id}")
        model.Add(end == start + dur)
        eligible = [d for d in doors if d.direction in ("both", a.direction)] or list(doors)
        lits = []
        for d in eligible:
            lit = model.NewBoolVar(f"x_{a.id}_{d.code}")
            choice[(a.id, d.code)] = lit
            lits.append(lit)
            per_door[d.code].append(model.NewOptionalIntervalVar(start, dur, end, lit, f"i_{a.id}_{d.code}"))
            if d.direction == "both":
                cost.append(lit)  # keep shared doors free when a dedicated one will do
        model.AddExactlyOne(lits)

        if pin:
            a.pinned = True
            try:
                at_min = datetime.fromisoformat(pin["start_ts"])
                model.Add(start == (at_min.hour * 60 + at_min.minute) // _SLOT)
            except (KeyError, ValueError):
                pass
            if (a.id, pin.get("door", "")) in choice:
                model.Add(choice[(a.id, pin["door"])] == 1)
            continue
        if a.direction == "in":
            # earlier is better, more so for deliveries orders are waiting on
            cost.append(a.weight * start)
            over = model.NewIntVar(0, horizon, f"o_{a.id}")
            model.Add(over >= end - recv_end // _SLOT)
            cost.append(200 * over)
        else:
            target = max((a.target or 0) // _SLOT, 0)
            late = model.NewIntVar(0, horizon, f"l_{a.id}")
            early = model.NewIntVar(0, horizon, f"y_{a.id}")
            model.Add(late >= start - target)
            model.Add(early >= target - start)
            cost.append(400 * late + 20 * early)

    for ivs in per_door.values():
        if len(ivs) > 1:
            model.AddNoOverlap(ivs)
    model.Minimize(sum(cost))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = time_limit
    solver.parameters.num_workers = 1  # small model; one worker keeps the answer repeatable
    solver.parameters.random_seed = 1
    status = solver.Solve(model)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        for a in appts:
            a.issue = "No feasible door plan — check pinned appointments"
        return
    for a in appts:
        minute = solver.Value(starts[a.id]) * _SLOT
        a.start = datetime.combine(day, datetime.min.time()) + timedelta(minutes=minute)
        a.door = next((d for (aid, d), lit in choice.items() if aid == a.id and solver.Value(lit)), "")
        if a.direction == "in" and minute + a.duration > recv_end:
            a.issue = f"Unloads after receiving closes ({ctx.settings.receiving_end})"
        elif a.direction == "out" and a.target is not None and minute > a.target:
            a.issue = f"Loading starts {minute - a.target} min late for the cut-off"
