"""Roto campaign scheduling: color changeovers + mold-to-arm compatibility."""
from __future__ import annotations

from datetime import datetime, timedelta

from takt.engine.campaign import allowed_machines, changeover_minutes, item_color
from takt.engine.scheduler import solve
from takt.models import (
    ChangeoverRule,
    Operation,
    PlantCalendar,
    ProductionOrder,
    SchedulingProblem,
    WorkCenter,
)

START = datetime(2026, 12, 7)
CAL = PlantCalendar(shift_start_hour=0, shift_hours=24.0, work_days=[0, 1, 2, 3, 4, 5, 6])


def _order(oid: str, item: str, due_days: int, run: float = 60.0) -> ProductionOrder:
    return ProductionOrder(
        id=oid,
        item_no=item,
        quantity=1,
        due_date=START + timedelta(days=due_days),
        operations=[
            Operation(
                id=f"{oid}-10", order_id=oid, sequence=10,
                work_center_id="ROTO", run_minutes=run,
            )
        ],
    )


def _problem(orders, machine_ids, rule) -> SchedulingProblem:
    return SchedulingProblem(
        horizon_start=START,
        calendar=CAL,
        work_centers=[
            WorkCenter(id="ROTO", name="Roto", machines=len(machine_ids),
                       machine_ids=machine_ids, changeover=rule)
        ],
        orders=orders,
    )


def test_item_color_parses_suffix_tokens():
    assert item_color("608 OR") == "OR"
    assert item_color("1510 BL AMZ") == "BL"  # channel qualifier skipped
    assert item_color("009-3 BK") == "BK"
    assert item_color("RR20 BK") == "BK"
    assert item_color("WP608") == ""  # no color token


def test_changeover_direction():
    rule = ChangeoverRule(same_minutes=0, darken_minutes=10, lighten_minutes=120, unknown_minutes=15)
    assert changeover_minutes(rule, "WH", "WH") == 0
    assert changeover_minutes(rule, "WH", "BK") == 10  # lighter -> darker: wipe
    assert changeover_minutes(rule, "BK", "WH") == 120  # darker -> lighter: purge
    assert changeover_minutes(rule, "", "BK") == 15  # unknown side


def test_shade_overrides_change_direction_and_add_colors():
    """Client palette corrections win over the built-in guess."""
    rule = ChangeoverRule(same_minutes=0, darken_minutes=10, lighten_minutes=120)
    palette = {**__import__("takt.engine.campaign", fromlist=["DEFAULT_SHADES"]).DEFAULT_SHADES,
               "GLOW": 0, "BK": 1}
    assert item_color("608 GLOW", palette) == "GLOW"  # custom color code recognized
    # with BK overridden to near-white, BK -> OR is now a darkening wipe
    assert changeover_minutes(rule, "BK", "OR", palette) == 10
    assert changeover_minutes(rule, "OR", "BK", palette) == 120


def test_allowed_machines_patterns_fail_open():
    machines = ["ARM1", "ARM2", "ARM3"]
    compat = {"608*": ["ARM2", "ARM3"], "999*": ["NOPE*"]}
    assert allowed_machines("608 OR", machines, compat) == [1, 2]
    assert allowed_machines("406 BL", machines, compat) == [0, 1, 2]  # no pattern
    assert allowed_machines("999 RD", machines, compat) == [0, 1, 2]  # zero matches -> open


def test_color_campaign_sequences_light_to_dark():
    """One arm, a white and a black job: the cheap plan runs WH then BK
    (10 min wipe) instead of BK then WH (120 min purge)."""
    rule = ChangeoverRule(same_minutes=0, darken_minutes=10, lighten_minutes=120, unknown_minutes=10)
    p = _problem([_order("WHITE", "608 WH", 5), _order("BLACK", "608 BK", 5)], ["ARM1"], rule)
    r = solve(p, time_limit_seconds=10)
    assert r.status in ("OPTIMAL", "FEASIBLE")
    ops = {so.order_id: so for so in r.operations}
    assert ops["WHITE"].machine_id == "ARM1" and ops["BLACK"].machine_id == "ARM1"
    first, second = sorted(ops.values(), key=lambda so: so.start)
    assert (first.order_id, second.order_id) == ("WHITE", "BLACK")
    gap = (second.start - first.end).total_seconds() / 60.0
    assert gap >= 10  # the wipe is enforced as a gap on the arm
    assert r.kpis["changeover_hours"]["ROTO"] == round(10 / 60.0, 1)


def test_mold_compat_restricts_arm_and_allows_parallel():
    """Two jobs, two arms: compat pins each mold to its own arm, so they run
    in parallel; pinning both to one arm serializes them."""
    rule = ChangeoverRule(
        same_minutes=0, darken_minutes=10, lighten_minutes=120, unknown_minutes=10,
        mold_compat={"608*": ["ARM1"], "406*": ["ARM2"]},
    )
    p = _problem([_order("A", "608 BK", 5), _order("B", "406 BK", 5)], ["ARM1", "ARM2"], rule)
    r = solve(p, time_limit_seconds=10)
    ops = {so.order_id: so for so in r.operations}
    assert ops["A"].machine_id == "ARM1"
    assert ops["B"].machine_id == "ARM2"
    assert ops["A"].start < ops["B"].end and ops["B"].start < ops["A"].end  # overlap

    pinned = ChangeoverRule(
        same_minutes=0, darken_minutes=10, lighten_minutes=120, unknown_minutes=10,
        mold_compat={"608*": ["ARM1"], "406*": ["ARM1"]},
    )
    p2 = _problem([_order("A", "608 BK", 5), _order("B", "406 BK", 5)], ["ARM1", "ARM2"], pinned)
    r2 = solve(p2, time_limit_seconds=10)
    ops2 = sorted(r2.operations, key=lambda so: so.start)
    assert all(so.machine_id == "ARM1" for so in ops2)
    assert ops2[1].start >= ops2[0].end  # serialized on the shared arm
