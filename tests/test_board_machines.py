"""Planning view on work centers the solver schedules machine by machine:
lanes are real machines, a pin fixes the machine, molds must fit, pins persist."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from takt.api import app as api
from takt.api import focus
from takt.engine import align
from takt.engine.campaign import DEFAULT_SHADES, lane_rules
from takt.engine.scheduler import _greedy_schedule, capacity_slots, solve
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
RULE = dict(same_minutes=0, darken_minutes=10, lighten_minutes=120, unknown_minutes=10)
client = TestClient(api.app)


def _order(oid: str, item: str, run: float = 60.0) -> ProductionOrder:
    return ProductionOrder(
        id=oid, item_no=item, quantity=1, due_date=START + timedelta(days=30),
        operations=[Operation(id=f"{oid}:10", order_id=oid, sequence=10, work_center_id="ROTO", run_minutes=run)],
    )


def _problem(orders, machines=("ARM1", "ARM2"), mold_compat=None) -> SchedulingProblem:
    rule = ChangeoverRule(**RULE, mold_compat=mold_compat or {})
    return SchedulingProblem(
        horizon_start=START, calendar=CAL, orders=orders,
        work_centers=[WorkCenter(id="ROTO", name="Roto", machines=len(machines),
                                 machine_ids=list(machines), changeover=rule)],
    )


def _pin(op_id: str, lane: int, minutes: int, mode: str = "time") -> dict:
    when = START + timedelta(minutes=minutes)
    return {"op_id": op_id, "order_id": op_id.split(":")[0], "wc": "ROTO", "lane": lane, "mode": mode,
            "start": when.isoformat(), "end": (when + timedelta(hours=1)).isoformat(),
            "locked": True, "source": "manual", "by": "test"}


@pytest.fixture()
def live(tmp_path, monkeypatch):
    """A solved two-arm problem loaded into the API state, pins isolated to a temp file."""
    monkeypatch.setenv("TAKT_PINS_FILE", str(tmp_path / "pins.json"))
    problem = _problem([_order("WHITE", "608 WH"), _order("BLACK", "608 BK"), _order("BIG", "900 BK")],
                       mold_compat={"900*": ["ARM2"]})
    result = solve(problem, time_limit_seconds=10)
    api._state.update(problem=problem, result=result, pins={}, lanes={})
    yield problem, result
    api._state.update(pins={}, lanes={})


def test_pin_fixes_the_machine_and_keeps_the_changeover():
    """Both jobs pinned onto ARM1 an hour apart: the solver keeps them on ARM1,
    but black then white needs the 120-minute purge, so one pin has to give."""
    p = _problem([_order("WHITE", "608 WH"), _order("BLACK", "608 BK")])
    pins = {"BLACK:10": _pin("BLACK:10", 0, 0), "WHITE:10": _pin("WHITE:10", 0, 60)}
    r = solve(p, time_limit_seconds=10, pins=pins)
    ops = {so.order_id: so for so in r.operations}
    assert ops["WHITE"].machine_id == "ARM1" and ops["BLACK"].machine_id == "ARM1"
    first, second = sorted(ops.values(), key=lambda so: so.start)
    rules = lane_rules(p.work_centers[0])
    need = rules.gap(rules.color(f"608 {'WH' if first.order_id == 'WHITE' else 'BK'}"),
                     rules.color(f"608 {'WH' if second.order_id == 'WHITE' else 'BK'}"))
    assert (second.start - first.end).total_seconds() / 60 >= need
    report = r.kpis["pins"]
    assert report["total"] == 2 and report["honored"] == 1
    assert "ARM1 is taken at that time" in report["conflicts"][0]["reason"]


def test_pin_to_a_machine_the_mold_cannot_use_is_reported_not_obeyed():
    p = _problem([_order("BIG", "900 BK")], mold_compat={"900*": ["ARM2"]})
    r = solve(p, time_limit_seconds=10, pins={"BIG:10": _pin("BIG:10", 0, 0)})
    assert r.operations[0].machine_id == "ARM2"
    reasons = [c["reason"] for c in r.kpis["pins"]["conflicts"]]
    assert any("cannot run on ARM1" in x for x in reasons)


def test_no_pins_leaves_the_model_untouched():
    """Same problem with pins=None and pins={} schedules identically."""
    p = _problem([_order("WHITE", "608 WH"), _order("BLACK", "608 BK"), _order("RED", "608 RD")], machines=("ARM1",))
    a = solve(p, time_limit_seconds=10)
    b = solve(p, time_limit_seconds=10, pins={})
    assert a.status == b.status == "OPTIMAL"
    assert a.objective == b.objective
    assert "pins" not in a.kpis and "pins" not in b.kpis


def test_warm_start_reserves_pinned_slots_and_reuses_the_gap_before_them():
    """The seed puts the pinned job on its machine at its time and packs an
    earlier-dispatched job into the idle time in front of it."""
    p = _problem([_order("EARLY", "608 BK"), _order("PINNED", "608 BK")], machines=("ARM1",))
    p.orders[0].due_date = START + timedelta(days=1)  # dispatched first
    rule = p.work_centers[0].changeover
    op_info = {"EARLY:10": (60, 0, 0, 1, "ROTO", ""), "PINNED:10": (60, 0, 0, 1, "ROTO", "")}
    matrix = {"EARLY:10": ("ROTO", (0,), "BK"), "PINNED:10": ("ROTO", (0,), "BK")}
    times, arm = _greedy_schedule(
        p, op_info, {}, matrix, {"ROTO": (rule, DEFAULT_SHADES)}, {"ROTO": 1}, {"PINNED:10": (500, 0)},
    )
    assert times["PINNED:10"] == (500, 560) and arm["PINNED:10"] == 0
    assert times["EARLY:10"] == (0, 60)  # in front of the pin, not queued behind it


def test_planning_view_lanes_are_the_real_machines(live):
    problem, result = live
    body = client.get("/api/focus", params={"wc": "ROTO"}).json()
    lanes = {r["id"]: r["name"] for r in body["resources"]["rows"]}
    assert list(lanes.values()) == ["ARM1", "ARM2"]
    assert body["resources"]["rows"][0]["wcInfo"] == "2 machines \u00b7 color changeovers"
    where = {a["event"]: lanes[a["resource"]] for a in body["assignments"]["rows"]}
    assert where == {so.operation_id: so.machine_id for so in result.operations}
    card = next(e for e in body["events"]["rows"] if e["orderId"] == "WHITE")
    assert card["color"] == "WH" and card["colorHex"] and card["machineId"] in ("ARM1", "ARM2")
    assert capacity_slots(problem.work_centers[0], problem.calendar) == 2


def test_drop_on_a_machine_the_mold_cannot_use_is_refused_with_the_ones_it_fits(live):
    start = (START + timedelta(hours=5)).isoformat()
    bad = client.put("/api/focus/pins", json={"pins": [{"op_id": "BIG:10", "lane": 0, "start": start}]})
    assert bad.status_code == 400
    assert "900 BK cannot run on ARM1" in bad.json()["detail"] and "ARM2" in bad.json()["detail"]
    ok = client.put("/api/focus/pins", json={"pins": [{"op_id": "BIG:10", "lane": 1, "start": start}]})
    assert ok.status_code == 200 and ok.json()["pins"][0]["lane"] == 1


def test_pins_survive_a_restart_and_closed_operations_are_dropped(live):
    problem, _ = live
    start = (START + timedelta(hours=5)).isoformat()
    client.put("/api/focus/pins", json={"pins": [{"op_id": "WHITE:10", "lane": 0, "start": start}]})
    api._state["pins"]["GONE:10"] = _pin("GONE:10", 0, 0)  # an order since finished in BC
    focus.save_pins()

    reloaded = focus._load_pins()  # what a fresh container reads at startup
    assert set(reloaded) == {"WHITE:10", "GONE:10"} and reloaded["WHITE:10"]["lane"] == 0

    assert focus.after_solve(problem) == 1
    assert set(focus._load_pins()) == {"WHITE:10"}


def test_auto_align_runs_light_to_dark_with_the_changeover_gap(live):
    problem, result = live
    rules = lane_rules(problem.work_centers[0])
    ranked = align.rank_ops(problem, result, "ROTO", [{"key": "color"}])
    assert [oid.split(":")[0] for oid in ranked][0] == "WHITE"  # lightest first

    placed = {pl.op_id: pl for pl in align.place(problem, result, "ROTO", ranked, 2, "backfill", None, rules)}
    assert placed["BIG:10"].lane == 1  # only where its mold fits
    by_lane: dict[int, list] = {}
    for pl in placed.values():
        by_lane.setdefault(pl.lane, []).append(pl)
    for lane_ops in by_lane.values():
        lane_ops.sort(key=lambda pl: pl.start)
        for a, b in zip(lane_ops, lane_ops[1:]):
            item = {o.id: o.item_no for o in problem.orders}
            gap = rules.gap(rules.color(item[a.op_id.split(":")[0]]), rules.color(item[b.op_id.split(":")[0]]))
            assert b.start - a.end >= gap
    metrics = align.lineup_metrics(problem, result, list(placed.values()), ranked, rules)
    assert "changeover_hours" in metrics


def test_color_sort_key_only_offered_where_changeovers_exist(live):
    problem, _ = live
    keys, presets = align.available_keys(problem)
    assert "color" in keys and any(p["id"] == "color_campaign" for p in presets)
    plain = SchedulingProblem(horizon_start=START, work_centers=[WorkCenter(id="PRESS")])
    keys, presets = align.available_keys(plain)
    assert "color" not in keys and not any(p["id"] == "color_campaign" for p in presets)
