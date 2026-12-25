"""Batch picking and pick-path sequencing.

Business Central can split picks per zone, bin or due date and sort by bin
ranking. It does not combine orders into one walk or order the stops for the
shortest route. This module does both, and reports the distance saved against
picking each order on its own.
"""
from __future__ import annotations

from dataclasses import dataclass

from .availability import LineStatus
from .context import Ctx

_TOTES = "ABCDEFGHJKLMNPQRSTUVWXYZ"


@dataclass
class Stop:
    bin: str
    item_no: str
    qty: float
    document_no: str
    line_no: int
    to_bin: str


def stops_for(lines: list[LineStatus]) -> list[Stop]:
    return [
        Stop(bin=t.bin, item_no=ls.line.item_no, qty=t.qty, document_no=ls.line.document_no,
             line_no=ls.line.line_no, to_bin=ls.line.to_bin)
        for ls in lines for t in ls.takes if t.qty > 0
    ]


def _nn_length(ctx: Ctx, bins: set[str]) -> float:
    """Cheap tour estimate (nearest neighbour, no improvement) for comparing batches."""
    left = set(bins)
    cur = None
    total = 0.0
    while left:
        nxt = min(left, key=lambda b: (ctx.layout.from_dock(b) if cur is None else ctx.layout.distance(cur, b), b))
        total += ctx.layout.from_dock(nxt) if cur is None else ctx.layout.distance(cur, nxt)
        left.remove(nxt)
        cur = nxt
    return total + (ctx.layout.from_dock(cur) if cur else 0.0)


def build_batches(ctx: Ctx, lines: list[LineStatus], prefix: str = "B") -> dict:
    """Pick walks for a planned wave, from Takt's own allocation."""
    return batch_stops(ctx, stops_for(lines), prefix)


def batch_stops(ctx: Ctx, stops: list[Stop], prefix: str = "B") -> dict:
    """Group orders into pick walks and sequence each walk.

    Seed each batch with the order that reaches deepest into the warehouse,
    then keep adding the order that lengthens the walk least.
    """
    by_order: dict[str, list[Stop]] = {}
    for s in stops:
        by_order.setdefault(s.document_no, []).append(s)
    bins_of = {doc: {s.bin for s in ss} for doc, ss in by_order.items()}
    cap = max(ctx.settings.batch_max_orders, 1)

    remaining = sorted(by_order)
    groups: list[list[str]] = []
    while remaining:
        seed = max(remaining, key=lambda d: (max(ctx.layout.from_dock(b) for b in bins_of[d]), d))
        batch = [seed]
        remaining.remove(seed)
        bins = set(bins_of[seed])
        while remaining and len(batch) < cap:
            base = _nn_length(ctx, bins)
            best = min(remaining, key=lambda d: (_nn_length(ctx, bins | bins_of[d]) - base, d))
            batch.append(best)
            remaining.remove(best)
            bins |= bins_of[best]
        groups.append(batch)

    batches: list[dict] = []
    total = 0.0
    for n, docs in enumerate(groups, start=1):
        tote = {doc: _TOTES[i % len(_TOTES)] for i, doc in enumerate(sorted(docs))}
        batch_stops = [s for d in docs for s in by_order[d]]
        route = ctx.layout.best_route([s.bin for s in batch_stops])
        order = {b: i for i, b in enumerate(route)}
        batch_stops.sort(key=lambda s: (order[s.bin], s.document_no, s.line_no))
        dist = ctx.layout.route_length(route)
        units = sum(s.qty for s in batch_stops)
        total += dist
        batches.append({
            "id": f"{prefix}{n}",
            "orders": [{"document_no": d, "tote": tote[d]} for d in sorted(docs)],
            "stops": [
                {"seq": i + 1, "bin": s.bin, "item_no": s.item_no,
                 "description": ctx.idx.item_desc(s.item_no), "qty": s.qty,
                 "document_no": s.document_no, "line_no": s.line_no, "tote": tote[s.document_no],
                 "to_bin": s.to_bin}
                for i, s in enumerate(batch_stops)
            ],
            "route": route,
            "distance_m": round(dist, 1),
            "minutes": round(ctx.minutes("pick", len(batch_stops), units) + ctx.walk_minutes(dist), 1),
        })

    discrete = sum(
        ctx.layout.route_length(ctx.layout.best_route([s.bin for s in ss])) for ss in by_order.values()
    )
    return {
        "batches": batches,
        "distance_m": round(total, 1),
        "discrete_distance_m": round(discrete, 1),
        "saved_pct": round(100 * (1 - total / discrete), 1) if discrete > 0 else 0.0,
        "minutes": round(sum(b["minutes"] for b in batches), 1),
        "lines": len(stops),
        "units": sum(s.qty for s in stops),
    }
