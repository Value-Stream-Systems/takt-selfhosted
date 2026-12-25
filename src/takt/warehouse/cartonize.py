"""Carton planning: how many boxes of which size an order needs.

Business Central holds cubage and weight per unit of measure but never uses
them to plan packing. Takt packs each order into the carton catalogue with
first-fit-decreasing, then swaps every carton for the smallest size that
still holds its content. Orders too large for cartons go on pallets.
"""
from __future__ import annotations

import math

from .context import Ctx
from .models import OutboundLine
from .settings import Carton

_EPS = 1e-9


def _smallest(cartons: list[Carton], cube: float, weight: float, fill: float) -> Carton:
    for c in cartons:
        if cube <= c.cubage * fill + _EPS and weight <= c.max_weight + _EPS:
            return c
    return cartons[-1]


def cartonize_order(ctx: Ctx, lines: list[OutboundLine]) -> dict:
    s = ctx.settings
    fill = s.carton_fill
    boxes = sorted((c for c in s.cartons if not c.pallet), key=lambda c: c.cubage)
    pallets = sorted((c for c in s.cartons if c.pallet), key=lambda c: c.cubage)
    unsized: list[str] = []
    units: list[tuple[str, float, float, float]] = []  # item, unit cube, unit weight, qty
    for line in lines:
        it = ctx.idx.items.get(line.item_no)
        if it is None or it.unit_cubage <= 0 or it.unit_weight <= 0:
            unsized.append(line.item_no)
            continue
        if line.qty > 0:
            units.append((line.item_no, it.unit_cubage, it.unit_weight, line.qty))
    cube = sum(u[1] * u[3] for u in units)
    weight = sum(u[2] * u[3] for u in units)
    out = {"cartons": [], "pallets": 0, "cube": round(cube, 1), "weight": round(weight, 1),
           "unsized": sorted(set(unsized))}
    if not units:
        return out

    big = boxes[-1] if boxes else None
    oversize = big is None or any(u[1] > big.cubage * fill or u[2] > big.max_weight for u in units)
    if pallets and (oversize or cube > 4 * big.cubage * fill):
        p = pallets[-1]
        n = max(math.ceil(cube / (p.cubage * fill)), math.ceil(weight / p.max_weight), 1)
        out["pallets"] = n
        out["cartons"] = [{
            "type": p.code, "fill_pct": round(100 * cube / (n * p.cubage)), "weight": round(weight / n, 1),
            "items": [{"item_no": u[0], "qty": u[3]} for u in units] if i == 0 else [],
        } for i in range(n)]
        return out
    if big is None:
        return out

    open_boxes: list[dict] = []  # each: cube, weight, items{item: qty}
    for item, ucube, uweight, qty in sorted(units, key=lambda u: (-u[1], u[0])):

        def room(box: dict) -> int:
            return min(
                math.floor((big.cubage * fill - box["cube"]) / ucube + _EPS),
                math.floor((big.max_weight - box["weight"]) / uweight + _EPS),
            )

        left = qty
        while left > _EPS:
            box = next((b for b in open_boxes if room(b) >= 1), None)
            if box is None:
                box = {"cube": 0.0, "weight": 0.0, "items": {}}
                open_boxes.append(box)
                take = min(left, max(room(box), 1))  # a unit that fits nothing still gets a box
            else:
                take = min(left, room(box))
            box["cube"] += take * ucube
            box["weight"] += take * uweight
            box["items"][item] = box["items"].get(item, 0.0) + take
            left -= take
    for box in open_boxes:
        c = _smallest(boxes, box["cube"], box["weight"], fill)
        out["cartons"].append({
            "type": c.code, "fill_pct": round(100 * box["cube"] / c.cubage),
            "weight": round(box["weight"], 1),
            "items": [{"item_no": i, "qty": q} for i, q in sorted(box["items"].items())],
        })
    return out


def cartonize_documents(ctx: Ctx, documents: list[str]) -> dict:
    by_doc: dict[str, list[OutboundLine]] = {}
    wanted = set(documents)
    for line in ctx.snap.outbound:
        if line.document_no in wanted and line.source_type != "production":
            by_doc.setdefault(line.document_no, []).append(line)
    orders = []
    totals: dict[str, int] = {}
    for doc in sorted(by_doc):
        plan = cartonize_order(ctx, by_doc[doc])
        for c in plan["cartons"]:
            totals[c["type"]] = totals.get(c["type"], 0) + 1
        orders.append({"document_no": doc, "customer": by_doc[doc][0].customer,
                       "carrier": by_doc[doc][0].carrier, **plan})
    size = {c.code: c.cubage for c in ctx.settings.cartons}
    return {
        "orders": orders,
        "totals": dict(sorted(totals.items(), key=lambda kv: size.get(kv[0], 0.0))),  # smallest carton first
        "weight": round(sum(o["weight"] for o in orders), 1),
        "unsized_orders": sum(1 for o in orders if o["unsized"]),
    }
