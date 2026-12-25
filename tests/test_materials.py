from datetime import datetime, timedelta

from takt.data.materials import (
    ComponentDemand,
    SupplySchedule,
    compute_release_dates,
    parse_lead_time_days,
)
from takt.models import Operation, ProductionOrder

START = datetime(2026, 10, 26, 6, 0)


def _order(oid: str, due_days: int) -> ProductionOrder:
    return ProductionOrder(
        id=oid,
        due_date=START + timedelta(days=due_days),
        operations=[Operation(id=f"{oid}:10", order_id=oid, sequence=10, work_center_id="WC", run_minutes=60)],
    )


def test_parse_lead_time_days():
    assert parse_lead_time_days("39\x02") == 39  # NAV SQL encoding for D
    assert parse_lead_time_days("27\x04") == 189  # chr(4) = W (not M!)
    assert parse_lead_time_days("6\x05") == 180  # chr(5) = M
    assert parse_lead_time_days("2W") == 14
    assert parse_lead_time_days("1M") == 30
    assert parse_lead_time_days("5D") == 5
    assert parse_lead_time_days("") == 14
    assert parse_lead_time_days(None) == 14


def test_on_hand_covers_demand_no_release_date():
    o = _order("O1", 5)
    compute_release_dates(
        [o],
        [ComponentDemand(order_id="O1", item_no="RM1", qty=10)],
        {"RM1": SupplySchedule(on_hand=50)},
        START,
    )
    assert o.release_date is None


def test_shortfall_waits_for_purchase_receipt():
    o = _order("O1", 5)
    receipt_date = START + timedelta(days=3)
    compute_release_dates(
        [o],
        [ComponentDemand(order_id="O1", item_no="RM1", qty=10)],
        {"RM1": SupplySchedule(on_hand=4, receipts=[(receipt_date, 100)])},
        START,
    )
    assert o.release_date == receipt_date


def test_earlier_due_order_gets_stock_first():
    early, late = _order("EARLY", 2), _order("LATE", 9)
    receipt_date = START + timedelta(days=6)
    supply = {"RM1": SupplySchedule(on_hand=10, receipts=[(receipt_date, 10)])}
    compute_release_dates(
        [late, early],  # order in list must not matter
        [
            ComponentDemand(order_id="EARLY", item_no="RM1", qty=10),
            ComponentDemand(order_id="LATE", item_no="RM1", qty=10),
        ],
        supply,
        START,
    )
    assert early.release_date is None  # got the stock
    assert late.release_date == receipt_date  # waits for the PO


def test_no_supply_falls_back_to_lead_time():
    o = _order("O1", 5)
    compute_release_dates(
        [o],
        [ComponentDemand(order_id="O1", item_no="RM1", qty=10)],
        {"RM1": SupplySchedule(on_hand=0, lead_days=21)},
        START,
    )
    assert o.release_date == START + timedelta(days=21)


def test_prod_order_supplied_component_ignored():
    o = _order("O1", 5)
    compute_release_dates(
        [o],
        [ComponentDemand(order_id="O1", item_no="SUB1", qty=10, supplied_by_prod_order=True)],
        {},
        START,
    )
    assert o.release_date is None
