"""Where the warehouse meets the production schedule.

Three things only Takt can do, because it holds both the finite-capacity
schedule and the bin-level stock:

  * staging — which components must be at which line by when, and whether
    the warehouse can actually pick them;
  * material reality — where the scheduler's "on hand" is not pickable
    (receiving dock, quality hold, blocked bins);
  * output forecast — finished quantities arriving from production, as
    put-away work for the warehouse.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

from ..models import ScheduleResult, SchedulingProblem
from .context import Ctx
from .models import OutboundLine

_EPS = 1e-6


def apply_schedule(lines: list[OutboundLine], problem: SchedulingProblem, result: ScheduleResult) -> int:
    """Re-time production component demand to the Takt schedule: a component is
    due when its order's first operation starts on the finite-capacity plan, at
    that operation's work center. Returns how many lines were re-timed."""
    names = {w.id: (w.name or w.id) for w in problem.work_centers}
    first: dict[str, tuple[datetime, str]] = {}
    for op in result.operations:
        if op.order_id not in first or op.start < first[op.order_id][0]:
            first[op.order_id] = (op.start, names.get(op.work_center_id, op.work_center_id))
    n = 0
    for line in lines:
        hit = first.get(line.document_no) if line.source_type == "production" else None
        if hit:
            line.due, line.ship_date, line.customer = hit[0], hit[0].date(), hit[1]
            n += 1
    return n


def staging_plan(ctx: Ctx, hours: int = 48) -> dict:
    """Production orders with the state of their component picks."""
    lead = timedelta(minutes=ctx.settings.staging_lead_minutes)
    limit = ctx.now + timedelta(hours=hours)
    rows: list[dict] = []
    for o in ctx.alloc.orders:
        if o.source_type != "production":
            continue
        due = o.due or min((ls.line.due for ls in o.lines if ls.line.due), default=None)
        if due is not None and due > limit:
            continue
        lines = []
        for ls in o.lines:
            line = ls.line
            state = ("staged" if line.qty_picked + _EPS >= line.qty
                     else "picking" if line.to_plan <= _EPS
                     else "ready" if ls.ready else "short")
            lines.append({
                "item_no": line.item_no, "description": ctx.idx.item_desc(line.item_no),
                "qty": line.qty, "staged": line.qty_picked, "on_pick": line.qty_on_pick,
                "short": ls.short, "state": state, "to_bin": line.to_bin,
                "reasons": [{"text": r.text, "fix": r.fix} for r in ls.reasons],
            })
        states = {x["state"] for x in lines}
        state = ("short" if "short" in states else "ready" if "ready" in states
                 else "picking" if "picking" in states else "staged")
        deliver_by = due - lead if due else None
        rows.append({
            "document_no": o.document_no,
            "work_center": o.customer,
            "starts": due.isoformat() if due else None,
            "deliver_by": deliver_by.isoformat() if deliver_by else None,
            "minutes_left": round((deliver_by - ctx.now).total_seconds() / 60) if deliver_by else None,
            "state": state,
            "lines": lines,
        })
    rows.sort(key=lambda r: (r["starts"] or "9", r["document_no"]))
    return {
        "orders": rows,
        "summary": {
            "orders": len(rows),
            "short": sum(1 for r in rows if r["state"] == "short"),
            "ready": sum(1 for r in rows if r["state"] == "ready"),
            "staged": sum(1 for r in rows if r["state"] == "staged"),
            "late": sum(1 for r in rows if r["state"] != "staged" and (r["minutes_left"] or 0) < 0),
        },
    }


def material_reality(problem: Optional[SchedulingProblem], ctx: Ctx) -> list[dict]:
    """Components the schedule counts as on hand that the warehouse cannot pick."""
    if problem is None:
        return []
    need: dict[str, dict] = {}
    for order in problem.orders:
        for comp in order.components:
            if comp.supplied_by_prod_order:
                continue
            n = need.setdefault(comp.item_no, {"required": 0.0, "on_hand": comp.on_hand, "orders": set(),
                                               "description": comp.description})
            n["required"] += max(comp.required_qty - comp.consumed_qty, 0.0)
            n["orders"].add(order.id)
    out: list[dict] = []
    for item, n in need.items():
        st = ctx.alloc.stock.get(item)
        if st is None:
            continue  # item not kept at this location
        assumed = min(n["on_hand"], n["required"])
        gap = assumed - st.pickable
        if gap <= _EPS:
            continue
        where = {role: qty for role, qty in st.by_role.items() if role != "pick" and qty > _EPS}
        out.append({
            "item_no": item,
            "description": n["description"] or ctx.idx.item_desc(item),
            "required": round(n["required"], 2),
            "schedule_on_hand": round(n["on_hand"], 2),
            "pickable": round(st.pickable, 2),
            "gap": round(gap, 2),
            "where": where,
            "orders": sorted(n["orders"]),
        })
    out.sort(key=lambda r: -r["gap"])
    return out


def output_forecast(problem: Optional[SchedulingProblem], result: Optional[ScheduleResult], days: int = 5,
                    start: Optional[datetime] = None) -> list[dict]:
    """Finished quantity leaving production per day — put-away work to come."""
    if problem is None or result is None:
        return []
    qty = {o.id: (o.quantity, o.item_no) for o in problem.orders}
    begin = (start or problem.horizon_start).date()
    by_day: dict[str, dict] = {}
    for r in result.orders:
        day = r.completion.date()
        if not (begin <= day < begin + timedelta(days=days)):
            continue
        q, _item = qty.get(r.order_id, (0.0, ""))
        d = by_day.setdefault(day.isoformat(), {"day": day.isoformat(), "orders": 0, "units": 0.0})
        d["orders"] += 1
        d["units"] += q
    return [by_day[k] for k in sorted(by_day)]
