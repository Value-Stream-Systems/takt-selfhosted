"""Configuration health: what in the Business Central warehouse setup is
missing or contradictory, why it matters, and how to fix it.

Directed put-away and pick only works as well as its master data. These
checks run on every load so problems surface before they turn into
"Nothing to handle".
"""
from __future__ import annotations

from datetime import timedelta

from .context import Ctx

_WEIGHT = {"high": 12.0, "medium": 6.0, "low": 2.5}


def _check(cid: str, severity: str, title: str, why: str, fix: str, examples: list[str]) -> dict:
    return {
        "id": cid, "severity": severity, "title": title, "why": why, "fix": fix,
        "count": len(examples), "examples": examples[:8],
    }


def health_report(ctx: Ctx) -> dict:
    snap, idx = ctx.snap, ctx.idx
    today = ctx.today
    stocked = {c.item_no for c in snap.contents if c.qty > 0}
    active = stocked | {o.item_no for o in snap.outbound} | {i.item_no for i in snap.inbound}
    racked = [b for b in snap.bins if b.racked]
    pick_bins = [b for b in racked if idx.role(b.code) in ("pick", "blocked", "dedicated")]
    checks: list[dict] = []

    def add(cid, severity, title, why, fix, examples):
        if examples:
            checks.append(_check(cid, severity, title, why, fix, sorted(examples)))

    add("item_dims", "high", "Items without cubage or weight",
        "Bin capacity checks, carton planning and slotting cannot size these items.",
        "Enter cubage and weight on Item Units of Measure.",
        [i.no for i in snap.items if i.no in active and (i.unit_cubage <= 0 or i.unit_weight <= 0)])

    add("face_minmax", "high", "Pick faces without Min./Max. Qty.",
        "Calculate Bin Replenishment skips them, so they run empty without warning.",
        "Set Min. Qty. and Max. Qty. on the fixed bin content — Takt proposes values under Replenishment.",
        [f"{c.item_no} in {c.bin}" for c in snap.contents
         if c.fixed and c.max_qty <= 0 and idx.role(c.bin) == "pick"])

    # a pick bin that holds the item, or is fixed for it, is its face: many sites use floating pick slots
    faces = {c.item_no for c in snap.contents if idx.role(c.bin) in ("pick", "blocked")}
    add("no_face", "medium", "Stocked items with no pick face",
        "Stock exists only in reserve or staging bins, so picks cannot be created for it.",
        "Move stock to a pick bin (Replenishment proposes the move), or create a fixed bin content in the pick zone.",
        [i for i in stocked if i not in faces
         and any(idx.role(c.bin) == "bulk" for c in idx.by_item.get(i, []) if c.qty > 0)])

    add("bin_ranking", "medium", "Storage bins with no Bin Ranking",
        "Unranked bins are chosen last for picks and put-aways, in no useful order.",
        "Set Bin Ranking — Takt proposes rankings from the layout under Slotting.",
        [b.code for b in racked if b.ranking <= 0])

    ranks = [b.ranking for b in pick_bins if b.ranking > 0]
    if len(ranks) >= 20:
        top = max(ranks.count(r) for r in set(ranks))
        if top / len(ranks) > 0.8:
            checks.append({
                "id": "flat_ranking", "severity": "medium",
                "title": "Pick bins share one Bin Ranking", "count": top, "examples": [],
                "why": "With equal rankings Business Central has no travel preference; picks zig-zag.",
                "fix": "Apply travel-based rankings from the Slotting tab.",
            })

    add("bin_capacity", "low", "Bins without capacity limits",
        "Put-away can overfill them; Bin Capacity Policy has nothing to check.",
        "Enter Maximum Cubage and Maximum Weight on the bin.",
        [b.code for b in racked if b.max_cubage <= 0 and b.max_weight <= 0])

    add("putaway_template", "low", "Items without a put-away template",
        "They fall back to the location template, which may not suit them.",
        "Assign a Put-away Template Code on the item or SKU.",
        [i.no for i in snap.items if i.no in active and not i.put_away_template])

    add("counting_period", "low", "Items without a counting period",
        "They never appear in Calculate Counting Period.",
        "Assign a Phys. Invt. Counting Period — or count by risk from the Counts tab.",
        [i.no for i in snap.items if i.no in stocked and not i.counting_period])

    by_item_faces: dict[str, list[str]] = {}
    for c in snap.contents:
        if c.fixed and idx.role(c.bin) == "pick":
            by_item_faces.setdefault(c.item_no, []).append(c.bin)
    add("split_face", "low", "Items with more than one pick face",
        "Demand splits across faces and each one replenishes separately.",
        "Keep one fixed pick bin per item unless volume needs two.",
        [f"{i} in {' and '.join(sorted(b))}" for i, b in by_item_faces.items() if len(b) > 1])

    def aged(role: str, days: int) -> list[str]:
        cut = today - timedelta(days=days)
        return [f"{c.item_no} × {c.qty:g} in {c.bin}" for c in snap.contents
                if c.qty > 0 and idx.role(c.bin) == role and c.last_inbound and c.last_inbound <= cut]

    add("receive_aged", "high", "Stock on the receiving dock for more than a day",
        "It is in inventory but cannot be picked until it is put away.",
        "Register the open put-aways (Tasks tab).", aged("receive", 1))
    add("qc_aged", "medium", "Stock on quality hold for more than two weeks",
        "QC bins are excluded from all item flows; forgotten holds become dead stock.",
        "Disposition it: move to a pick bin, or adjust out.", aged("qc", 14))

    add("blocked_stock", "medium", "Stock in bins blocked for outbound movement",
        "It counts as inventory but can never be picked.",
        "Clear Block Movement on the bin or move the stock.",
        [f"{c.item_no} × {c.qty:g} in {c.bin}" for c in snap.contents
         if c.qty > 0 and idx.role(c.bin) == "blocked"])

    add("adjust_balance", "medium", "Quantity left in the adjustment bin",
        "Warehouse and item ledger disagree until Calculate Whse. Adjustment is posted.",
        "Run Calculate Whse. Adjustment in the item journal and post it.",
        [f"{c.item_no} × {c.qty:g}" for c in snap.contents if c.qty and idx.role(c.bin) == "adjust"])

    add("aged_stock", "low", "Stock that has not moved in six months",
        "It ties up bins and cash.",
        "Review for return, discount or scrap.", aged("bulk", 180) + aged("pick", 180))

    order = {"high": 0, "medium": 1, "low": 2}
    checks.sort(key=lambda c: (order[c["severity"]], -c["count"]))
    penalty = sum(_WEIGHT[c["severity"]] * (0.5 + 0.5 * min(c["count"] / 20.0, 1.0)) for c in checks)
    used = {c.bin for c in snap.contents if c.qty > 0}
    return {
        "score": max(0, round(100 - penalty)),
        "checks": checks,
        "counts": {s: sum(1 for c in checks if c["severity"] == s) for s in ("high", "medium", "low")},
        "facts": {
            "bins": len(snap.bins),
            "rack_bins": len(racked),
            "bins_in_use": len(used),
            "items_stocked": len(stocked),
            "directed": snap.directed,
        },
    }
