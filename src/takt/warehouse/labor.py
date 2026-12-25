"""Labour planning: hours of work by day and by function against the hours
the roster can give.

Business Central knows what must be received, picked and shipped on each
date, but never adds it up as work. Takt prices every line with a labour
standard — the defaults from settings, replaced by what workers actually
take once enough tasks have been confirmed on the handhelds.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Optional

from .context import Ctx
from .replenishment import replenishment_plan

_KINDS = ("receive", "putaway", "pick", "pack", "replen", "count")
_LABEL = {"receive": "Receiving", "putaway": "Put-away", "pick": "Picking", "pack": "Packing",
          "replen": "Replenishment", "count": "Counting"}
_EPS = 1e-6


def _workdays(start: date, n: int, work_days: list[int]) -> list[date]:
    """Today (always planned, whatever the weekday) and the working days after it."""
    out, d = [], start
    while len(out) < n:
        if d.weekday() in work_days or d == start:
            out.append(d)
        d += timedelta(days=1)
    return out


def labor_plan(
    ctx: Ctx, days: int = 5, observed: Optional[dict[str, dict]] = None,
    productivity: Optional[list[dict]] = None, output: Optional[list[dict]] = None,
    metres_per_pick_line: Optional[float] = None,
) -> dict:
    """`observed` = median minutes per task from confirmed work (overrides standards);
    `output` = finished quantity arriving from production per day (extra put-away)."""
    s = ctx.settings
    snap = ctx.snap
    observed = observed or {}
    today = ctx.today
    calendar = _workdays(today, days, s.work_days)
    span = set(calendar)
    work: dict[date, dict[str, list[float]]] = {d: {k: [0.0, 0.0] for k in _KINDS} for d in calendar}

    def add(day: date, kind: str, lines: float, units: float = 0.0) -> None:
        if day in span:
            work[day][kind][0] += lines
            work[day][kind][1] += units

    for line in snap.inbound:
        day = max(line.expected, today)
        add(day, "receive", 1, line.qty)
        add(day, "putaway", 1, line.qty)
    for c in snap.contents:  # backlog already on the dock
        if c.qty > _EPS and ctx.idx.role(c.bin) == "receive":
            add(today, "putaway", 1, c.qty)
    for line in snap.outbound:
        left = line.qty - line.qty_picked
        if left <= _EPS:
            continue
        day = max(line.ship_date, today)
        add(day, "pick", 1, left)
        if line.source_type != "production":
            add(day, "pack", 1, left)
    for row in output or []:
        try:
            add(date.fromisoformat(row["day"]), "putaway", row.get("orders", 0), row.get("units", 0.0))
        except (KeyError, ValueError):
            pass
    replen = replenishment_plan(ctx)
    add(today, "replen", len(replen["moves"]), sum(m["qty"] for m in replen["moves"]))
    # later days: a face needs a top-up on the day its queued demand takes it below minimum
    faces = [c for c in snap.contents if c.fixed and c.max_qty > 0 and ctx.idx.role(c.bin) == "pick"]
    demand: dict[str, dict[date, float]] = {}
    for line in snap.outbound:
        if line.to_plan > _EPS:
            d = demand.setdefault(line.item_no, {})
            day = max(line.ship_date, today)
            d[day] = d.get(day, 0.0) + line.to_plan
    for c in faces:
        d = demand.get(c.item_no)
        if not d:
            continue
        level = c.qty - d.get(today, 0.0)
        for day in calendar[1:]:
            before, level = level, level - d.get(day, 0.0)
            if before >= c.min_qty > level:
                add(day, "replen", 1, c.max_qty - max(level, 0.0))
    for day in calendar:
        add(day, "count", s.counts_per_day)

    def minutes(kind: str, lines: float, units: float) -> float:
        if kind in observed:
            return lines * observed[kind]["minutes_per_task"]
        base = ctx.minutes(kind, lines, units)
        if kind == "pick" and metres_per_pick_line:
            base += ctx.walk_minutes(lines * metres_per_pick_line)
        return base

    operators = sum(1 for w in snap.workers if w.role != "supervisor")
    capacity = operators * s.shift_hours * s.utilisation
    rows = []
    for day in calendar:
        hours = {k: round(minutes(k, *work[day][k]) / 60.0, 1) for k in _KINDS}
        total = round(sum(hours.values()), 1)
        cap = capacity
        rows.append({
            "day": day.isoformat(),
            "weekday": day.strftime("%a"),
            "hours": hours,
            "lines": {k: round(work[day][k][0]) for k in _KINDS},
            "total": total,
            "capacity": round(cap, 1),
            "gap": round(total - cap, 1),
            "load_pct": round(100 * total / cap) if cap > 0 else None,
            "people_short": round(max(total - cap, 0.0) / (s.shift_hours * s.utilisation), 1),
        })
    worst = max(rows, key=lambda r: r["gap"]) if rows else None
    if worst and worst["gap"] > 0.5:
        headline = (f"{worst['weekday']} {worst['day'][5:]} needs {worst['total']:.0f} h against "
                    f"{worst['capacity']:.0f} h on the roster — about {worst['people_short']:.1f} people short.")
    elif rows:
        headline = "The roster covers the work in view."
    else:
        headline = ""
    return {
        "days": rows,
        "kinds": [{"code": k, "label": _LABEL[k]} for k in _KINDS],
        "roster": {
            "operators": operators, "shift_hours": s.shift_hours, "utilisation": s.utilisation,
            "capacity_hours": round(capacity, 1),
        },
        "standards": [
            {
                "kind": k, "label": _LABEL[k],
                "per_line": s.standards[k].per_line if k in s.standards else 0.0,
                "per_unit": s.standards[k].per_unit if k in s.standards else 0.0,
                "observed": observed.get(k, {}).get("minutes_per_task"),
                "samples": observed.get(k, {}).get("samples", 0),
            }
            for k in _KINDS
        ],
        "productivity": productivity or [],
        "headline": headline,
    }
