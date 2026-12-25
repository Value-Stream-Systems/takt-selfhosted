"""Roto-molding campaign semantics: item colors and changeover costs.

A rotational-molding arm runs many molds of one resin color per cycle;
switching color mid-stream costs a purge. Going lighter -> darker only
needs a quick wipe (the darker pigment covers residue); darker -> lighter
needs a full clean-out. Items encode their color as a suffix token of the
item number ("608 OR", "RR20 BK", "1510 BL AMZ"), so campaigning falls out
of the data without any BC customization.
"""
from __future__ import annotations

from fnmatch import fnmatch

from ..models import ChangeoverRule

# shade rank: 0 = lightest ... 10 = darkest (tie = treat as darkening: wipe)
DEFAULT_SHADES: dict[str, int] = {
    "WH": 0, "CLR": 0, "NAT": 0,
    "YL": 1, "GD": 1,
    "PK": 2, "TN": 2,
    "OR": 3, "OB": 3,
    "RD": 4, "TC": 4,
    "GR": 5, "LM": 5,
    "TQ": 5, "AQ": 5,
    "BL": 6, "BB": 6,
    "PR": 7,
    "MRN": 8, "BRN": 8, "CAMO": 8,
    "NVY": 9, "GRY": 9,
    "BK": 10,
}

# item-number suffix tokens that are packaging/channel qualifiers, not colors
_QUALIFIERS = {"AMZ", "BAGGED", "ASST", "BULK", "DISPLAY", "CS", "EA", "PDQ"}


def item_color(item_no: str, shades: dict[str, int] | None = None) -> str:
    """Color code parsed from an item number's trailing tokens ('' if none)."""
    palette = shades or DEFAULT_SHADES
    for token in reversed((item_no or "").upper().split()):
        if token in _QUALIFIERS:
            continue
        if token in palette:
            return token
    return ""


def changeover_minutes(rule: ChangeoverRule, color_from: str, color_to: str,
                       shades: dict[str, int] | None = None) -> int:
    """Sequence-dependent changeover between two colors on the same machine."""
    palette = shades or DEFAULT_SHADES
    if color_from == color_to:
        return int(rule.same_minutes)
    if not color_from or not color_to:
        return int(rule.unknown_minutes)
    if palette.get(color_to, 5) >= palette.get(color_from, 5):
        return int(rule.darken_minutes)
    return int(rule.lighten_minutes)


def allowed_machines(item_no: str, machine_ids: list[str],
                     mold_compat: dict[str, list[str]]) -> list[int]:
    """Indices of machines this item's mold may run on.

    The first item pattern that matches wins; items matching no pattern
    (or matching zero machines) may run anywhere — fail open so a bad
    pattern can never make the schedule infeasible.
    """
    item = (item_no or "").upper()
    for pattern, machine_patterns in mold_compat.items():
        if fnmatch(item, pattern.upper()):
            idx = [
                i for i, m in enumerate(machine_ids)
                if any(fnmatch(m.upper(), mp.upper()) for mp in machine_patterns)
            ]
            if idx:
                return idx
            break
    return list(range(len(machine_ids)))


# display swatches for the built-in color codes (client-defined codes have none)
SHADE_HEX: dict[str, str] = {
    "WH": "#f4f4f4", "CLR": "#dfe9ee", "NAT": "#e9e2cf",
    "YL": "#f4d35e", "GD": "#d4a72c",
    "PK": "#f29bbd", "TN": "#c9a57a",
    "OR": "#f08c2e", "OB": "#3c8fd6",
    "RD": "#d6453d", "TC": "#c0633a",
    "GR": "#3f9b4f", "LM": "#9bd13f",
    "TQ": "#2bb5a8", "AQ": "#4cc3d9",
    "BL": "#2a6fdb", "BB": "#4b5fc4",
    "PR": "#7a4fd0",
    "MRN": "#7d2636", "BRN": "#6b4a2f", "CAMO": "#59633d",
    "NVY": "#273e8f", "GRY": "#7d8794",
    "BK": "#16181c",
}


def is_matrix_wc(wc) -> bool:
    """Work centers the solver schedules machine by machine with changeovers."""
    return bool(wc.changeover and not wc.infinite and wc.machine_ids)


def earliest_on_machine(booked: list[tuple], est, dur, color: str, gap):
    """Earliest t >= est on one machine, keeping the changeover gap to the job
    before and the job after. `booked` holds (start, end, color); `gap(a, b)`
    is the changeover from color a to color b."""
    candidates = sorted({est, *(e + gap(c, color) for _, e, c in booked if e + gap(c, color) > est)})
    for t in candidates:
        if all(e + gap(c, color) <= t or t + dur + gap(color, c) <= s for s, e, c in booked):
            return t
    return candidates[-1]  # after the last booking always fits


class LaneRules:
    """Per-machine rules of a changeover work center.

    One place for what the solver, the planning view and auto-align must agree
    on: which machines an item may run on and the gap between two jobs.
    """

    def __init__(self, wc) -> None:
        self.wc_id: str = wc.id
        self.machine_ids: list[str] = list(wc.machine_ids)
        self.rule: ChangeoverRule = wc.changeover
        self.palette: dict[str, int] = {
            **DEFAULT_SHADES,
            **{k.upper(): int(v) for k, v in self.rule.shades.items()},
        }

    def color(self, item_no: str) -> str:
        return item_color(item_no, self.palette)

    def shade(self, item_no: str) -> int:
        """Shade rank for sorting light to dark; items with no color sort last."""
        return self.palette.get(self.color(item_no), 99)

    def allowed(self, item_no: str) -> list[int]:
        return allowed_machines(item_no, self.machine_ids, self.rule.mold_compat)

    def gap(self, color_from: str, color_to: str) -> int:
        return changeover_minutes(self.rule, color_from, color_to, self.palette)

    def machine_name(self, lane: int) -> str:
        return self.machine_ids[lane] if 0 <= lane < len(self.machine_ids) else f"Lane {lane + 1}"


def lane_rules(wc) -> LaneRules | None:
    return LaneRules(wc) if is_matrix_wc(wc) else None
