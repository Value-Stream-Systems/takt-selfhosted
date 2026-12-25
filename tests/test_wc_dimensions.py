"""Work-center dimensions flow from the loader rows to the board, insights, AI and exports."""
from datetime import datetime, timedelta

from takt.analysis import compute_insights
from takt.analysis.dimensions import dimension_codes, dimension_rollup
from takt.analysis.exports import sales_date_changes, to_csv
from takt.api import app as api
from takt.data.semantics import apply_wc_dimensions
from takt.engine.scheduler import solve
from takt.models import (
    DemandLink,
    Operation,
    ProductionOrder,
    SchedulingProblem,
    WorkCenter,
)

HORIZON = datetime(2026, 10, 26, 6, 0)  # a Monday 06:00


def _solved():
    work_centers = [WorkCenter(id="PRESS"), WorkCenter(id="PACK"), WorkCenter(id="SAW")]
    apply_wc_dimensions(
        work_centers,
        [
            ("PRESS ", "FACILITY", "DENVER"),
            ("PRESS", "WCTR CAT", "ROTARY"),
            ("PACK", "FACILITY", "MADISON"),
            ("PACK", "WCTR CAT", ""),  # blank value is ignored
            ("GONE", "FACILITY", "DENVER"),  # unknown work center is ignored
        ],
    )
    orders = [
        ProductionOrder(
            id="PO-A",
            item_no="FG-1",
            due_date=HORIZON - timedelta(days=3),  # already past due -> late
            demand_links=[
                DemandLink(kind="sales", document_no="S-100", line_no=10000, customer="ACME",
                           quantity=10, ship_date=HORIZON - timedelta(days=3), amount=1_000),
            ],
            operations=[
                Operation(id="A-10", order_id="PO-A", sequence=1, work_center_id="PRESS",
                          setup_minutes=30, run_minutes=90),
                Operation(id="A-20", order_id="PO-A", sequence=2, work_center_id="PACK",
                          setup_minutes=0, run_minutes=60),
                Operation(id="A-30", order_id="PO-A", sequence=3, work_center_id="SAW",
                          setup_minutes=0, run_minutes=60),
            ],
        ),
    ]
    problem = SchedulingProblem(horizon_start=HORIZON, work_centers=work_centers, orders=orders)
    return problem, solve(problem, time_limit_seconds=5)


def test_loader_rows_attach_to_work_centers():
    problem, _ = _solved()
    dims = {w.id: w.dimensions for w in problem.work_centers}
    assert dims == {
        "PRESS": {"FACILITY": "DENVER", "WCTR CAT": "ROTARY"},
        "PACK": {"FACILITY": "MADISON"},
        "SAW": {},
    }
    assert dimension_codes(problem) == ["FACILITY", "WCTR CAT"]


def test_rollup_and_insights_carry_dimensions():
    problem, result = _solved()
    denver = dimension_rollup(problem, result)["FACILITY"]["DENVER"]
    assert denver == {"work_centers": ["PRESS"], "operations": 1, "scheduled_hours": 2.0, "late_orders": 1}

    insights = compute_insights(problem, result)
    assert insights["wc_dimensions"] == ["FACILITY", "WCTR CAT"]
    by_wc = {b["work_center"]: b["dimensions"] for b in insights["bottlenecks"]}
    assert by_wc["PRESS"] == {"FACILITY": "DENVER", "WCTR CAT": "ROTARY"}
    assert by_wc["SAW"] == {}
    assert {r["work_center"]: r["dimensions"] for r in insights["weekly_load"]} == by_wc


def test_export_lists_routing_dimension_values():
    problem, result = _solved()
    rows = sales_date_changes(problem, result)
    assert rows[0]["wc_facility"] == "DENVER; MADISON"
    assert rows[0]["wc_wctr_cat"] == "ROTARY"
    header = to_csv(rows).splitlines()[0]
    assert header.endswith("slip_days,wc_facility,wc_wctr_cat")


def test_board_and_ai_expose_dimensions():
    problem, result = _solved()
    api._state["problem"] = problem
    api._state["result"] = result

    rows = {r["id"]: r for r in api.board_data()["rows"]}
    assert rows["PRESS"]["dimensions"] == {"FACILITY": "DENVER", "WCTR CAT": "ROTARY"}
    assert rows["SAW"]["dimensions"] == {}  # the board groups rows without a value under (none)

    context = api._ai_wc_dimension_context()["work_center_dimensions"]
    assert context["FACILITY"]["MADISON"]["work_centers"] == 1

    hit = api._ai_lookup("denver")["work_center_dimensions"][0]
    assert (hit["dimension"], hit["value"], hit["work_centers"]) == ("FACILITY", "DENVER", ["PRESS"])
    assert api._ai_lookup("press")["work_centers"][0]["dimensions"]["FACILITY"] == "DENVER"


def test_takt_board_payload():
    problem, result = _solved()
    problem.orders[0].operations[0].nav_start = HORIZON - timedelta(days=5)
    api._state["problem"] = problem
    api._state["result"] = result

    board = api.board_data()
    assert board["calendar"] == {"shiftStartHour": 6, "shiftHours": 10.0, "workDays": [0, 1, 2, 3, 4]}
    press = next(r for r in board["rows"] if r["id"] == "PRESS")
    assert press["capacity"] == 1 and press["dimensions"]["FACILITY"] == "DENVER"
    first = next(e for e in board["events"] if e["id"] == "A-10")
    assert first["navStart"] == (HORIZON - timedelta(days=5)).isoformat() and first["navEnd"] is None
    assert {"from": "A-10", "to": "A-20", "cross": False} in board["links"]
