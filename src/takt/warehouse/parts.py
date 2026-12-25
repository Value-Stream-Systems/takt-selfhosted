"""What was really done for a task, as parts.

A task is one Business Central line: take this much of this item from this bin
(and this lot). The floor does not always agree. The lot on the shelf is another
one, half of it came from the bin next door, or the picker took a case where the
line said pieces. So a task is confirmed as one or more parts, each with its own
quantity, bin, lot or serial number and unit. One part that matches the line is
the ordinary case and registers exactly as before.

Business Central still decides which lot a pick asks for (FEFO, expiration,
the order's own tracking) when it creates the pick. Takt shows that choice,
lets a scan confirm or replace it, and registers what was scanned.
"""
from __future__ import annotations

import json
from datetime import date
from typing import Optional

from . import plates as plate_engine
from .context import Ctx
from .models import LotStock

_EPS = 1e-9
_NO_TAKE = ("receive", "ship", "adjust", "qc", "blocked")  # bins a worker cannot take stock for an order from
_MOVES = ("putaway", "replen", "move")
_LOTS_SHOWN = 50  # a bin of serial numbers can hold hundreds; the handheld lists the first to go


class PartError(Exception):
    pass


def _up(value) -> str:
    return str(value or "").strip().upper()


def tracking(ctx: Ctx, item_no: str) -> str:
    """"lot", "serial", "lot+serial" or "": what Business Central requires on a warehouse line."""
    it = ctx.idx.items.get(item_no)
    return it.tracking if it else ""


def expired(ctx: Ctx, expiry: Optional[date]) -> bool:
    return expiry is not None and expiry < ctx.today


def lots_view(ctx: Ctx, bin_code: str, item_no: str) -> list[dict]:
    """Lots and serial numbers of an item in a bin, first to expire first."""
    return [{"lot": s.lot_no, "serial": s.serial_no, "qty": s.qty,
             "expiry": s.expiry.isoformat() if s.expiry else "", "blocked": s.blocked,
             "expired": expired(ctx, s.expiry)}
            for s in ctx.idx.lots_at(bin_code, item_no) if s.qty > _EPS]


def source_view(ctx: Ctx, task: dict, bin_code: str) -> dict:
    """What the handheld needs to take a task's item from this bin: how much is free there,
    the units it is held in, and its lots. Raises PartError when the bin cannot be used."""
    own = _up(bin_code) == _up(task["from_bin"])
    code = task["from_bin"] if own else next((b for b in ctx.idx.bins if _up(b) == _up(bin_code)), "")
    if not code:
        raise PartError(f"{bin_code} is not a bin")
    c = ctx.idx.content(code, task["item_no"])
    if not own:
        if task["kind"] == "putaway":
            raise PartError("A put-away is taken from the bin it was received into")
        role = ctx.idx.role(code)
        if role in _NO_TAKE:
            raise PartError(f"{code} is a {role} bin: stock cannot be taken from it for this task")
        if c is None or c.qty - c.pick_qty <= _EPS:
            raise PartError(f"No free {task['item_no']} in {code}")
    free = (c.qty - (0.0 if own else c.pick_qty)) if c is not None else 0.0
    it = ctx.idx.items.get(task["item_no"])
    base = it.base_uom if it else task.get("uom", "")
    packs = c is not None and c.uom and c.per > 1
    units: list[dict] = []
    if packs and own and task.get("bc_no") and not task.get("breakbulk") and c.loose > _EPS:
        # the bin holds cases and loose pieces: the worker says which one was taken
        first = task.get("line_uom") or base
        units = [{"uom": c.uom, "per": c.per}, {"uom": base, "per": 1.0}]
        units.sort(key=lambda u: u["uom"] != first)
    elif not own:
        # another bin holds the item its own way: cases, loose pieces or both
        units = ([{"uom": c.uom, "per": c.per}] if packs else []) \
            + ([{"uom": base, "per": 1.0}] if not packs or c.loose > _EPS else [])
    b = ctx.idx.bins.get(code)
    lots = lots_view(ctx, code, task["item_no"]) if tracking(ctx, task["item_no"]) else []
    return {"bin": code, "zone": b.zone if b else "", "own": own, "free": max(free, 0.0), "units": units,
            "lots": lots[:_LOTS_SHOWN], "lots_total": len(lots)}


def other_bins(ctx: Ctx, task: dict, limit: int = 4) -> list[dict]:
    """Other bins the item could be taken from, nearest first: shown when a bin comes up short."""
    if task["kind"] not in ("pick", "replen", "move"):
        return []
    out = []
    for c in ctx.idx.by_item.get(task["item_no"], []):
        if c.bin == task["from_bin"] or c.qty - c.pick_qty <= _EPS or ctx.idx.role(c.bin) in _NO_TAKE:
            continue
        out.append({"bin": c.bin, "free": c.qty - c.pick_qty, "role": ctx.idx.role(c.bin),
                    "metres": ctx.layout.distance(task["from_bin"], c.bin)})
    out.sort(key=lambda r: (r["role"] != "pick", r["metres"]))
    return out[:limit]


def _lot_check(ctx: Ctx, task: dict, bin_code: str, lot: str, serial: str, qty: float) -> Optional[LotStock]:
    """The scanned lot or serial must be in the bin, usable, and cover the quantity. Without lot
    data for the bin (an older connector) Business Central checks it when registering."""
    item = task["item_no"]
    here = [s for s in ctx.idx.lots_at(bin_code, item) if s.qty > _EPS]
    if not here:
        return None
    match = [s for s in here if (not lot or _up(s.lot_no) == lot) and (not serial or _up(s.serial_no) == serial)]
    what = f"Serial {serial}" if serial else f"Lot {lot}"
    if not match:
        names = sorted({s.serial_no or s.lot_no for s in here})
        more = f" and {len(names) - 5} more" if len(names) > 5 else ""
        raise PartError(f"{what} is not in {bin_code}. In this bin: {', '.join(names[:5])}{more}")
    if all(s.blocked for s in match):
        raise PartError(f"{what} is blocked in Business Central")
    it = ctx.idx.items.get(item)
    if it is not None and it.strict_expiry and all(expired(ctx, s.expiry) for s in match):
        raise PartError(f"{what} expired on {match[0].expiry:%d %b %Y} and cannot be shipped")
    have = sum(s.qty for s in match)
    if have < qty - _EPS:
        raise PartError(f"{what} has only {have:g} in {bin_code}")
    return match[0]


def normalise(ctx: Ctx, task: dict, parts: list[dict]) -> list[dict]:
    """Check the parts a worker confirmed against the task and the stock, and fill in what was
    left to the line. Raises PartError with the sentence the handheld shows."""
    kind, track = task["kind"], tracking(ctx, task["item_no"])
    it = ctx.idx.items.get(task["item_no"])
    base = it.base_uom if it else ""
    out: list[dict] = []
    serials: set[str] = set()
    for p in parts:
        qty = float(p.get("qty") or 0)
        if qty <= _EPS:
            continue
        src = source_view(ctx, task, p.get("bin") or task["from_bin"])
        bin_code = src["bin"]
        if not src["own"] and qty > src["free"] + _EPS:
            raise PartError(f"Only {src['free']:g} free in {bin_code}")
        to_bin = task["to_bin"]
        if p.get("to_bin") and _up(p["to_bin"]) != _up(task["to_bin"]):
            if kind not in _MOVES:
                raise PartError("A pick is placed in the bin the order ships from")
            to_bin = next((b for b in ctx.idx.bins if _up(b) == _up(p["to_bin"])), "")
            if not to_bin:
                raise PartError(f"{p['to_bin']} is not a bin")
            if ctx.idx.bins[to_bin].block in ("inbound", "all"):
                raise PartError(f"{to_bin} is blocked for putting stock in")
        lot = _up(p.get("lot")) or _up(task.get("lot_no"))
        serial = _up(p.get("serial")) or _up(task.get("serial_no"))
        expiry = ""
        if "lot" in track and not lot:
            raise PartError("Scan the lot number")
        if "serial" in track:
            if not serial:
                raise PartError("Scan the serial number")
            if abs(qty - 1.0) > _EPS:
                raise PartError("A serial number is one unit")
            if serial in serials:
                raise PartError(f"Serial {serial} was scanned twice")
            serials.add(serial)
        if track:
            found = _lot_check(ctx, task, bin_code, lot if "lot" in track else "", serial if "serial" in track else "", qty)
            if found is not None:
                lot = lot or _up(found.lot_no)
                expiry = found.expiry.isoformat() if found.expiry else ""
        else:
            lot, serial = "", ""
        uom = str(p.get("uom") or "").strip()
        line_unit = task.get("line_uom") or base
        if not uom and not src["own"] and src["units"] and all(u["uom"] != line_unit for u in src["units"]):
            uom = src["units"][0]["uom"]  # the other bin does not hold the line's unit at all
        if uom and uom != line_unit:
            choice = next((u for u in src["units"] if u["uom"] == uom), None)
            if choice is None:
                raise PartError(f"{task['item_no']} is not held in {uom} in {bin_code}")
            if abs(qty / choice["per"] - round(qty / choice["per"])) > 1e-6:
                raise PartError(f"{qty:g} is not a whole number of {uom}")
        else:
            uom = ""
        plate = plate_engine.norm(p.get("plate"))
        out.append({"qty": qty, "bin": bin_code, "to_bin": to_bin, "lot": lot, "serial": serial,
                    "expiry": expiry, "uom": uom, **({"plate": plate} if plate else {})})
    total = sum(p["qty"] for p in out)
    if total > task["qty"] + _EPS:
        raise PartError(f"Quantity {total:g} is more than the task quantity {task['qty']:g}")
    return out


def count_parts(ctx: Ctx, task: dict, parts: list[dict]) -> list[dict]:
    """A count of a tracked item, lot by lot or serial by serial: what was found in the bin.
    Business Central posts a count of a tracked item per lot, so one total is not enough."""
    track = tracking(ctx, task["item_no"])
    found: dict[tuple[str, str], dict] = {}
    for p in parts:
        qty = float(p.get("qty") or 0)
        if qty <= _EPS:
            continue
        lot = _up(p.get("lot")) if "lot" in track else ""
        serial = _up(p.get("serial")) if "serial" in track else ""
        if "lot" in track and not lot:
            raise PartError("Scan the lot number")
        if "serial" in track:
            if not serial:
                raise PartError("Scan the serial number")
            if abs(qty - 1.0) > _EPS:
                raise PartError("A serial number is one unit")
            if (lot, serial) in found:
                raise PartError(f"Serial {serial} was scanned twice")
        known = next((s for s in ctx.snap.lots if s.item_no == task["item_no"]
                      and (_up(s.lot_no), _up(s.serial_no)) == (lot, serial) and s.expiry), None)
        row = found.setdefault((lot, serial), {
            "qty": 0.0, "bin": task["from_bin"], "to_bin": "", "lot": lot, "serial": serial,
            "expiry": known.expiry.isoformat() if known else "", "uom": ""})
        row["qty"] += qty
    return list(found.values())


def count_variances(ctx: Ctx, task: dict, parts: list[dict]) -> list[tuple[str, float, float]]:
    """Where a lot-by-lot count differs from what Takt has in the bin: (what, expected, counted)."""
    expected: dict[tuple[str, str], float] = {}
    for s in ctx.idx.lots_at(task["from_bin"], task["item_no"]):
        if s.qty > _EPS:
            key = (_up(s.lot_no), _up(s.serial_no))
            expected[key] = expected.get(key, 0.0) + s.qty
    counted = {(p["lot"], p["serial"]): p["qty"] for p in parts}
    out = []
    for key in sorted(set(expected) | set(counted)):
        was, now = expected.get(key, 0.0), counted.get(key, 0.0)
        if abs(was - now) > _EPS:
            out.append((f"serial {key[1]}" if key[1] else f"lot {key[0]}", was, now))
    return out


def of(task: dict) -> list[dict]:
    """The parts a confirmed task was done in. A task confirmed before parts existed, or one
    with nothing to say, is a single part that follows its line."""
    raw = task.get("parts") or ""
    if raw:
        return json.loads(raw)
    if task["kind"] == "count" or task.get("qty_done", 0.0) <= _EPS:
        return []
    return [{"qty": task["qty_done"], "bin": task["from_bin"], "to_bin": task["to_bin"],
             "lot": task.get("lot_no", ""), "serial": task.get("serial_no", ""), "expiry": "", "uom": ""}]


def changes(task: dict) -> list[str]:
    """Where the confirmed parts differ from the Business Central line, in words."""
    parts = of(task)
    out: list[str] = []
    if task["kind"] == "count":
        return out  # a count has no line to differ from
    for p in parts:
        qty = f"{p['qty']:g} " if len(parts) > 1 else ""
        if p["bin"] != task["from_bin"]:
            out.append(f"{qty}from {p['bin']}")
        if p["to_bin"] != task["to_bin"]:
            out.append(f"{qty}to {p['to_bin']}")
        was, now = _up(task.get("lot_no")), _up(p.get("lot"))
        if now and now != was:
            out.append(f"{qty}lot {now}" + (f" instead of {was}" if was else ""))
        was, now = _up(task.get("serial_no")), _up(p.get("serial"))
        if now and now != was:
            out.append(f"serial {now}" + (f" instead of {was}" if was else ""))
        if p.get("uom"):
            out.append(f"{qty}taken in {p['uom']}")
    if len(parts) > 1 and not out:
        out.append(f"in {len(parts)} parts")
    return out


def differs(task: dict) -> bool:
    """Whether registering must change the Business Central line first."""
    parts = of(task)
    return len(parts) > 1 or bool(changes(task))


def handle(task: dict) -> Optional[dict]:
    """A confirmed task as the connector's registerParts action takes it. Blank means
    "as the line says"."""
    parts = of(task)
    if not parts:
        return None
    return {"take": task["bc_line"], "place": task["bc_place_line"], "parts": [
        {"qtyBase": p["qty"], "bin": p["bin"] if p["bin"] != task["from_bin"] else "",
         "toBin": p["to_bin"] if p["to_bin"] != task["to_bin"] else "",
         "lot": p.get("lot", ""), "serial": p.get("serial", ""), "uom": p.get("uom", "")}
        for p in parts]}
