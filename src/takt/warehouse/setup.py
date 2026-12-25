"""Setup assistant: generate a rack of bins with travel-based rankings.

Setting up directed put-away and pick means creating hundreds of bins and
ranking them by hand. This builds the bins from a rack description, ranks
them by distance from the dock, and returns rows ready for Business Central's
configuration package (table 7354 Bin) or the Bin Creation Worksheet.
"""
from __future__ import annotations

import csv
import io
from datetime import datetime
from typing import Optional

from pydantic import BaseModel

from .layout import Layout, LayoutConfig
from .models import Bin, Snapshot


class BinSpec(BaseModel):
    location: str = ""
    zone: str = "PICK"
    bin_type: str = "PUTPICK"
    aisle_from: int = 1
    aisle_to: int = 1
    bays: int = 10
    levels: int = 4
    code_format: str = "{aisle:02d}-{bay:02d}-{level}"
    max_cubage: float = 0.0
    max_weight: float = 0.0
    ranking_low: int = 200
    ranking_high: int = 500


_COLUMNS = ["Location Code", "Code", "Zone Code", "Bin Type Code", "Bin Ranking",
            "Maximum Cubage", "Maximum Weight"]


def generate_bins(spec: BinSpec, existing: Optional[set[str]] = None,
                  layout_cfg: Optional[LayoutConfig] = None) -> dict:
    existing = existing or set()
    if spec.aisle_to < spec.aisle_from or spec.bays < 1 or spec.levels < 1:
        return {"bins": [], "skipped": [], "csv": "", "columns": _COLUMNS, "error": "Empty rack description"}
    if (spec.aisle_to - spec.aisle_from + 1) * spec.bays * spec.levels > 20000:
        return {"bins": [], "skipped": [], "csv": "", "columns": _COLUMNS,
                "error": "More than 20,000 bins — split the rack into smaller runs"}
    codes: list[str] = []
    skipped: list[str] = []
    for a in range(spec.aisle_from, spec.aisle_to + 1):
        for b in range(1, spec.bays + 1):
            for lv in range(1, spec.levels + 1):
                try:
                    code = spec.code_format.format(aisle=a, bay=b, level=lv)
                except (KeyError, IndexError, ValueError):
                    return {"bins": [], "skipped": [], "csv": "", "columns": _COLUMNS,
                            "error": "Code format must use {aisle}, {bay} and {level}"}
                if len(code) > 20:
                    return {"bins": [], "skipped": [], "csv": "", "columns": _COLUMNS,
                            "error": f"Bin code {code} is longer than Business Central's 20 characters"}
                (skipped if code in existing else codes).append(code)

    # rank on a scratch layout: nearest and lowest bins get the highest ranking
    snap = Snapshot(as_of=datetime.now(), bins=[Bin(code=c) for c in codes])
    lay = Layout(snap, layout_cfg)
    cost = {b.code: lay.pick_cost(b.code) for b in snap.bins}
    ordered = sorted(codes, key=lambda c: (cost[c], c))
    span = max(len(ordered) - 1, 1)
    rank = {c: spec.ranking_low + round((spec.ranking_high - spec.ranking_low) * (1 - i / span))
            for i, c in enumerate(ordered)}

    rows = [{
        "location": spec.location, "code": c, "zone": spec.zone, "bin_type": spec.bin_type,
        "ranking": rank[c], "max_cubage": spec.max_cubage, "max_weight": spec.max_weight,
    } for c in codes]
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(_COLUMNS)
    for r in rows:
        w.writerow([r["location"], r["code"], r["zone"], r["bin_type"], r["ranking"],
                    r["max_cubage"], r["max_weight"]])
    return {"bins": rows, "skipped": skipped, "csv": buf.getvalue(), "columns": _COLUMNS, "error": ""}
