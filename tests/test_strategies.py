"""Strategy weight profiles."""
from datetime import datetime, timedelta

import pytest

from takt.engine.strategies import apply_strategy
from takt.models import (
    DemandLink,
    Operation,
    PlantCalendar,
    ProductionOrder,
    SchedulingProblem,
    WorkCenter,
)

HORIZON = datetime(2026, 10, 26, 6, 0)


def _order(oid: str, due_days: int = 5, wc: str = "PRESS", **kwargs) -> ProductionOrder:
    return ProductionOrder(
        id=oid,
        due_date=HORIZON + timedelta(days=due_days),
        operations=[
            Operation(id=f"{oid}-10", order_id=oid, sequence=1, work_center_id=wc,
                      setup_minutes=10, run_minutes=100)
        ],
        **kwargs,
    )


def _problem(orders: list[ProductionOrder]) -> SchedulingProblem:
    return SchedulingProblem(
        horizon_start=HORIZON,
        calendar=PlantCalendar(),
        work_centers=[WorkCenter(id="PRESS"), WorkCenter(id="PACK", machines=2)],
        orders=orders,
    )


def test_invalid_strategy_rejected():
    with pytest.raises(ValueError):
        apply_strategy(_problem([_order("A")]), "nope")


def test_due_resets_weights():
    o = _order("A")
    o.weight = 9
    apply_strategy(_problem([o]), "due")
    assert o.weight == 1


def test_tier_weights_and_upstream_flow():
    top = _order("TOP", demand_links=[DemandLink(kind="sales", document_no="S-1", tier="X")])
    low = _order("LOW", demand_links=[DemandLink(kind="sales", document_no="S-2", tier="D")])
    feeder = _order("FEEDER")  # supplies TOP, inherits its tier
    top.predecessor_order_ids = ["FEEDER"]
    unknown = _order("UNK")  # no sales pegging
    apply_strategy(_problem([top, low, feeder, unknown]), "tier")
    assert top.weight == 10
    assert low.weight == 1
    assert feeder.weight == 10
    assert unknown.weight == 2


def test_revenue_scales_and_sums_downstream():
    big = _order("BIG", demand_links=[DemandLink(kind="sales", document_no="S-1", amount=90000)])
    small = _order("SMALL", demand_links=[DemandLink(kind="sales", document_no="S-2", amount=9000)])
    feeder = _order("FEEDER")
    big.predecessor_order_ids = ["FEEDER"]
    apply_strategy(_problem([big, small, feeder]), "revenue")
    assert big.weight == 10 and feeder.weight == 10
    assert small.weight == 2


def test_oldest_prioritizes_earliest_due():
    old = _order("OLD", due_days=-30)
    new = _order("NEW", due_days=30)
    apply_strategy(_problem([old, new]), "oldest")
    assert old.weight == 10
    assert new.weight == 1


def test_ready_boosts_material_ready_orders():
    gated = _order("GATED")
    gated.release_date = HORIZON + timedelta(days=10)
    busy_ready = _order("BUSY")  # ready, but PRESS is the loaded WC
    open_ready = _order("OPEN", wc="PACK")  # ready and PACK has lighter per-machine load
    apply_strategy(_problem([gated, busy_ready, open_ready]), "ready")
    assert gated.weight == 1
    assert busy_ready.weight == 7
    assert open_ready.weight == 10
