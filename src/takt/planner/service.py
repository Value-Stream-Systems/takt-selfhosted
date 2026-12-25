"""A whole planning run: net, date the production proposals against the schedule, net
again from those dates, rank what needs a person — and the same for a what-if."""
from __future__ import annotations

import copy
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Optional

from ..models import SchedulingProblem
from .engine import Demand, PlanningInputs, PlanResult, plan


@dataclass
class Scenario:
    """A question to ask the plan before committing to anything."""

    name: str = ""
    forecast_pct: float = 0.0  # forecast up or down
    lead_time_days: int = 0  # purchased lead times longer or shorter
    vendor_no: str = ""  # ... for one vendor only
    safety_stock_pct: float = 0.0
    supply_slips: list[dict] = field(default_factory=list)  # [{document_no, days}]
    extra_demand: list[dict] = field(default_factory=list)  # [{item_no, quantity, due, amount}]
    extra_machines: dict[str, int] = field(default_factory=dict)  # work center -> machines added
    extra_hours: dict[str, float] = field(default_factory=dict)  # work center -> hours a day added

    def describe(self) -> list[str]:
        out: list[str] = []
        if self.forecast_pct:
            out.append(f"forecast {self.forecast_pct:+g}%")
        if self.lead_time_days:
            who = f" from vendor {self.vendor_no}" if self.vendor_no else ""
            out.append(f"purchased lead times {self.lead_time_days:+d} days{who}")
        if self.safety_stock_pct:
            out.append(f"safety stock {self.safety_stock_pct:+g}%")
        for s in self.supply_slips:
            out.append(f"{s.get('document_no')} arrives {int(s.get('days') or 0):+d} days")
        for d in self.extra_demand:
            out.append(f"a new order for {float(d.get('quantity') or 0):g} {d.get('item_no')} due {d.get('due')}")
        for wc, n in self.extra_machines.items():
            out.append(f"{n:+d} machine(s) at {wc}")
        for wc, h in self.extra_hours.items():
            out.append(f"{h:+g} hours a day at {wc}")
        return out


def apply_scenario(inputs: PlanningInputs, sc: Scenario) -> PlanningInputs:
    """A copy of the inputs with the scenario applied; the originals are untouched."""
    inp = copy.deepcopy(inputs)
    if sc.forecast_pct:
        for d in inp.demands:
            if d.kind == "forecast":
                d.quantity = max(d.quantity * (1 + sc.forecast_pct / 100.0), 0.0)
    cards = [*inp.items.values(), *inp.skus.values()]
    if sc.lead_time_days:
        for it in cards:
            if it.replenishment == "purchase" and (not sc.vendor_no or it.vendor_no == sc.vendor_no):
                it.lead_days = max(it.lead_days + sc.lead_time_days, 0)
                if it.actual_lead_days is not None:
                    it.actual_lead_days = max(it.actual_lead_days + sc.lead_time_days, 0)
    if sc.safety_stock_pct:
        for it in cards:
            it.safety_stock = max(it.safety_stock * (1 + sc.safety_stock_pct / 100.0), 0.0)
    for slip in sc.supply_slips:
        doc, days = str(slip.get("document_no") or "").strip(), int(slip.get("days") or 0)
        for s in inp.supplies:
            if s.document_no == doc:
                s.due = max(s.due + timedelta(days=days), inp.today)
                s.original_due = s.due
                s.flexible = False  # the question is what happens if it does slip
    for row in sc.extra_demand:
        due = row.get("due")
        when = date.fromisoformat(str(due)[:10]) if due else inp.today
        inp.demands.append(Demand(
            item_no=str(row.get("item_no") or "").strip(), due=max(when, inp.today),
            quantity=float(row.get("quantity") or 0), kind="sales", document_no="WHAT-IF",
            detail="what-if order", customer="What-if order", amount=float(row.get("amount") or 0),
            location=str(row.get("location") or "").strip().upper()))
    return inp


def scenario_problem(problem: Optional[SchedulingProblem], sc: Scenario) -> Optional[SchedulingProblem]:
    if problem is None or not (sc.extra_machines or sc.extra_hours):
        return problem
    centers = []
    for wc in problem.work_centers:
        more, hours = sc.extra_machines.get(wc.id, 0), sc.extra_hours.get(wc.id, 0.0)
        if more or hours:
            wc = wc.model_copy(update={
                "machines": max(wc.machines + more, 1),
                **({"daily_hours": (wc.daily_hours or problem.calendar.shift_hours) + hours,
                    "days_week": wc.days_week or len(problem.calendar.work_days)} if hours else {}),
            })
        centers.append(wc)
    return problem.model_copy(update={"work_centers": centers})


def run(
    inputs: PlanningInputs,
    problem: Optional[SchedulingProblem] = None,
    *,
    capacity: bool = True,
    baseline_late: frozenset[str] | set[str] = frozenset(),
    pins: Optional[dict] = None,
    client=None,
    time_limit_seconds: int = 12,
    order_completion: Optional[dict[str, date]] = None,
    routing_cache: Optional[dict] = None,
) -> tuple[PlanResult, Optional[dict]]:
    """The plan and what the capacity pass found (None when it did not run).

    Production proposals are dated by the schedule, and everything below them is
    netted again from those dates, one level of the bill of material per round.
    """
    if order_completion:
        inputs = replace(inputs, order_completion=dict(order_completion))
    result = plan(inputs)
    info: Optional[dict] = None
    if capacity and problem is not None and any(p.type == "prod" for p in result.proposals):
        from .feasibility import capacity_check, routing_lines

        try:
            if routing_cache is not None and "lines" not in routing_cache:
                wanted = {it.routing_no for it in [*inputs.items.values(), *inputs.skus.values()]
                          if it.routing_no}
                routing_cache["lines"] = routing_lines(client, wanted)
            lines = routing_cache["lines"] if routing_cache is not None else None
            dates: dict[str, tuple[date, date]] = {}
            for round_no in range(3):
                if all(p.id in dates for p in result.proposals if p.type == "prod"):
                    break
                found = capacity_check(
                    result.proposals, inputs, problem, client=client,
                    time_limit_seconds=time_limit_seconds, baseline_late=baseline_late, pins=pins,
                    known=dates, rounds=3 if round_no == 0 else 2, lines=lines)
                new = found.pop("dates", {})
                info = found if info is None else {
                    **found, "solves": info.get("solves", 0) + found.get("solves", 0),
                    "started_earlier": info.get("started_earlier", 0) + found.get("started_earlier", 0)}
                if not new:
                    break
                dates.update(new)
                result = plan(replace(inputs, prod_dates=dates))
        except Exception as exc:  # the capacity pass is best-effort
            info = {"checked": 0, "note": f"capacity check failed: {exc}"}
    return result, info


def summary(result: PlanResult) -> dict:
    props, acts, exc = result.proposals, result.actions, result.exceptions
    # a sales order is at risk when something it is pegged to cannot be there in time
    at_risk_orders: dict[str, float] = {}
    for x in exc:
        if x.kind not in ("late", "stockout", "capacity", "behind", "overdue", "expedite"):
            continue
        for doc, amount in x.impact.sales.items():
            at_risk_orders[doc] = max(at_risk_orders.get(doc, 0.0), amount)
    overdue = [x for x in exc if x.kind == "overdue"]
    return {
        "proposals": len(props),
        "production": sum(1 for p in props if p.type == "prod"),
        "purchase": sum(1 for p in props if p.type == "purchase"),
        "transfer": sum(1 for p in props if p.type == "transfer"),
        "value": round(sum(p.value for p in props), 2),
        "with_warnings": sum(1 for p in props if p.warnings),
        "capacity_infeasible": sum(1 for p in props if p.feasible is False),
        "actions": len(acts),
        "reschedule": sum(1 for a in acts if a.action in ("reschedule", "reschedule_change")),
        "change_qty": sum(1 for a in acts if a.action in ("change_qty", "reschedule_change")),
        "cancel": sum(1 for a in acts if a.action == "cancel"),
        "cash_freed": round(sum(a.value for a in acts if a.action in ("cancel", "change_qty", "reschedule_change")), 2),
        "exceptions": len(exc),
        "exceptions_high": sum(1 for x in exc if x.severity == "high"),
        "overdue": len(overdue),
        "orders_at_risk": len(at_risk_orders),
        "revenue_at_risk": round(sum(at_risk_orders.values()), 2),
    }


def compare(base: PlanResult, other: PlanResult) -> dict:
    """What a scenario changes against the plan it was asked of."""
    a, b = summary(base), summary(other)
    keys = ("proposals", "value", "actions", "exceptions_high", "capacity_infeasible",
            "orders_at_risk", "revenue_at_risk", "cash_freed")
    delta = {k: round(b[k] - a[k], 2) for k in keys}
    def row(p, why: str) -> dict:
        return {"id": p.id, "type": p.type, "item_no": p.item_no, "description": p.description,
                "quantity": p.quantity, "due_date": p.due_date.isoformat(),
                "order_date": p.order_date.isoformat(), "value": p.value, "change": why,
                "late_days": p.late_days, "feasible": p.feasible}

    # the first order for an item in one plan against the first in the other, and so on:
    # a proposal whose date moved is the same order re-timed, not one gone and one new
    def groups(result: PlanResult) -> dict[tuple, list]:
        out: dict[tuple, list] = {}
        for p in sorted(result.proposals, key=lambda p: (p.order_date, p.due_date)):
            out.setdefault((p.type, p.item_no, p.location), []).append(p)
        return out

    before, after = groups(base), groups(other)
    changes: list[dict] = []
    for key in sorted(set(before) | set(after)):
        was, now = before.get(key, []), after.get(key, [])
        for a_, b_ in zip(was, now):
            bits = []
            if abs(a_.quantity - b_.quantity) > 1e-9:
                bits.append(f"quantity {a_.quantity:g} → {b_.quantity:g}")
            if a_.order_date != b_.order_date:
                bits.append(f"order by {a_.order_date.isoformat()} → {b_.order_date.isoformat()}")
            if a_.due_date != b_.due_date:
                bits.append(f"due {a_.due_date.isoformat()} → {b_.due_date.isoformat()}")
            if a_.late_days != b_.late_days:
                bits.append(f"{a_.late_days}d late → {b_.late_days}d late")
            if a_.feasible != b_.feasible and b_.feasible is not None and a_.feasible is not None:
                bits.append("now fits the plant" if b_.feasible else "no longer fits the plant")
            if bits:
                changes.append(row(b_, "; ".join(bits)))
        changes += [row(p, "new") for p in now[len(was):]]
        changes += [row(p, "no longer needed") for p in was[len(now):]]
    changes.sort(key=lambda c: (c["order_date"], c["item_no"]))
    return {"baseline": a, "scenario": b, "delta": delta, "changes": changes}


def promises(result: PlanResult, sc: Scenario) -> list[dict]:
    """For each order a scenario adds: can it ship when wanted, and if not, what is in the way."""
    out: list[dict] = []
    if not sc.extra_demand:
        return out
    blocking = [x for x in result.exceptions if "WHAT-IF" in x.impact.sales]
    for row_ in sc.extra_demand:
        item_no = str(row_.get("item_no") or "").strip()
        mine = [x for x in blocking if x.item_no == item_no] or blocking
        out.append({
            "item_no": item_no, "quantity": float(row_.get("quantity") or 0), "due": row_.get("due"),
            "on_time": not mine,
            "days_late": max((x.days for x in mine), default=0),
            "because": [x.title for x in mine[:4]],
        })
    return out
