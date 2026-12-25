"""Shipment planning: which released sales orders to give the warehouse next.

Business Central creates a warehouse shipment for one order at a time, or for
whatever a filter happens to catch. This module looks at every released order
that is not on a shipment yet and says, against the stock that can really be
picked, what would ship now, what needs reserve brought down first and what is
simply short — so a planner can group orders by customer or ship-to, take the
most valuable first, and release only what the floor can do.
"""
from __future__ import annotations

from .availability import allocate
from .context import Ctx

_EPS = 1e-6
_BRING_DOWN = {"bulk", "receive"}  # stock on site that only needs moving to a pick bin


def ship_to_key(line) -> str:
    """Orders with the same key can travel on one warehouse shipment."""
    place = line.ship_to_code or f"{line.ship_to_name}|{line.ship_to_city}".upper()
    return f"{line.customer_no or line.customer}|{place}"


def shipment_plan(ctx: Ctx) -> dict:
    snap = ctx.snap
    pending = [ln for ln in snap.pending if ln.qty > _EPS]
    orders: list[dict] = []
    if pending:
        # these orders queue behind what the warehouse already has, in the same ship-date order
        trial = snap.model_copy(update={"outbound": list(snap.outbound) + pending})
        for o in allocate(trial, ctx.idx).orders:
            mine = [ls for ls in o.lines if ls.line.pending]
            if not mine:
                continue
            head = mine[0].line
            lines, now, down, short = [], 0.0, 0.0, 0.0
            for ls in mine:
                later = sum(r.qty for r in ls.reasons if r.code in _BRING_DOWN)
                gone = max(ls.short - later, 0.0)
                now, down, short = now + ls.alloc, down + later, short + gone
                pack = ctx.idx.pack(ls.takes[0].bin, ls.line.item_no) if ls.takes else ("", 0.0)
                lines.append({
                    "line_no": ls.line.line_no, "item_no": ls.line.item_no,
                    "description": ctx.idx.item_desc(ls.line.item_no), "qty": ls.line.qty,
                    "now": ls.alloc, "after_letdown": later, "short": gone, "amount": ls.line.amount,
                    "pack_uom": pack[0], "pack_qty": pack[1],
                    "reason": ls.reasons[0].text if ls.reasons else "",
                })
            qty = sum(ls.line.qty for ls in mine)
            status = ("ready" if down + short <= _EPS else "letdown" if short <= _EPS
                      else "partial" if now + down > _EPS else "short")
            orders.append({
                "document_no": o.document_no, "external_no": head.external_no,
                "customer_no": head.customer_no, "customer": head.customer,
                "ship_to": ship_to_key(head), "ship_to_code": head.ship_to_code,
                "ship_to_name": head.ship_to_name or head.customer,
                "ship_to_place": ", ".join(p for p in (head.ship_to_city, head.ship_to_region) if p),
                "ship_date": o.ship_date.isoformat(), "carrier": o.carrier, "ship_complete": o.ship_complete,
                "lines": len(mine), "units": qty, "amount": round(sum(ls.line.amount for ls in mine), 2),
                "status": status,
                "lines_ready": sum(1 for ls in mine if ls.ready),
                "fill_now": round(100 * now / qty) if qty > 0 else 0,
                "fill_after_letdown": round(100 * (now + down) / qty) if qty > 0 else 0,
                "detail": lines,
            })
    orders.sort(key=lambda r: (-r["amount"], r["document_no"]))
    count = lambda s: sum(1 for r in orders if r["status"] == s)  # noqa: E731
    return {
        "orders": orders,
        "summary": {
            "orders": len(orders),
            "customers": len({r["customer_no"] or r["customer"] for r in orders}),
            "ship_tos": len({r["ship_to"] for r in orders}),
            "lines": sum(r["lines"] for r in orders),
            "amount": round(sum(r["amount"] for r in orders)),
            "ready": count("ready"), "letdown": count("letdown"), "partial": count("partial"),
            "short": count("short"),
            "amount_ready": round(sum(r["amount"] for r in orders if r["status"] == "ready")),
            "amount_letdown": round(sum(r["amount"] for r in orders if r["status"] == "letdown")),
            "on_shipments": len({o.shipment_no for o in snap.outbound if o.shipment_no}),
        },
    }
