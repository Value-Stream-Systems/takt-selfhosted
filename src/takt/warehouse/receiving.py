"""Receiving: count what comes off the truck against its order, then post it.

Business Central receives through a warehouse receipt: Qty. to Receive on each
line, item tracking for lots and serial numbers, Post Receipt, and the put-away
is created. Three kinds of document arrive that way: a purchase order, a
transfer order from another location (for what that location has shipped) and
a sales return order. Takt keeps the counting on the handheld. A worker opens
the order, counts each line (scanning the lot or serial numbers and the
expiration date where the item asks for them), and the supervisor posts the
receipt from the control tower after seeing what will be sent.

Lot and serial numbers may already be on the line in Business Central. On a
purchase order or a return they were entered ahead of the delivery, and are
what the dock is told to expect: scanning one confirms it, and a different
number replaces it once the worker has said so. On a transfer they were posted
when the other location shipped, so they can only be confirmed.

Counts live in Takt's store until they are posted. More than the order has
outstanding is refused: an over-receipt is a purchasing decision, not a count.
"""
from __future__ import annotations

from datetime import date
from typing import Optional

from . import plates as plate_engine
from .context import Ctx
from .models import BinContent, ExpectedLot, InboundLine, LotStock
from .store import WarehouseStore
from .tasks import P_PUTAWAY, reserve, units

_EPS = 1e-9
KINDS = ("purchase", "transfer", "return")
LABEL = {"purchase": "Purchase order", "transfer": "Transfer order", "return": "Sales return"}


class ReceivingError(Exception):
    pass


def _up(value) -> str:
    return str(value or "").strip().upper()


def _name(line_or_kind) -> str:
    kind = line_or_kind if isinstance(line_or_kind, str) else line_or_kind.source_type
    return LABEL.get(kind, LABEL["purchase"]).lower()


def _lines(ctx: Ctx, document_no: str, source: str = "") -> list[InboundLine]:
    """What can be received on one order. Two kinds of document may share a number; then the
    kind says which, and without it the purchase order is meant."""
    key = _up(document_no)
    rows = [i for i in ctx.snap.inbound if _up(i.document_no) == key and i.to_receive > _EPS]
    kinds = {i.source_type for i in rows}
    kind = source if source in kinds else next((k for k in KINDS if k in kinds), "")
    return sorted((i for i in rows if i.source_type == kind), key=lambda i: i.line_no)


def _counted(store: WarehouseStore) -> dict[tuple[str, str, int], list[dict]]:
    out: dict[tuple[str, str, int], list[dict]] = {}
    for r in store.receipts(posted=False):
        out.setdefault((r["source_type"], r["document_no"], r["line_no"]), []).append(r)
    return out


def _key(line: InboundLine) -> tuple[str, str, int]:
    return (line.source_type, line.document_no, line.line_no)


def tracking(ctx: Ctx, line: InboundLine) -> str:
    """lot | serial | lot+serial: what must be scanned for this line. The item's tracking code
    says so for a purchase or a return; numbers already on the line say so for any of them."""
    it = ctx.idx.items.get(line.item_no)
    asked = {"purchase": it.receipt_tracking, "return": it.return_tracking}.get(line.source_type, "") if it else ""
    kinds = {k for k in asked.split("+") if k}
    kinds |= {"lot" for e in line.expected_lots if e.lot_no} | {"serial" for e in line.expected_lots if e.serial_no}
    return "+".join(k for k in ("lot", "serial") if k in kinds)


def _expected(line: InboundLine, lot: str, serial: str) -> Optional[ExpectedLot]:
    return next((e for e in line.expected_lots if _up(e.lot_no) == lot and _up(e.serial_no) == serial), None)


def _said(e) -> str:
    """'lot L1' or 'serial S1', from an expected lot or a counted row."""
    lot = e.lot_no if isinstance(e, ExpectedLot) else e.get("lot_no", e.get("lot", ""))
    serial = e.serial_no if isinstance(e, ExpectedLot) else e.get("serial_no", e.get("serial", ""))
    return f"serial {serial}" if serial else f"lot {lot}"


def _line_view(ctx: Ctx, line: InboundLine, counts: list[dict]) -> dict:
    it = ctx.idx.items.get(line.item_no)
    done = sum(c["qty"] for c in counts)
    track = tracking(ctx, line)

    def got(e: ExpectedLot) -> float:
        return sum(c["qty"] for c in counts if _up(c["lot_no"]) == _up(e.lot_no) and _up(c["serial_no"]) == _up(e.serial_no))

    return {
        "line_no": line.line_no, "item_no": line.item_no,
        "description": line.description or (it.description if it else ""),
        "uom": it.base_uom if it else "", "pack_uom": line.uom, "pack_qty": line.per if line.uom else 0.0,
        "expected": line.to_receive, "counted": done, "remaining": max(line.to_receive - done, 0.0),
        "tracking": track, "expiry_dates": bool(it and it.expiry_dates and line.source_type != "transfer"),
        "expiry_entry": bool(it and it.expiry_entry and line.source_type != "transfer"),
        # numbers Business Central already has on the line; on a transfer no other can arrive
        "expected_lots": [{"lot": e.lot_no, "serial": e.serial_no, "qty": e.qty, "counted": got(e),
                           "expiry": e.expiry.isoformat() if e.expiry else ""} for e in line.expected_lots],
        "lots_fixed": line.source_type == "transfer",
        "counts": [{"id": c["id"], "qty": c["qty"], "lot": c["lot_no"], "serial": c["serial_no"],
                    "expiry": c["expiry"], "badge": c["badge"], "ts": c["ts"], "plate": c["plate_no"],
                    "unexpected": bool(line.expected_lots and (c["lot_no"] or c["serial_no"])
                                       and _expected(line, _up(c["lot_no"]), _up(c["serial_no"])) is None)}
                   for c in counts],
    }


def documents(ctx: Ctx, store: WarehouseStore) -> list[dict]:
    """Orders with something to receive here, the ones being counted first."""
    counted = _counted(store)
    docs: dict[tuple[str, str], dict] = {}
    for i in ctx.snap.inbound:
        if i.to_receive <= _EPS:
            continue  # a transfer the other location has not shipped yet
        d = docs.setdefault((i.source_type, i.document_no), {
            "document_no": i.document_no, "source": i.source_type, "source_label": LABEL.get(i.source_type, ""),
            "vendor": i.vendor_name or i.vendor, "expected": i.expected.isoformat(),
            "lines": 0, "qty": 0.0, "counted_lines": 0, "counted": 0.0, "receipt_no": "", "released": True,
        })
        mine = counted.get(_key(i), [])
        d["lines"] += 1
        d["qty"] += i.to_receive
        d["counted"] += sum(c["qty"] for c in mine)
        d["counted_lines"] += 1 if mine else 0
        d["expected"] = min(d["expected"], i.expected.isoformat())
        d["receipt_no"] = d["receipt_no"] or i.receipt_no
        d["released"] = d["released"] and i.released
    today = ctx.today.isoformat()
    for d in docs.values():
        d["late"] = d["expected"] < today
    return sorted(docs.values(), key=lambda d: (d["counted_lines"] == 0, d["expected"], d["document_no"]))


def document(ctx: Ctx, store: WarehouseStore, document_no: str, source: str = "") -> Optional[dict]:
    lines = _lines(ctx, document_no, source)
    if not lines:
        return None
    counted = _counted(store)
    head = next(d for d in documents(ctx, store)
                if (d["source"], d["document_no"]) == (lines[0].source_type, lines[0].document_no))
    # the plates being filled for this order, so the next count can go onto one of them
    plates = [plate_engine.summary(ctx, store, p) for p in store.plates(statuses=("open",))
              if (p["source_type"], p["document_no"]) == (lines[0].source_type, lines[0].document_no)]
    return {**head, "rows": [_line_view(ctx, i, counted.get(_key(i), [])) for i in lines], "plates": plates}


def add_count(
    ctx: Ctx, store: WarehouseStore, badge: str, document_no: str, qty: float, line_no: int = 0,
    item_no: str = "", lot: str = "", serial: str = "", expiry: str = "", source: str = "",
    other_lot: bool = False, plate_no: str = "",
) -> dict:
    """Record a count against an order line. The line is named, or found from the item scanned.
    other_lot: the worker has confirmed a lot or serial number the order did not expect.
    plate_no: the license plate (pallet) the counted stock was put on."""
    lines = _lines(ctx, document_no, source)
    if not lines:
        raise ReceivingError(f"{LABEL.get(source, 'Order')} {document_no} has nothing to receive here")
    counted = _counted(store)
    what = f"{_name(lines[0])} {lines[0].document_no}"

    def remaining(i: InboundLine) -> float:
        return i.to_receive - sum(c["qty"] for c in counted.get(_key(i), []))

    if line_no:
        line = next((i for i in lines if i.line_no == line_no), None)
    else:
        mine = [i for i in lines if _up(i.item_no) == _up(item_no)]
        if not mine:
            raise ReceivingError(f"{item_no or 'That item'} is not on {what}")
        line = next((i for i in mine if remaining(i) >= qty - _EPS), None) or next(
            (i for i in mine if remaining(i) > _EPS), mine[0])
    if line is None:
        raise ReceivingError(f"That line is not on the {_name(lines[0])}")
    if not line.released:
        raise ReceivingError(f"{what[0].upper()}{what[1:]} is not released in Business Central")
    if qty <= _EPS:
        raise ReceivingError("Enter a quantity")
    left = remaining(line)
    if qty > left + _EPS:
        short = "in transit" if line.source_type == "transfer" else "outstanding"
        raise ReceivingError(f"{qty:g} counted, but only {max(left, 0):g} of {line.item_no} is {short} on the order")

    it = ctx.idx.items.get(line.item_no)
    track = tracking(ctx, line)
    lot, serial = (_up(lot) if "lot" in track else ""), (_up(serial) if "serial" in track else "")
    if "lot" in track and not lot:
        raise ReceivingError("Scan or enter the lot number")
    if "serial" in track:
        if not serial:
            raise ReceivingError("Scan the serial number")
        if abs(qty - 1.0) > _EPS:
            raise ReceivingError("A serial number is one unit")
        if any(_up(c["serial_no"]) == serial for c in store.receipts(posted=False) if c["item_no"] == line.item_no):
            raise ReceivingError(f"Serial {serial} was already counted")
        if any(_up(s.serial_no) == serial for s in ctx.snap.lots if s.item_no == line.item_no and s.qty > _EPS):
            raise ReceivingError(f"Serial {serial} is already in stock")

    known = _expected(line, lot, serial) if track else None
    said = f"serial {serial}" if serial else f"lot {lot}"
    if track and line.expected_lots and known is None:
        listed = ", ".join(_said(e) for e in line.expected_lots[:6])
        if line.source_type == "transfer":
            # the lots of a transfer were posted when it was shipped: nothing else can be on the truck
            raise ReceivingError(f"{said[0].upper()}{said[1:]} was not shipped on {what}. In transit: {listed}")
        if not other_lot:
            raise ReceivingError(f"{said[0].upper()}{said[1:]} is not what {what} expects ({listed}). "
                                 "Scan it again to receive it instead")
    if known is not None and line.source_type == "transfer":
        already = sum(c["qty"] for c in counted.get(_key(line), [])
                      if _up(c["lot_no"]) == lot and _up(c["serial_no"]) == serial)
        if qty > known.qty - already + _EPS:
            raise ReceivingError(f"Only {max(known.qty - already, 0):g} of {said} is in transit on {what}")

    when = ""
    dated = track and it is not None and it.expiry_dates and line.source_type != "transfer"
    if dated and expiry:
        try:
            when = date.fromisoformat(expiry.strip()[:10]).isoformat()
        except ValueError:
            raise ReceivingError("The expiration date must be a date")
    if known is not None and known.expiry and not when:
        when = known.expiry.isoformat()  # the date Business Central already has for it
    if dated and it.expiry_entry and not when:
        in_stock = any(s.expiry for s in ctx.snap.lots if s.item_no == line.item_no and _up(s.lot_no) == lot and lot)
        if not in_stock:
            raise ReceivingError("Enter the expiration date")
    plate = ""
    if plate_no:
        try:
            plate = plate_engine.receive_onto(ctx, store, plate_no, line.document_no, line.source_type, line.item_no,
                                              qty, lot, serial, when, badge=badge)["no"]
        except plate_engine.PlateError as e:
            raise ReceivingError(str(e))
    return store.add_receipt(badge=badge, document_no=line.document_no, line_no=line.line_no, item_no=line.item_no,
                             qty=qty, lot_no=lot, serial_no=serial, expiry=when, source_type=line.source_type,
                             plate_no=plate)


def remove_count(store: WarehouseStore, count_id: str, badge: str = "") -> bool:
    """Take back a count that is not posted yet; what it put on a plate comes off again."""
    row = store.receipt(count_id)
    if row is None or row["posted"]:
        return False
    plate_engine.receive_undo(store, row, badge=badge)
    return store.delete_receipt(count_id)


def mark_posted(store: WarehouseStore, ids: list[str]) -> None:
    """Counts that Business Central has received. A plate with nothing left to post is now
    stock in the receiving bin and can be put away."""
    rows = [r for r in (store.receipt(i) for i in ids) if r is not None]
    store.mark_receipts(ids)
    plate_engine.receipts_posted(store, {r["plate_no"] for r in rows})


def _differences(line: Optional[InboundLine], tracked: list[dict]) -> list[str]:
    """What the dock counted that the order did not expect, for the supervisor to see before
    posting. Posting writes the dock's numbers; expected numbers that did not arrive give way."""
    if line is None or not line.expected_lots or not tracked:
        return []
    other = [t for t in tracked if _expected(line, _up(t["lot"]), _up(t["serial"])) is None]
    if not other:
        return []
    arrived = {(_up(t["lot"]), _up(t["serial"])) for t in tracked}
    missed = [e for e in line.expected_lots if (_up(e.lot_no), _up(e.serial_no)) not in arrived]
    got = ", ".join(_said(t) + ("" if t["serial"] else f" × {t['qtyBase']:g}") for t in other)
    out = f"{line.item_no}: {got} not expected"
    if missed:
        out += " (the order has " + ", ".join(
            _said(e) + ("" if e.serial_no else f" × {e.qty:g}") for e in missed[:6]) + ")"
    return [out]


def waiting(ctx: Ctx, store: WarehouseStore) -> list[dict]:
    """Counted and not yet posted, one entry for each order: what posting would send."""
    by_doc: dict[tuple[str, str], dict] = {}
    for r in store.receipts(posted=False):
        d = by_doc.setdefault((r["source_type"], r["document_no"]), {
            "document_no": r["document_no"], "source": r["source_type"], "lines": {}, "ids": [], "qty": 0.0})
        line = d["lines"].setdefault(r["line_no"], {"line_no": r["line_no"], "item_no": r["item_no"], "qty": 0.0,
                                                    "tracking": {}})
        line["qty"] += r["qty"]
        d["qty"] += r["qty"]
        d["ids"].append(r["id"])
        if r["lot_no"] or r["serial_no"]:
            t = line["tracking"].setdefault((r["lot_no"], r["serial_no"]), {
                "lot": r["lot_no"], "serial": r["serial_no"], "expiry": r["expiry"], "qtyBase": 0.0})
            t["qtyBase"] += r["qty"]
            t["expiry"] = t["expiry"] or r["expiry"]
    by_line = {_key(i): i for i in ctx.snap.inbound}
    out = []
    for (kind, no), d in by_doc.items():
        lines, notes = [], []
        for _, ln in sorted(d["lines"].items()):
            tracked = list(ln["tracking"].values())
            lines.append({**ln, "tracking": tracked})
            notes += _differences(by_line.get((kind, no, ln["line_no"])), tracked)
        head = next((i for i in ctx.snap.inbound if (i.source_type, i.document_no) == (kind, no)), None)
        out.append({"document_no": no, "source": kind, "source_label": LABEL.get(kind, ""),
                    "vendor": (head.vendor_name or head.vendor) if head else "",
                    "receipt_no": head.receipt_no if head else "", "lines": lines, "ids": d["ids"], "qty": d["qty"],
                    "notes": notes})
    return sorted(out, key=lambda d: (d["document_no"], d["source"]))


# ---- the demo warehouse: there is no Business Central to post to ---------------------

def _arrive(ctx: Ctx, row: dict) -> None:
    """Put a counted quantity in the receiving bin and take it off the order."""
    bin_code = ctx.snap.receipt_bin
    c = ctx.idx.content(bin_code, row["item_no"])
    if c is None:
        c = BinContent(bin=bin_code, item_no=row["item_no"])
        ctx.snap.contents.append(c)
        ctx.idx.by_bin.setdefault(bin_code, []).append(c)
        ctx.idx.by_item.setdefault(row["item_no"], []).append(c)
    c.qty += row["qty"]
    c.last_inbound = ctx.today
    if row["lot_no"] or row["serial_no"]:
        ctx.snap.lots.append(LotStock(
            bin=bin_code, item_no=row["item_no"], lot_no=row["lot_no"], serial_no=row["serial_no"], qty=row["qty"],
            expiry=date.fromisoformat(row["expiry"]) if row["expiry"] else None))
    for i in ctx.snap.inbound:
        if _key(i) == (row["source_type"], row["document_no"], row["line_no"]):
            i.qty = max(i.qty - row["qty"], 0.0)
            if i.receivable is not None:
                i.receivable = max(i.receivable - row["qty"], 0.0)
            # what arrived is no longer expected
            for e in i.expected_lots:
                if (_up(e.lot_no), _up(e.serial_no)) == (_up(row["lot_no"]), _up(row["serial_no"])):
                    e.qty = max(e.qty - row["qty"], 0.0)
            # and a number that was expected gives way to one that came instead, the last first
            over = sum(e.qty for e in i.expected_lots) - i.to_receive
            for e in reversed(i.expected_lots):
                cut = min(e.qty, max(over, 0.0))
                e.qty -= cut
                over -= cut
            i.expected_lots = [e for e in i.expected_lots if e.qty > _EPS]
    ctx.snap.inbound = [i for i in ctx.snap.inbound if i.qty > _EPS]


def apply_posted(ctx: Ctx, store: WarehouseStore) -> None:
    """Demo only: the demo warehouse is rebuilt on every load, so today's posted receipts are
    put back before the day's tasks are replayed over them."""
    rows = store.receipts(posted=True, since=ctx.today.isoformat() + "T00:00:00")
    for r in rows:
        _arrive(ctx, r)
    if rows:
        ctx.refresh()


def _put_away_bin(ctx: Ctx, item_no: str) -> str:
    """Where the demo sends a receipt: the item's fixed pick bin, else a bin that already holds it."""
    rows = [c for c in ctx.idx.by_item.get(item_no, []) if ctx.idx.role(c.bin) in ("pick", "bulk")]
    rows.sort(key=lambda c: (not c.fixed, ctx.idx.role(c.bin) != "pick", c.bin))
    if rows:
        return rows[0].bin
    return next((b.code for b in ctx.snap.bins if ctx.idx.role(b.code) == "bulk" and not ctx.idx.by_bin.get(b.code)), "")


def post_demo(ctx: Ctx, store: WarehouseStore) -> dict:
    """Receive everything counted into the receiving bin and queue its put-aways, as posting a
    warehouse receipt does in Business Central."""
    rows = store.receipts(posted=False)
    tasks = 0
    for r in rows:
        _arrive(ctx, r)
    ctx.refresh()
    for r in rows:
        to_bin = _put_away_bin(ctx, r["item_no"])
        if not to_bin:
            continue
        t = store.add_task(
            kind="putaway", priority=P_PUTAWAY, item_no=r["item_no"], description=ctx.idx.item_desc(r["item_no"]),
            from_bin=ctx.snap.receipt_bin, to_bin=to_bin, qty=r["qty"], document_no=r["document_no"],
            line_no=r["line_no"], lot_no=r["lot_no"], serial_no=r["serial_no"], expiry=r["expiry"],
            **units(ctx, r["item_no"], ctx.snap.receipt_bin),
        )
        reserve(ctx, t)
        tasks += 1
    mark_posted(store, [r["id"] for r in rows])
    ctx.refresh()
    return {"documents": len({(r["source_type"], r["document_no"]) for r in rows}), "lines": len(rows), "tasks": tasks}
