"""Slotting: put the items picked most often in the cheapest pick faces.

Business Central's Bin Ranking is a number someone typed in once. This module
measures every pick face by its round trip from the dock (plus a penalty for
high levels), ranks items by how often they are picked, and proposes:

  * moves — only into a face that is empty or has just been vacated, in an
    order that can be executed as plain BC movements;
  * bin rankings that reflect travel, for write-back to the Bin table.
"""
from __future__ import annotations

from .context import Ctx

_MIN_GAIN = 0.2  # a move must cut the item's travel by at least this share


def _faces(ctx: Ctx) -> dict[str, str]:
    """item -> its pick face (fixed bin, else the pick bin holding most of it)."""
    out: dict[str, tuple[int, float, str]] = {}
    for c in ctx.snap.contents:
        if ctx.idx.role(c.bin) != "pick" or not ctx.idx.bins[c.bin].racked:
            continue
        key = (1 if c.fixed else 0, c.qty, c.bin)
        if c.item_no not in out or key > out[c.item_no]:
            out[c.item_no] = key
    return {item: v[2] for item, v in out.items()}


def abc_classes(ctx: Ctx) -> dict[str, str]:
    """A = items making up 80% of pick lines, B = next 15%, C = the rest."""
    ranked = sorted(ctx.velocity.items(), key=lambda kv: (-kv[1].picks, kv[0]))
    total = sum(v.picks for _, v in ranked) or 1
    out: dict[str, str] = {}
    run = 0
    for item, v in ranked:
        out[item] = "A" if run < 0.8 * total else "B" if run < 0.95 * total else "C"
        run += v.picks
    return out


def slotting_plan(ctx: Ctx, max_moves: int = 40) -> dict:
    idx, lay = ctx.idx, ctx.layout
    faces = _faces(ctx)
    vel = ctx.velocity
    abc = abc_classes(ctx)
    pick_bins = [b for b in ctx.snap.bins if b.racked and idx.role(b.code) == "pick"]
    cost = {b.code: lay.pick_cost(b.code) for b in pick_bins}
    occupied = {c.bin for c in ctx.snap.contents if c.qty > 0 or c.fixed}
    free = sorted((b.code for b in pick_bins if b.code not in occupied), key=lambda c: (cost[c], c))

    def fits(item_no: str, bin_code: str) -> bool:
        it = idx.items.get(item_no)
        c = idx.content(faces[item_no], item_no)
        b = idx.bins[bin_code]
        qty = max(c.max_qty if c else 0.0, c.qty if c else 0.0)
        if it and it.unit_cubage > 0 and b.max_cubage > 0 and qty * it.unit_cubage > b.max_cubage:
            return False
        if it and it.unit_weight > 0 and b.max_weight > 0 and qty * it.unit_weight > b.max_weight:
            return False
        return True

    current = sum(vel[i].picks * cost[b] for i, b in faces.items() if i in vel)
    moves: list[dict] = []
    saved = 0.0
    for item in sorted((i for i in faces if i in vel), key=lambda i: (-vel[i].picks, i)):
        here = faces[item]
        target = next((b for b in free if cost[b] < cost[here] * (1 - _MIN_GAIN) and fits(item, b)), None)
        if target is None:
            continue
        gain = vel[item].picks * (cost[here] - cost[target])
        c = idx.content(here, item)
        moves.append({
            "seq": len(moves) + 1,
            "item_no": item,
            "description": idx.item_desc(item),
            "abc": abc.get(item, "C"),
            "picks": vel[item].picks,
            "from_bin": here,
            "to_bin": target,
            "qty": c.qty if c else 0.0,
            "from_cost_m": round(cost[here], 1),
            "to_cost_m": round(cost[target], 1),
            "saved_m": round(gain),
        })
        saved += gain
        free.remove(target)
        # the vacated face is now available to a slower item
        free.append(here)
        free.sort(key=lambda c: (cost[c], c))
        if len(moves) >= max_moves:
            break

    # travel-based ranking: best face gets the highest number, bulk stays below every face
    ordered = sorted(cost, key=lambda c: (cost[c], c))
    span = max(len(ordered) - 1, 1)
    rankings = []
    for i, code in enumerate(ordered):
        proposed = 200 + round(300 * (1 - i / span))
        b = idx.bins[code]
        if b.ranking != proposed:
            rankings.append({"bin": code, "current": b.ranking, "proposed": proposed})

    span_days = max(len({h.day for h in ctx.snap.history if h.kind == "pick"}), 1)
    return {
        "moves": moves,
        "rankings": rankings,
        "summary": {
            "pick_faces": len(pick_bins),
            "faces_free": len([b for b in pick_bins if b.code not in occupied]),
            "items_slotted": len(faces),
            "travel_now_km": round(current / 1000, 1),
            "travel_saved_km": round(saved / 1000, 1),
            "saved_pct": round(100 * saved / current, 1) if current > 0 else 0.0,
            "saved_m_per_day": round(saved / span_days),
            "minutes_per_day": round(ctx.walk_minutes(saved / span_days)),
            "history_days": span_days,
            "rankings_to_change": len(rankings),
        },
        "abc": {k: sum(1 for v in abc.values() if v == k) for k in "ABC"},
    }
