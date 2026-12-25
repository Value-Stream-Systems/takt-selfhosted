"""BC loader assembly test: canned API rows -> SchedulingProblem."""
from __future__ import annotations

from datetime import datetime

from takt.data.bc_loader import load_bc_problem

START = datetime(2026, 12, 7)


class FakeBC:
    """Stands in for BCClient; returns canned Takt API rows."""

    def __init__(self) -> None:
        self.rows: dict[str, list[dict]] = {
            "taktWorkCenters": [
                {"no": "WC100", "name": "Assembly", "efficiency": 100,
                 "unitOfMeasureCode": "MINUTES", "queueTime": 30,
                 "queueTimeUnitOfMeasCode": "MINUTES"},
                {"no": "WC200", "name": "Paint", "efficiency": 100,
                 "unitOfMeasureCode": "MINUTES", "queueTime": 0,
                 "queueTimeUnitOfMeasCode": ""},
            ],
            "taktMachineCenters": [
                {"no": "MC1", "workCenterNo": "WC200"},
                {"no": "MC2", "workCenterNo": "WC200"},
            ],
            "taktCalendarEntries": [],
            "taktProductionOrders": [
                {"no": "PO1", "description": "Finished good", "status": "Released",
                 "dueDate": "2026-12-20", "systemId": "id-1"},
                {"no": "PO2", "description": "Subassembly", "status": "Firm_x0020_Planned",
                 "dueDate": "2026-12-15", "systemId": "id-2"},
            ],
            "taktProdOrderLines": [
                {"status": "Released", "prodOrderNo": "PO1", "lineNo": 10000,
                 "itemNo": "FG", "remainingQuantity": 10, "quantity": 12, "scrapPct": 0},
                {"status": "Firm_x0020_Planned", "prodOrderNo": "PO2", "lineNo": 10000,
                 "itemNo": "SUB", "remainingQuantity": 5, "quantity": 5, "scrapPct": 0},
            ],
            "taktProdOrderRoutingLines": [
                {"status": "Released", "prodOrderNo": "PO1", "operationNo": "10",
                 "no": "WC100", "description": "Assemble",
                 "setupTime": 30, "setupTimeUnitOfMeasCode": "MINUTES",
                 "runTime": 6, "runTimeUnitOfMeasCode": "MINUTES",
                 "expectedCapacityNeed": 0, "moveTime": 0, "waitTime": 0,
                 "moveTimeUnitOfMeasCode": "", "waitTimeUnitOfMeasCode": "",
                 "scrapFactorPct": 0, "sendAheadQuantity": 0, "concurrentCapacities": 1,
                 "scrapFactorPctAccumulated": None, "fixedScrapQtyAccum": None,
                 "startingDateTime": "2026-12-10T06:00:00Z",
                 "endingDateTime": "2026-12-10T08:00:00Z"},
                {"status": "Firm_x0020_Planned", "prodOrderNo": "PO2", "operationNo": "10",
                 "no": "WC200", "description": "Paint sub",
                 "setupTime": 1, "setupTimeUnitOfMeasCode": "HOURS",
                 "runTime": 0.5, "runTimeUnitOfMeasCode": "HOURS",
                 "lotSize": 5,
                 "expectedCapacityNeed": 0, "moveTime": 0, "waitTime": 0,
                 "moveTimeUnitOfMeasCode": "", "waitTimeUnitOfMeasCode": "",
                 "scrapFactorPct": 0, "sendAheadQuantity": 0, "concurrentCapacities": 1,
                 "scrapFactorPctAccumulated": None, "fixedScrapQtyAccum": None,
                 "startingDateTime": None, "endingDateTime": None},
            ],
            "taktReservationEntries": [
                # PO2 output feeds PO1's component demand (order-to-order pegging)
                {"entryNo": 1, "positive": True, "sourceType": 5406, "sourceId": "PO2",
                 "sourceRefNo": 0, "sourceProdOrderLine": 10000, "itemNo": "SUB",
                 "quantityBase": 5, "shipmentDate": None},
                {"entryNo": 1, "positive": False, "sourceType": 5407, "sourceId": "PO1",
                 "sourceRefNo": 10000, "sourceProdOrderLine": 10000, "itemNo": "SUB",
                 "quantityBase": -5, "shipmentDate": None},
                # PO1 output is pegged to sales order SO1
                {"entryNo": 2, "positive": True, "sourceType": 5406, "sourceId": "PO1",
                 "sourceRefNo": 0, "sourceProdOrderLine": 10000, "itemNo": "FG",
                 "quantityBase": 10, "shipmentDate": None},
                {"entryNo": 2, "positive": False, "sourceType": 37, "sourceId": "SO1",
                 "sourceRefNo": 10000, "sourceProdOrderLine": 0, "itemNo": "FG",
                 "quantityBase": -10, "shipmentDate": "2026-12-22"},
            ],
            "taktSalesLines": [
                {"documentNo": "SO1", "lineNo": 10000, "customerName": "Acme Corp",
                 "customerTier": "A",
                 "itemNo": "FG", "description": "Finished good", "outstandingQty": 10,
                 "shipmentDate": "2026-12-22", "outstandingAmount": 1500.0},
            ],
            "taktProdOrderComponents": [
                {"status": "Released", "prodOrderNo": "PO1", "itemNo": "SUB",
                 "remainingQuantity": 5},
                {"status": "Released", "prodOrderNo": "PO1", "itemNo": "RM",
                 "remainingQuantity": 20},
            ],
            "taktItems": [
                {"no": "RM", "description": "Raw material",
                 "leadTimeCalculation": "5D", "inventory": 5},
                {"no": "SUB", "description": "Subassembly item",
                 "leadTimeCalculation": "", "inventory": 0},
            ],
            "taktPurchaseLines": [
                # fully received, but the PO was never closed: it must not look like a coming receipt
                {"documentNo": "PUR0", "no": "RM", "outstandingQtyBase": 0,
                 "expectedReceiptDate": "2026-12-01"},
                {"documentNo": "PUR1", "no": "RM", "outstandingQtyBase": 15,
                 "expectedReceiptDate": "2026-12-12"},
            ],
            "taktCapacityLedgerEntries": [
                {"orderNo": "PO1", "operationNo": "10", "outputQuantity": 2},
            ],
            "taktItemLedgerEntries": [
                {"orderNo": "PO1", "itemNo": "RM", "quantity": -8},
            ],
        }

    def get_all(self, entity_set, select=None, filter_=None, page_size=5000):
        return list(self.rows.get(entity_set, []))


def _problem():
    return load_bc_problem(horizon_start=START, client=FakeBC())


def test_orders_and_status_mapping():
    p = _problem()
    by_id = {o.id: o for o in p.orders}
    assert set(by_id) == {"PO1", "PO2"}
    assert by_id["PO1"].nav_status == 3  # Released
    assert by_id["PO2"].nav_status == 2  # Firm Planned (OData-encoded space)
    assert by_id["PO1"].quantity == 10
    assert by_id["PO1"].finished_qty == 2  # 12 total - 10 remaining


def test_routing_times_use_uom_and_queue_inherits():
    p = _problem()
    op1 = {o.id: o for o in p.orders}["PO1"].operations[0]
    assert op1.setup_minutes == 30  # MINUTES passthrough
    assert op1.run_minutes == 60  # 6 min/unit * 10 remaining
    assert op1.queue_minutes == 30  # WC100 queue time
    op2 = {o.id: o for o in p.orders}["PO2"].operations[0]
    assert op2.setup_minutes == 60  # 1 HOUR -> 60 min
    # 0.5 HOURS per Lot Size of 5 (one multi-cavity cycle) x 5 remaining = 1 cycle
    assert op2.run_minutes == 30


def test_pegging_links():
    p = _problem()
    by_id = {o.id: o for o in p.orders}
    assert by_id["PO1"].predecessor_order_ids == ["PO2"]
    sales = [d for d in by_id["PO1"].demand_links if d.kind == "sales"]
    assert len(sales) == 1
    assert sales[0].document_no == "SO1"
    assert sales[0].customer == "Acme Corp"
    assert sales[0].amount == 1500.0
    assert sales[0].quantity == 10
    assert sales[0].tier == "A"  # customer Takt Tier from the sales line API
    assert sales[0].soft is False  # hard reservation, no soft inference added


def test_components_supply_and_postings():
    p = _problem()
    po1 = {o.id: o for o in p.orders}["PO1"]
    comps = {c.item_no: c for c in po1.components}
    assert comps["SUB"].supplied_by_prod_order is True
    rm = comps["RM"]
    assert rm.on_hand == 5
    assert rm.on_po == 15
    assert rm.lead_days == 5
    assert rm.next_receipt_po == "PUR1"
    assert rm.consumed_qty == 8  # posted consumption (negative ledger qty)
    assert po1.operations[0].posted_output_qty == 2


def test_work_centers_and_open_sales():
    p = _problem()
    wcs = {w.id: w for w in p.work_centers}
    assert wcs["WC100"].machines == 1
    assert wcs["WC200"].machines == 2  # two machine centers
    assert len(p.open_sales) == 1
    assert p.open_sales[0].customer == "Acme Corp"


def test_a_machine_center_named_by_a_routing_is_a_center_of_its_own():
    """Business Central lets a routing line point at one machine center instead of its work
    center. That machine gets its name and the shifts of the work center it belongs to."""
    bc = FakeBC()
    bc.rows["taktMachineCenters"][0]["name"] = "Painting cabin"
    bc.rows["taktProdOrderRoutingLines"][1]["no"] = "MC1"  # PO2 is painted in cabin MC1, not anywhere in WC200
    bc.rows["taktCalendarEntries"] = [
        {"capacityType": "Work Center", "no": "WC200", "date": f"2026-12-{day:02d}", "startingTime": "06:00:00",
         "endingTime": "22:00:00", "capacityEffective": 1920}
        for day in (14, 15, 16, 17, 18)]
    p = load_bc_problem(horizon_start=START, client=bc)
    wcs = {w.id: w for w in p.work_centers}
    assert (wcs["MC1"].name, wcs["MC1"].machines, wcs["MC1"].daily_hours, wcs["MC1"].days_week) == (
        "Painting cabin", 1, 16.0, 5)
    assert "MC2" not in wcs                 # no routing points at it: it stays a machine of WC200
    assert wcs["WC200"].machines == 2       # and the work center is as it was
    assert {o.id: o for o in p.orders}["PO2"].operations[0].work_center_id == "MC1"


def test_work_center_grouping_from_bc():
    """BC default dimensions and the work center group both become board groupings."""
    bc = FakeBC()
    bc.rows["taktWorkCenters"][0]["workCenterGroupCode"] = "1"
    bc.rows["taktWorkCenters"][1]["workCenterGroupCode"] = ""  # blank group is not a value
    bc.rows["taktWorkCenterDimensions"] = [
        {"no": "WC100", "dimensionCode": "FACILITY", "dimensionValueCode": "DENVER"},
        {"no": "WC200 ", "dimensionCode": "FACILITY", "dimensionValueCode": "MADISON"},
        {"no": "WC200", "dimensionCode": "AREA", "dimensionValueCode": ""},  # blank value ignored
        {"no": "GONE", "dimensionCode": "FACILITY", "dimensionValueCode": "DENVER"},  # unknown WC ignored
    ]
    p = load_bc_problem(horizon_start=START, client=bc)
    dims = {w.id: w.dimensions for w in p.work_centers}
    assert dims == {
        "WC100": {"WC GROUP": "1", "FACILITY": "DENVER"},
        "WC200": {"FACILITY": "MADISON"},
    }


def test_soft_pegging_without_reservations():
    """No reservation entries: sales lines are matched to orders by item +
    ship-date FIFO, netting free stock first; Planned orders with inferred
    demand survive pruning."""
    bc = FakeBC()
    bc.rows["taktReservationEntries"] = []
    bc.rows["taktProductionOrders"].append(
        {"no": "PO3", "description": "MRP planned FG", "status": "Planned",
         "dueDate": "2026-12-22", "systemId": "id-3"})
    bc.rows["taktProdOrderLines"] = [
        {"status": "Released", "prodOrderNo": "PO1", "lineNo": 10000,
         "itemNo": "FG", "remainingQuantity": 10, "quantity": 10, "scrapPct": 0},
        {"status": "Firm_x0020_Planned", "prodOrderNo": "PO2", "lineNo": 10000,
         "itemNo": "FG", "remainingQuantity": 5, "quantity": 5, "scrapPct": 0},
        {"status": "Planned", "prodOrderNo": "PO3", "lineNo": 10000,
         "itemNo": "FG", "remainingQuantity": 5, "quantity": 5, "scrapPct": 0},
    ]
    bc.rows["taktProdOrderRoutingLines"].append(
        {**bc.rows["taktProdOrderRoutingLines"][1],
         "status": "Planned", "prodOrderNo": "PO3"})
    bc.rows["taktItems"].append(
        {"no": "FG", "description": "Finished good",
         "leadTimeCalculation": "", "inventory": 4})
    bc.rows["taktSalesLines"] = [
        {"documentNo": "SO-A", "lineNo": 10000, "customerName": "Acme Corp",
         "customerTier": "X",
         "itemNo": "FG", "description": "Finished good", "outstandingQty": 6,
         "shipmentDate": "2026-12-18", "outstandingAmount": 600.0},
        {"documentNo": "SO-B", "lineNo": 10000, "customerName": "Globex",
         "customerTier": "",
         "itemNo": "FG", "description": "Finished good", "outstandingQty": 14,
         "shipmentDate": "2026-12-21", "outstandingAmount": 1400.0},
        # partially suppliable: only 4 units of FG supply remain after SO-A/SO-B
        {"documentNo": "SO-C", "lineNo": 10000, "customerName": "Initech",
         "customerTier": "",
         "itemNo": "FG", "description": "Finished good", "outstandingQty": 10,
         "shipmentDate": "2026-12-22", "outstandingAmount": 1000.0},
        # item with no production orders and no stock at all
        {"documentNo": "SO-D", "lineNo": 10000, "customerName": "Hooli",
         "customerTier": "",
         "itemNo": "NOPROD", "description": "Never produced", "outstandingQty": 5,
         "shipmentDate": "2026-12-23", "outstandingAmount": 250.0},
    ]

    p = load_bc_problem(horizon_start=START, client=bc)
    by_id = {o.id: o for o in p.orders}
    assert set(by_id) == {"PO1", "PO2", "PO3"}  # PO3 kept: soft demand pegged

    def links(oid):
        return [(d.document_no, d.quantity, d.amount, d.customer, d.soft)
                for d in by_id[oid].demand_links if d.kind == "sales"]

    # SO-A needs 6: 4 ship from stock, 2 from PO2 (earliest due).
    # SO-B needs 14: 3 left on PO2, 10 on PO1, 1 spills to PO3.
    assert links("PO2") == [("SO-A", 2.0, 200.0, "Acme Corp", True),
                            ("SO-B", 3.0, 300.0, "Globex", True)]
    assert links("PO1") == [("SO-B", 10.0, 1000.0, "Globex", True)]
    assert links("PO3") == [("SO-B", 1.0, 100.0, "Globex", True),
                            ("SO-C", 4.0, 400.0, "Initech", True)]
    # customer tier rides along on soft links too
    so_a = [d for d in by_id["PO2"].demand_links if d.document_no == "SO-A"][0]
    assert so_a.tier == "X"

    # leftover demand nothing supplies is flagged on the open sales lines
    unsupplied = {s.document_no: s.unsupplied_qty for s in p.open_sales}
    assert unsupplied == {"SO-A": 0.0, "SO-B": 0.0, "SO-C": 6.0, "SO-D": 5.0}
