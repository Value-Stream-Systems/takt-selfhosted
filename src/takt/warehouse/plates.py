"""License plates: one number for a pallet, carton or tote and everything on it.

Business Central knows what is in a bin by item (and lot). It does not know
that forty of those cases stand on one pallet that can be moved, counted or
shipped as a unit. A license plate says so. It has lines (item, lot, serial
number, quantity), the bin it is in, and optionally the plate it sits on, so
cartons can stand on a pallet.

A plate is a statement about stock that Business Central already has in the
bin, never a second stock figure. Everything a plate does goes through the
same tasks as loose stock: a part of a task can come off a plate or go into
one, and Business Central registers the task exactly as before. That is also
how a plate is kept honest: what the plates in a bin hold is compared with
what the bin holds on every load (see drift).

Statuses:
  new      a number and a label, nothing on it yet
  open     being filled on the dock; the receipt is not posted, so it is not stock yet
  stored   in a bin
  staged   picked for an order and standing in the shipping bin
  shipped  left with its order
  closed   emptied, or broken down into a pick bin
  missing  not found where it should be at a count
"""
from __future__ import annotations

import re
from typing import Optional

from .context import Ctx
from .store import WarehouseStore

_EPS = 1e-9
IN_STOCK = ("stored", "staged")
LIVE = ("new", "open", "stored", "staged")
KINDS = ("pallet", "carton", "tote")
_TAKES = ("pick", "putaway", "replen", "move")


class PlateError(Exception):
    pass


def _up(value) -> str:
    return str(value or "").strip().upper()


# ---- numbers ---------------------------------------------------------------------

def norm(code) -> str:
    """A scanned plate number as it is stored. A GS1-128 shipping label reads (00) and
    eighteen digits; the eighteen digits are the number."""
    text = re.sub(r"^\]C1", "", _up(code))
    m = re.fullmatch(r"\(00\)\s*(\d{18})", text) or re.fullmatch(r"00(\d{18})", text)
    return m.group(1) if m else text


def check_digit(digits: str) -> str:
    """GS1 mod-10 check digit for the digits before it."""
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(digits)))
    return str((10 - total % 10) % 10)


def gs1_prefix(ctx: Ctx) -> str:
    """The company prefix when it can make an SSCC: seven to ten digits."""
    prefix = re.sub(r"\D", "", ctx.settings.gs1_company_prefix or "")
    return prefix if 7 <= len(prefix) <= 10 else ""


def sscc(prefix: str, serial: int, extension: str = "0") -> str:
    """Serial shipping container code: extension digit, company prefix, serial reference
    filled to seventeen digits, check digit."""
    room = 16 - len(prefix)
    if serial >= 10 ** room:
        raise PlateError("The SSCC serial numbers for this company prefix are used up")
    body = f"{extension}{prefix}{serial:0{room}d}"
    return body + check_digit(body)


def is_sscc(no: str) -> bool:
    return bool(re.fullmatch(r"\d{18}", no)) and check_digit(no[:17]) == no[17]


def new_number(ctx: Ctx, store: WarehouseStore, shipping: bool = False) -> str:
    """A shipping plate is numbered with an SSCC when the company prefix is set; any other
    plate from Takt's own series."""
    prefix = gs1_prefix(ctx)
    if shipping and prefix:
        return sscc(prefix, store.next_number("sscc"))
    while True:
        no = f"{_up(ctx.settings.plate_prefix) or 'LP'}{store.next_number('plate'):06d}"
        if store.plate(no) is None:
            return no


# ---- plates and what is on them ---------------------------------------------------

def get(store: WarehouseStore, code) -> Optional[dict]:
    no = norm(code)
    return store.plate(no) if no else None


def need(store: WarehouseStore, code) -> dict:
    plate = get(store, code)
    if plate is None:
        raise PlateError(f"{str(code).strip() or 'That'} is not a license plate Takt knows")
    return plate


def create(ctx: Ctx, store: WarehouseStore, kind: str = "pallet", badge: str = "", document_no: str = "",
           source_type: str = "", shipping: bool = False) -> dict:
    kind = kind if kind in KINDS else "pallet"
    plate = store.add_plate(no=new_number(ctx, store, shipping), kind=kind, status="new", badge=badge,
                            document_no=document_no, source_type=source_type)
    store.add_plate_event(plate["no"], "created", badge=badge,
                          note=f"for {document_no}" if document_no else "")
    return plate


def descendants(store: WarehouseStore, no: str) -> list[dict]:
    """The plates standing on this one, and on those."""
    out: list[dict] = []
    todo = [no]
    while todo:
        for child in store.plates(parent=todo.pop()):
            out.append(child)
            todo.append(child["no"])
    return out


def lines(store: WarehouseStore, no: str, deep: bool = False) -> list[dict]:
    """What a plate holds; with deep, also what the plates standing on it hold."""
    rows = store.plate_lines(no)
    if deep:
        for child in descendants(store, no):
            rows += store.plate_lines(child["no"])
    return rows


def add(store: WarehouseStore, no: str, item_no: str, qty: float, lot: str = "", serial: str = "",
        expiry: str = "", badge: str = "", note: str = "", event: str = "added") -> None:
    lot, serial = _up(lot), _up(serial)
    have = next((r["qty"] for r in store.plate_lines(no, item_no)
                 if (r["lot_no"], r["serial_no"]) == (lot, serial)), 0.0)
    store.set_plate_line(no, item_no, lot, serial, have + qty, expiry)
    plate = store.plate(no) or {}
    store.add_plate_event(no, event, badge=badge, bin=plate.get("bin", ""), item_no=item_no, qty=qty, note=note)


def take(store: WarehouseStore, no: str, item_no: str, qty: float, lot: str = "", serial: str = "",
         badge: str = "", note: str = "", close_empty: bool = True, event: str = "taken") -> None:
    """Take a quantity of an item off a plate: from the named lot or serial number, else from
    its lots first to expire first. A plate with nothing left on it is closed."""
    lot, serial = _up(lot), _up(serial)
    rows = [r for r in store.plate_lines(no, item_no)
            if (not lot or r["lot_no"] == lot) and (not serial or r["serial_no"] == serial)]
    if sum(r["qty"] for r in rows) < qty - _EPS:
        # a plate filled before the item was tracked has lines without a lot: they still count
        rows = store.plate_lines(no, item_no)
    if sum(r["qty"] for r in rows) < qty - _EPS:
        raise PlateError(f"Plate {no} holds only {sum(r['qty'] for r in rows):g} of {item_no}")
    left = qty
    for r in sorted(rows, key=lambda r: (r["expiry"] or "9999", r["lot_no"], r["serial_no"])):
        part = min(r["qty"], left)
        if part <= _EPS:
            continue
        store.set_plate_line(no, item_no, r["lot_no"], r["serial_no"], r["qty"] - part)
        left -= part
    plate = store.plate(no) or {}
    store.add_plate_event(no, event, badge=badge, bin=plate.get("bin", ""), item_no=item_no, qty=-qty, note=note)
    if close_empty and not store.plate_lines(no) and not store.plates(parent=no):
        close(store, no, badge=badge, note="emptied")


def close(store: WarehouseStore, no: str, badge: str = "", note: str = "") -> None:
    """Nothing is on it any more. A plate that stood on another comes off it."""
    plate = store.plate(no)
    if plate is None or plate["status"] == "closed":
        return
    for r in store.plate_lines(no):
        store.set_plate_line(no, r["item_no"], r["lot_no"], r["serial_no"], 0.0)
    store.update_plate(no, status="closed", bin="", parent="")
    store.add_plate_event(no, "closed", badge=badge, bin=plate["bin"], note=note)


def set_bin(store: WarehouseStore, no: str, bin_code: str, status: str = "", **more) -> None:
    """Where a plate is; the plates standing on it are in the same place."""
    fields = {"bin": bin_code, **({"status": status} if status else {}), **more}
    store.update_plate(no, **fields)
    for child in descendants(store, no):
        store.update_plate(child["no"], **fields)


def nest(store: WarehouseStore, child_code, parent_code, badge: str = "") -> dict:
    """Stand one plate on another (a carton on a pallet), or take it off with a blank parent."""
    child = need(store, child_code)
    if not _up(parent_code):
        if child["parent"]:
            store.update_plate(child["no"], parent="")
            store.add_plate_event(child["no"], "taken off", badge=badge, bin=child["bin"], note=child["parent"])
        return store.plate(child["no"]) or child
    parent = need(store, parent_code)
    if parent["no"] == child["no"]:
        raise PlateError("A plate cannot stand on itself")
    if child["status"] not in IN_STOCK:
        raise PlateError(f"Plate {child['no']} is {child['status']}: only a plate that is in a bin can be put on another")
    if parent["no"] in {d["no"] for d in descendants(store, child["no"])}:
        raise PlateError(f"Plate {parent['no']} already stands on {child['no']}")
    if parent["status"] == "new":
        # an empty pallet takes the place, status and order of the first thing put on it
        store.update_plate(parent["no"], status=child["status"], bin=child["bin"],
                           document_no=parent["document_no"] or child["document_no"],
                           source_type=parent["source_type"] or child["source_type"])
    elif parent["status"] not in IN_STOCK:
        raise PlateError(f"Plate {parent['no']} is {parent['status']}")
    elif parent["bin"] != child["bin"]:
        raise PlateError(f"Plate {parent['no']} is in {parent['bin']}, {child['no']} in {child['bin']}: "
                         "bring them together first")
    elif (parent["document_no"] and child["document_no"] and child["status"] == "staged"
          and parent["document_no"] != child["document_no"]):
        raise PlateError(f"Plate {parent['no']} is for order {parent['document_no']}, "
                         f"{child['no']} for {child['document_no']}")
    store.update_plate(child["no"], parent=parent["no"])
    store.add_plate_event(child["no"], "put on", badge=badge, bin=child["bin"], note=parent["no"])
    return store.plate(child["no"]) or child


# ---- plates and the stock in a bin -------------------------------------------------

def held(store: WarehouseStore, bin_code: str, item_no: str) -> list[dict]:
    """What plates standing in a bin hold of an item, line by line."""
    return store.plate_stock(bin=bin_code, item_no=item_no)


def _in_bin(ctx: Ctx, bin_code: str, item_no: str, lot: str = "", serial: str = "") -> float:
    """What Takt has in a bin of an item; of one lot or serial number when the bin is tracked by it."""
    if lot or serial:
        rows = [s for s in ctx.idx.lots_at(bin_code, item_no)
                if (not lot or _up(s.lot_no) == lot) and (not serial or _up(s.serial_no) == serial)]
        if rows:
            return sum(s.qty for s in rows)
    c = ctx.idx.content(bin_code, item_no)
    return c.qty if c is not None else 0.0


def plan_takes(ctx: Ctx, store: WarehouseStore, task: dict, parts: list[dict]) -> list[dict]:
    """Which plates the parts of a task come off, checked before anything is written.

    A part that names a plate comes off that plate. A part that does not comes off the loose
    stock in the bin first; what the loose stock cannot cover comes off the plate when only one
    plate in the bin holds the item. When several do, the worker has to say which, and the task
    is refused until a plate is scanned.

    Returns one entry for each part that touches a plate: {part, plate, qty, lot, serial, whole}.
    whole: the plate was named and this part is everything on it, so the plate itself travels.
    """
    if task["kind"] not in _TAKES:
        return []
    item = task["item_no"]
    ops: list[dict] = []
    loose_left: dict[tuple, float] = {}
    plate_left: dict[tuple, float] = {}

    def left_on(row: dict) -> float:
        key = (row["plate_no"], row["lot_no"], row["serial_no"])
        return plate_left.setdefault(key, row["qty"])

    for n, p in enumerate(parts):
        bin_code, qty = p["bin"], p["qty"]
        lot, serial = _up(p.get("lot")), _up(p.get("serial"))
        rows = held(store, bin_code, item)
        if p.get("plate"):
            plate = need(store, p["plate"])
            if plate["status"] not in IN_STOCK:
                raise PlateError(f"Plate {plate['no']} is {plate['status']}: nothing can be taken from it")
            if plate["bin"] != bin_code:
                raise PlateError(f"Plate {plate['no']} is in {plate['bin']}, not in {bin_code}")
            mine = [r for r in rows if r["plate_no"] == plate["no"]]
            exact = [r for r in mine if (not lot or r["lot_no"] == lot) and (not serial or r["serial_no"] == serial)]
            use = exact if sum(left_on(r) for r in exact) >= qty - _EPS else mine
            have = sum(left_on(r) for r in use)
            if have < qty - _EPS:
                raise PlateError(f"Plate {plate['no']} holds only {have:g} of {item}")
            own = store.plate_lines(plate["no"])
            whole = (len(own) == 1 and own[0]["item_no"] == item and abs(own[0]["qty"] - qty) <= _EPS
                     and not store.plates(parent=plate["no"]))
            rest = qty
            for r in use:
                part = min(left_on(r), rest)
                plate_left[(r["plate_no"], r["lot_no"], r["serial_no"])] -= part
                rest -= part
            ops.append({"part": n, "plate": plate["no"], "qty": qty, "lot": lot, "serial": serial, "whole": whole})
            continue
        if not rows:
            continue
        tracked = [r for r in rows if (not lot or r["lot_no"] == lot) and (not serial or r["serial_no"] == serial)]
        by_lot = bool(lot or serial) and bool(tracked) and any(r["lot_no"] or r["serial_no"] for r in rows)
        use = tracked if by_lot else rows
        key = (bin_code, lot, serial) if by_lot else (bin_code, "", "")
        if key not in loose_left:
            total = _in_bin(ctx, bin_code, item, *(key[1:] if by_lot else ("", "")))
            loose_left[key] = max(total - sum(r["qty"] for r in use), 0.0)
        from_loose = min(loose_left[key], qty)
        loose_left[key] -= from_loose
        rest = qty - from_loose
        if rest <= _EPS:
            continue
        names = sorted({r["plate_no"] for r in use if left_on(r) > _EPS})
        if len(names) != 1:
            if not names:
                continue  # more was taken than Takt has in the bin: the task itself answers for that
            raise PlateError(f"{rest:g} of {item} in {bin_code} is on plates {', '.join(names[:4])}"
                             f"{' and more' if len(names) > 4 else ''}: scan the plate you take from")
        mine = [r for r in use if r["plate_no"] == names[0]]
        rest = min(rest, sum(left_on(r) for r in mine))
        taken = rest
        for r in mine:
            part = min(left_on(r), rest)
            plate_left[(r["plate_no"], r["lot_no"], r["serial_no"])] -= part
            rest -= part
        ops.append({"part": n, "plate": names[0], "qty": taken, "lot": lot if by_lot else "",
                    "serial": serial if by_lot else "", "whole": False})
    return ops


def check_into(store: WarehouseStore, task: dict, code) -> dict:
    """The plate a pick is put into: an empty one, or one already being filled for this order."""
    plate = need(store, code)
    if task["kind"] != "pick":
        raise PlateError("Only a pick is put into a shipping plate")
    if plate["status"] not in ("new", "staged"):
        raise PlateError(f"Plate {plate['no']} is {plate['status']}: pick into an empty plate, "
                         "or one already started for this order")
    if plate["status"] == "staged" and plate["document_no"] and plate["document_no"] != task["document_no"]:
        raise PlateError(f"Plate {plate['no']} is for order {plate['document_no']}, this pick for {task['document_no']}")
    return plate


def apply_takes(ctx: Ctx, store: WarehouseStore, task: dict, parts: list[dict], ops: list[dict],
                into: str = "", badge: str = "") -> None:
    """Carry out what plan_takes decided, and fill the shipping plate a pick was put into."""
    kind = task["kind"]
    whole_parts: set[int] = set()
    for op in ops:
        p = parts[op["part"]]
        what = f"{kind} {task['document_no'] or task['id']}".strip()
        if not op["whole"]:
            take(store, op["plate"], task["item_no"], op["qty"], op["lot"], op["serial"], badge=badge, note=what)
            continue
        whole_parts.add(op["part"])
        if kind == "pick":
            # the pallet itself goes to shipping: it is the shipping plate, no re-labelling
            set_bin(store, op["plate"], p["to_bin"], status="staged", document_no=task["document_no"],
                    source_type="sales")
            store.add_plate_event(op["plate"], "picked whole", badge=badge, bin=p["to_bin"],
                                  item_no=task["item_no"], qty=op["qty"], note=task["document_no"])
            if into:
                nest(store, op["plate"], into, badge=badge)
        elif ctx.idx.role(p["to_bin"]) == "pick":
            close(store, op["plate"], badge=badge, note=f"broken down into pick bin {p['to_bin']}")
        else:
            set_bin(store, op["plate"], p["to_bin"])
            store.add_plate_event(op["plate"], "moved", badge=badge, bin=p["to_bin"], note=f"from {p['bin']}")
    if into and kind == "pick":
        target = need(store, into)
        filled = False
        for n, p in enumerate(parts):
            if n in whole_parts or p["qty"] <= _EPS:
                continue
            add(store, target["no"], task["item_no"], p["qty"], p.get("lot", ""), p.get("serial", ""),
                p.get("expiry", ""), badge=badge, note=task["document_no"], event="picked into")
            filled = True
        if filled or whole_parts:
            set_bin(store, target["no"], task["to_bin"], status="staged",
                    document_no=target["document_no"] or task["document_no"], source_type="sales")


# ---- counting by plate --------------------------------------------------------------

def plan_count(ctx: Ctx, store: WarehouseStore, task: dict, seen: list[str]) -> dict:
    """A count where the worker says which plates are in the bin instead of counting what is on
    them. Returns the lines those plates hold of the item, and what to do about plates that were
    expected and not seen, or seen and expected elsewhere."""
    item, bin_code = task["item_no"], task["from_bin"]
    expected = {r["plate_no"] for r in held(store, bin_code, item)}
    found: list[dict] = []
    rows: list[dict] = []
    names: list[str] = []
    for code in seen:
        plate = need(store, code)
        if plate["no"] in names:
            continue
        names.append(plate["no"])
        mine = store.plate_lines(plate["no"], item)
        if plate["no"] not in expected:
            if plate["status"] not in IN_STOCK + ("missing",):
                raise PlateError(f"Plate {plate['no']} is {plate['status']}: it should not be in a bin")
            if not mine:
                raise PlateError(f"Plate {plate['no']} does not hold {item}")
            found.append(plate)
        rows += mine
    return {"lines": rows, "seen": names, "found": found,
            "missing": sorted(expected - set(names))}


def apply_count(store: WarehouseStore, task: dict, plan: dict, badge: str = "") -> None:
    bin_code = task["from_bin"]
    for plate in plan["found"]:
        was = plate["bin"] or plate["status"]
        set_bin(store, plate["no"], bin_code, status="stored" if plate["status"] == "missing" else "")
        store.add_plate_event(plate["no"], "found at count", badge=badge, bin=bin_code, note=f"was {was}")
        store.add_exception("plate_found", bin=bin_code, item_no=task["item_no"], task_id=task["id"], badge=badge,
                            note=f"plate {plate['no']} found in {bin_code}, Takt had it in {was}")
    for no in plan["missing"]:
        store.update_plate(no, status="missing")
        store.add_plate_event(no, "not found at count", badge=badge, bin=bin_code)
        store.add_exception("plate_missing", bin=bin_code, item_no=task["item_no"], task_id=task["id"], badge=badge,
                            note=f"plate {no} was not in {bin_code}")


# ---- receiving onto a plate ----------------------------------------------------------

def receive_onto(ctx: Ctx, store: WarehouseStore, code, document_no: str, source_type: str, item_no: str,
                 qty: float, lot: str = "", serial: str = "", expiry: str = "", badge: str = "") -> dict:
    """Put a dock count on a plate. The plate is open until the receipt is posted: only then is
    what it holds stock that can be moved."""
    plate = need(store, code)
    if plate["status"] not in ("new", "open"):
        raise PlateError(f"Plate {plate['no']} is {plate['status']}: receive onto a new plate")
    if plate["status"] == "open" and plate["document_no"] != document_no:
        raise PlateError(f"Plate {plate['no']} is being filled for {plate['document_no']}")
    if plate["status"] == "new":
        store.update_plate(plate["no"], status="open", bin=ctx.snap.receipt_bin, document_no=document_no,
                           source_type=source_type)
    add(store, plate["no"], item_no, qty, lot, serial, expiry, badge=badge, note=document_no, event="received onto")
    return store.plate(plate["no"]) or plate


def receive_undo(store: WarehouseStore, row: dict, badge: str = "") -> None:
    """A dock count was removed: it comes off its plate again."""
    no = row.get("plate_no") or ""
    plate = store.plate(no) if no else None
    if plate is None or plate["status"] != "open":
        return
    take(store, no, row["item_no"], row["qty"], row["lot_no"], row["serial_no"], badge=badge,
         note="count removed", close_empty=False, event="count removed")
    if not store.plate_lines(no):
        store.update_plate(no, status="new", bin="", document_no="", source_type="")


def receipts_posted(store: WarehouseStore, plate_nos: set[str]) -> int:
    """After a receipt is posted: a plate with nothing unposted on it is stock in the receiving bin."""
    waiting = {r["plate_no"] for r in store.receipts(posted=False) if r["plate_no"]}
    done = 0
    for no in sorted(plate_nos - waiting - {""}):
        plate = store.plate(no)
        if plate is not None and plate["status"] == "open":
            store.update_plate(no, status="stored")
            store.add_plate_event(no, "received", bin=plate["bin"], note=plate["document_no"])
            done += 1
    return done


# ---- what the screens show ------------------------------------------------------------

def _line_view(ctx: Ctx, r: dict) -> dict:
    it = ctx.idx.items.get(r["item_no"])
    return {"plate_no": r["plate_no"], "item_no": r["item_no"], "description": it.description if it else "",
            "uom": it.base_uom if it else "", "qty": r["qty"], "lot": r["lot_no"], "serial": r["serial_no"],
            "expiry": r["expiry"]}


def summary(ctx: Ctx, store: WarehouseStore, plate: dict) -> dict:
    """One row for a list: what it is, where, and what is on it in a few words."""
    rows = lines(store, plate["no"], deep=True)
    items = sorted({r["item_no"] for r in rows})
    on_it = len(store.plates(parent=plate["no"]))
    return {
        "no": plate["no"], "kind": plate["kind"], "status": plate["status"], "bin": plate["bin"],
        "parent": plate["parent"], "document_no": plate["document_no"], "source_type": plate["source_type"],
        "sscc": is_sscc(plate["no"]), "lines": len(rows), "qty": sum(r["qty"] for r in rows),
        "items": items[:3], "item_count": len(items), "plates_on_it": on_it,
        "what": (f"{items[0]}" if len(items) == 1 else f"{len(items)} items" if items else "empty")
                + (f", {on_it} plate{'s' if on_it != 1 else ''} on it" if on_it else ""),
        "updated_ts": plate["updated_ts"], "created_ts": plate["created_ts"], "synced": not plate["dirty"],
    }


def view(ctx: Ctx, store: WarehouseStore, code) -> Optional[dict]:
    """Everything about one plate: lines, the plates on it, where it has been."""
    plate = get(store, code)
    if plate is None:
        return None
    role = ctx.idx.role(plate["bin"]) if plate["bin"] in ctx.idx.bins else ""
    b = ctx.idx.bins.get(plate["bin"])
    return {
        **summary(ctx, store, plate), "zone": b.zone if b else "", "role": role,
        "rows": [_line_view(ctx, r) for r in store.plate_lines(plate["no"])],
        "children": [{**summary(ctx, store, c), "rows": [_line_view(ctx, r) for r in store.plate_lines(c["no"])]}
                     for c in descendants(store, plate["no"])],
        "events": [{"ts": e["ts"], "kind": e["kind"], "badge": e["badge"], "bin": e["bin"], "item_no": e["item_no"],
                    "qty": e["qty"], "note": e["note"]} for e in store.plate_events(plate["no"])],
    }


def in_bin(ctx: Ctx, store: WarehouseStore, bin_code: str) -> list[dict]:
    return [summary(ctx, store, p) for p in store.plates(statuses=IN_STOCK + ("open",), bin=bin_code)]


def drift(ctx: Ctx, store: WarehouseStore) -> list[dict]:
    """Where the plates in a bin hold more of an item than the bin does. Somebody moved or
    adjusted that stock without the plate, and the plate is now wrong."""
    totals: dict[tuple[str, str], dict] = {}
    for r in store.plate_stock():
        t = totals.setdefault((r["bin"], r["item_no"]), {"qty": 0.0, "plates": set()})
        t["qty"] += r["qty"]
        t["plates"].add(r["plate_no"])
    out = []
    for (bin_code, item), t in sorted(totals.items()):
        if bin_code not in ctx.idx.bins:
            out.append({"bin": bin_code, "item_no": item, "on_plates": t["qty"], "in_bin": 0.0,
                        "plates": sorted(t["plates"]), "why": f"{bin_code or 'no bin'} is not a bin at this location"})
            continue
        have = _in_bin(ctx, bin_code, item)
        if t["qty"] > have + 1e-6:
            out.append({"bin": bin_code, "item_no": item, "on_plates": t["qty"], "in_bin": have,
                        "plates": sorted(t["plates"]),
                        "why": f"plates hold {t['qty']:g}, the bin holds {have:g}"})
    return out


def label(ctx: Ctx, store: WarehouseStore, code) -> Optional[dict]:
    """What a plate's label says. The barcode is the plate number; an SSCC is printed as GS1-128
    with application identifier 00."""
    v = view(ctx, store, code)
    if v is None:
        return None
    rows = v["rows"] + [r for c in v["children"] for r in c["rows"]]
    head = next((o for o in ctx.snap.outbound if o.document_no == v["document_no"]), None) if v["document_no"] else None
    return {
        "no": v["no"], "kind": v["kind"], "status": v["status"], "bin": v["bin"], "sscc": v["sscc"],
        "barcode": f"(00){v['no']}" if v["sscc"] else v["no"],
        "human": f"(00) {v['no'][0]} {v['no'][1:17]} {v['no'][17]}" if v["sscc"] else v["no"],
        "document_no": v["document_no"], "source_type": v["source_type"],
        "ship_to": (head.ship_to_name or head.customer) if head else "",
        "ship_to_city": ", ".join(x for x in ((head.ship_to_city, head.ship_to_region) if head else ()) if x),
        "carrier": head.carrier if head else "", "location": ctx.snap.location,
        "rows": rows[:12], "more": max(len(rows) - 12, 0), "qty": sum(r["qty"] for r in rows),
        "plates_on_it": len(v["children"]), "printed": ctx.now.strftime("%Y-%m-%d %H:%M"),
    }


def payload(store: WarehouseStore, plate: dict) -> dict:
    """A plate as the connector's syncPlates action takes it."""
    return {
        "no": plate["no"], "kind": plate["kind"], "status": plate["status"], "bin": plate["bin"],
        "parent": plate["parent"], "sourceType": plate["source_type"], "sourceNo": plate["document_no"],
        "createdBy": plate["badge"], "createdAt": plate["created_ts"], "updatedAt": plate["updated_ts"],
        "lines": [{"item": r["item_no"], "lot": r["lot_no"], "serial": r["serial_no"], "expiry": r["expiry"],
                   "qtyBase": r["qty"]} for r in store.plate_lines(plate["no"])],
    }
