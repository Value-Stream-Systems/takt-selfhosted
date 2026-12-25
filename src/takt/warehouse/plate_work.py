"""Work done with whole license plates: putting a pallet away, moving it, and telling the
handheld which plates a task can use.

Nothing here is a new kind of work for Business Central. Moving a plate confirms the put-away
lines that cover what is on it (cutting a line in two when two pallets share it) and, for stock
that is not on a put-away, creates the same Takt moves a re-slotting would. The plate itself
only changes bin.
"""
from __future__ import annotations

import json
from . import parts as part_engine
from . import plates as plate_engine
from . import tasks as task_engine
from .context import Ctx
from .plates import PlateError
from .store import WarehouseStore

_EPS = 1e-9
_DEMO_PLATES = 18


def _bin(ctx: Ctx, code: str) -> str:
    found = next((b for b in ctx.idx.bins if b.upper() == str(code or "").strip().upper()), "")
    if not found:
        raise PlateError(f"{str(code).strip() or 'That'} is not a bin")
    return found


def _fits(task: dict, line: dict) -> bool:
    """A put-away line can carry a plate line of the same item, and the same lot when both say one."""
    if task["item_no"] != line["item_no"]:
        return False
    for a, b in ((task["lot_no"], line["lot_no"]), (task["serial_no"], line["serial_no"])):
        if a and b and a.upper() != b.upper():
            return False
    return True


def _plan(ctx: Ctx, store: WarehouseStore, plate: dict, dest: str, badge: str) -> tuple[dict, list[dict]]:
    """How a plate's contents get from its bin to dest: put-away lines first, Takt moves for the
    rest. Returns ({task id: (task, [pieces])}, [moves]); raises when the stock is not free to go."""
    src = plate["bin"]
    putaways = [t for t in store.tasks(states=("open", "active"), kind="putaway")
                if t["from_bin"] == src and t["badge"] in ("", badge)]
    putaways.sort(key=lambda t: (t["document_no"] != plate["document_no"], t["created_ts"], t["bc_line"]))
    room = {t["id"]: t["qty"] for t in putaways}
    by_task: dict[str, tuple[dict, list[dict]]] = {}
    moves: list[dict] = []
    free: dict[str, float] = {}
    for line in plate_engine.lines(store, plate["no"], deep=True):
        left = line["qty"]
        piece = {"lot": line["lot_no"], "serial": line["serial_no"], "expiry": line["expiry"]}
        for t in putaways:
            part = min(left, room[t["id"]])
            if part <= _EPS or not _fits(t, line):
                continue
            by_task.setdefault(t["id"], (t, []))[1].append({**piece, "qty": part})
            room[t["id"]] -= part
            left -= part
        if left <= _EPS:
            continue
        item = line["item_no"]
        if item not in free:
            c = ctx.idx.content(src, item)
            free[item] = max(c.qty - c.pick_qty, 0.0) if c is not None else 0.0
        if left > free[item] + _EPS:
            raise PlateError(
                f"{left:g} of {item} on plate {plate['no']} is not free to move in {src}: Takt has "
                f"{free[item]:g} there that no open pick or put-away has claimed")
        free[item] -= left
        moves.append({**piece, "qty": left, "item_no": item})
    # what the handheld would be told if it confirmed these one by one, before anything is written
    for t, pieces in by_task.values():
        part_engine.normalise(ctx, {**t, "qty": sum(p["qty"] for p in pieces)},
                              [{"qty": p["qty"], "to_bin": dest, "lot": p["lot"], "serial": p["serial"]} for p in pieces])
    for m in moves:
        probe = {"kind": "move", "item_no": m["item_no"], "from_bin": src, "to_bin": dest, "qty": m["qty"],
                 "lot_no": "", "serial_no": "", "bc_no": "", "breakbulk": 0, "line_uom": ""}
        part_engine.normalise(ctx, probe, [{"qty": m["qty"], "lot": m["lot"], "serial": m["serial"]}])
    return by_task, moves


def suggest_bin(ctx: Ctx, store: WarehouseStore, plate: dict) -> str:
    """Where most of what is on the plate is to be put away, if its put-away lines say. A mixed
    pallet is never sent to a pick bin: that is one item's place."""
    weight: dict[str, float] = {}
    lines = plate_engine.lines(store, plate["no"], deep=True)
    mixed = len({ln["item_no"] for ln in lines}) > 1
    for t in store.tasks(states=("open", "active"), kind="putaway"):
        if t["from_bin"] != plate["bin"] or not t["to_bin"] or not any(_fits(t, ln) for ln in lines):
            continue
        if mixed and ctx.idx.role(t["to_bin"]) == "pick":
            continue
        weight[t["to_bin"]] = weight.get(t["to_bin"], 0.0) + t["qty"]
    return max(weight, key=lambda b: (weight[b], b)) if weight else ""


def move(ctx: Ctx, store: WarehouseStore, code, to_bin: str, badge: str) -> dict:
    """Move a plate, and everything standing on it, to another bin: one scan of the plate, one
    of the bin. A plate that arrives in a pick bin is broken down: its stock is loose there."""
    plate = plate_engine.need(store, code)
    no = plate["no"]
    if plate["status"] == "open":
        raise PlateError(f"The receipt for plate {no} has not been posted yet: it is not stock until it is")
    if plate["status"] == "staged":
        raise PlateError(f"Plate {no} is staged for order {plate['document_no']}: it leaves with the shipment")
    if plate["status"] != "stored":
        raise PlateError(f"Plate {no} is {plate['status']}: it is not in a bin")
    if plate["parent"]:
        raise PlateError(f"Plate {no} stands on {plate['parent']}: move that one, or take this one off it first")
    dest = _bin(ctx, to_bin)
    src = plate["bin"]
    if dest == src:
        raise PlateError(f"Plate {no} is already in {src}")
    if ctx.idx.bins[dest].block in ("inbound", "all"):
        raise PlateError(f"{dest} is blocked for putting stock in")
    items = sorted({ln["item_no"] for ln in plate_engine.lines(store, no, deep=True)})
    if len(items) > 1 and ctx.idx.role(dest) == "pick":
        raise PlateError(f"{dest} is a pick bin and plate {no} holds {len(items)} items. Put the pallet in a "
                         "reserve bin, or put its items away one by one")
    try:
        by_task, moves = _plan(ctx, store, plate, dest, badge)
    except part_engine.PartError as e:
        raise PlateError(str(e))
    done = 0
    for t, pieces in by_task.values():
        total = sum(p["qty"] for p in pieces)
        t = task_engine.split_task(ctx, store, t, total)
        task_engine.confirm_task(
            ctx, store, t["id"], badge, total, plate_ops=False,
            parts=[{"qty": p["qty"], "to_bin": dest, "lot": p["lot"], "serial": p["serial"]} for p in pieces])
        store.update_task(t["id"], note=f"plate {no}")
        done += 1
    for m in moves:
        t = store.add_task(
            kind="move", priority=task_engine.P_MOVE, item_no=m["item_no"],
            description=ctx.idx.item_desc(m["item_no"]), from_bin=src, to_bin=dest, qty=m["qty"],
            lot_no=m["lot"], serial_no=m["serial"], expiry=m["expiry"], note=f"plate {no}",
            **task_engine.units(ctx, m["item_no"], src))
        task_engine.reserve(ctx, t)
        task_engine.confirm_task(ctx, store, t["id"], badge, m["qty"], plate_ops=False,
                                 parts=[{"qty": m["qty"], "lot": m["lot"], "serial": m["serial"]}])
        done += 1
    broken = ctx.idx.role(dest) == "pick"
    if broken:
        for p in [*plate_engine.descendants(store, no), plate]:
            plate_engine.close(store, p["no"], badge=badge, note=f"broken down into pick bin {dest}")
    else:
        plate_engine.set_bin(store, no, dest)
        store.add_plate_event(no, "moved", badge=badge, bin=dest, note=f"from {src}")
    return {"plate": plate_engine.view(ctx, store, no), "from_bin": src, "to_bin": dest, "tasks": done,
            "put_aways": len(by_task), "moves": len(moves), "broken_down": broken}


def hints(ctx: Ctx, store: WarehouseStore, task: dict) -> dict:
    """What the handheld shows about plates for a task.

    plates: the plates in the task's bin that hold its item; scanning one is as good as scanning
    the bin, and says which pallet the stock came off.
    whole: for a pick, full pallets of the item elsewhere that the pick could take as they stand
    instead of breaking stock out of the pick bin.
    putaway: for a put-away, the pallet the stock arrived on, to be put away whole in one scan.
    """
    item, src = task["item_no"], task["from_bin"]
    by_plate: dict[str, dict] = {}
    for r in plate_engine.held(store, src, item):
        p = by_plate.setdefault(r["plate_no"], {"no": r["plate_no"], "kind": r["kind"], "qty": 0.0, "lots": []})
        p["qty"] += r["qty"]
        if r["lot_no"] or r["serial_no"]:
            p["lots"].append(r["serial_no"] or r["lot_no"])
    for p in by_plate.values():
        own = store.plate_lines(p["no"])
        p["single"] = len(own) == 1 and not store.plates(parent=p["no"])
        p["lines"] = len(own)
    out: dict = {"plates": sorted(by_plate.values(), key=lambda p: p["no"]), "whole": [], "putaway": None}
    if task["kind"] == "pick":
        seen: dict[str, dict] = {}
        for r in store.plate_stock(item_no=item, statuses=("stored",)):
            role = ctx.idx.role(r["bin"]) if r["bin"] in ctx.idx.bins else ""
            if r["bin"] == src or r["parent"] or role in part_engine._NO_TAKE or role == "":
                continue
            if task["lot_no"] and r["lot_no"] and task["lot_no"].upper() != r["lot_no"]:
                continue
            p = seen.setdefault(r["plate_no"], {"no": r["plate_no"], "bin": r["bin"], "qty": 0.0, "lot": r["lot_no"]})
            p["qty"] += r["qty"]
        for p in seen.values():
            own = store.plate_lines(p["no"])
            c = ctx.idx.content(p["bin"], item)
            if (len(own) == 1 and p["qty"] <= task["qty"] + _EPS and c is not None
                    and c.qty - c.pick_qty >= p["qty"] - _EPS and not store.plates(parent=p["no"])):
                out["whole"].append({**p, "metres": round(ctx.layout.distance(src, p["bin"]))})
        out["whole"].sort(key=lambda p: (-p["qty"], p["metres"]))
        out["whole"] = out["whole"][:3]
    if task["kind"] == "putaway" and out["plates"]:
        best = max(out["plates"], key=lambda p: (p["qty"], p["no"]))
        plate = store.plate(best["no"])
        if plate is not None and plate["status"] == "stored" and not plate["parent"]:
            rows = plate_engine.lines(store, plate["no"], deep=True)
            out["putaway"] = {"no": plate["no"], "kind": plate["kind"], "lines": len(rows),
                              "qty": sum(r["qty"] for r in rows), "items": sorted({r["item_no"] for r in rows})[:4]}
    return out


# ---- on load ------------------------------------------------------------------------------

def seed_demo(ctx: Ctx, store: WarehouseStore) -> int:
    """Pallets for the demo warehouse: the reserve stock of some bins stands on plates, so one-scan
    moves, let-downs by pallet and counts by plate can be tried without Business Central."""
    bins: dict[str, list] = {}
    for c in ctx.snap.contents:
        if c.qty > _EPS and ctx.idx.role(c.bin) == "bulk":
            bins.setdefault(c.bin, []).append(c)
    prefix = (ctx.settings.plate_prefix or "LP").strip().upper()
    rows = []
    for n, bin_code in enumerate(sorted(bins)[::2][:_DEMO_PLATES], start=1):
        lines = []
        for c in bins[bin_code]:
            lots = [s for s in ctx.idx.lots_at(bin_code, c.item_no) if s.qty > _EPS]
            lines += [{"item_no": c.item_no, "lot_no": s.lot_no.upper(), "serial_no": s.serial_no.upper(), "qty": s.qty,
                       "expiry": s.expiry.isoformat() if s.expiry else ""} for s in lots] \
                or [{"item_no": c.item_no, "qty": c.qty}]
        rows.append({"no": f"{prefix}{n:06d}", "kind": "pallet", "status": "stored", "bin": bin_code,
                     "lines": lines, "event": "put away"})
    store.seed_plates(rows)
    store.set_counter("plate", len(rows))
    return len(rows)


def mark_shipped(ctx: Ctx, store: WarehouseStore) -> int:
    """A staged plate whose order has nothing left standing in the shipping bin has left with it."""
    staged: dict[str, float] = {}
    for o in ctx.snap.outbound:
        staged[o.document_no] = staged.get(o.document_no, 0.0) + o.qty_picked
    gone = 0
    for p in store.plates(statuses=("staged",), parent=""):
        if not p["document_no"] or staged.get(p["document_no"], 0.0) > _EPS:
            continue
        ship(store, p["no"], note="its order is no longer in the shipping bin")
        gone += 1
    return gone


def ship(store: WarehouseStore, no: str, badge: str = "", note: str = "") -> None:
    plate = store.plate(no)
    if plate is None:
        return
    plate_engine.set_bin(store, no, "", status="shipped")
    for p in [plate, *plate_engine.descendants(store, no)]:
        store.add_plate_event(p["no"], "shipped", badge=badge, bin=plate["bin"], note=note or plate["document_no"])


def after_load(ctx: Ctx, store: WarehouseStore) -> None:
    """Keep the plates in step with a freshly loaded warehouse."""
    if ctx.snap.source == "bc":
        mark_shipped(ctx, store)
        return
    # the demo warehouse starts every day as it was built, so yesterday's plates describe nothing
    day_start = ctx.today.isoformat() + "T00:00:00"
    if any(p["created_ts"] < day_start for p in store.plates()):
        store.reset_plates()
    if store.plate_count() == 0:
        seed_demo(ctx, store)


# ---- Business Central ----------------------------------------------------------------------

def import_rows(store: WarehouseStore, plates: list[dict], lines: list[dict]) -> int:
    """Rebuild the plates from Business Central when Takt's own store has none (a new or
    restored store). Business Central is then as Takt last left it."""
    if store.plate_count() or not plates:
        return 0
    def text(value) -> str:
        return str(value or "").replace("_x0020_", " ").strip()

    by_plate: dict[str, list[dict]] = {}
    for r in lines:
        expiry = str(r.get("expirationDate") or "")[:10]
        if float(r.get("quantityBase") or 0) > 0:
            by_plate.setdefault(text(r.get("plateNo")), []).append({
                "item_no": text(r.get("itemNo")), "lot_no": text(r.get("lotNo")), "serial_no": text(r.get("serialNo")),
                "qty": float(r.get("quantityBase") or 0), "expiry": "" if expiry.startswith("0001") else expiry})
    highest = 0
    rows = []
    for r in plates:
        no = text(r.get("no"))
        rows.append({"no": no, "kind": text(r.get("kind")).lower() or "pallet",
                     "status": text(r.get("status")).lower() or "stored", "bin": text(r.get("binCode")),
                     "parent": text(r.get("parentNo")), "document_no": text(r.get("sourceNo")),
                     "source_type": text(r.get("sourceType")).lower(), "badge": text(r.get("createdBy")),
                     "dirty": 0, "lines": by_plate.get(no, []), "event": "taken back from Business Central"})
        digits = "".join(ch for ch in no if ch.isdigit())
        if digits and len(digits) < 12:
            highest = max(highest, int(digits))
    store.seed_plates(rows)
    store.set_counter("plate", highest)  # new numbers go on from the last one used
    return len(rows)


def sync_payload(store: WarehouseStore, limit: int = 40) -> tuple[list[dict], str]:
    """The plates Business Central has not seen in their present state, as one syncPlates body."""
    batch = store.plates(dirty=True)[:limit]
    return batch, json.dumps([plate_engine.payload(store, p) for p in batch], separators=(",", ":"))


def overview(ctx: Ctx, store: WarehouseStore, status: str = "", q: str = "") -> dict:
    """The Plates tab: every live plate, what does not agree with the bins, and what Business
    Central has not been told yet."""
    every = store.plates()
    counts: dict[str, int] = {}
    for p in every:
        counts[p["status"]] = counts.get(p["status"], 0) + 1
    want = tuple(s for s in status.split(",") if s) or plate_engine.LIVE + ("missing",)
    key = q.strip().upper()
    rows = []
    for p in every:
        if p["status"] not in want:
            continue
        row = plate_engine.summary(ctx, store, p)
        if key and key not in " ".join([row["no"], row["bin"], row["document_no"], *row["items"]]).upper():
            continue
        rows.append(row)
    order = {s: n for n, s in enumerate(("missing", "open", "staged", "stored", "new", "shipped", "closed"))}
    rows.sort(key=lambda r: (order.get(r["status"], 9), r["bin"], r["no"]))
    return {"plates": rows[:400], "total": len(rows), "counts": counts, "drift": plate_engine.drift(ctx, store),
            "unsynced": sum(1 for p in every if p["dirty"]), "is_bc": ctx.snap.source == "bc",
            "sscc": bool(plate_engine.gs1_prefix(ctx)), "kinds": list(plate_engine.KINDS)}

