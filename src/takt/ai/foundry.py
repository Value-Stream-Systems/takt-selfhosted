"""Azure AI Foundry layer: schedule explanation and planner chat.

The solver produces the schedule; the model only interprets it. The schedule
context is serialized into the prompt so answers are grounded in actual data.
"""
from __future__ import annotations

import json
from typing import Callable, Optional

from openai import AzureOpenAI

from ..config import settings
from ..models import ScheduleResult

_SYSTEM_PROMPT = """You are a production scheduling copilot for a manufacturer
running Microsoft Dynamics 365 Business Central. You are given the output of a
finite-capacity forward scheduler (OR-Tools CP-SAT). Answer the planner's
questions using ONLY the schedule data provided. Be concise and concrete:
name order numbers, work centers, dates, and hours. When an order is late,
explain the driving constraint (capacity queue, prerequisite order, or
material release date). Do not invent orders or dates not present in the data.

NUMBERS — repeat them exactly as given. Money amounts are whole currency units:
a revenue of 45.0 is $45, never $45,000. Do not rescale, round up or add thousands.
When lateness_causes lists a cause for an order, state that cause; do not
substitute a different one.

DOCUMENT TYPES — do not mix these up:
* PRODUCTION orders are the scheduled jobs (the "order"/"completes" rows).
* PURCHASE orders (POs) bring in component material from vendors; they appear
  as next-receipt references on an order's components.
* SALES orders (SOs) are customer demand that production orders feed.
When the planner mentions a specific document number, item, customer, or work
center, ALWAYS call the lookup tool first — the schedule digest only contains
the worst late orders, not everything.
For aggregate purchase-order questions ("which POs are late / overdue / holding
up material"), answer from problem_purchase_orders in the schedule data: those
are the POs with receipts overdue or gating late production orders. An empty or
missing problem_purchase_orders means no open PO is currently a problem.
Work centers carry Business Central dimensions and a work center group (for
example a facility or category code).
work_center_dimensions in the schedule data rolls scheduled hours and late
orders up per dimension value; call lookup with a dimension code or value to
list the work centers behind it.

You can RUN WHAT-IF SCENARIOS with the run_scenario tool: add machines or
weekend shifts, extend daily hours, boost order priorities, move due dates,
delay a purchase order (delay_po — use lookup first to confirm which
production orders wait on it), or build a BALANCED PLAN
(rebalance_due_dates=true) that forward-schedules and proposes achievable new
promise dates for the sales orders of late jobs.
Use work center names exactly as they appear in the schedule data. After a
scenario runs, summarize the before/after KPIs and recommend whether to apply
it. Changing Business Central itself happens outside this tool — date proposals are
recommendations for the planner to confirm."""

_SCENARIO_TOOL = {
    "type": "function",
    "function": {
        "name": "run_scenario",
        "description": (
            "Re-solve the schedule with modifications and compare against the live "
            "baseline. Use for any what-if question (overtime, extra machines, "
            "weekend shifts, priorities, due-date moves) and to build a balanced "
            "plan with achievable promise dates (rebalance_due_dates)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Short scenario label"},
                "strategy": {
                    "type": "string",
                    "enum": ["due", "tier", "revenue", "oldest", "ready"],
                    "description": "Optional re-prioritization strategy",
                },
                "add_machines": {
                    "type": "object",
                    "description": "Extra parallel machines per work center, e.g. {\"PACKAGING\": 1}. Also models added shifts/overtime at one work center.",
                    "additionalProperties": {"type": "integer"},
                },
                "add_saturday": {"type": "boolean", "description": "Run Saturdays plant-wide"},
                "add_sunday": {"type": "boolean", "description": "Run Sundays plant-wide"},
                "shift_hours": {"type": "number", "description": "Plant hours per day override (default 10)"},
                "priority_orders": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Order IDs to push to the front",
                },
                "due_date_changes": {
                    "type": "object",
                    "description": "Order ID -> new due date (YYYY-MM-DD)",
                    "additionalProperties": {"type": "string"},
                },
                "delay_po": {
                    "type": "object",
                    "description": "Purchase order no -> days delayed; pushes the release of production orders waiting on that PO's material",
                    "additionalProperties": {"type": "integer"},
                },
                "rebalance_due_dates": {
                    "type": "boolean",
                    "description": "Build a balanced plan: propose achievable due dates (completion + buffer) for every still-late order",
                },
                "rebalance_buffer_days": {"type": "integer", "description": "Safety days added to proposed dates (default 2)"},
            },
        },
    },
}

_LOOKUP_TOOL = {
    "type": "function",
    "function": {
        "name": "lookup",
        "description": (
            "Look up live schedule facts for any document or entity the planner "
            "mentions: a production order no, purchase order no, sales order no, "
            "item no, customer name, or work center. Returns what it is, its dates, "
            "lateness, and everything linked to it (components, POs, sales orders, "
            "up/downstream production orders). Always call this before answering "
            "questions about a specific document."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "The document no / item no / customer / work center to look up",
                }
            },
            "required": ["query"],
        },
    },
}


def _client() -> Optional[AzureOpenAI]:
    if not settings.azure_ai_endpoint or not settings.azure_ai_api_key:
        return None
    return AzureOpenAI(
        azure_endpoint=settings.azure_ai_endpoint,
        api_key=settings.azure_ai_api_key,
        api_version=settings.azure_ai_api_version,
    )


def _schedule_context(result: ScheduleResult, max_late: int = 40, extra: Optional[dict] = None) -> str:
    """Compact digest that fits the model context window (full dump does not)."""
    late = sorted(
        (r for r in result.orders if r.late), key=lambda r: -r.tardiness_minutes
    )
    on_time = [r for r in result.orders if not r.late]
    wc: dict[str, dict] = {}
    for so in result.operations:
        agg = wc.setdefault(so.work_center_id, {"ops": 0, "busy_hours": 0.0})
        agg["ops"] += 1
        agg["busy_hours"] += (so.end - so.start).total_seconds() / 3600.0
    payload = {
        "status": result.status,
        "kpis": result.kpis,
        "orders_total": len(result.orders),
        "orders_late": len(late),
        "orders_on_time": len(on_time),
        "work_centers": {
            k: {"ops": v["ops"], "busy_hours": round(v["busy_hours"], 1)}
            for k, v in sorted(wc.items(), key=lambda kv: -kv[1]["busy_hours"])
        },
        "worst_late_orders": [
            {
                "order": r.order_id,
                "item": r.item_no,
                "due": r.due_date.date().isoformat(),
                "completes": r.completion.date().isoformat(),
                "tardiness_hours": round(r.tardiness_minutes / 60.0, 1),
            }
            for r in late[:max_late]
        ],
    }
    if extra:
        payload.update(extra)
    return json.dumps(payload, default=str)


def ai_available() -> bool:
    return _client() is not None


def complete(system: str, user: str, temperature: float = 0.3) -> str:
    """One-shot grounded completion (Takt Planner narratives, parameter critic)."""
    client = _client()
    if client is None:
        return ("Azure AI Foundry is not configured. Set AZURE_AI_ENDPOINT, "
                "AZURE_AI_API_KEY and AZURE_AI_DEPLOYMENT to enable AI features.")
    response = client.chat.completions.create(
        model=settings.azure_ai_deployment,
        temperature=temperature,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    )
    return (response.choices[0].message.content or "").strip()


def explain_schedule(result: ScheduleResult, extra_context: Optional[dict] = None) -> str:
    return chat(
        "Summarize this schedule for the morning production meeting: overall health, "
        "which orders are late and why, where the bottlenecks are, which customers and "
        "sales orders are most affected (revenue at risk), and the top 3 "
        "actions the planner should consider.",
        result,
        extra_context=extra_context,
    )


def chat(question: str, result: ScheduleResult, extra_context: Optional[dict] = None) -> str:
    answer, _ = chat_with_scenarios(question, result, scenario_runner=None, extra_context=extra_context)
    return answer


def chat_with_scenarios(
    question: str,
    result: ScheduleResult,
    scenario_runner: Optional[Callable[[dict], dict]] = None,
    extra_context: Optional[dict] = None,
    lookup_runner: Optional[Callable[[str], dict]] = None,
) -> tuple[str, Optional[dict]]:
    """Grounded chat; when scenario_runner is given the model may invoke it.
    Returns (answer, last_scenario_payload_or_None)."""
    client = _client()
    if client is None:
        return (
            "Azure AI Foundry is not configured. Set AZURE_AI_ENDPOINT, "
            "AZURE_AI_API_KEY and AZURE_AI_DEPLOYMENT in .env to enable AI features."
        ), None
    messages: list[dict] = [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {"role": "user", "content": f"SCHEDULE DATA:\n{_schedule_context(result, extra=extra_context)}\n\nQUESTION: {question}"},
    ]
    tools = []
    if scenario_runner:
        tools.append(_SCENARIO_TOOL)
    if lookup_runner:
        tools.append(_LOOKUP_TOOL)
    last_payload: Optional[dict] = None
    try:
        for _ in range(5):  # at most 4 tool rounds (lookup + scenario) + final answer
            response = client.chat.completions.create(
                model=settings.azure_ai_deployment,
                messages=messages,
                temperature=0.2,
                max_tokens=900,
                **({"tools": tools} if tools else {}),
            )
            msg = response.choices[0].message
            if not msg.tool_calls:
                return msg.content or "", last_payload
            messages.append(
                {"role": "assistant", "content": msg.content, "tool_calls": [
                    {"id": tc.id, "type": "function",
                     "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                    for tc in msg.tool_calls
                ]}
            )
            for tc in msg.tool_calls:
                try:
                    args = json.loads(tc.function.arguments or "{}")
                    if tc.function.name == "lookup" and lookup_runner:
                        content = json.dumps(lookup_runner(args.get("query", "")), default=str)
                    elif tc.function.name == "run_scenario" and scenario_runner:
                        payload = scenario_runner(args)
                        last_payload = payload
                        digest = {k: payload[k] for k in ("name", "status", "applied", "warnings", "baseline", "scenario", "delta", "date_proposals_total")}
                        digest["date_proposals_sample"] = payload.get("date_proposals", [])[:10]
                        if payload.get("customer_impact"):
                            ci = payload["customer_impact"]
                            digest["customer_impact"] = {
                                "customers_improved": ci["customers_improved"],
                                "customers_worsened": ci["customers_worsened"],
                                "revenue_derisked": ci["revenue_derisked"],
                                "revenue_at_risk_before": ci["baseline"]["revenue_at_risk"],
                                "revenue_at_risk_after": ci["scenario"]["revenue_at_risk"],
                                "top_movers": ci["top_movers"][:5],
                            }
                        content = json.dumps(digest, default=str)
                    else:
                        content = json.dumps({"error": f"unknown tool {tc.function.name}"})
                except Exception as exc:  # tool errors go back to the model, not a 500
                    content = json.dumps({"error": str(exc)})
                messages.append({"role": "tool", "tool_call_id": tc.id, "content": content})
        return "Scenario loop limit reached — try a more specific request.", last_payload
    except Exception as exc:  # surface AOAI errors to the planner instead of a 500
        return f"AI request failed: {exc}", last_payload