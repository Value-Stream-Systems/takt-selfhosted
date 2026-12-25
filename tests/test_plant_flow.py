"""Plant flow: materials -> work centers -> customers, risk callouts, flows between plants."""
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from takt.analysis.plant_flow import OTHER_CUSTOMERS, OTHER_MATERIALS, STOCK, build_plant_flow
from takt.api import app as api
from takt.engine.scheduler import solve
from takt.models import (
    ComponentInfo,
    DemandLink,
    MaterialGate,
    Operation,
    PlantCalendar,
    ProductionOrder,
    SchedulingProblem,
    WorkCenter,
)

START = datetime(2026, 11, 2)  # Monday
PO_DATE = START + timedelta(days=2)


def _op(order: str, seq: int, wc: str, hours: float) -> Operation:
    return Operation(id=f"{order}:{seq}", order_id=order, sequence=seq, work_center_id=wc, run_minutes=hours * 60)


def _resin() -> dict:
    return {
        "material_gates": [MaterialGate(item_no="RESIN", reason="po_receipt", ready=PO_DATE)],
        "release_date": PO_DATE,
        "components": [ComponentInfo(item_no="RESIN", required_qty=10, on_hand=0, on_po=50,
                                     next_receipt_date=PO_DATE, next_receipt_po="PO-1")],
    }


def _sale(doc: str, customer: str, amount: float) -> list[DemandLink]:
    return [DemandLink(kind="sales", document_no=doc, line_no=10000, customer=customer, amount=amount)]


def _problem() -> SchedulingProblem:
    late, fine = START + timedelta(days=1), START + timedelta(days=30)
    return SchedulingProblem(
        horizon_start=START,
        calendar=PlantCalendar(shift_start_hour=6, shift_hours=10, work_days=[0, 1, 2, 3, 4]),
        work_centers=[
            WorkCenter(id="MOLD", name="Molding", machines=1, dimensions={"FACILITY": "DENVER"}),
            WorkCenter(id="PACK", name="Packing", machines=2, dimensions={"FACILITY": "MADISON"}),
        ],
        orders=[
            # A is late: its resin lands after its due date. F feeds A and has no customer of its own.
            ProductionOrder(id="A", due_date=late, operations=[_op("A", 10, "MOLD", 4), _op("A", 20, "PACK", 2)],
                            demand_links=_sale("SO1", "ACME", 1000), predecessor_order_ids=["F"], **_resin()),
            ProductionOrder(id="F", due_date=late, operations=[_op("F", 10, "MOLD", 30)]),
            ProductionOrder(id="C", due_date=fine, operations=[_op("C", 10, "PACK", 3)],
                            demand_links=_sale("SO2", "BETA", 500), **_resin()),
            ProductionOrder(id="D", due_date=fine, operations=[_op("D", 10, "PACK", 1)]),
        ],
    )


def _flow(**kwargs) -> dict:
    problem = _problem()
    return build_plant_flow(problem, solve(problem, 10), **kwargs)


def test_three_columns_and_bands():
    flow = _flow()
    nodes = {n["id"]: n for n in flow["nodes"]}
    assert set(nodes) == {"wc:MOLD", "wc:PACK", "mat:RESIN", "cust:ACME", "cust:BETA", STOCK}
    bands = {(b["source"], b["target"]): b for b in flow["links"]}

    # the resin holds up A on both work centers and C on packing
    assert bands[("mat:RESIN", "wc:MOLD")]["orders"] == 1
    assert bands[("mat:RESIN", "wc:PACK")]["orders"] == 2
    assert bands[("mat:RESIN", "wc:PACK")]["hours"] == 5.0
    # the feeder's molding hours count toward the customer it ends up serving
    acme = bands[("wc:MOLD", "cust:ACME")]
    assert acme["orders"] == 2 and acme["hours"] == 34.0
    assert acme["lateOrders"] == 2 and acme["lateHours"] == 34.0
    # on-time work for another customer, and work for stock
    assert bands[("wc:PACK", "cust:BETA")]["lateOrders"] == 0
    assert bands[("wc:PACK", STOCK)]["orders"] == 1

    resin = nodes["mat:RESIN"]
    assert (resin["state"], resin["po"], resin["orders"], resin["ordersOnPo"]) == ("po", "PO-1", 2, 2)
    assert sorted(resin["orderIds"]) == ["A", "C"]
    assert nodes["wc:MOLD"]["dimensions"] == {"FACILITY": "DENVER"}
    assert {r["id"] for r in nodes["wc:MOLD"]["late"]} == {"A", "F"}


def test_revenue_at_risk_counts_a_sales_line_once():
    flow = _flow()
    nodes = {n["id"]: n for n in flow["nodes"]}
    # A and its feeder are both late for the same sales line
    assert nodes["wc:MOLD"]["revenueAtRisk"] == 1000
    assert nodes["cust:ACME"]["revenueAtRisk"] == 1000 and nodes["cust:ACME"]["revenue"] == 1000
    assert nodes["cust:BETA"]["revenueAtRisk"] == 0
    assert flow["meta"]["revenueAtRisk"] == 1000


def test_late_order_that_still_ships_on_time_is_not_revenue_at_risk():
    problem = _problem()
    a = next(o for o in problem.orders if o.id == "A")
    a.demand_links[0].ship_date = START + timedelta(days=60)  # promised long after it will finish
    flow = build_plant_flow(problem, solve(problem, 10))
    acme = next(n for n in flow["nodes"] if n["id"] == "cust:ACME")
    assert acme["lateOrders"] == 2  # late against the production due date
    assert acme["revenueAtRisk"] == 0 and flow["meta"]["revenueAtRisk"] == 0
    assert flow["risks"]["customers"] == []


def test_risk_callouts():
    risks = _flow()["risks"]
    assert [r["id"] for r in risks["singleMachine"]] == ["wc:MOLD"]  # PACK has two machines
    assert risks["singleMachine"][0]["lateOrders"] == 2
    assert [(r["id"], r["po"], r["orders"]) for r in risks["poGates"]] == [("mat:RESIN", "PO-1", 2)]
    assert [(r["id"], r["revenueAtRisk"]) for r in risks["customers"]] == [("cust:ACME", 1000)]


def test_work_moving_between_plants():
    site = _flow()["sites"]["FACILITY"]
    assert {v["value"]: v["workCenters"] for v in site["values"]} == {"DENVER": ["MOLD"], "MADISON": ["PACK"]}
    assert site["transfers"] == [{"from": "DENVER", "to": "MADISON", "orders": 1, "lateOrders": 1}]


def test_lane_bands_count_each_order_once():
    problem = _problem()
    for wc in problem.work_centers:  # one plant: every order now stays inside a single lane
        wc.dimensions = {"FACILITY": "DENVER"}
    flow = build_plant_flow(problem, solve(problem, 10))
    bands = {(b["source"], b["target"]): b for b in flow["laneLinks"]["FACILITY"]}
    resin = bands[("mat:RESIN", "lane:FACILITY:DENVER")]
    # A is held up on two work centers of the lane: still one order, with both sets of hours
    assert (resin["orders"], resin["hours"]) == (2, 9.0)
    acme = bands[("lane:FACILITY:DENVER", "cust:ACME")]
    assert (acme["orders"], acme["lateOrders"], acme["hours"]) == (2, 2, 36.0)
    denver = flow["sites"]["FACILITY"]["values"][0]
    assert denver["orders"] == 4 and {r["id"] for r in denver["late"]} == {"A", "F"}


def test_long_tails_are_rolled_up():
    flow = _flow(max_materials=0, max_customers=1)
    ids = {n["id"] for n in flow["nodes"]}
    assert OTHER_MATERIALS in ids and "mat:RESIN" not in ids
    assert {"cust:ACME", OTHER_CUSTOMERS} <= ids and "cust:BETA" not in ids
    other = next(n for n in flow["nodes"] if n["id"] == OTHER_CUSTOMERS)
    assert other["label"] == "1 more customers" and other["orders"] == 1


def test_endpoint_and_plant_settings_round_trip(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "_SETTINGS_FILE", tmp_path / "settings.json")
    client = TestClient(api.app)
    assert client.post("/api/schedule/run?source=sample&strategy=due").status_code == 200
    flow = client.get("/api/schedule/flow").json()
    assert {n["type"] for n in flow["nodes"]} >= {"wc"} and flow["meta"]["orders"] > 0

    assert client.get("/api/settings/plants").json() == {"dimension": "", "locations": {}}
    body = {"dimension": "FACILITY", "locations": {"DENVER": {"lat": 39.74, "lon": -104.99}}}
    assert client.put("/api/settings/plants", json=body).status_code == 200
    assert client.get("/api/settings/plants").json() == body
    assert client.put("/api/settings/plants", json={"dimension": "X", "locations": {"A": {"lat": 200, "lon": 0}}}).status_code == 422
