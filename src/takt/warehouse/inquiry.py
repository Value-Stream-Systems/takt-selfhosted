"""Look-up by scan: what is in this bin, where is this item, where is this lot.

Read-only. It answers from the snapshot Takt plans on, with today's confirmed
work applied, so a worker standing at a bin sees what Takt believes is there
and can say so when the shelf disagrees.
"""
from __future__ import annotations

from typing import Optional

from . import parts as part_engine
from . import plate_work
from . import plates as plate_engine
from .context import Ctx
from .store import OPEN_STATES, WarehouseStore

_ROLE = {
    "pick": "Pick bin", "bulk": "Reserve", "receive": "Receiving", "ship": "Shipping", "qc": "Quality hold",
    "adjust": "Adjustment", "blocked": "Blocked for picking", "dedicated": "Dedicated", "production": "To production",
}


def _content(ctx: Ctx, c) -> dict:
    it = ctx.idx.items.get(c.item_no)
    packs = c.uom and c.per > 1
    return {
        "bin": c.bin, "item_no": c.item_no, "description": it.description if it else "",
        "uom": it.base_uom if it else "", "qty": c.qty, "on_pick": min(c.pick_qty, c.qty),
        "free": max(c.qty - c.pick_qty, 0.0),
        "pack_uom": c.uom if packs else "", "pack_qty": c.per if packs else 0.0,
        "packs": int((c.qty - c.loose) // c.per) if packs else 0, "loose": c.loose if packs else 0.0,
        "fixed": c.fixed, "min_qty": c.min_qty, "max_qty": c.max_qty, "hold": c.hold,
        "last_inbound": c.last_inbound.isoformat() if c.last_inbound else "",
        "lots": part_engine.lots_view(ctx, c.bin, c.item_no)[:20],
    }


def _bin(ctx: Ctx, store: WarehouseStore, code: str) -> dict:
    b = ctx.idx.bins[code]
    role = ctx.idx.role(code)
    contents = [_content(ctx, c) for c in ctx.idx.by_bin.get(code, []) if c.qty > 1e-9]
    contents.sort(key=lambda r: r["item_no"])
    tasks = [t for t in store.tasks(states=OPEN_STATES) if code in (t["from_bin"], t["to_bin"])]
    return {
        "kind": "bin", "bin": code, "zone": b.zone, "bin_type": b.bin_type, "role": role,
        "role_label": _ROLE.get(role, role), "ranking": b.ranking, "block": b.block,
        "description": b.description, "contents": contents,
        "tasks": [{"kind": t["kind"], "item_no": t["item_no"], "qty": t["qty"], "from_bin": t["from_bin"],
                   "to_bin": t["to_bin"], "status": t["status"], "document_no": t["document_no"]}
                  for t in tasks[:12]],
        "tasks_total": len(tasks),
        "plates": plate_engine.in_bin(ctx, store, code),
    }


def _where(ctx: Ctx, rows: list) -> list[dict]:
    out = []
    for c in rows:
        if c.qty <= 1e-9:
            continue
        role = ctx.idx.role(c.bin)
        b = ctx.idx.bins.get(c.bin)
        out.append({**_content(ctx, c), "zone": b.zone if b else "", "role": role,
                    "role_label": _ROLE.get(role, role), "metres": round(ctx.layout.from_dock(c.bin))})
    out.sort(key=lambda r: ({"pick": 0, "bulk": 1}.get(r["role"], 2), r["metres"], r["bin"]))
    return out


def plate(ctx: Ctx, store: WarehouseStore, code: str) -> Optional[dict]:
    """A license plate: what is on it, where it is, and where it would be put away."""
    found = plate_engine.view(ctx, store, code)
    if found is None:
        return None
    raw = store.plate(found["no"]) or {}
    return {**found, "kind": "plate", "plate_kind": found["kind"], "role_label": _ROLE.get(found["role"], found["role"]),
            "suggested_bin": plate_work.suggest_bin(ctx, store, raw) if found["status"] == "stored" else ""}


def lookup(ctx: Ctx, store: WarehouseStore, code: str) -> Optional[dict]:
    """A bin code, an item number, a license plate, or a lot or serial number, in that order."""
    key = code.strip().upper()
    if not key:
        return None
    bin_code = next((b for b in ctx.idx.bins if b.upper() == key), None)
    if bin_code is not None:
        return _bin(ctx, store, bin_code)
    item_no = next((i for i in ctx.idx.items if i.upper() == key), None)
    if item_no is not None:
        it = ctx.idx.items[item_no]
        bins = _where(ctx, ctx.idx.by_item.get(item_no, []))
        on_plates: dict[str, dict] = {}
        for r in store.plate_stock(item_no=item_no):
            p = on_plates.setdefault(r["plate_no"], {"no": r["plate_no"], "bin": r["bin"], "status": r["status"], "qty": 0.0})
            p["qty"] += r["qty"]
        return {"kind": "item", "item_no": item_no, "description": it.description, "uom": it.base_uom,
                "tracking": it.tracking, "total": sum(r["qty"] for r in bins),
                "free": sum(r["free"] for r in bins if r["role"] == "pick"), "bins": bins,
                "plates": sorted(on_plates.values(), key=lambda p: (p["bin"], p["no"]))}
    found = plate(ctx, store, code)
    if found is not None:
        return found
    lots = [s for s in ctx.snap.lots if s.qty > 1e-9 and key in (s.lot_no.upper(), s.serial_no.upper())]
    if lots:
        first = lots[0]
        it = ctx.idx.items.get(first.item_no)
        return {
            "kind": "lot", "lot": first.lot_no, "serial": first.serial_no if key == first.serial_no.upper() else "",
            "item_no": first.item_no, "description": it.description if it else "", "uom": it.base_uom if it else "",
            "expiry": first.expiry.isoformat() if first.expiry else "",
            "expired": part_engine.expired(ctx, first.expiry), "blocked": any(s.blocked for s in lots),
            "total": sum(s.qty for s in lots),
            "bins": sorted(({"bin": s.bin, "qty": s.qty, "role_label": _ROLE.get(ctx.idx.role(s.bin), "")}
                            for s in lots if s.item_no == first.item_no), key=lambda r: r["bin"]),
        }
    return None
