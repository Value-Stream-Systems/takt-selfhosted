from datetime import timedelta

import pytest

from takt.api import app as api
from takt.data.sample_loader import load_sample_problem
from takt.engine.scenario import ScenarioRequest
from takt.engine.scheduler import solve


@pytest.fixture()
def live_state():
    problem = load_sample_problem()
    result = solve(problem, time_limit_seconds=20)
    api._state["problem"] = problem
    api._state["result"] = result
    api._state["pending_changes"] = []
    yield problem, result
    api._state["pending_changes"] = []


def test_applied_scenario_stages_changes(live_state):
    problem, _ = live_state
    order = problem.orders[0]
    payload = api._scenario(
        ScenarioRequest(
            name="test",
            due_date_changes={order.id: order.due_date + timedelta(days=14)},
            rebalance_due_dates=True,
            apply=True,
            time_limit_seconds=20,
        )
    )
    assert payload["applied_to_board"]
    changes = api.list_changes()["changes"]
    assert any(c["kind"] == "due_date" and c["order_id"] == order.id for c in changes)
    late_total = payload["date_proposals_total"]
    assert sum(1 for c in changes if c["kind"] == "promise_date") == late_total


def test_manual_change_save_preview_and_discard(live_state):
    api.add_manual_change(
        api.ManualChangeRequest(order_id="SO-1", description="Moved SO-1", old="a", new="b")
    )
    api._add_change("ai", "promise_date", "new promise for SO-2", order_id="SO-2", new="2027-01-15")
    count = api.list_changes()["count"]
    assert count == 2

    preview = api.save_changes(api.SaveChangesRequest(execute=False))
    assert preview["dry_run"] is True
    assert len(preview["actions"]) == 1  # only the date change is NAV-writable
    assert preview["actions"][0]["new_date"] == "2027-01-15"
    assert len(preview["board_only"]) == 1
    assert api.list_changes()["count"] == count  # preview must not clear anything

    cid = api.list_changes()["changes"][0]["id"]
    api.discard_change(cid)
    assert api.list_changes()["count"] == count - 1
    api.discard_all_changes()
    assert api.list_changes()["count"] == 0


def test_ai_lookup_grounds_orders_pos_and_wcs(live_state):
    from takt.models import ComponentInfo

    problem, result = live_state
    order = problem.orders[0]
    order.components = [
        ComponentInfo(item_no="RAW-9", required_qty=100, on_hand=0, on_po=100,
                      next_receipt_date=order.due_date, next_receipt_qty=100,
                      next_receipt_po="PO-8123")
    ]

    # production order by id
    hit = api._ai_lookup(order.id)
    assert hit["production_orders"][0]["order"] == order.id
    assert hit["production_orders"][0]["completes"] is not None

    # purchase order resolves to the orders it gates
    po = api._ai_lookup("PO-8123")
    assert po["purchase_order_links"][0]["gates_order"] == order.id
    assert po["purchase_order_links"][0]["order_covered_by_stock"] is False

    # work center lookup
    wc = problem.work_centers[0]
    wch = api._ai_lookup(wc.id)
    assert any(w["id"] == wc.id for w in wch["work_centers"])

    # unknown document -> explicit miss, no hallucination material
    miss = api._ai_lookup("PO-DOES-NOT-EXIST")
    assert miss["found"] is False and "hint" in miss


def test_ai_po_context_flags_overdue_and_gating_pos(live_state):
    from datetime import datetime, timedelta

    from takt.models import ComponentInfo

    problem, result = live_state
    order = problem.orders[0]
    covered = problem.orders[1]
    order.components = [
        ComponentInfo(item_no="RAW-1", required_qty=50, on_hand=0, on_po=50,
                      next_receipt_date=datetime.now() - timedelta(days=9),
                      next_receipt_qty=50, next_receipt_po="PO-OVERDUE"),
    ]
    # stock covers this one -> its PO must NOT appear
    covered.components = [
        ComponentInfo(item_no="RAW-2", required_qty=10, on_hand=10, on_po=10,
                      next_receipt_date=datetime.now() - timedelta(days=30),
                      next_receipt_qty=10, next_receipt_po="PO-COVERED"),
    ]

    ctx = api._ai_po_context()
    assert ctx is not None
    pos = {p["po"]: p for p in ctx["problem_purchase_orders"]["pos"]}
    assert "PO-OVERDUE" in pos
    assert pos["PO-OVERDUE"]["days_overdue"] == 9
    assert order.id in pos["PO-OVERDUE"]["gates_prod_orders"]
    assert "PO-COVERED" not in pos

    merged = api._ai_extra_context()
    assert merged is not None and "problem_purchase_orders" in merged


def test_board_and_lookup_show_progress(live_state):
    problem, _ = live_state
    order = problem.orders[0]
    order.quantity_total = 100.0
    order.finished_qty = 25.0
    order.operations[0].posted_output_qty = 40.0

    data = api.board_data()
    ev = {e["id"]: e for e in data["events"]}
    first_op = order.operations[0].id
    assert ev[first_op]["orderProgress"] == 25
    assert ev[first_op]["progress"] == 40
    # other orders carry no progress
    other = next(e for e in data["events"] if e["orderId"] != order.id)
    assert other["orderProgress"] == 0

    hit = api._ai_lookup(order.id)["production_orders"][0]
    assert hit["percent_complete"] == 25
    assert hit["qty_finished"] == 25.0


def test_latest_edit_per_order_wins(live_state):
    api._add_change("ai", "promise_date", "first", order_id="SO-9", new="2027-01-01")
    api._add_change("ai", "promise_date", "second", order_id="SO-9", new="2027-02-01")
    changes = [c for c in api.list_changes()["changes"] if c["order_id"] == "SO-9"]
    assert len(changes) == 1
    assert changes[0]["new"] == "2027-02-01"
