"""Takt Planner engine: BC reordering policies, pegging, BOM explosion."""
from __future__ import annotations

from datetime import date, timedelta

from takt.planner.engine import (
    BomLine,
    Demand,
    PlanItem,
    PlanningInputs,
    StockLot,
    Supply,
    plan,
    run_planning,
)

TODAY = date(2026, 12, 10)


def _inp(**kw) -> PlanningInputs:
    return PlanningInputs(today=TODAY, horizon_days=90, bucket_days=7, **kw)


def test_lot_for_lot_covers_shortfall_and_safety_stock_once():
    items = {"FG": PlanItem(no="FG", on_hand=0, safety_stock=60, policy="Lot-for-Lot",
                            replenishment="prod", lead_days=5, routing_no="R")}
    demands = [Demand("FG", TODAY + timedelta(days=14), 240, "sales", "SO-1"),
               Demand("FG", TODAY + timedelta(days=15), 5, "sales", "SO-2")]
    props = run_planning(_inp(items=items, demands=demands))
    assert len(props) == 1  # same accumulation bucket
    p = props[0]
    assert p.quantity == 305  # 240 + 5 demand + 60 safety stock, counted once
    assert p.due_date == TODAY + timedelta(days=14)
    assert p.order_date == TODAY + timedelta(days=9)
    assert {g.document_no for g in p.pegs} == {"SO-1", "SO-2"}
    assert p.type == "prod"


def test_supply_nets_against_demand_and_multiple_rounds_up():
    items = {"FG": PlanItem(no="FG", on_hand=10, policy="Lot-for-Lot",
                            replenishment="prod", multiple=8)}
    demands = [Demand("FG", TODAY + timedelta(days=7), 50, "sales", "SO-1")]
    supplies = [Supply("FG", TODAY + timedelta(days=3), 20, "purchase", "PO-9")]
    props = run_planning(_inp(items=items, demands=demands, supplies=supplies))
    assert len(props) == 1
    # need 50 - 10 on hand - 20 inbound = 20 -> rounded to 3 cycles of 8 = 24
    assert props[0].quantity == 24
    assert any("multiple" in t for t in props[0].trace)


def test_order_policy_one_proposal_per_demand():
    items = {"MTO": PlanItem(no="MTO", policy="Order", replenishment="prod", routing_no="R")}
    demands = [Demand("MTO", TODAY + timedelta(days=10), 7, "sales", "SO-A"),
               Demand("MTO", TODAY + timedelta(days=11), 9, "sales", "SO-B")]
    props = run_planning(_inp(items=items, demands=demands))
    assert [(p.quantity, p.pegs[0].document_no) for p in props] == [(7, "SO-A"), (9, "SO-B")]


def test_fixed_reorder_qty_triggers_on_opening_balance():
    items = {"RM": PlanItem(no="RM", on_hand=5, policy="Fixed Reorder Qty",
                            reorder_point=100, reorder_qty=50, vendor_no="V1",
                            replenishment="purchase", lead_days=14)}
    props = run_planning(_inp(items=items))
    assert len(props) == 1
    p = props[0]
    assert p.type == "purchase"
    assert p.quantity == 100  # 2 x 50 restores ROP 100 from balance 5
    assert p.pegs[0].kind == "reorder point"
    # ordered the day the reorder point is reached, here a lead time later
    assert (p.order_date, p.due_date, p.warnings) == (TODAY, TODAY + timedelta(days=14), [])


def test_a_reorder_point_item_counts_what_is_already_on_order():
    items = {"RM": PlanItem(no="RM", on_hand=5, policy="Fixed Reorder Qty", reorder_point=100,
                            reorder_qty=50, vendor_no="V1", lead_days=14)}
    on_order = [Supply("RM", TODAY + timedelta(days=6), 100, "purchase", "PO-1")]
    assert plan(_inp(items=items, supplies=on_order)).proposals == []
    # 5 + 100 on order - 40 sold = 65: at the reorder point again, one more lot
    sold = [Demand("RM", TODAY + timedelta(days=20), 40, "sales", "SO-1")]
    (p,) = plan(_inp(items=items, supplies=on_order, demands=sold)).proposals
    assert (p.quantity, p.order_date) == (50, TODAY + timedelta(days=20))


def test_a_reorder_that_cannot_land_before_stock_runs_out_says_so():
    items = {"RM": PlanItem(no="RM", on_hand=5, policy="Fixed Reorder Qty", reorder_point=100,
                            reorder_qty=50, vendor_no="V1", lead_days=14)}
    sold = [Demand("RM", TODAY + timedelta(days=3), 30, "sales", "SO-1", amount=900.0, customer="Adatum")]
    r = plan(_inp(items=items, demands=sold))
    first = r.proposals[0]
    assert (first.order_date, first.late_days) == (TODAY, 11)
    x = r.exceptions[0]
    assert (x.kind, x.impact.orders, x.impact.revenue, x.impact.customers) == ("stockout", 1, 900.0, ["Adatum"])


def test_components_of_a_production_order_that_exists_are_planned_and_traced_to_the_sale():
    items = {
        "FG": PlanItem(no="FG", policy="Lot-for-Lot", replenishment="prod", bom_no="B", routing_no="R"),
        "BAR": PlanItem(no="BAR", policy="Lot-for-Lot", vendor_no="V1", lead_days=5, on_hand=4),
    }
    r = plan(_inp(
        items=items,
        demands=[Demand("FG", TODAY + timedelta(days=12), 10, "sales", "SO-9", amount=4200.0, customer="Trey"),
                 Demand("BAR", TODAY + timedelta(days=2), 20, "component", "101005",
                        detail="for FG", parent="order:101005")],
        supplies=[Supply("FG", TODAY + timedelta(days=10), 10, "prod_order", "101005", firm=True)],
        bom_lines=[BomLine("B", "BAR", 2.0)],
    ))
    (p,) = r.proposals  # the order covers the sale: only its component is short
    assert (p.item_no, p.quantity, p.late_days) == ("BAR", 16, 3)
    assert p.impact.production_orders == ["101005"]
    assert (p.impact.orders, p.impact.revenue) == (1, 4200.0)
    assert r.exceptions[0].ref_id == p.id and r.exceptions[0].kind == "late"


def test_a_late_order_is_moved_up_before_a_new_one_is_raised():
    items = {"RM": PlanItem(no="RM", policy="Lot-for-Lot", vendor_no="V1", lead_days=21)}
    r = plan(_inp(items=items,
                  demands=[Demand("RM", TODAY + timedelta(days=10), 50, "sales", "SO-1")],
                  supplies=[Supply("RM", TODAY + timedelta(days=30), 50, "purchase", "PO-7", line_no=10000)]))
    assert r.proposals == []
    (a,) = r.actions
    assert (a.action, a.document_no, a.line_no, a.new_due_date, a.days) == (
        "reschedule", "PO-7", 10000, TODAY + timedelta(days=10), -20)
    assert "vendor has to agree" in a.warnings[0]  # 10 days out against a 21 day lead time
    assert r.exceptions[0].kind == "expedite"
    # an order outside the item's rescheduling period is left alone and a new one raised
    items["RM"].reschedule_days = 7
    r = plan(_inp(items=items,
                  demands=[Demand("RM", TODAY + timedelta(days=10), 50, "sales", "SO-1")],
                  supplies=[Supply("RM", TODAY + timedelta(days=30), 50, "purchase", "PO-7")]))
    assert [p.quantity for p in r.proposals] == [50]


def test_orders_nothing_needs_are_cancelled_reduced_or_pushed_out():
    items = {"RM": PlanItem(no="RM", policy="Lot-for-Lot", vendor_no="V1", unit_cost=2.0, multiple=10)}
    r = plan(_inp(
        items=items,
        demands=[Demand("RM", TODAY + timedelta(days=40), 60, "sales", "SO-1")],
        supplies=[Supply("RM", TODAY + timedelta(days=10), 100, "purchase", "PO-1"),
                  Supply("RM", TODAY + timedelta(days=50), 80, "purchase", "PO-2"),
                  Supply("RM", TODAY + timedelta(days=60), 30, "prod_order", "101001", firm=True)]))
    assert r.proposals == []
    by = {a.document_no: a for a in r.actions}
    assert set(by) == {"PO-1", "PO-2"}  # an order released to the floor is never called off
    assert (by["PO-2"].action, by["PO-2"].value) == ("cancel", 160.0)
    one = by["PO-1"]  # 60 needed of 100, 30 days later than it is due
    assert (one.action, one.new_quantity, one.new_due_date) == (
        "reschedule_change", 60, TODAY + timedelta(days=40))
    # an order two days early is not worth a phone call
    r = plan(_inp(items=items,
                  demands=[Demand("RM", TODAY + timedelta(days=12), 100, "sales", "SO-1")],
                  supplies=[Supply("RM", TODAY + timedelta(days=10), 100, "purchase", "PO-1")]))
    assert r.actions == []


def test_what_the_plan_does_with_a_production_order_moves_its_components_with_it():
    items = {
        "FG": PlanItem(no="FG", policy="Lot-for-Lot", replenishment="prod", bom_no="B", routing_no="R"),
        "BAR": PlanItem(no="BAR", policy="Lot-for-Lot", vendor_no="V1", lead_days=30),
    }
    order = [Supply("FG", TODAY + timedelta(days=10), 10, "prod_order", "FP-1"),
             Supply("BAR", TODAY + timedelta(days=30), 10, "purchase", "PO-1")]
    needs = Demand("BAR", TODAY + timedelta(days=8), 10, "component", "FP-1", parent="order:FP-1")
    # the sale is a month after the order's due date: the order can wait, and so can its bar
    r = plan(_inp(items=items, supplies=order,
                  demands=[needs, Demand("FG", TODAY + timedelta(days=40), 10, "sales", "SO-1")]))
    by = {a.document_no: a for a in r.actions}
    assert (by["FP-1"].action, by["FP-1"].days) == ("reschedule", 30)
    assert by["PO-1"].days == 8 and r.exceptions == []  # not: pull the bar in 22 days
    # the plant finishes it after the sale anyway: late, not early, and the bar is needed as planned
    r = plan(_inp(items=items, supplies=order, order_completion={"FP-1": TODAY + timedelta(days=45)},
                  demands=[needs, Demand("FG", TODAY + timedelta(days=40), 10, "sales", "SO-1")]))
    assert [(a.document_no, a.days) for a in r.actions] == [("PO-1", -22)]
    late = next(x for x in r.exceptions if x.kind == "behind")
    assert (late.document_no, late.days, late.impact.orders) == ("FP-1", 5, 1)
    # nobody wants the product: the order is called off and its bar with it
    r = plan(_inp(items=items, supplies=order, demands=[needs]))
    assert {a.document_no: a.action for a in r.actions} == {"FP-1": "cancel", "PO-1": "cancel"}


def test_a_make_to_order_item_is_not_proposed_again_once_its_order_exists():
    items = {"MTO": PlanItem(no="MTO", policy="Order", replenishment="prod", routing_no="R")}
    demands = [Demand("MTO", TODAY + timedelta(days=10), 7, "sales", "SO-A"),
               Demand("MTO", TODAY + timedelta(days=11), 9, "sales", "SO-B")]
    made = [Supply("MTO", TODAY + timedelta(days=10), 7, "prod_order", "FP-1")]
    assert [(p.quantity, p.pegs[0].document_no) for p in plan(_inp(
        items=items, demands=demands, supplies=made)).proposals] == [(9, "SO-B")]


def test_the_items_own_lot_accumulation_period_decides_what_is_combined():
    def proposals(period):
        items = {"FG": PlanItem(no="FG", policy="Lot-for-Lot", replenishment="prod", lot_accum_days=period)}
        return [p.quantity for p in run_planning(_inp(items=items, demands=[
            Demand("FG", TODAY + timedelta(days=14), 240, "sales", "SO-1"),
            Demand("FG", TODAY + timedelta(days=17), 5, "sales", "SO-2"),
            Demand("FG", TODAY + timedelta(days=30), 40, "sales", "SO-3")]))]

    assert proposals(None) == [245, 40]  # the run's default: a week
    assert proposals(1) == [240, 5, 40]
    assert proposals(30) == [285]


def test_stock_on_hold_expired_or_expiring_before_it_is_needed_is_not_counted():
    items = {"SY": PlanItem(no="SY", on_hand=100, policy="Lot-for-Lot", vendor_no="V1", unit_cost=3.0)}
    lots = [StockLot("SY", 20, lot_no="L-OLD", expires=TODAY - timedelta(days=9)),
            StockLot("SY", 10, lot_no="L-QC", hold="lot blocked"),
            StockLot("SY", 30, lot_no="L-SOON", expires=TODAY + timedelta(days=20))]
    r = plan(_inp(items=items, stock_lots=lots,
                  demands=[Demand("SY", TODAY + timedelta(days=5), 10, "sales", "SO-1"),
                           Demand("SY", TODAY + timedelta(days=40), 60, "sales", "SO-2")]))
    # 100 on hand = 30 unusable + 30 dated + 40 free; SO-1 takes 10 of the dated lot first,
    # the other 20 expire before SO-2, which gets the 40 free and is 20 short
    (p,) = r.proposals
    assert p.quantity == 20
    assert any("cannot be used" in t for t in p.trace)
    kinds = {x.kind: x for x in r.exceptions}
    assert kinds["expiry"].value == 60.0 and "L-SOON" in kinds["expiry"].detail
    assert kinds["unusable"].value == 90.0


def test_the_lead_time_vendors_actually_deliver_in_is_used_when_it_is_longer():
    def order_date(basis, samples=6):
        items = {"RM": PlanItem(no="RM", policy="Lot-for-Lot", vendor_no="V1", lead_days=7,
                                actual_lead_days=18, lead_samples=samples)}
        (p,) = run_planning(PlanningInputs(
            today=TODAY, items=items, lead_time_basis=basis,
            demands=[Demand("RM", TODAY + timedelta(days=40), 5, "sales", "SO-1")]))
        return p.order_date, " ".join(p.trace)

    when, trace = order_date("observed")
    assert when == TODAY + timedelta(days=22) and "from the last 6 receipts" in trace
    assert order_date("card")[0] == TODAY + timedelta(days=33)
    assert order_date("observed", samples=2)[0] == TODAY + timedelta(days=33)  # too few to trust


def test_planning_by_location_keeps_stock_where_it_is_and_proposes_transfers():
    card = PlanItem(no="CF", policy="Lot-for-Lot", vendor_no="V1", lead_days=10)
    demand = [Demand("CF", TODAY + timedelta(days=20), 30, "sales", "SO-1", location="EAST")]
    stock = {("CF", "MAIN"): 100.0}
    # as one pool the stock at MAIN covers it; by location EAST is short
    card.on_hand = 100
    assert run_planning(_inp(items={"CF": card}, demands=demand)) == []
    (p,) = run_planning(_inp(items={"CF": card}, demands=demand, by_location=True, stock=stock))
    assert (p.type, p.location, p.quantity) == ("purchase", "EAST", 30)
    assert "100 at MAIN is not needed there" in p.alternatives[0]
    # a stockkeeping unit that says EAST is fed from MAIN: a transfer, and MAIN buys what it lacks
    skus = {("CF", "EAST"): PlanItem(no="CF", policy="Lot-for-Lot", replenishment="transfer",
                                     transfer_from="MAIN", lead_days=2)}
    props = run_planning(_inp(items={"CF": card}, demands=demand, by_location=True,
                              stock={("CF", "MAIN"): 10.0}, skus=skus))
    assert [(p.type, p.location, p.from_location, p.quantity) for p in props] == [
        ("purchase", "MAIN", "", 20), ("transfer", "EAST", "MAIN", 30)]
    buy = props[0]
    assert buy.due_date == TODAY + timedelta(days=18)  # when the transfer has to ship
    assert [g.document_no for g in buy.pegs if g.kind == "sales"] == ["SO-1"]


def test_without_stockkeeping_units_the_item_cards_stock_level_is_kept_in_one_place():
    card = PlanItem(no="CF", policy="Fixed Reorder Qty.", reorder_point=96, reorder_qty=180,
                    vendor_no="V1", lead_days=7)
    # a branch holds a few left over from a transfer: only the main location reorders
    stock = {("CF", "DC"): 95.0, ("CF", "EAST"): 20.0}
    result = plan(_inp(items={"CF": card}, by_location=True, stock=stock))
    (p,) = result.proposals
    assert (p.location, p.quantity) == ("DC", 180)
    assert "20 at EAST is not needed there" in p.alternatives[0]
    assert any("more than one location" in n for n in result.stats["notes"])
    # what the branch is asked for is covered there, and no more than that
    demand = [Demand("CF", TODAY + timedelta(days=20), 50, "sales", "SO-1", location="EAST")]
    east = [p for p in plan(_inp(items={"CF": card}, demands=demand, by_location=True, stock=stock)).proposals
            if p.location == "EAST"]
    assert [p.quantity for p in east] == [30]
    assert any("no stockkeeping unit at EAST" in t for t in east[0].trace)
    # a stockkeeping unit says what its own location keeps, wherever the rest of the item is
    skus = {("CF", "EAST"): PlanItem(no="CF", policy="Fixed Reorder Qty.", reorder_point=40, reorder_qty=60,
                                     vendor_no="V1", lead_days=7)}
    props = plan(_inp(items={"CF": card}, by_location=True, stock=stock, skus=skus)).proposals
    assert sorted((p.location, p.quantity) for p in props) == [("DC", 180), ("EAST", 60)]


def test_exceptions_are_ranked_by_the_revenue_they_hold_up():
    items = {n: PlanItem(no=n, policy="Lot-for-Lot", vendor_no="V1", lead_days=30) for n in ("A", "B", "C")}
    r = plan(_inp(items=items, demands=[
        Demand("A", TODAY + timedelta(days=5), 1, "sales", "SO-1", amount=500.0, customer="Small"),
        Demand("B", TODAY + timedelta(days=5), 1, "sales", "SO-2", amount=90000.0, customer="Big"),
        Demand("C", TODAY + timedelta(days=5), 1, "forecast", "FC")]))
    assert [(x.item_no, x.severity, x.impact.revenue) for x in r.exceptions] == [
        ("B", "high", 90000.0), ("A", "high", 500.0), ("C", "medium", 0.0)]


def test_a_scheduled_start_from_the_capacity_pass_sets_when_components_are_needed():
    items = {
        "FG": PlanItem(no="FG", policy="Lot-for-Lot", replenishment="prod", bom_no="B",
                       routing_no="R", lead_days=3),
        "BAR": PlanItem(no="BAR", policy="Lot-for-Lot", vendor_no="V1"),
    }
    args = dict(items=items, bom_lines=[BomLine("B", "BAR", 1.0)],
                demands=[Demand("FG", TODAY + timedelta(days=20), 10, "sales", "SO-1")])
    first = {p.item_no: p for p in run_planning(_inp(**args))}
    assert first["BAR"].due_date == TODAY + timedelta(days=17)
    # the same proposal has the same id on every run, so the schedule's dates find it again
    start, finish = TODAY + timedelta(days=9), TODAY + timedelta(days=23)
    again = {p.item_no: p for p in run_planning(_inp(prod_dates={first["FG"].id: (start, finish)}, **args))}
    assert again["FG"].id == first["FG"].id
    assert (again["FG"].order_date, again["FG"].feasible, again["FG"].late_days) == (start, False, 3)
    assert again["BAR"].due_date == start


def test_a_proposal_that_would_finish_late_is_started_earlier_and_its_components_follow():
    from datetime import datetime

    from takt.models import SchedulingProblem, WorkCenter
    from takt.planner import service

    items = {
        "FG": PlanItem(no="FG", policy="Lot-for-Lot", replenishment="prod", bom_no="B",
                       routing_no="R", lead_days=1),
        "BAR": PlanItem(no="BAR", policy="Lot-for-Lot", vendor_no="V1", lead_days=2),
    }
    inputs = _inp(items=items, bom_lines=[BomLine("B", "BAR", 1.0)],
                  demands=[Demand("FG", TODAY + timedelta(days=11), 10, "sales", "SO-1")])  # a Monday
    # 10 pieces at 4 hours each on one machine working 10 hours a day: four working days
    lines = {"R": [{"routingNo": "R", "operationNo": "10", "no": "WC1", "setupTime": 0, "runTime": 240,
                    "lotSize": 1, "setupTimeUnitOfMeasCode": "MINUTES", "runTimeUnitOfMeasCode": "MINUTES"}]}
    problem = SchedulingProblem(horizon_start=datetime(2026, 12, 10, 6, 0),
                                work_centers=[WorkCenter(id="WC1", name="Mill")])
    result, info = service.run(inputs, problem, routing_cache={"lines": lines}, time_limit_seconds=5)
    by = {p.item_no: p for p in result.proposals}
    # a day's lead time says start Sunday the 20th; the plant needs Wednesday the 16th
    assert (by["FG"].order_date, by["FG"].projected_completion, by["FG"].feasible) == (
        TODAY + timedelta(days=6), TODAY + timedelta(days=11), True)
    assert info["started_earlier"] == 1 and any("capacity: starts" in t for t in by["FG"].trace)
    assert by["BAR"].due_date == TODAY + timedelta(days=6)
    assert [x.kind for x in result.exceptions] == []
    # the same order due in two days cannot be made in time, and the plan says where it waits
    rush = _inp(items=items, bom_lines=[BomLine("B", "BAR", 1.0)],
                demands=[Demand("FG", TODAY + timedelta(days=2), 10, "sales", "SO-1", amount=800.0)])
    result, _ = service.run(rush, problem, routing_cache={"lines": lines}, time_limit_seconds=5)
    fg = next(p for p in result.proposals if p.item_no == "FG")
    assert (fg.feasible, fg.late_days) == (False, 3)
    assert (result.exceptions[0].kind, result.exceptions[0].impact.revenue) == ("capacity", 800.0)


def test_a_policy_reads_the_same_as_business_central_captions_it_and_as_its_api_encodes_it():
    """The API names an enum value by encoding what a name cannot hold: the period of
    'Fixed Reorder Qty.' and the hyphens of 'Lot-for-Lot'."""
    from takt.planner.bc_source import _norm_enum

    assert _norm_enum("Fixed_x0020_Reorder_x0020_Qty_x002E_") == "Fixed Reorder Qty."
    assert _norm_enum("Lot_x002D_for_x002D_Lot") == "Lot-for-Lot"
    for policy in ("Fixed Reorder Qty.", "Fixed_x0020_Reorder_x0020_Qty_x002E_"):
        items = {"RM": PlanItem(no="RM", on_hand=5, policy=policy, reorder_point=100, reorder_qty=50,
                                vendor_no="V1", replenishment="purchase", lead_days=14)}
        (p,) = run_planning(_inp(items=items))
        assert (p.quantity, p.pegs[0].kind) == (100, "reorder point")
    for policy in ("Lot-for-Lot", "Lot_x002D_for_x002D_Lot"):
        items = {"FG": PlanItem(no="FG", on_hand=0, safety_stock=60, policy=policy, replenishment="prod")}
        (p,) = run_planning(_inp(items=items, demands=[Demand("FG", TODAY + timedelta(days=14), 240, "sales", "SO-1")]))
        assert p.quantity == 300  # the safety stock is only kept under Lot-for-Lot


def test_bom_explosion_creates_component_purchase_proposal():
    items = {
        "FG": PlanItem(no="FG", policy="Lot-for-Lot", replenishment="prod",
                       bom_no="BOM-FG", routing_no="R", lead_days=3),
        "RESIN": PlanItem(no="RESIN", policy="Lot-for-Lot", replenishment="purchase",
                          vendor_no="V9", lead_days=7, on_hand=10),
    }
    boms = [BomLine(bom_no="BOM-FG", component_no="RESIN", quantity_per=2.0, scrap_pct=0)]
    demands = [Demand("FG", TODAY + timedelta(days=20), 30, "sales", "SO-1")]
    props = run_planning(_inp(items=items, demands=demands, bom_lines=boms))
    by_item = {p.item_no: p for p in props}
    assert by_item["FG"].quantity == 30
    comp = by_item["RESIN"]
    assert comp.quantity == 50  # 30 x 2 = 60 need - 10 on hand
    assert comp.type == "purchase"
    assert comp.due_date == by_item["FG"].order_date  # due when production starts
    assert comp.pegs[0].kind == "component"
    # nested traceability: the component inherits the root sales order peg
    sales_pegs = [g for g in comp.pegs if g.kind == "sales"]
    assert sales_pegs and sales_pegs[0].document_no == "SO-1"
    assert "via FG" in sales_pegs[0].detail
    assert comp.level == 1 and by_item["FG"].level == 0


def test_three_level_bom_traces_to_sales_order():
    """FG -> SUB -> RESIN: the deepest purchase still shows the sales order."""
    items = {
        "FG": PlanItem(no="FG", policy="Lot-for-Lot", replenishment="prod",
                       bom_no="B-FG", routing_no="R"),
        "SUB": PlanItem(no="SUB", policy="Lot-for-Lot", replenishment="prod",
                        bom_no="B-SUB", routing_no="R"),
        "RESIN": PlanItem(no="RESIN", policy="Lot-for-Lot", replenishment="purchase",
                          vendor_no="V9"),
    }
    boms = [BomLine("B-FG", "SUB", 1.0), BomLine("B-SUB", "RESIN", 3.0)]
    demands = [Demand("FG", TODAY + timedelta(days=30), 10, "sales", "SO-TOP", detail="Petsmart")]
    props = run_planning(_inp(items=items, demands=demands, bom_lines=boms))
    resin = next(p for p in props if p.item_no == "RESIN")
    assert resin.quantity == 30 and resin.level == 2
    sales = [g for g in resin.pegs if g.kind == "sales"]
    assert sales and sales[0].document_no == "SO-TOP"
    assert "via SUB" in sales[0].detail  # chain resolved through the middle level


def test_blank_policy_plans_demand_only_no_safety_stock():
    items = {"X": PlanItem(no="X", on_hand=0, policy="", safety_stock=500,
                           replenishment="purchase", vendor_no="V")}
    demands = [Demand("X", TODAY + timedelta(days=5), 12, "sales", "SO-1")]
    props = run_planning(_inp(items=items, demands=demands))
    assert len(props) == 1
    assert props[0].quantity == 12  # safety stock NOT planned for blank policy


def test_planner_api_run_and_approve_dry_run(monkeypatch):
    """Endpoint flow: run -> proposals -> approve preview, with a fake BC source."""
    from takt.api import app as api

    items = {"FG": PlanItem(no="FG", policy="Lot-for-Lot", replenishment="prod",
                            routing_no="R", unit_cost=4.0)}
    demands = [Demand("FG", TODAY + timedelta(days=9), 16, "sales", "SO-77")]
    fake_inputs = _inp(items=items, demands=demands)

    import takt.planner.bc_source as bc_source
    monkeypatch.setattr(bc_source, "load_planning_inputs", lambda **kw: fake_inputs)
    monkeypatch.setattr(api.bc_client, "configured", lambda: True)
    api._state["problem"] = None  # skip capacity pass
    api._state.pop("planner", None)

    payload = api.planner_run(api.PlannerRunRequest(capacity_check=False))
    assert payload["summary"]["proposals"] == 1
    p = payload["proposals"][0]
    assert p["item_no"] == "FG" and p["quantity"] == 16
    assert p["pegs"][0]["document_no"] == "SO-77"
    assert payload["summary"]["value"] == 64.0

    preview = api.planner_approve(api.PlannerApproveRequest(ids=[p["id"]], execute=False))
    assert preview["dry_run"] is True
    assert preview["actions"][0]["item_no"] == "FG"
    # nothing removed on dry run
    assert len(api._state["planner"]["result"].proposals) == 1


def test_a_what_if_shows_what_changes_and_leaves_the_plan_alone(monkeypatch):
    from takt.api import app as api

    items = {"RM": PlanItem(no="RM", policy="Lot-for-Lot", vendor_no="V1", lead_days=40, unit_cost=2.0)}
    inputs = _inp(items=items,
                  demands=[Demand("RM", TODAY + timedelta(days=30), 100, "sales", "SO-1", amount=5000.0),
                           Demand("RM", TODAY + timedelta(days=60), 200, "forecast", "FC")],
                  supplies=[Supply("RM", TODAY + timedelta(days=25), 100, "purchase", "PO-1")])
    import takt.planner.bc_source as bc_source
    monkeypatch.setattr(bc_source, "load_planning_inputs", lambda **kw: inputs)
    monkeypatch.setattr(api.bc_client, "configured", lambda: True)
    api._state["problem"] = None
    api._state.pop("planner", None)
    base = api.planner_run(api.PlannerRunRequest(capacity_check=False))
    assert [p["quantity"] for p in base["proposals"]] == [200]

    # the purchase order slips three weeks and a new one takes 40 days: the sale is at risk
    w = api.planner_whatif(api.PlannerWhatIfRequest(supply_slips=[{"document_no": "PO-1", "days": 21}]))
    assert w["scenario"] == ["PO-1 arrives +21 days"]
    assert (w["comparison"]["delta"]["orders_at_risk"], w["comparison"]["delta"]["revenue_at_risk"]) == (1, 5000.0)
    # forecast up a half: the same proposal, bigger
    w = api.planner_whatif(api.PlannerWhatIfRequest(forecast_pct=50))
    assert [(c["quantity"], c["change"]) for c in w["comparison"]["changes"]] == [(300, "quantity 200 → 300")]
    assert w["comparison"]["delta"]["value"] == 200.0
    assert [p["quantity"] for p in api.planner_proposals()["proposals"]] == [200]  # untouched
    assert [p["quantity"] for p in api.planner_whatif_adopt()["proposals"]] == [300]


def test_approving_a_change_to_an_existing_order_previews_it_in_plain_words(monkeypatch):
    from takt.api import app as api

    items = {"RM": PlanItem(no="RM", policy="Lot-for-Lot", vendor_no="V1", lead_days=5)}
    inputs = _inp(items=items,
                  demands=[Demand("RM", TODAY + timedelta(days=10), 50, "sales", "SO-1")],
                  supplies=[Supply("RM", TODAY + timedelta(days=30), 50, "purchase", "PO-7",
                                   line_no=10000, system_id="sid-1")])
    import takt.planner.bc_source as bc_source
    monkeypatch.setattr(bc_source, "load_planning_inputs", lambda **kw: inputs)
    monkeypatch.setattr(api.bc_client, "configured", lambda: True)
    api._state["problem"] = None
    api._state.pop("planner", None)
    payload = api.planner_run(api.PlannerRunRequest(capacity_check=False))
    (a,) = payload["actions"]
    preview = api.planner_approve(api.PlannerApproveRequest(ids=[a["id"]]))
    assert preview["actions"][0]["what"] == (
        f"Move purchase order PO-7 line 10000 from {TODAY + timedelta(days=30)} to {TODAY + timedelta(days=10)}")

    calls = []

    class FakeBC:
        def invoke_bound_action(self, entity, sid, action, body):
            calls.append((entity, sid, action, body))
            return type("R", (), {"ok": True, "status_code": 200, "text": ""})()

    monkeypatch.setattr(api.bc_writeback, "BCClient", FakeBC)
    done = api.planner_approve(api.PlannerApproveRequest(ids=[a["id"]], execute=True))
    assert calls == [("taktPurchaseLines", "sid-1", "reschedule",
                      {"newDate": (TODAY + timedelta(days=10)).isoformat()})]
    assert done["changed"] == 1 and api.planner_proposals()["actions"] == []


class _FakeBC:
    """A connector that answers from canned rows; an entity it does not have, or a field
    it does not know, fails the way an older connector does."""

    def __init__(self, tables: dict[str, list[dict]]):
        self.tables = tables

    def get_all(self, entity, select=None, filter_=None, page_size=5000):
        if entity not in self.tables:
            raise RuntimeError(f"404 {entity}")
        rows = self.tables[entity]
        for name in (select or "").split(","):
            if name and rows and name not in rows[0]:
                raise RuntimeError(f"400 no field {name} on {entity}")
        return rows


def _company(**more) -> dict[str, list[dict]]:
    item = {"no": "CF", "description": "Coffee", "inventory": 40, "unitCost": 3, "leadTimeCalculation": "7D",
            "routingNo": "", "productionBOMNo": "", "replenishmentSystem": "Purchase",
            "manufacturingPolicy": "Make-to-Stock", "reorderingPolicy": "Lot_x002D_for_x002D_Lot",
            "reorderPoint": 0, "reorderQuantity": 0, "maximumInventory": 0, "safetyStockQuantity": 0,
            "safetyLeadTime": "", "minimumOrderQuantity": 0, "maximumOrderQuantity": 0,
            "orderMultiple": 0, "vendorNo": "V1"}
    tables = {
        "taktItems": [item],
        "taktSalesLines": [{"documentNo": "SO-1", "itemNo": "CF", "outstandingQty": 30,
                            "shipmentDate": (TODAY + timedelta(days=20)).isoformat(),
                            "customerName": "Adatum", "outstandingAmount": 600}],
        "taktPurchaseLines": [], "taktProductionOrders": [], "taktProdOrderLines": [],
        "taktProdOrderComponents": [], "taktProdBOMLines": [], "taktForecastEntries": [],
        "taktPurchReceiptLines": [
            {"documentNo": f"R{n}", "itemNo": "CF", "orderDate": (TODAY - timedelta(days=60 + days)).isoformat(),
             "postingDate": (TODAY - timedelta(days=60)).isoformat()}
            for n, days in enumerate((19, 21, 20, 90, 20))],
    }
    tables.update(more)
    return tables


def test_the_loader_does_without_what_an_older_connector_cannot_give():
    from takt.planner.bc_source import load_planning_inputs

    inp = load_planning_inputs(client=_FakeBC(_company()), today=TODAY)
    assert inp.by_location is False and any("1.0.0.21" in n for n in inp.notes)
    item = inp.items["CF"]
    # the typical receipt took 20 days; the one ordered three months ahead does not skew it
    assert (item.lot_accum_days, item.lead_days, item.actual_lead_days, item.lead_samples) == (None, 7, 20, 5)
    assert plan(inp).proposals == []  # 30 wanted, 40 on hand
    # 25 of the 40 sit in a lot quality has blocked: the warehouse says so, and 15 are short
    held = _company(
        taktWhseLotInfos=[{"itemNo": "CF", "lotNo": "L1", "blocked": True}],
        taktWhseLotBins=[{"locationCode": "DC", "itemNo": "CF", "binCode": "A-01-A1", "lotNo": "L1",
                          "expirationDate": "0001-01-01", "qtyBase": 25}])
    (p,) = plan(load_planning_inputs(client=_FakeBC(held), today=TODAY)).proposals
    assert (p.quantity, p.order_date) == (15, TODAY)  # 20 days to get it, needed in 20


def test_the_loader_plans_by_location_when_the_connector_gives_stock_by_location():
    from takt.planner.bc_source import load_planning_inputs

    tables = _company()
    periods = {"lotAccumulationPeriod": "2W", "reschedulingPeriod": "", "dampenerPeriod": "3D",
               "dampenerQuantity": 0, "overflowLevel": 0}
    tables["taktItems"][0].update(periods)
    tables["taktSalesLines"][0]["locationCode"] = "EAST"
    sku = {**{k: v for k, v in tables["taktItems"][0].items() if k not in ("no", "manufacturingPolicy")},
           "itemNo": "CF", "locationCode": "EAST", "variantCode": "", "inventory": 0,
           "replenishmentSystem": "Transfer", "transferFromCode": "MAIN", "leadTimeCalculation": "2D",
           "vendorNo": "", "description": ""}
    tables.update(
        taktStockkeepingUnits=[sku],
        taktItemStocks=[{"itemNo": "CF", "locationCode": "MAIN", "lotNo": "", "expirationDate": "0001-01-01",
                         "remainingQuantity": 40}],
        taktProductionOrders=[{"no": "X", "status": "Finished", "dueDate": None, "systemId": "s", "locationCode": ""}],
        taktWhseTransferLines=[],
    )
    inp = load_planning_inputs(client=_FakeBC(tables), today=TODAY)
    assert inp.by_location is True and inp.notes == []
    assert (inp.items["CF"].lot_accum_days, inp.items["CF"].dampener_days, inp.items["CF"].reschedule_days) == (14, 3, None)
    (p,) = plan(inp).proposals  # MAIN has the 40: EAST is fed from it, nothing is bought
    assert (p.type, p.from_location, p.location, p.quantity, p.description) == ("transfer", "MAIN", "EAST", 30, "Coffee")
    assert p.order_date == TODAY + timedelta(days=18)
    # an order line without a location is planned where its item is kept, when that is one place
    tables["taktItems"].append({**tables["taktItems"][0], "no": "TE", "description": "Tea", "inventory": 50})
    tables["taktItemStocks"].append({"itemNo": "TE", "locationCode": "MAIN", "lotNo": "",
                                     "expirationDate": "0001-01-01", "remainingQuantity": 50})
    tables["taktSalesLines"].append({**tables["taktSalesLines"][0], "documentNo": "SO-2", "itemNo": "TE",
                                     "locationCode": ""})
    inp = load_planning_inputs(client=_FakeBC(tables), today=TODAY)
    assert [d.location for d in inp.demands if d.item_no == "TE"] == ["MAIN"] and "1 demand" in inp.notes[0]
    assert [p.item_no for p in plan(inp).proposals] == ["CF"]

    # 12 already shipped to EAST sit in the in-transit location until they are received: they
    # arrive on their transfer order and are not the stock of a location to plan
    tables["taktItemStocks"].append({"itemNo": "CF", "locationCode": "ROAD", "lotNo": "",
                                     "expirationDate": "0001-01-01", "remainingQuantity": 12})
    tables["taktWhseTransferLines"].append({
        "documentNo": "T-1", "lineNo": 10000, "itemNo": "CF", "transferFromCode": "MAIN",
        "transferToCode": "EAST", "outstandingQtyBase": 0, "qtyInTransitBase": 12,
        "receiptDate": (TODAY + timedelta(days=1)).isoformat(), "shipmentDate": TODAY.isoformat(),
        "systemId": "t"})
    inp = load_planning_inputs(client=_FakeBC(tables), today=TODAY)
    assert ("CF", "ROAD") not in inp.stock and any("ROAD is on its way" in n for n in inp.notes)
    (p,) = [p for p in plan(inp).proposals if p.item_no == "CF"]
    assert (p.type, p.quantity) == ("transfer", 18)  # 30 wanted at EAST, 12 already coming
    # from 1.0.0.22 the connector says which locations are in-transit: nothing is worked out
    tables["taktWhseTransferLines"][0]["qtyInTransitBase"] = 5  # would not account for the 12
    tables["taktWhseLocations"] = [{"code": "ROAD", "useAsInTransit": True},
                                   {"code": "MAIN", "useAsInTransit": False}]
    assert ("CF", "ROAD") not in load_planning_inputs(client=_FakeBC(tables), today=TODAY).stock
