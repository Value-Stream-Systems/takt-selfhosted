"""Auto-align a work center's lineup: rank operations by planner sort keys,
then place them on machine lanes (strict order or backfill), in working
minutes so nights/weekends are respected.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from ..models import ScheduleResult, SchedulingProblem
from .calendar import datetime_to_working_minutes, working_minutes_to_datetime
from .campaign import LaneRules, earliest_on_machine, is_matrix_wc, lane_rules
from .strategies import _flow_upstream

# key -> (label, default direction)
SORT_KEYS: dict[str, tuple[str, str]] = {
    "tier": ("Customer tier", "asc"),
    "due": ("Due date", "asc"),
    "ship": ("Ship date", "asc"),
    "revenue": ("Revenue", "desc"),
    "status": ("BC status (Released first)", "asc"),
    "ready": ("Material ready", "asc"),
    "item": ("Item / setup group", "asc"),
    "age": ("Order age", "asc"),
    "slack": ("Slack (most urgent)", "asc"),
    "color": ("Color (light to dark)", "asc"),
}

BUILTIN_PRESETS: list[dict] = [
    {"id": "tier_due", "name": "Tier, then due date", "keys": [{"key": "tier"}, {"key": "due"}]},
    {"id": "due", "name": "Due date", "keys": [{"key": "due"}]},
    {"id": "ship", "name": "Ship date", "keys": [{"key": "ship"}]},
    {"id": "revenue", "name": "Revenue at risk", "keys": [{"key": "revenue"}, {"key": "due"}]},
    {"id": "released_first", "name": "Released first, then due date", "keys": [{"key": "status"}, {"key": "due"}]},
    {"id": "fewest_setups", "name": "Fewest setups", "keys": [{"key": "item"}, {"key": "due"}]},
    {"id": "critical", "name": "Most urgent first (slack)", "keys": [{"key": "slack"}]},
    {"id": "color_campaign", "name": "Color campaign (light to dark)", "keys": [{"key": "color"}, {"key": "due"}]},
]

# only meaningful where a work center is scheduled machine by machine with changeovers
_CHANGEOVER_ONLY_KEYS = {"color"}


def available_keys(problem: SchedulingProblem | None) -> tuple[dict[str, tuple[str, str]], list[dict]]:
    """Sort keys and built-in presets to offer: the color ones only when some
    work center actually has a changeover rule."""
    if problem is not None and any(is_matrix_wc(wc) for wc in problem.work_centers):
        return SORT_KEYS, BUILTIN_PRESETS
    keys = {k: v for k, v in SORT_KEYS.items() if k not in _CHANGEOVER_ONLY_KEYS}
    presets = [p for p in BUILTIN_PRESETS if not any(k["key"] in _CHANGEOVER_ONLY_KEYS for k in p["keys"])]
    return keys, presets

_TIER_RANK = {"X": 0, "A": 1, "B": 2, "C": 3, "D": 4, "0": 0, "1": 1, "2": 2, "3": 3, "4": 4}
_NO_CUSTOMER_TIER = 3  # stock / ship-from-stock orders rank as tier C


@dataclass
class Placement:
    op_id: str
    lane: int
    start: float  # working minutes from horizon start
    end: float


def _wm(problem: SchedulingProblem, dt: datetime) -> float:
    return datetime_to_working_minutes(problem.calendar, problem.horizon_start, dt)


def _dt(problem: SchedulingProblem, wm: float, start: bool) -> datetime:
    return working_minutes_to_datetime(problem.calendar, problem.horizon_start, wm, roll_forward=start)


def op_minutes(problem: SchedulingProblem, so) -> float:
    """Working minutes an operation occupies a lane.

    Sized from setup + run (not its current span): overdue ops sit before the
    horizon, where their wall-clock span maps to zero working time.
    """
    model = next((op for o in problem.orders if o.id == so.order_id for op in o.operations if op.id == so.operation_id), None)
    if model is not None and model.floor_status in ("running", "paused") and model.floor_remaining_minutes is not None:
        return max(model.floor_remaining_minutes, 1.0)
    cc = max(int(model.concurrent_capacities or 1), 1) if model is not None else 1
    nominal = so.setup_minutes + so.run_minutes / cc
    span = _wm(problem, so.end) - _wm(problem, so.start)
    return max(nominal if nominal > 0 else span, 1.0)


def order_tiers(problem: SchedulingProblem) -> dict[str, int]:
    """Best customer tier per order (0=X … 4=D), inherited by feeder orders."""
    direct: dict[str, float] = {}
    for o in problem.orders:
        ranks = [_TIER_RANK[d.tier.upper()] for d in o.demand_links if d.kind == "sales" and d.tier.upper() in _TIER_RANK]
        if ranks:
            direct[o.id] = 5.0 - min(ranks)  # flow on a "higher is better" scale
    flowed = _flow_upstream(problem, direct, combine="max")
    return {oid: (int(5 - v) if v > 0 else _NO_CUSTOMER_TIER) for oid, v in flowed.items()}


def _key_values(problem: SchedulingProblem, result: ScheduleResult, wc_id: str) -> dict[str, dict[str, float | str]]:
    """Sort-key value per operation on this work center (lower sorts first, before direction)."""
    orders = {o.id: o for o in problem.orders}
    tiers = order_tiers(problem)
    revenue = _flow_upstream(
        problem,
        {o.id: sum(d.amount for d in o.demand_links if d.kind == "sales") for o in problem.orders},
        combine="sum",
    )
    ops = [op for op in result.operations if op.work_center_id == wc_id]
    center = next((w for w in problem.work_centers if w.id == wc_id), None)
    rules = lane_rules(center) if center is not None else None
    by_order: dict[str, list] = {}
    for so in result.operations:
        by_order.setdefault(so.order_id, []).append(so)
    item_first_due: dict[str, float] = {}
    for op in ops:
        o = orders.get(op.order_id)
        if o:
            due = _wm(problem, o.due_date)
            item_first_due[o.item_no] = min(item_first_due.get(o.item_no, due), due)

    values: dict[str, dict[str, float | str]] = {}
    for op in ops:
        o = orders.get(op.order_id)
        if o is None:
            continue
        due = _wm(problem, o.due_date)
        ships = [d.ship_date for d in o.demand_links if d.kind == "sales" and d.ship_date]
        ready = _wm(problem, o.release_date) if o.release_date else 0.0
        remaining = sum(
            op_minutes(problem, so)
            for so in by_order.get(o.id, [])
            if so.start >= op.start
        )
        values[op.operation_id] = {
            "tier": tiers.get(o.id, _NO_CUSTOMER_TIER),
            "due": due,
            "ship": _wm(problem, min(ships)) if ships else due,
            "revenue": revenue.get(o.id, 0.0),
            "status": -o.nav_status,
            "ready": ready,
            # group same items together, groups ordered by their earliest due date
            "item": f"{item_first_due.get(o.item_no, due):014.1f}|{o.item_no}",
            "age": o.id,
            "slack": due - ready - remaining,
            # shade rank first so light runs before dark, same colors stay together
            "color": f"{rules.shade(o.item_no):02d}|{rules.color(o.item_no)}" if rules else "",
        }
    return values


def rank_ops(
    problem: SchedulingProblem, result: ScheduleResult, wc_id: str, keys: list[dict]
) -> list[str]:
    """Operation ids on the work center, best first by the planner's sort keys."""
    values = _key_values(problem, result, wc_id)
    ordered = sorted(values, key=lambda oid: (values[oid]["due"], oid))  # stable fallback
    for spec in reversed(keys):
        key = spec.get("key")
        if key not in SORT_KEYS:
            raise ValueError(f"Unknown sort key: {key}")
        desc = (spec.get("dir") or SORT_KEYS[key][1]) == "desc"
        ordered.sort(key=lambda oid: values[oid][key], reverse=desc)
    return ordered


def _earliest_gap(busy: list[tuple[float, float]], est: float, dur: float) -> float:
    t = est
    for s, e in sorted(busy):
        if e <= t:
            continue
        if s >= t + dur:
            break
        t = max(t, e)
    return t


def place(
    problem: SchedulingProblem,
    result: ScheduleResult,
    wc_id: str,
    ranked: list[str],
    n_lanes: int,
    mode: str = "backfill",
    fixed: dict[str, tuple[int, datetime]] | None = None,
    rules: LaneRules | None = None,
) -> list[Placement]:
    """Place ranked ops on lanes at their earliest feasible start.

    `fixed` holds ops that must stay put (manual pins): op_id -> (lane, start).
    Backfill lets a lower-ranked op use an idle gap only where it delays no
    higher-ranked op (they were placed first); strict never starts an op
    before the one ranked above it.
    With `rules` (a work center scheduled machine by machine) each lane is a
    real machine: an op only goes where its mold fits, and the changeover gap
    to its neighbours is kept.
    """
    fixed = fixed or {}
    orders = {o.id: o for o in problem.orders}
    sched = {so.operation_id: so for so in result.operations}
    op_model = {op.id: op for o in problem.orders for op in o.operations}
    dur = {oid: op_minutes(problem, sched[oid]) for oid in ranked if oid in sched}

    def item_of(oid: str) -> str:
        o = orders.get(sched[oid].order_id)
        return o.item_no if o else ""

    color_of = {oid: rules.color(item_of(oid)) for oid in dur} if rules else {}

    def book(lane: int, s: float, oid: str) -> None:
        lanes_busy[lane].append((s, s + dur[oid], color_of[oid]) if rules else (s, s + dur[oid]))

    def fit(lane: int, est: float, oid: str) -> float:
        if rules:
            return earliest_on_machine(lanes_busy[lane], est, dur[oid], color_of[oid], rules.gap)
        return _earliest_gap(lanes_busy[lane], est, dur[oid])

    def lanes_for(oid: str):
        if rules:
            fits = [i for i in rules.allowed(item_of(oid)) if i < len(lanes_busy)]
            if fits:
                return fits
        return range(len(lanes_busy))

    # routing predecessor on another work center (current schedule)
    prev_end: dict[str, float] = {}
    for o in problem.orders:
        seq = sorted((op for op in o.operations if op.id in sched), key=lambda op: op.sequence)
        for a, b in zip(seq, seq[1:]):
            if b.id in dur and a.work_center_id != wc_id:
                prev_end[b.id] = _wm(problem, sched[a.id].end)
    # feeder orders (made-in-house components) must finish before the consumer starts
    order_done: dict[str, float] = {}
    for so in result.operations:
        order_done[so.order_id] = max(order_done.get(so.order_id, 0.0), _wm(problem, so.end))

    lanes_busy: list[list[tuple]] = [[] for _ in range(max(n_lanes, 1))]
    out: list[Placement] = []
    for oid, (lane, start) in fixed.items():
        if oid not in dur:
            continue
        while lane >= len(lanes_busy):
            lanes_busy.append([])
        s = _wm(problem, start)
        book(lane, s, oid)
        out.append(Placement(oid, lane, s, s + dur[oid]))

    floor_start = 0.0
    for oid in ranked:
        if oid in fixed or oid not in dur:
            continue
        o = orders.get(sched[oid].order_id)
        op = op_model.get(oid)
        if op is not None and op.floor_status in ("running", "done"):
            est = _wm(problem, sched[oid].start)  # already on the floor: stays where it is
        else:
            est = max(
                _wm(problem, o.release_date) if o and o.release_date else 0.0,
                prev_end.get(oid, 0.0),
                *(order_done.get(p, 0.0) for p in (o.predecessor_order_ids if o else [])),
            )
            if mode == "strict":
                est = max(est, floor_start)
        best: tuple[float, int] | None = None
        for i in lanes_for(oid):
            t = fit(i, est, oid)
            if best is None or t < best[0]:
                best = (t, i)
        t, lane = best
        book(lane, t, oid)
        out.append(Placement(oid, lane, t, t + dur[oid]))
        floor_start = max(floor_start, t)
    return out


def lineup_metrics(
    problem: SchedulingProblem, result: ScheduleResult, placements: list[Placement], ranked: list[str],
    rules: LaneRules | None = None,
) -> dict:
    orders = {o.id: o for o in problem.orders}
    sched = {so.operation_id: so for so in result.operations}
    late_ops: set[str] = set()
    for p in placements:
        o = orders.get(sched[p.op_id].order_id)
        if o and p.end > _wm(problem, o.due_date):
            late_ops.add(p.op_id)
    setups = 0
    idle = 0.0
    changeover = 0.0
    by_lane: dict[int, list[Placement]] = {}
    for p in placements:
        by_lane.setdefault(p.lane, []).append(p)
    for lane_ops in by_lane.values():
        lane_ops.sort(key=lambda p: p.start)
        last_item = None
        for i, p in enumerate(lane_ops):
            o = orders.get(sched[p.op_id].order_id)
            item = o.item_no if o else ""
            if item != last_item:
                setups += 1
            if rules and i:
                changeover += rules.gap(rules.color(last_item or ""), rules.color(item))
            last_item = item
            if i:
                idle += max(p.start - lane_ops[i - 1].end, 0.0)
    first_slip = next((oid for oid in ranked if oid in late_ops), None)
    end = max((p.end for p in placements), default=0.0)
    out = {
        "ops": len(placements),
        "late": len(late_ops),
        "setups": setups,
        "idle_hours": round(idle / 60.0, 1),
        "first_slip": sched[first_slip].order_id if first_slip else None,
        "finish": _dt(problem, end, start=False).isoformat() if placements else None,
    }
    if rules:
        out["changeover_hours"] = round(changeover / 60.0, 1)
    return out


def to_rows(problem: SchedulingProblem, placements: list[Placement]) -> list[dict]:
    return [
        {
            "op_id": p.op_id,
            "lane": p.lane,
            "start": _dt(problem, p.start, start=True).isoformat(),
            "end": _dt(problem, p.end, start=False).isoformat(),
        }
        for p in placements
    ]
