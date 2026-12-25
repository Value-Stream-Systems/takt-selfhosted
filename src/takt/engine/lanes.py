"""Machine-lane assignment for a work center's scheduled operations.

NAV records which work center an operation runs on, not which machine, so
lanes are a Takt assignment: interval partitioning that keeps each op on its
previous lane when that lane is still free (stable across re-solves).
"""
from __future__ import annotations

from ..models import ScheduledOperation


def assign_lanes(
    ops: list[ScheduledOperation], previous: dict[str, int] | None = None
) -> dict[str, int]:
    """Map operation id -> 0-based lane so no two ops on a lane overlap."""
    previous = previous or {}
    lane_free_at: list = []  # lane index -> end datetime of its last op
    out: dict[str, int] = {}
    for op in sorted(ops, key=lambda o: (o.start, o.end, o.operation_id)):
        free = [i for i, t in enumerate(lane_free_at) if t <= op.start]
        want = previous.get(op.operation_id)
        if want is not None and want in free:
            lane = want
        elif want is not None and want >= len(lane_free_at):
            lane_free_at.extend([op.start] * (want + 1 - len(lane_free_at)))
            lane = want
        elif free:
            lane = free[0]
        else:
            lane = len(lane_free_at)
            lane_free_at.append(op.start)
        lane_free_at[lane] = op.end
        out[op.operation_id] = lane
    return out
