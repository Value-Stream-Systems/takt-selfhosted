"""Printable dispatch sheets: /print/schedule index + per-WC/machine views."""
import pytest

from takt.api import app as api
from takt.data.sample_loader import load_sample_problem
from takt.engine.scheduler import solve


@pytest.fixture()
def live_state():
    problem = load_sample_problem()
    result = solve(problem, time_limit_seconds=20)
    api._state["problem"] = problem
    api._state["result"] = result
    yield problem, result


def test_print_index_lists_work_centers(live_state):
    _, result = live_state
    resp = api.print_schedule()
    html = resp.body.decode()
    for wc_id in {so.work_center_id for so in result.operations}:
        assert f"work_center={wc_id}" in html


def test_print_sheet_filters_and_renders(live_state):
    problem, result = live_state
    wc = result.operations[0].work_center_id
    resp = api.print_schedule(work_center=wc, days=365)
    html = resp.body.decode()
    on_wc = {so.order_id for so in result.operations if so.work_center_id == wc}
    off_wc_ops = [so for so in result.operations if so.work_center_id != wc]
    assert all(oid in html for oid in on_wc)
    # ops of other WCs only appear if the same order also runs here
    assert "window.print()" in html
    if off_wc_ops:
        other = {so.work_center_id for so in off_wc_ops}
        assert all(f"{w} — run sequence" not in html for w in other)


def test_print_sheet_machine_filter(live_state):
    _, result = live_state
    # sample problem has no matrix WCs -> machine filter yields empty sheet
    wc = result.operations[0].work_center_id
    resp = api.print_schedule(work_center=wc, machine="NOPE")
    assert "Nothing scheduled" in resp.body.decode()
