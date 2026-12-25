"""Replenishment driven by what is about to be picked.

Business Central's Calculate Bin Replenishment looks at Min./Max. Qty. on
fixed bins when somebody runs it. Takt also looks at the demand already
waiting on each pick face, says which top-ups must happen before which
cut-off, and proposes Min./Max. values from actual pick history.

Many warehouses have no fixed pick bins at all: stock floats into whichever
pick bin is free, with reserve in the racks above. Business Central never
replenishes those, and once it has put a pick against a reserve bin the rest of
that bin cannot be moved. Takt brings the stock down before the pick exists:

  * a let-down moves a whole reserve bin, as a pallet comes down in one piece;
  * reserve is taken bottom-up: the rack above the pick bin first, lowest level
    first, then the lowest levels elsewhere, same aisle and nearest first;
  * it goes into the pick bin the item is in, then the one it was last picked
    from, then the nearest free pick bin — one pallet's worth to a bin.
"""
from __future__ import annotations

import math
from datetime import timedelta

from .context import Ctx, at

_EPS = 1e-6


def _face_demand(ctx: Ctx, horizon_days: int) -> dict[str, dict]:
    """Outstanding demand per item inside the horizon, with its earliest deadline."""
    out: dict[str, dict] = {}
    limit = ctx.today + timedelta(days=horizon_days)
    for line in ctx.snap.outbound:
        if line.to_plan <= _EPS or line.ship_date > limit:
            continue
        d = out.setdefault(line.item_no, {"qty": 0.0, "first": None, "docs": set()})
        d["qty"] += line.to_plan
        d["docs"].add(line.document_no)
        when = line.due or at(max(line.ship_date, ctx.today), ctx.settings.carrier(line.carrier).cutoff)
        if d["first"] is None or when < d["first"]:
            d["first"] = when
    return out


def replenishment_plan(ctx: Ctx, horizon_days: int = 1) -> dict:
    idx = ctx.idx
    demand = _face_demand(ctx, horizon_days)
    moves: list[dict] = []
    no_reserve: list[dict] = []

    # reserve stock per item, lowest-ranked bin first, oldest stock first (as BC replenishes)
    reserve: dict[str, list[list]] = {}
    for c in ctx.snap.contents:
        if c.qty - c.pick_qty > _EPS and idx.role(c.bin) == "bulk":
            reserve.setdefault(c.item_no, []).append([c.bin, c.qty - c.pick_qty, c.last_inbound])
    for rows in reserve.values():
        rows.sort(key=lambda r: (idx.bins[r[0]].ranking, r[2] or ctx.today, r[0]))

    faces = [c for c in ctx.snap.contents if c.fixed and idx.role(c.bin) == "pick"]
    for c in sorted(faces, key=lambda c: (c.item_no, c.bin)):
        d = demand.get(c.item_no)
        need = d["qty"] if d else 0.0
        coming = ctx.incoming.get((c.bin, c.item_no), 0.0)  # open replenishment tasks
        free = c.qty - c.pick_qty + coming
        short = max(need - free, 0.0)
        below_min = c.max_qty > 0 and c.qty + coming < c.min_qty
        if short <= _EPS and not below_min:
            continue
        # fill to Max. Qty.; without a maximum, bring exactly what demand needs
        have = c.qty + coming
        target = max(c.max_qty, have + short) if c.max_qty > 0 else have + short
        want = target - have
        rows = reserve.get(c.item_no, [])
        available = sum(r[1] for r in rows)
        base = {
            "item_no": c.item_no,
            "description": idx.item_desc(c.item_no),
            "to_bin": c.bin,
            "face_qty": c.qty,
            "min_qty": c.min_qty,
            "max_qty": c.max_qty,
            "demand": need,
            "short": short,
            "needed_by": d["first"].isoformat() if d and short > _EPS else None,
            "orders": len(d["docs"]) if d else 0,
            "urgency": "urgent" if short > _EPS else "below_min",
        }
        if available <= _EPS:
            if short > _EPS:
                no_reserve.append(base)
            continue
        must = short if short > _EPS else 0.0  # what the waiting orders cannot do without
        moved = 0.0
        for row in rows:
            if want <= _EPS:
                break
            qty = _whole_packs(idx.pack(row[0], c.item_no)[1], row[1], want, must, below_min and moved <= _EPS)
            if qty <= _EPS:
                continue
            row[1] -= qty
            want -= qty
            moved += qty
            must = max(must - qty, 0.0)
            moves.append({**base, "id": f"{row[0]}>{c.bin}>{c.item_no}", "from_bin": row[0], "qty": float(qty)})

    # ---- items with no fixed face: bring exactly what the waiting orders need -------------------
    fixed_items = {c.item_no for c in faces}
    in_pick: dict[str, list] = {}
    for c in ctx.snap.contents:
        if idx.role(c.bin) == "pick":
            in_pick.setdefault(c.item_no, []).append(c)
    taken = {c.bin for c in ctx.snap.contents if c.qty > _EPS or c.fixed} | {b for b, _ in ctx.incoming}
    for item_no, d in sorted(demand.items()):
        if item_no in fixed_items:
            continue
        here = in_pick.get(item_no, [])
        coming = sum(q for (b, i), q in ctx.incoming.items() if i == item_no and idx.role(b) == "pick")
        # a bin with more on picks than it holds covers nothing; it does not add to the shortfall
        short = d["qty"] - sum(max(c.qty - c.pick_qty, 0.0) for c in here) - coming
        if short <= _EPS:
            continue
        rows = reserve.get(item_no, [])
        if sum(r[1] for r in rows) <= _EPS:
            continue  # nothing in reserve: Orders says what is inbound
        base = {
            "item_no": item_no, "description": idx.item_desc(item_no), "min_qty": 0.0, "max_qty": 0.0,
            "demand": d["qty"], "short": short, "needed_by": d["first"].isoformat(),
            "orders": len(d["docs"]), "urgency": "urgent", "whole_bin": True,
        }
        targets = _floating_faces(ctx, item_no, here, taken)
        target = next(targets, None)
        home = target[0] if target else ""  # the item's pick bin: reserve is judged from here
        want = short
        for row in sorted(rows, key=lambda r: _bottom_up(ctx, r[0], home)):
            if want <= _EPS or target is None:
                break
            to_bin, room, on_face, why = target
            qty = row[1]  # the whole bin: a pallet comes down in one piece
            if qty <= _EPS:
                continue
            row[1] = 0.0
            want -= qty
            moves.append({**base, "id": f"{row[0]}>{to_bin}>{item_no}", "from_bin": row[0], "to_bin": to_bin,
                          "face_qty": on_face, "why": why, "source": _source_note(ctx, row[0], home),
                          "qty": float(qty)})
            target = (to_bin, room - qty, on_face, why) if room - qty > _EPS else next(targets, None)

    moves.sort(key=lambda m: (0 if m["urgency"] == "urgent" else 1, m["needed_by"] or "9", -m["short"], m["item_no"]))
    unlocked = {doc for m in moves if m["urgency"] == "urgent"
                for doc in demand.get(m["item_no"], {}).get("docs", set())}
    return {
        "moves": moves,
        "no_reserve": no_reserve,
        "tuning": minmax_tuning(ctx),
        "summary": {
            "moves": len(moves),
            "urgent": sum(1 for m in moves if m["urgency"] == "urgent"),
            "urgent_items": len({m["item_no"] for m in moves if m["urgency"] == "urgent"}),
            "below_min": sum(1 for m in moves if m["urgency"] == "below_min"),
            "orders_unlocked": len(unlocked),
            "no_reserve": len(no_reserve),
            "minutes": round(ctx.minutes("replen", len(moves), sum(m["qty"] for m in moves))),
        },
    }


def _whole_packs(per: float, in_bin: float, want: float, must: float, below_min: bool) -> float:
    """How much of a reserve bin a top-up takes. Reserve that is held in cases comes down in
    whole cases: nobody carries a part of one, and a part case left in reserve is the next
    count variance. As many as fit under the maximum; more when the waiting orders need more;
    one case when the face is below minimum and not even one fits."""
    if per <= 1 + _EPS:
        return min(in_bin, want)
    packs = int((want + _EPS) // per)
    if packs * per < must - _EPS:
        packs = int(-(-(must - _EPS) // per))
    if packs == 0 and (below_min or must > _EPS):
        packs = 1
    return min(packs, int((in_bin + _EPS) // per)) * per


def _rack(ctx: Ctx, bin_code: str) -> tuple[str, int]:
    b = ctx.idx.bins.get(bin_code)
    return (b.aisle, b.bay) if b is not None and b.racked else ("", 0)


def _bottom_up(ctx: Ctx, reserve_bin: str, pick_bin: str) -> tuple:
    """Order in which reserve comes down: up the rack over the pick bin first, then the lowest
    level in the other racks (B before C), same aisle and nearest first. Bins that are not in a
    rack come last: a floor row is fair game, but a bin named TRUCK or after another site is
    not somewhere to send a lift truck while the racks still hold the item."""
    b = ctx.idx.bins[reserve_bin]
    same_rack = bool(pick_bin) and b.racked and _rack(ctx, reserve_bin) == _rack(ctx, pick_bin)
    same_aisle = bool(pick_bin) and b.racked and b.aisle == _rack(ctx, pick_bin)[0]
    far = ctx.layout.distance(pick_bin, reserve_bin) if pick_bin else ctx.layout.from_dock(reserve_bin)
    return (0 if same_rack else 1 if b.racked else 2, b.level, 0 if same_aisle else 1, far, reserve_bin)


def _source_note(ctx: Ctx, reserve_bin: str, pick_bin: str) -> str:
    b = ctx.idx.bins[reserve_bin]
    if not b.racked:
        return "not in a rack"
    if _rack(ctx, reserve_bin) == _rack(ctx, pick_bin):
        return "same rack"
    return "same aisle" if b.aisle == _rack(ctx, pick_bin)[0] else "nearest at this level"


def _floating_faces(ctx: Ctx, item_no: str, here: list, taken: set[str]):
    """Pick bins for reserve stock of an item with no fixed pick bin, best first:
    (bin, room, quantity already there, why). Each bin offered is marked as taken."""
    idx = ctx.idx
    it = idx.items.get(item_no)
    pallet = max((c.qty for c in idx.by_item.get(item_no, [])), default=0.0)

    def room(bin_code: str, holds: float) -> float:
        b = idx.bins[bin_code]
        if it and it.unit_cubage > 0 and b.max_cubage > 0:
            return max(math.floor(b.max_cubage / it.unit_cubage) - holds, 0.0)
        return max(pallet - holds, 0.0)

    # only rack bins are pick faces: a named floor bin that happens to hold the item is staging
    here = [c for c in here if idx.bins[c.bin].racked]
    for c in sorted(here, key=lambda c: (-c.qty, c.bin)):  # already in the pick zone: fill those first
        if room(c.bin, c.qty) > _EPS:
            yield c.bin, room(c.bin, c.qty), c.qty, "already in this pick bin"
    last = max((h for h in ctx.snap.history if h.kind == "pick" and h.item_no == item_no
                and idx.role(h.bin) == "pick" and idx.bins[h.bin].racked and h.bin not in taken),
               key=lambda h: (h.day, h.bin), default=None)
    if last is not None and room(last.bin, 0.0) > _EPS:
        taken.add(last.bin)
        yield last.bin, room(last.bin, 0.0), 0.0, "last picked from this bin"
    near = max(here, key=lambda c: (c.qty, c.bin)).bin if here else (last.bin if last is not None else "")
    free = sorted((b for b in ctx.snap.bins if b.racked and idx.role(b.code) == "pick"),
                  key=lambda b: (b.level,  # a pick bin on the floor before one that needs a lift
                                 ctx.layout.distance(near, b.code) if near else ctx.layout.pick_cost(b.code),
                                 b.code))
    for b in free:
        if b.code in taken or room(b.code, 0.0) <= _EPS:
            continue
        taken.add(b.code)
        yield b.code, room(b.code, 0.0), 0.0, "nearest free pick bin"


def minmax_tuning(ctx: Ctx) -> list[dict]:
    """Min./Max. Qty. proposals from pick history: cover days of real demand,
    capped by what physically fits in the bin."""
    s = ctx.settings
    idx = ctx.idx
    out: list[dict] = []
    for c in ctx.snap.contents:
        if not c.fixed or idx.role(c.bin) != "pick":
            continue
        v = ctx.velocity.get(c.item_no)
        if v is None or v.picks < 5:
            continue
        it = idx.items.get(c.item_no)
        b = idx.bins[c.bin]
        cap = math.inf
        if it and it.unit_cubage > 0 and b.max_cubage > 0:
            cap = min(cap, math.floor(b.max_cubage / it.unit_cubage))
        if it and it.unit_weight > 0 and b.max_weight > 0:
            cap = min(cap, math.floor(b.max_weight / it.unit_weight))
        new_min = max(1, math.ceil(v.daily_units * s.replen_cover_days_min))
        new_max = max(new_min + 1, math.ceil(v.daily_units * s.replen_cover_days_max))
        capped = new_max > cap
        if capped:
            new_max = int(cap)
            new_min = max(1, min(new_min, new_max // 2))
        if new_max <= 0:
            continue
        if c.max_qty > 0:
            drift = max(abs(new_min - c.min_qty) / max(c.min_qty, 1), abs(new_max - c.max_qty) / c.max_qty)
            if drift < 0.5:
                continue
            reason = ("Max. covers under a day of picks" if c.max_qty < v.daily_units
                      else "Face holds far more than it turns over" if new_max < c.max_qty
                      else "Out of step with pick history")
        else:
            reason = "No limits set"
        out.append({
            "bin": c.bin,
            "item_no": c.item_no,
            "description": idx.item_desc(c.item_no),
            "daily_units": round(v.daily_units, 1),
            "min_qty": c.min_qty,
            "max_qty": c.max_qty,
            "new_min": float(new_min),
            "new_max": float(new_max),
            "reason": reason + (" (bin capacity limits Max.)" if capped else ""),
        })
    out.sort(key=lambda r: (r["max_qty"] > 0, -r["daily_units"]))
    return out
