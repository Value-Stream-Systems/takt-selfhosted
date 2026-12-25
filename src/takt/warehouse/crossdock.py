"""Cross-dock planning before the truck arrives.

Business Central calculates cross-dock quantities when a warehouse receipt is
posted. By then the dock is busy. Takt matches expected receipts — and stock
already sitting on the receiving dock — against orders that are short, so the
supervisor knows in advance which deliveries to send straight to shipping.
"""
from __future__ import annotations

from datetime import timedelta

from .context import Ctx

_EPS = 1e-6


def crossdock_plan(ctx: Ctx, days: int = 3) -> dict:
    idx = ctx.idx
    window = timedelta(days=ctx.settings.cross_dock_window_days)
    horizon = ctx.today + timedelta(days=days)

    # demand still short after allocating pickable stock, soonest ship date first
    short: dict[str, list[dict]] = {}
    for o in ctx.alloc.orders:
        for ls in o.lines:
            if ls.short > _EPS:
                short.setdefault(ls.line.item_no, []).append({
                    "document_no": o.document_no, "customer": o.customer, "ship_date": max(o.ship_date, ctx.today),
                    "priority": o.priority, "left": ls.short, "source_type": o.source_type,
                })
    for rows in short.values():
        rows.sort(key=lambda r: (r["ship_date"], r["priority"], r["document_no"]))

    supplies: list[dict] = []
    for c in ctx.snap.contents:
        if c.qty > _EPS and idx.role(c.bin) == "receive":
            supplies.append({"source": c.bin, "kind": "on dock", "item_no": c.item_no, "qty": c.qty,
                             "arrives": ctx.today, "vendor": ""})
    for line in sorted(ctx.snap.inbound, key=lambda i: (i.expected, i.document_no, i.line_no)):
        if line.expected <= horizon and line.supply:
            supplies.append({"source": line.document_no, "kind": "expected", "item_no": line.item_no,
                             "qty": line.qty, "arrives": max(line.expected, ctx.today), "vendor": line.vendor})

    out: list[dict] = []
    for sup in supplies:
        left = sup["qty"]
        matches = []
        for d in short.get(sup["item_no"], []):
            if left <= _EPS:
                break
            if d["left"] <= _EPS or not (sup["arrives"] <= d["ship_date"] <= sup["arrives"] + window):
                continue
            qty = min(left, d["left"])
            d["left"] -= qty
            left -= qty
            matches.append({"document_no": d["document_no"], "customer": d["customer"],
                            "ship_date": d["ship_date"].isoformat(), "qty": qty,
                            "source_type": d["source_type"]})
        if not matches:
            continue
        crossed = sup["qty"] - left
        out.append({
            "source": sup["source"],
            "kind": sup["kind"],
            "vendor": sup["vendor"],
            "item_no": sup["item_no"],
            "description": idx.item_desc(sup["item_no"]),
            "arrives": sup["arrives"].isoformat(),
            "qty_inbound": sup["qty"],
            "qty_cross_dock": crossed,
            "qty_put_away": left,
            "orders": matches,
            "to_bin": ctx.snap.cross_dock_bin,
        })
    out.sort(key=lambda r: (r["arrives"], r["source"], r["item_no"]))
    docs = {m["document_no"] for r in out for m in r["orders"]}
    return {
        "opportunities": out,
        "summary": {
            "opportunities": len(out),
            "units": sum(r["qty_cross_dock"] for r in out),
            "orders": len(docs),
            "today": sum(1 for r in out if r["arrives"] == ctx.today.isoformat()),
            # each cross-docked line skips one put-away and one pick
            "minutes_saved": round(sum(
                ctx.minutes("putaway", 1, r["qty_cross_dock"]) + ctx.minutes("pick", len(r["orders"]), r["qty_cross_dock"])
                for r in out
            )),
        },
    }
