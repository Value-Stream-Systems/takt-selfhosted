"""Planning strategies: translate planner intent into CP-SAT order weights.

Weights multiply tardiness in the objective, so a weight-10 order is ten
times more expensive to delay than a weight-1 order.
"""
from __future__ import annotations

from ..models import SchedulingProblem

STRATEGIES = {
    "due": "Balanced — minimize total lateness",
    "tier": "Customer tier first (X highest … D lowest)",
    "revenue": "Highest revenue first",
    "oldest": "Oldest orders first",
    "ready": "Ready to run first (material on hand, open capacity)",
}

# BC stores the Tier field as a letter (blank = untiered); NAV stored the
# option's integer index: 0=X (highest) … 4=D. Accept both.
_TIER_WEIGHT = {
    "X": 10, "A": 7, "B": 5, "C": 3, "D": 1,
    "0": 10, "1": 7, "2": 5, "3": 3, "4": 1,
}
_UNKNOWN_TIER_WEIGHT = 2


def _consumers_map(problem: SchedulingProblem) -> dict[str, list[str]]:
    consumers: dict[str, list[str]] = {}
    for o in problem.orders:
        for p in o.predecessor_order_ids:
            consumers.setdefault(p, []).append(o.id)
    return consumers


def _flow_upstream(
    problem: SchedulingProblem, direct: dict[str, float], combine: str
) -> dict[str, float]:
    """Push demand-side value up the supply chain so feeder orders inherit it."""
    consumers = _consumers_map(problem)
    memo: dict[str, float] = {}

    def value(oid: str, stack: frozenset[str]) -> float:
        if oid in memo:
            return memo[oid]
        if oid in stack:  # cycle guard
            return 0.0
        downstream = [value(c, stack | {oid}) for c in consumers.get(oid, ())]
        own = direct.get(oid, 0.0)
        if combine == "max":
            v = max([own, *downstream]) if downstream else own
        else:  # sum
            v = own + sum(downstream)
        memo[oid] = v
        return v

    return {o.id: value(o.id, frozenset()) for o in problem.orders}


def apply_strategy(problem: SchedulingProblem, strategy: str) -> None:
    if strategy not in STRATEGIES:
        raise ValueError(f"strategy must be one of {sorted(STRATEGIES)}")
    for o in problem.orders:
        o.weight = 1
    if strategy == "due":
        return

    if strategy == "tier":
        direct = {
            o.id: float(
                max(
                    (_TIER_WEIGHT.get(d.tier.upper(), 0) for d in o.demand_links if d.kind == "sales"),
                    default=0,
                )
            )
            for o in problem.orders
        }
        flowed = _flow_upstream(problem, direct, combine="max")
        for o in problem.orders:
            o.weight = int(flowed[o.id]) or _UNKNOWN_TIER_WEIGHT

    elif strategy == "revenue":
        direct = {
            o.id: sum(d.amount for d in o.demand_links if d.kind == "sales")
            for o in problem.orders
        }
        flowed = _flow_upstream(problem, direct, combine="sum")
        top = max(flowed.values(), default=0.0)
        for o in problem.orders:
            o.weight = 1 + round(9 * flowed[o.id] / top) if top > 0 else 1

    elif strategy == "oldest":
        dues = [o.due_date for o in problem.orders]
        oldest, newest = min(dues), max(dues)
        span = max((newest - oldest).total_seconds(), 1.0)
        for o in problem.orders:
            age = (newest - o.due_date).total_seconds() / span  # 1 = oldest
            o.weight = 1 + round(9 * age)

    elif strategy == "ready":
        # Entry work-center load: minutes of queued work per machine
        load: dict[str, float] = {}
        machines = {w.id: max(w.machines, 1) for w in problem.work_centers}
        for o in problem.orders:
            for op in o.operations:
                load[op.work_center_id] = load.get(op.work_center_id, 0.0) + op.total_minutes / machines.get(op.work_center_id, 1)
        sorted_loads = sorted(load.values())
        if sorted_loads:
            mid = len(sorted_loads) // 2
            median = (
                sorted_loads[mid]
                if len(sorted_loads) % 2
                else (sorted_loads[mid - 1] + sorted_loads[mid]) / 2
            )
        else:
            median = 0.0
        for o in problem.orders:
            ready = o.release_date is None or o.release_date <= problem.horizon_start
            if not ready:
                o.weight = 1
                continue
            entry_wc = o.operations[0].work_center_id if o.operations else ""
            open_capacity = load.get(entry_wc, 0.0) <= median
            o.weight = 10 if open_capacity else 7
