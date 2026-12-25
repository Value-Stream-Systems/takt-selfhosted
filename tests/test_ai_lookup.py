"""AI lookup covers open sales lines that aren't pegged to production."""
from datetime import datetime

from takt.api import app as api
from takt.data.sample_loader import load_sample_problem
from takt.engine.scheduler import solve
from takt.models import OpenSalesLine


def _with_state():
    problem = load_sample_problem()
    problem.open_sales = [
        OpenSalesLine(
            document_no="S-082116",
            line_no=10000,
            customer="ACME Corp",
            item_no="STOCK-ITEM",
            description="Gasket, ships from stock",
            outstanding_qty=500,
            ship_date=datetime(2026, 11, 15),
            amount=12_500,
        )
    ]
    result = solve(problem, time_limit_seconds=20)
    api._state["problem"] = problem
    api._state["result"] = result
    return problem


def test_lookup_finds_unlinked_sales_order():
    _with_state()
    out = api._ai_lookup("S-082116")
    lines = out.get("open_sales_lines")
    assert lines and lines[0]["document"] == "S-082116"
    assert lines[0]["customer"] == "ACME Corp"
    assert lines[0]["linked_to_production"] is False
    assert "open_sales_note" in out
    assert "sales_demand" not in out


def test_lookup_still_reports_not_found():
    _with_state()
    out = api._ai_lookup("S-999999")
    assert out.get("found") is False
    assert "shipped" in out["hint"]
