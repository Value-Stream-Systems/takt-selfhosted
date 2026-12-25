from datetime import datetime

from takt.data.semantics import prune_unpegged_planned
from takt.models import DemandLink, ProductionOrder

DUE = datetime(2026, 11, 2)


def _o(oid: str, status: int, links=(), preds=()) -> ProductionOrder:
    return ProductionOrder(
        id=oid, nav_status=status, due_date=DUE,
        demand_links=list(links), predecessor_order_ids=list(preds),
    )


def test_prune_keeps_pegged_planned_and_their_suppliers():
    orders = {
        "REL-1": _o("REL-1", 3, preds=["PLO-SUB1"]),
        "PLO-SUB1": _o("PLO-SUB1", 1, links=[DemandLink(kind="prod_order", document_no="REL-1")]),
        "PLO-SO": _o("PLO-SO", 1, links=[DemandLink(kind="sales", document_no="S-1")], preds=["PLO-SUB2"]),
        "PLO-SUB2": _o("PLO-SUB2", 1, links=[DemandLink(kind="prod_order", document_no="PLO-SO")]),
        "PLO-NOISE": _o("PLO-NOISE", 1),
        "PLO-ORPHAN": _o("PLO-ORPHAN", 1, preds=["PLO-ORPHAN-SUB"]),
        "PLO-ORPHAN-SUB": _o(
            "PLO-ORPHAN-SUB", 1, links=[DemandLink(kind="prod_order", document_no="PLO-ORPHAN")]
        ),
        "FPO-1": _o("FPO-1", 2),
    }
    prune_unpegged_planned(orders)
    assert set(orders) == {"REL-1", "PLO-SUB1", "PLO-SO", "PLO-SUB2", "FPO-1"}


def test_prune_drops_links_to_removed_consumers():
    orders = {
        "REL-1": _o("REL-1", 3, links=[DemandLink(kind="prod_order", document_no="PLO-X")]),
        "PLO-X": _o("PLO-X", 1, preds=["REL-1"]),
    }
    prune_unpegged_planned(orders)
    assert set(orders) == {"REL-1"}
    assert orders["REL-1"].demand_links == []
