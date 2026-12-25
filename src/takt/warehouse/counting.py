"""Cycle counting by risk instead of by calendar.

Business Central counts an item when its counting period comes round. Takt
ranks every stocked bin by how likely it is to be wrong and how much that
would cost: past adjustments, value, pick activity, time since the last
count, a short pick, and whether the bin is nearly empty (the cheapest moment
to count it). The daily list is cut to what the team can count.
"""
from __future__ import annotations

from .context import Ctx

_PERIOD_DAYS = {"A": 30, "B": 90, "C": 365}


def _period_days(code: str) -> int:
    code = (code or "").upper()
    for key, days in (("MONTH", 30), ("QUART", 90), ("YEAR", 365), ("WEEK", 7)):
        if key in code:
            return days
    return _PERIOD_DAYS.get(code[:1], 180)


def count_plan(ctx: Ctx, queued: set[tuple[str, str]] | None = None) -> dict:
    """`queued` = (bin, item) pairs that already have an open count task."""
    queued = queued or set()
    idx = ctx.idx
    adjustments: dict[tuple[str, str], list[float]] = {}
    for h in ctx.snap.history:
        if h.kind == "adjustment":
            adjustments.setdefault((h.bin, h.item_no), []).append(h.qty)

    rows: list[dict] = []
    for c in ctx.snap.contents:
        role = idx.role(c.bin)
        if role not in ("pick", "bulk", "blocked") or (c.qty <= 0 and not c.fixed and not c.hold):
            continue
        it = idx.items.get(c.item_no)
        v = ctx.velocity.get(c.item_no)
        adj = adjustments.get((c.bin, c.item_no), [])
        value = c.qty * (it.unit_cost if it else 0.0)
        reasons: list[tuple[float, str]] = []
        if c.hold:
            reasons.append((100.0, "Short pick — quantity is in doubt"))
        if adj:
            reasons.append((min(len(adj), 4) * 7.0, f"Adjusted {len(adj)}× in the last {ctx.settings.history_days} days"))
        if value > 0:
            reasons.append((20.0 * min(value / 5000.0, 1.0), f"${value:,.0f} of stock"))
        if v and role == "pick":
            reasons.append((15.0 * min(v.picks / 100.0, 1.0), f"{v.picks} picks"))
        period = _period_days(it.counting_period if it else "")
        if it is None or it.last_counted is None:
            reasons.append((18.0, "Never counted"))
        else:
            age = (ctx.today - it.last_counted).days
            if age > period:
                reasons.append((min(25.0, 10.0 + 15.0 * (age - period) / period), f"Last counted {age} days ago"))
        if c.fixed and role == "pick" and 0 <= c.qty <= max(2.0, 0.05 * c.max_qty):
            reasons.append((10.0, "Nearly empty — quick to count"))
        score = sum(p for p, _ in reasons)
        if score <= 0:
            continue
        reasons.sort(key=lambda r: -r[0])
        rows.append({
            "bin": c.bin,
            "item_no": c.item_no,
            "description": idx.item_desc(c.item_no),
            "zone": idx.bins[c.bin].zone,
            "expected": c.qty,
            "value": round(value, 2),
            "score": round(score, 1),
            "reason": reasons[0][1],
            "reasons": [text for _, text in reasons[:3]],
            "hold": bool(c.hold),
            "queued": (c.bin, c.item_no) in queued,
        })
    rows.sort(key=lambda r: (-r["score"], r["bin"], r["item_no"]))
    today_list = rows[: max(ctx.settings.counts_per_day, 0)]
    route = ctx.layout.best_route([r["bin"] for r in today_list])
    order = {b: i for i, b in enumerate(route)}
    today_list.sort(key=lambda r: order.get(r["bin"], 0))
    walk = ctx.layout.route_length(route)
    net = [q for qs in adjustments.values() for q in qs]
    return {
        "today": today_list,
        "backlog": len(rows) - len(today_list),
        "summary": {
            "counts": len(today_list),
            "holds": sum(1 for r in rows if r["hold"]),
            "minutes": round(ctx.minutes("count", len(today_list)) + ctx.walk_minutes(walk)),
            "walk_m": round(walk),
            "adjustments": len(net),
            "adjusted_units": round(sum(abs(q) for q in net), 1),
            "repeat_offenders": sum(1 for qs in adjustments.values() if len(qs) >= 3),
        },
    }
