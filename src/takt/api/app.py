"""FastAPI service: run schedules, serve the dashboard, AI chat, write-back."""
from __future__ import annotations

import json
import os
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from ..ai import foundry
from ..auth import web as auth_web
from ..analysis.customers import customer_impact
from ..analysis.dimensions import dimension_rollup
from ..config import modules, settings, warehouse_only
from ..data import bc_client
from ..data.sample_loader import load_sample_problem
from ..engine.campaign import SHADE_HEX, lane_rules
from ..engine.scenario import ScenarioRequest, run_scenario
from ..engine.scheduler import capacity_slots, solve
from ..engine.strategies import STRATEGIES, apply_strategy
from ..floor import api as floor_api
from ..warehouse import api as warehouse_api
from ..warehouse import service as warehouse_service
from . import focus as focus_api
from ..models import ChangeoverRule, PlantCalendar, ScheduleResult, SchedulingProblem
from ..writeback import bc_writeback

app = FastAPI(title="Takt", version="0.1.0")

_STATIC = Path(__file__).parent / "static"
# frontend/dist sits 3 levels up in the src layout (src/takt/api) and
# 2 levels up when the package is deployed at the app root (takt/api).
_UI_DIST = next(
    (
        p / "frontend" / "dist"
        for p in Path(__file__).resolve().parents[1:4]
        if (p / "frontend" / "dist" / "index.html").exists()
    ),
    Path(__file__).resolve().parents[3] / "frontend" / "dist",
)

# In-memory state: latest problem + result (single-planner tool; swap for a
# DB/cache if multiple planners need concurrent sessions).
_state: dict = {"problem": None, "result": None, "pending_changes": []}

# Planner settings survive restarts: App Service /home persists across deploys.
_SETTINGS_FILE = Path(os.environ.get("HOME") or Path.cwd()) / "takt_settings.json"


def _load_planner_settings() -> dict:
    try:
        return json.loads(_SETTINGS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_planner_settings(data: dict) -> None:
    _SETTINGS_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _infinite_wcs() -> set[str]:
    return {w.upper() for w in _load_planner_settings().get("infinite_work_centers", [])}


def _apply_infinite_flags(problem: SchedulingProblem) -> None:
    infinite = _infinite_wcs()
    for wc in problem.work_centers:
        wc.infinite = wc.id.upper() in infinite


def _apply_changeover_rules(problem: SchedulingProblem) -> None:
    cfg = _load_planner_settings().get("changeover_work_centers", {})
    rules = {str(k).upper(): v for k, v in cfg.items() if isinstance(v, dict)}
    for wc in problem.work_centers:
        raw = rules.get(wc.id.upper())
        try:
            wc.changeover = ChangeoverRule(**raw) if raw is not None else None
        except Exception:
            wc.changeover = None  # malformed settings never break the solve


class ChatRequest(BaseModel):
    question: str


class ManualChangeRequest(BaseModel):
    order_id: str = ""
    operation_id: str = ""
    description: str
    old: str = ""
    new: str = ""


class SaveChangesRequest(BaseModel):
    execute: bool = False  # False = dry-run preview of the write actions


class InfiniteWcsRequest(BaseModel):
    work_centers: list[str]


class ChangeoverSettingsRequest(BaseModel):
    # wc id -> ChangeoverRule fields (null/omitted removes the rule)
    work_centers: dict[str, Optional[dict]] = {}


class StandardsProposalItem(BaseModel):
    item_no: str
    operation_no: str
    new_run_minutes: Optional[float] = None  # per unit
    new_setup_minutes: Optional[float] = None


class StandardsApplyRequest(BaseModel):
    items: list[StandardsProposalItem]


class PlannerRunRequest(BaseModel):
    horizon_days: int = 90
    bucket_days: int = 7  # lot accumulation for items that do not set their own period
    forecast_name: str = ""
    capacity_check: bool = True
    by_location: Optional[bool] = None  # None = by location when the company has more than one
    dampener_days: int = 5  # do not push an order out by less than this
    reschedule_days: Optional[int] = None  # None = the whole horizon
    lead_time_basis: str = "observed"  # "observed" (receipts, when longer) | "card"


class PlannerWhatIfRequest(BaseModel):
    name: str = ""
    forecast_pct: float = 0.0
    lead_time_days: int = 0
    vendor_no: str = ""
    safety_stock_pct: float = 0.0
    supply_slips: list[dict] = Field(default_factory=list)  # [{document_no, days}]
    extra_demand: list[dict] = Field(default_factory=list)  # [{item_no, quantity, due, amount}]
    extra_machines: dict[str, int] = Field(default_factory=dict)
    extra_hours: dict[str, float] = Field(default_factory=dict)
    capacity_check: bool = True


class PlannerApproveRequest(BaseModel):
    ids: list[str]
    execute: bool = False


class WritebackRequest(BaseModel):
    order_ids: list[str]
    execute: bool = False  # False = dry run preview


# The page names its hashed JS/CSS bundles. Without this a browser keeps an old
# page for hours after a deployment and runs the previous UI against the new API.
_REVALIDATE = {"Cache-Control": "no-cache"}


@app.get("/")
def index() -> FileResponse:
    if (_UI_DIST / "index.html").exists():
        return FileResponse(_UI_DIST / "index.html", headers=_REVALIDATE)
    return FileResponse(_STATIC / "index.html", headers=_REVALIDATE)


@app.get("/floor")
def floor_kiosk() -> FileResponse:
    if (_UI_DIST / "floor.html").exists():
        return FileResponse(_UI_DIST / "floor.html", headers=_REVALIDATE)
    raise HTTPException(404, "Floor kiosk UI not built — run npm run build in frontend/")


@app.get("/warehouse")
def warehouse_control() -> FileResponse:
    if (_UI_DIST / "warehouse.html").exists():
        return FileResponse(_UI_DIST / "warehouse.html", headers=_REVALIDATE)
    raise HTTPException(404, "Warehouse UI not built — run npm run build in frontend/")


@app.get("/warehouse/tasks")
def warehouse_tasks() -> FileResponse:
    if (_UI_DIST / "tasks.html").exists():
        return FileResponse(_UI_DIST / "tasks.html", headers=_REVALIDATE)
    raise HTTPException(404, "Warehouse task app not built — run npm run build in frontend/")


@app.get("/takt.svg")
def takt_logo() -> FileResponse:
    if (_UI_DIST / "takt.svg").exists():
        return FileResponse(_UI_DIST / "takt.svg", media_type="image/svg+xml")
    raise HTTPException(404, "logo not built")


_PRINT_CSS = """
  * { box-sizing: border-box; }
  body { font: 13px/1.45 'Segoe UI', Arial, sans-serif; color: #111; margin: 24px; }
  h1 { font-size: 20px; margin: 0 0 2px; }
  .sub { color: #555; margin-bottom: 14px; }
  .toolbar { margin: 10px 0 18px; }
  .toolbar a, .toolbar button { margin-right: 10px; font-size: 13px; }
  table { border-collapse: collapse; width: 100%; margin-bottom: 18px; }
  th, td { border: 1px solid #bbb; padding: 4px 7px; text-align: left; vertical-align: top; }
  th { background: #efefef; }
  h2.day { font-size: 15px; margin: 18px 0 6px; border-bottom: 2px solid #333; padding-bottom: 2px; }
  .chip { display: inline-block; padding: 0 6px; border: 1px solid #999; border-radius: 8px; font-size: 11px; }
  .late { color: #b00020; font-weight: 600; }
  .muted { color: #777; }
  .links li { margin: 3px 0; }
  @media print { .toolbar { display: none; } h2.day { page-break-after: avoid; } tr { page-break-inside: avoid; } }
"""


@app.get("/print/schedule")
def print_schedule(work_center: str = "", machine: str = "", days: int = 7) -> Response:
    """Printable dispatch sheet for a work center (optionally one machine/arm).

    Without parameters, renders an index of print links for every work center
    and, where arms are assigned, every machine.
    """
    import html as _html

    problem: Optional[SchedulingProblem] = _state["problem"]
    result: Optional[ScheduleResult] = _state["result"]
    if problem is None or result is None:
        raise HTTPException(404, "No schedule yet — POST /api/schedule/run first")

    def page(title: str, body: str) -> Response:
        return Response(
            f"<!doctype html><html><head><meta charset='utf-8'><title>{_html.escape(title)}</title>"
            f"<style>{_PRINT_CSS}</style></head><body>{body}</body></html>",
            media_type="text/html",
        )

    generated = datetime.now().strftime("%Y-%m-%d %H:%M")

    if not work_center:
        wcs_used = sorted({so.work_center_id for so in result.operations})
        machines_used: dict[str, set] = {}
        for so in result.operations:
            if so.machine_id:
                machines_used.setdefault(so.work_center_id, set()).add(so.machine_id)
        items = []
        for w in wcs_used:
            items.append(f"<li><a href='/print/schedule?work_center={_html.escape(w)}'>{_html.escape(w)}</a></li>")
            for m in sorted(machines_used.get(w, ())):
                items.append(
                    f"<li style='margin-left:22px'><a href='/print/schedule?work_center={_html.escape(w)}"
                    f"&machine={_html.escape(m)}'>{_html.escape(m)}</a></li>"
                )
        body = (
            f"<h1>Print a schedule</h1><div class='sub'>Generated {generated}</div>"
            f"<ul class='links'>{''.join(items)}</ul>"
        )
        return page("Takt — print schedules", body)

    wc = work_center.strip().upper()
    mc = machine.strip().upper()
    orders_by_id = {o.id: o for o in problem.orders}
    horizon_end = result.horizon_start + timedelta(days=max(days, 1))
    sops = sorted(
        (
            so
            for so in result.operations
            if so.work_center_id.upper() == wc
            and (not mc or so.machine_id.upper() == mc)
            and so.start < horizon_end
        ),
        key=lambda so: so.start,
    )

    from ..engine.campaign import item_color

    show_machine = any(so.machine_id for so in sops)
    by_day: dict[str, list] = {}
    for so in sops:
        by_day.setdefault(so.start.strftime("%A, %b %d %Y"), []).append(so)

    sections = []
    pos = 0
    for day, day_ops in by_day.items():
        rows = []
        for so in day_ops:
            pos += 1
            o = orders_by_id.get(so.order_id)
            customers = ", ".join(sorted({d.customer for d in (o.demand_links if o else []) if d.customer}))
            color = item_color(o.item_no) if o else ""
            due = o.due_date.strftime("%m/%d") if o else ""
            late = o is not None and so.end > o.due_date
            rows.append(
                "<tr>"
                f"<td>{pos}</td>"
                f"<td><b>{_html.escape(so.order_id)}</b></td>"
                f"<td>{_html.escape(o.item_no if o else '')}</td>"
                f"<td>{_html.escape((o.description if o else so.description) or '')}</td>"
                f"<td>{(o.quantity if o else 0):g}</td>"
                f"<td>{f'<span class=chip>{_html.escape(color)}</span>' if color else ''}</td>"
                + (f"<td>{_html.escape(so.machine_id)}</td>" if show_machine else "")
                + f"<td>{so.start.strftime('%H:%M')}</td>"
                f"<td>{so.end.strftime('%H:%M') if so.end.date() == so.start.date() else so.end.strftime('%m/%d %H:%M')}</td>"
                f"<td>{(so.setup_minutes + so.run_minutes) / 60:.1f}</td>"
                f"<td class='{'late' if late else ''}'>{due}</td>"
                f"<td>{_html.escape(customers)}</td>"
                "</tr>"
            )
        head = (
            "<tr><th>#</th><th>Order</th><th>Item</th><th>Description</th><th>Qty</th><th>Color</th>"
            + ("<th>Arm</th>" if show_machine else "")
            + "<th>Start</th><th>End</th><th>Hrs</th><th>Due</th><th>Customer</th></tr>"
        )
        sections.append(f"<h2 class='day'>{_html.escape(day)}</h2><table>{head}{''.join(rows)}</table>")

    title = f"{wc}{' · ' + mc if mc else ''} — run sequence"
    body = (
        f"<h1>{_html.escape(title)}</h1>"
        f"<div class='sub'>Takt finite-capacity schedule · generated {generated} · next {max(days,1)} days"
        f" · {len(sops)} operations</div>"
        "<div class='toolbar'><button onclick='window.print()'>🖨 Print</button>"
        "<a href='/print/schedule'>All work centers</a></div>"
        + ("".join(sections) if sections else "<p class='muted'>Nothing scheduled in this window.</p>")
    )
    return page(title, body)


def _load_problem(source: str) -> SchedulingProblem:
    if source == "auto":
        source = "bc" if bc_client.configured() else "sample"
    if source == "sample":
        return load_sample_problem()
    if source == "bc":
        from ..data.bc_loader import load_bc_problem  # live Business Central pull

        return load_bc_problem()
    raise HTTPException(400, "source must be 'sample', 'bc' or 'auto'")


@app.post("/api/schedule/run")
def run_schedule(source: str = "sample", strategy: str = "") -> ScheduleResult:
    # empty strategy = reuse the planner's last choice (keeps hourly auto-solves sticky)
    planner = _load_planner_settings()
    if not strategy:
        strategy = planner.get("strategy") if planner.get("strategy") in STRATEGIES else "due"
    if strategy not in STRATEGIES:
        raise HTTPException(400, f"strategy must be one of {sorted(STRATEGIES)}")
    if planner.get("strategy") != strategy:
        planner["strategy"] = strategy
        _save_planner_settings(planner)
    problem = _load_problem(source)
    _apply_infinite_flags(problem)
    _apply_changeover_rules(problem)
    apply_strategy(problem, strategy)
    # overlay live shop-floor progress (done ops free capacity, running ops pin to now)
    pins = {"done": 0, "running": 0, "paused": 0}
    try:
        from ..floor import service as floor_service

        pins = floor_service.apply_floor_progress(problem, floor_api.get_store())
    except Exception:
        pass  # capture DB unavailable — solve the plain problem
    lineup = _locked_lineup()
    result = solve(problem, time_limit_seconds=settings.solver_time_limit, pins=lineup)
    if result.status not in ("OPTIMAL", "FEASIBLE", "HEURISTIC") and sum(pins.values()) > 0:
        # dirty floor data (e.g. two running jobs on one machine) — retry unpinned
        from ..floor import service as floor_service

        floor_service.clear_floor_progress(problem)
        result = solve(problem, time_limit_seconds=settings.solver_time_limit, pins=lineup)
        pins = {"done": 0, "running": 0, "paused": 0}
    for p in lineup.values():
        p["planned"] = True
    focus_api.after_solve(problem)  # drop pins of closed operations, persist the rest
    result.kpis["strategy"] = strategy
    result.kpis["floor_progress"] = pins
    _state["problem"] = problem
    _state["result"] = result
    _state["pending_changes"] = []  # fresh solve supersedes staged edits
    return result


@app.post("/api/schedule/nav")
def nav_schedule(source: str = "auto") -> ScheduleResult:
    """Show BC's own plan (infinite capacity, routing dates) without solving —
    the 'before' picture; one click of Solve then reveals the finite-capacity reality."""
    from ..engine.baseline import nav_baseline

    problem = _load_problem(source)
    _apply_infinite_flags(problem)
    result = nav_baseline(problem)
    planner = _load_planner_settings()
    result.kpis["strategy"] = planner.get("strategy") if planner.get("strategy") in STRATEGIES else "due"
    _state["problem"] = problem
    _state["result"] = result
    _state["pending_changes"] = []
    return result


@app.get("/api/schedule/strategies")
def list_strategies() -> dict:
    return {"strategies": STRATEGIES}


@app.get("/api/schedule/latest")
def latest_schedule() -> ScheduleResult:
    if _state["result"] is None:
        raise HTTPException(404, "No schedule yet — POST /api/schedule/run first")
    return _state["result"]


@app.get("/api/schedule/insights")
def schedule_insights() -> dict:
    result = _require_result()
    if _state["problem"] is None:
        raise HTTPException(404, "No problem loaded")
    from ..analysis import compute_insights

    return compute_insights(_state["problem"], result)


@app.get("/api/schedule/modeling")
def modeling_suggestions() -> dict:
    """Data-quality and model-fidelity suggestions for better planning."""
    if _state["problem"] is None:
        raise HTTPException(404, "No schedule yet — POST /api/schedule/run first")
    from ..analysis import compute_modeling_suggestions

    return compute_modeling_suggestions(_state["problem"], _state["result"])


@app.get("/api/schedule/export/sales-dates")
def export_sales_date_changes(format: str = "json", buffer_days: int = 2):
    """Sales lines whose promised date the optimized plan cannot meet (CSV/JSON)."""
    result = _require_result()
    if _state["problem"] is None:
        raise HTTPException(404, "No problem loaded")
    from ..analysis.exports import sales_date_changes, to_csv

    rows = sales_date_changes(_state["problem"], result, buffer_days=buffer_days)
    if format == "csv":
        filename = f"takt-sales-date-changes-{date.today().isoformat()}.csv"
        return Response(
            to_csv(rows),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
    return {"count": len(rows), "buffer_days": buffer_days, "rows": rows}


@app.get("/api/schedule/accuracy")
def standards_accuracy_report() -> dict:
    """Configured lead times & routing standards vs actual history (from BC)."""
    from ..analysis.accuracy import standards_accuracy

    payload = standards_accuracy()
    try:
        from ..floor import service as floor_service

        payload["floor"] = floor_service.standards_feedback(_state["problem"], floor_api.get_store())
    except Exception:
        payload["floor"] = []
    return payload


@app.get("/api/schedule/flow")
def plant_flow() -> dict:
    """Plant flow: problem materials -> work centers -> customers, risks, flows between plants."""
    result = _require_result()
    if _state["problem"] is None:
        raise HTTPException(404, "No problem loaded")
    from ..analysis.plant_flow import build_plant_flow

    return build_plant_flow(_state["problem"], result)


class PlantLocation(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)


class PlantSettingsRequest(BaseModel):
    dimension: str = Field("", max_length=40)  # work-center dimension that names the plant
    locations: dict[str, PlantLocation] = Field(default_factory=dict)  # dimension value -> where it is


@app.get("/api/settings/plants")
def get_plant_settings() -> dict:
    cfg = _load_planner_settings().get("plants", {})
    return {"dimension": cfg.get("dimension", ""), "locations": cfg.get("locations", {})}


@app.put("/api/settings/plants")
def put_plant_settings(req: PlantSettingsRequest) -> dict:
    data = _load_planner_settings()
    data["plants"] = {
        "dimension": req.dimension.strip(),
        "locations": {k: v.model_dump() for k, v in req.locations.items() if k.strip()},
    }
    _save_planner_settings(data)
    return data["plants"]


@app.get("/api/settings/workcenters")
def get_workcenter_settings() -> dict:
    infinite = sorted(_infinite_wcs())
    problem: Optional[SchedulingProblem] = _state["problem"]
    known = (
        [{"id": wc.id, "name": wc.name or wc.id, "machines": wc.machines, "infinite": wc.infinite} for wc in problem.work_centers]
        if problem
        else []
    )
    return {"infinite": infinite, "work_centers": known}


@app.put("/api/settings/workcenters")
def set_workcenter_settings(req: InfiniteWcsRequest) -> dict:
    cleaned = sorted({w.strip().upper() for w in req.work_centers if w.strip()})
    data = _load_planner_settings()
    data["infinite_work_centers"] = cleaned
    _save_planner_settings(data)
    # flag the in-memory problem too so scenarios pick it up without a reload
    if _state["problem"] is not None:
        _apply_infinite_flags(_state["problem"])
    return {"infinite": cleaned, "note": "re-run the schedule to apply capacity changes"}


@app.get("/api/settings/changeovers")
def get_changeover_settings() -> dict:
    cfg = _load_planner_settings().get("changeover_work_centers", {})
    problem: Optional[SchedulingProblem] = _state["problem"]
    machines = {wc.id: wc.machine_ids for wc in problem.work_centers} if problem else {}
    # transparency: show the color each scheduled item resolved to, so a
    # client can audit the guesses and override via the shades map
    from ..engine.campaign import DEFAULT_SHADES, item_color

    color_preview: list[dict] = []
    if problem:
        rules = {str(k).upper(): v for k, v in cfg.items() if isinstance(v, dict)}
        seen: set[str] = set()
        for o in problem.orders:
            if o.item_no in seen or not o.item_no:
                continue
            seen.add(o.item_no)
            wc_ids = {op.work_center_id.upper() for op in o.operations}
            rule = next((rules[w] for w in wc_ids if w in rules), None)
            if rule is None:
                continue  # only items that touch a changeover-managed WC
            palette = {**DEFAULT_SHADES, **{k.upper(): int(v) for k, v in (rule.get("shades") or {}).items()}}
            color = item_color(o.item_no, palette)
            color_preview.append(
                {
                    "item_no": o.item_no,
                    "color": color or None,
                    "shade_rank": palette.get(color) if color else None,
                }
            )
        color_preview.sort(key=lambda r: (r["color"] is None, r["shade_rank"] or 0, r["item_no"]))
    return {
        "work_centers": cfg,
        "machine_ids": machines,
        "default_shades": DEFAULT_SHADES,
        "color_preview": color_preview,
    }


@app.put("/api/settings/changeovers")
def set_changeover_settings(req: ChangeoverSettingsRequest) -> dict:
    validated: dict[str, dict] = {}
    for wc_id, raw in (req.work_centers or {}).items():
        if raw is None:
            continue  # omitted/null removes the rule
        try:
            validated[wc_id.strip().upper()] = ChangeoverRule(**raw).model_dump()
        except Exception as exc:
            raise HTTPException(400, f"Invalid changeover rule for {wc_id}: {exc}")
    data = _load_planner_settings()
    data["changeover_work_centers"] = validated
    _save_planner_settings(data)
    if _state["problem"] is not None:
        _apply_changeover_rules(_state["problem"])
    return {"work_centers": validated, "note": "re-run the schedule to apply changeover rules"}


def _add_change(
    source: str,
    kind: str,
    description: str,
    order_id: str = "",
    old: str = "",
    new: str = "",
    writable: bool = True,
) -> dict:
    changes: list[dict] = _state["pending_changes"]
    if order_id:  # latest edit per (kind, order) wins
        changes[:] = [c for c in changes if not (c["kind"] == kind and c["order_id"] == order_id)]
    change = {
        "id": uuid.uuid4().hex[:8],
        "ts": datetime.now().isoformat(timespec="seconds"),
        "source": source,
        "kind": kind,
        "order_id": order_id,
        "description": description,
        "old": old,
        "new": new,
        "writable": writable,
    }
    changes.append(change)
    return change


def _stage_scenario_changes(req: ScenarioRequest, payload: dict, baseline: SchedulingProblem) -> None:
    """Record what an applied scenario changes so the planner can review before saving."""
    label = req.name
    applied = payload.get("applied", {})
    old_due = {o.id: o.due_date.date().isoformat() for o in baseline.orders}
    for wc, extra in applied.get("add_machines", {}).items():
        _add_change("ai", "assumption", f"{label}: +{extra} machine(s) at {wc}", writable=False)
    if applied.get("add_saturday"):
        _add_change("ai", "assumption", f"{label}: plant runs Saturdays", writable=False)
    if applied.get("add_sunday"):
        _add_change("ai", "assumption", f"{label}: plant runs Sundays", writable=False)
    if applied.get("shift_hours"):
        _add_change("ai", "assumption", f"{label}: shift length {applied['shift_hours']}h/day", writable=False)
    if applied.get("strategy"):
        _add_change("ai", "assumption", f"{label}: strategy '{applied['strategy']}'", writable=False)
    for oid in applied.get("priority_orders", []):
        _add_change("ai", "assumption", f"{label}: prioritized {oid}", order_id=oid, writable=False)
    for oid, new in applied.get("due_date_changes", {}).items():
        _add_change(
            "ai", "due_date", f"{label}: move due date of {oid}",
            order_id=oid, old=old_due.get(oid, ""), new=new,
        )
    for p in payload.get("date_proposals", []):
        so = f" (SO {p['sales_order']} \u00b7 {p['customer']})" if p["sales_order"] else ""
        _add_change(
            "ai", "promise_date", f"{label}: new promise date for {p['order_id']}{so}",
            order_id=p["order_id"], old=p["current_due"], new=p["proposed_due"],
        )


def _locked_lineup() -> dict[str, dict]:
    """Planner-locked work-center pins the solver must keep."""
    return {oid: p for oid, p in _state.setdefault("pins", {}).items() if p.get("locked")}


def _scenario(req: ScenarioRequest) -> dict:
    if _state["problem"] is None or _state["result"] is None:
        raise HTTPException(404, "No schedule yet — POST /api/schedule/run first")
    baseline_problem: SchedulingProblem = _state["problem"]
    problem, result, payload = run_scenario(
        baseline_problem, _state["result"], req,
        default_time_limit=settings.solver_time_limit,
        pins=_locked_lineup(),
    )
    if req.apply:
        _stage_scenario_changes(req, payload, baseline_problem)
        _state["problem"] = problem
        _state["result"] = result
        payload["applied_to_board"] = True
    return payload


@app.post("/api/schedule/scenario")
def schedule_scenario(req: ScenarioRequest) -> dict:
    """What-if solve with overrides; apply=true promotes it to the live board."""
    return _scenario(req)


_NAV_STATUS = {1: "Planned", 2: "Firm Planned", 3: "Released"}
_TIER_RANK = {"X": 0, "A": 1, "B": 2, "C": 3, "D": 4, "0": 0, "1": 1, "2": 2, "3": 3, "4": 4}
_TIER_LETTER = "XABCD"  # a tier stored as an option index maps back to its letter


def _board_events(result, problem: Optional[SchedulingProblem], op_ids: Optional[set[str]] = None) -> list[dict]:
    """Per-operation board/brick payload (tooltip + focus-card fields)."""
    order_meta = {o.order_id: o for o in result.orders}
    orders = {o.id: o for o in problem.orders} if problem is not None else {}
    cache: dict[str, dict] = {}

    def order_info(order_id: str) -> dict:
        if order_id in cache:
            return cache[order_id]
        order = orders.get(order_id)
        info: dict = {"feeds": [], "consumes": [], "gatedBy": [], "components": [], "orderProgress": 0,
                      "customer": "", "tier": "", "quantity": 0.0, "navStatus": "", "material": "none"}
        if order is not None:
            if order.quantity_total > 0:
                info["orderProgress"] = round(100 * min(order.finished_qty / order.quantity_total, 1.0))
            labels = []
            for d in order.demand_links:
                if d.kind == "sales":
                    qty = f" ({d.quantity:,.0f})" if d.quantity else ""
                    ship = f" ship {d.ship_date.date().isoformat()}" if d.ship_date else ""
                    labels.append(f"SO {d.document_no} \u00b7 {d.customer or 'unknown'}{qty}{ship}")
                elif d.kind == "transfer":
                    labels.append(f"Transfer {d.document_no}")
                else:
                    labels.append(f"Prod. order {d.document_no}")
            info["feeds"] = labels[:6]
            info["consumes"] = order.predecessor_order_ids[:6]
            info["gatedBy"] = [f"{g.item_no} ({g.ready.date().isoformat()})" for g in order.material_gates[:4]]
            info["components"] = [
                {
                    "item": c.item_no,
                    "desc": c.description[:40],
                    "need": round(c.required_qty, 1),
                    "onHand": round(c.on_hand, 1),
                    "onPo": round(c.on_po, 1),
                    "consumed": round(c.consumed_qty, 1),
                    "nextDate": c.next_receipt_date.date().isoformat() if c.next_receipt_date else None,
                    "nextQty": round(c.next_receipt_qty, 1),
                    "nextPo": c.next_receipt_po,
                    "made": c.supplied_by_prod_order,
                    "leadDays": c.lead_days,
                }
                for c in order.components[:10]
            ]
            sales = [d for d in order.demand_links if d.kind == "sales"]
            if sales:
                top = min(sales, key=lambda d: _TIER_RANK.get(d.tier.upper(), 9))
                info["customer"] = top.customer
                rank = _TIER_RANK.get(top.tier.upper())
                info["tier"] = _TIER_LETTER[rank] if rank is not None else top.tier
            info["quantity"] = order.quantity
            info["navStatus"] = _NAV_STATUS.get(order.nav_status, "")
            buy = [c for c in order.components if not c.supplied_by_prod_order]
            if any(g.reason == "po_receipt" for g in order.material_gates):
                info["material"] = "waiting"
            elif order.material_gates:
                info["material"] = "short"  # held up, and nothing is on order
            elif any(c.on_hand < c.required_qty and c.on_po <= 0 for c in buy):
                info["material"] = "short"
            elif buy:
                info["material"] = "covered"
        cache[order_id] = info
        return info

    op_progress: dict[str, int] = {}
    for order in orders.values():
        if order.quantity_total > 0:
            for op in order.operations:
                if op.posted_output_qty > 0:
                    op_progress[op.id] = round(100 * min(op.posted_output_qty / order.quantity_total, 1.0))

    # machine-by-machine work centers: which machine runs it and the resin color
    rules_by_wc = {wc.id: lane_rules(wc) for wc in (problem.work_centers if problem is not None else [])}

    events = []
    for op in result.operations:
        if op_ids is not None and op.operation_id not in op_ids:
            continue
        meta = order_meta.get(op.order_id)
        info = order_info(op.order_id)
        rules = rules_by_wc.get(op.work_center_id)
        color = rules.color(meta.item_no) if rules and meta else ""
        events.append(
            {
                "id": op.operation_id,
                "name": op.order_id,
                "startDate": op.start.isoformat(),
                "endDate": op.end.isoformat(),
                "manuallyScheduled": True,
                "eventColor": "red" if (meta and meta.late) else "green",
                "orderId": op.order_id,
                "operation": op.description,
                "workCenter": op.work_center_id,
                "machineId": op.machine_id,
                "color": color,
                "colorHex": SHADE_HEX.get(color, ""),
                "itemNo": meta.item_no if meta else "",
                "itemDesc": meta.description if meta else "",
                "dueDate": meta.due_date.isoformat() if meta else None,
                "late": bool(meta and meta.late),
                "setupMinutes": op.setup_minutes,
                "runMinutes": op.run_minutes,
                "progress": op_progress.get(op.operation_id, 0),
                **info,
            }
        )
    return events


def _board_links(result, problem: Optional[SchedulingProblem]) -> list[dict]:
    """Operation links: routing steps within an order, then feeder order -> consumer."""
    if problem is None:
        return []
    scheduled_ids = {op.operation_id for op in result.operations}
    links: list[dict] = []
    first_op: dict[str, str] = {}
    last_op: dict[str, str] = {}
    for order in problem.orders:
        ops = sorted((o for o in order.operations if o.id in scheduled_ids), key=lambda o: o.sequence)
        if not ops:
            continue
        first_op[order.id] = ops[0].id
        last_op[order.id] = ops[-1].id
        links += [{"from": a.id, "to": b.id, "cross": False} for a, b in zip(ops, ops[1:])]
    for order in problem.orders:
        for pred in order.predecessor_order_ids:
            if pred in last_op and order.id in first_op:
                links.append({"from": last_op[pred], "to": first_op[order.id], "cross": True})
    return links


@app.get("/api/schedule/board")
def board_data() -> dict:
    """Latest schedule for the board: rows with capacity, operations, links, calendar."""
    result = _require_result()
    problem: Optional[SchedulingProblem] = _state["problem"]
    cal = problem.calendar if problem else PlantCalendar()
    used_wcs = {op.work_center_id for op in result.operations}
    rows = [
        {
            "id": wc.id,
            "name": wc.name or wc.id,
            "machines": wc.machines,
            "infinite": wc.infinite,
            "capacity": capacity_slots(wc, cal),  # parallel slots the solver gives this center
            "dimensions": wc.dimensions,
        }
        for wc in (problem.work_centers if problem else [])
        if wc.id in used_wcs
    ]
    nav_dates = {
        op.id: (op.nav_start, op.nav_end) for o in (problem.orders if problem else []) for op in o.operations
    }
    lineup = _state.get("pins") or {}
    conflicts = {c["op_id"]: c["reason"] for c in (result.kpis.get("pins") or {}).get("conflicts", [])}
    events = _board_events(result, problem)
    for e in events:
        pin = lineup.get(e["id"])
        if pin and pin.get("locked") and pin.get("planned"):
            e["pinned"] = True
            e["pinMode"] = pin["mode"]
        if e["id"] in conflicts:
            e["pinConflict"] = conflicts[e["id"]]
        nav_start, nav_end = nav_dates.get(e["id"], (None, None))
        e["navStart"] = nav_start.isoformat() if nav_start else None
        e["navEnd"] = nav_end.isoformat() if nav_end else None
    return {
        "horizonStart": result.horizon_start.isoformat(),
        "mode": result.kpis.get("mode") or "solved",
        "calendar": {
            "shiftStartHour": cal.shift_start_hour,
            "shiftHours": cal.shift_hours,
            "workDays": cal.work_days,  # Monday = 0
        },
        "rows": rows,
        "events": events,
        "links": _board_links(result, problem),
    }


@app.get("/api/order/{order_id}/graph")
def order_graph(order_id: str) -> dict:
    """Full supply chain around one order: materials/POs -> orders -> demand."""
    problem: Optional[SchedulingProblem] = _state["problem"]
    result: Optional[ScheduleResult] = _state["result"]
    if problem is None or result is None:
        raise HTTPException(404, "No schedule yet — POST /api/schedule/run first")

    by_id = {o.id: o for o in problem.orders}
    if order_id not in by_id:
        raise HTTPException(404, f"Order {order_id} not in current schedule")
    consumers: dict[str, list[str]] = {}
    for o in problem.orders:
        for p in o.predecessor_order_ids:
            consumers.setdefault(p, []).append(o.id)
    res_by_id = {r.order_id: r for r in result.orders}

    # BFS both directions to collect the connected order chain
    chain: set[str] = set()
    frontier = [order_id]
    while frontier:
        oid = frontier.pop()
        if oid in chain or oid not in by_id:
            continue
        chain.add(oid)
        frontier.extend(by_id[oid].predecessor_order_ids)
        frontier.extend(consumers.get(oid, []))

    nodes: list[dict] = []
    links: list[dict] = []
    seen: set[str] = set()

    def add_node(node: dict) -> None:
        if node["id"] not in seen:
            seen.add(node["id"])
            nodes.append(node)

    for oid in chain:
        o = by_id[oid]
        r = res_by_id.get(oid)
        add_node(
            {
                "id": oid,
                "type": "order",
                "label": oid,
                "item": o.item_no,
                "desc": o.description[:60],
                "qty": round(o.quantity, 1),
                "due": o.due_date.date().isoformat(),
                "completes": r.completion.date().isoformat() if r else None,
                "late": bool(r.late) if r else False,
                "focus": oid == order_id,
                "ops": len(o.operations),
                "progress": round(100 * o.finished_qty / o.quantity_total)
                if o.quantity_total > 0
                else 0,
                "workCenters": list(dict.fromkeys(op.work_center_id for op in o.operations)),
            }
        )
        for p in o.predecessor_order_ids:
            if p in chain:
                links.append({"source": p, "target": oid, "type": "flow"})
        # Purchased materials (skip in-house supplied; those appear as order links)
        for comp in o.components:
            if comp.supplied_by_prod_order:
                continue
            mat_id = f"mat:{comp.item_no}"
            covered = comp.on_hand >= comp.required_qty
            add_node(
                {
                    "id": mat_id,
                    "type": "material",
                    "label": comp.item_no,
                    "desc": comp.description[:60],
                    "onHand": round(comp.on_hand, 1),
                    "onPo": round(comp.on_po, 1),
                    "nextDate": comp.next_receipt_date.date().isoformat()
                    if comp.next_receipt_date
                    else None,
                    "nextPo": comp.next_receipt_po,
                    "leadDays": comp.lead_days,
                    "state": "ok" if covered else ("po" if comp.on_po > 0 else "short"),
                }
            )
            links.append(
                {"source": mat_id, "target": oid, "type": "supply", "qty": round(comp.required_qty, 1)}
            )
            if comp.next_receipt_po:
                po_id = f"po:{comp.next_receipt_po}"
                add_node(
                    {
                        "id": po_id,
                        "type": "po",
                        "label": comp.next_receipt_po,
                        "desc": f"Receipt {comp.next_receipt_date.date().isoformat()}"
                        if comp.next_receipt_date
                        else "",
                        "qty": round(comp.next_receipt_qty, 1),
                    }
                )
                links.append({"source": po_id, "target": mat_id, "type": "po"})
        # Downstream demand (sales/transfers)
        for d in o.demand_links:
            if d.kind == "prod_order":
                continue  # already represented by order->order flow
            dem_id = f"{d.kind}:{d.document_no}"
            add_node(
                {
                    "id": dem_id,
                    "type": "demand",
                    "label": d.document_no,
                    "desc": d.customer[:60],
                    "qty": round(d.quantity, 1),
                    "ship": d.ship_date.date().isoformat() if d.ship_date else None,
                    "kind": d.kind,
                }
            )
            links.append({"source": oid, "target": dem_id, "type": "demand"})

    return {"focus": order_id, "nodes": nodes, "links": links}


@app.get("/api/ai/status")
def ai_status() -> dict:
    return {"available": foundry.ai_available()}


def _ai_customer_context() -> Optional[dict]:
    """Compact customer/SO digest for AI grounding (None when no pegging data)."""
    if _state["problem"] is None or _state["result"] is None:
        return None
    ci = customer_impact(_state["problem"], _state["result"])
    if ci["summary"]["sales_orders_total"] == 0:
        return None
    return {
        "customer_impact": {
            "summary": ci["summary"],
            "top_customers_at_risk": [
                {
                    "customer": c["customer"],
                    "tier": c["tier"],
                    "late_sales_orders": c["late_sales_orders"],
                    "revenue_at_risk": c["revenue_at_risk"],
                    "worst_slip_days": c["worst_slip_days"],
                }
                for c in ci["customers"][:10]
                if c["revenue_at_risk"] > 0 or c["late_sales_orders"] > 0
            ],
        }
    }


def _ai_po_context() -> Optional[dict]:
    """Problem purchase orders for AI grounding: receipts overdue or gating late work."""
    problem: Optional[SchedulingProblem] = _state["problem"]
    result: Optional[ScheduleResult] = _state["result"]
    if problem is None or result is None:
        return None
    res_by_id = {r.order_id: r for r in result.orders}
    today = datetime.now().date()
    pos: dict[str, dict] = {}
    for o in problem.orders:
        for c in o.components:
            if not c.next_receipt_po or c.on_hand >= c.required_qty:
                continue  # no open PO, or stock already covers this order
            e = pos.setdefault(
                c.next_receipt_po,
                {"items": set(), "receipt": None, "gated": set(), "late": set(), "customers": set()},
            )
            e["items"].add(c.item_no)
            rec = c.next_receipt_date.date() if c.next_receipt_date else None
            if rec and (e["receipt"] is None or rec < e["receipt"]):
                e["receipt"] = rec
            e["gated"].add(o.id)
            r = res_by_id.get(o.id)
            if r and r.late:
                e["late"].add(o.id)
            for d in o.demand_links:
                if d.customer:
                    e["customers"].add(d.customer)
    rows = []
    for po_no, e in pos.items():
        overdue = (today - e["receipt"]).days if e["receipt"] and e["receipt"] < today else 0
        if overdue <= 0 and not e["late"]:
            continue  # receipt on time and nothing late waits on it
        rows.append(
            {
                "po": po_no,
                "items": sorted(e["items"])[:4],
                "expected_receipt": e["receipt"].isoformat() if e["receipt"] else None,
                "days_overdue": overdue,
                "gates_prod_orders": sorted(e["gated"])[:6],
                "late_prod_orders_gated": sorted(e["late"])[:6],
                "customers_downstream": sorted(e["customers"])[:4],
            }
        )
    if not rows:
        return None
    rows.sort(key=lambda x: (-x["days_overdue"], -len(x["late_prod_orders_gated"])))
    return {
        "problem_purchase_orders": {
            "note": (
                "POs with days_overdue > 0 have an expected receipt date in the past and the "
                "material is still short — chase the vendor. POs with days_overdue = 0 are on "
                "schedule but gate production orders that are late anyway."
            ),
            "pos": rows[:15],
        }
    }


def _ai_wc_dimension_context() -> Optional[dict]:
    """Load and lateness rolled up per work-center dimension value (facility etc.)."""
    if _state["problem"] is None or _state["result"] is None:
        return None
    rollup = dimension_rollup(_state["problem"], _state["result"])
    if not rollup:
        return None
    return {
        "work_center_dimensions": {
            code: {value: {**s, "work_centers": len(s["work_centers"])} for value, s in values.items()}
            for code, values in rollup.items()
        }
    }


def _ai_lateness_context() -> Optional[dict]:
    """Why orders are late, as the Insights panel shows it, so the AI repeats it and does not guess."""
    if _state["problem"] is None or _state["result"] is None:
        return None
    from ..analysis import compute_insights

    ins = compute_insights(_state["problem"], _state["result"])
    return {
        "lateness_causes": {
            "note": (
                "cause is one of: material (waiting on a component), capacity (queued behind other "
                "work), past_due_backlog (the due date had already passed before planning started)"
            ),
            "counts": {k: {"orders": v["orders"], "tardiness_hours": v["tardiness_hours"]} for k, v in ins["lateness_causes"].items()},
            "worst_orders": [
                {"order": o["order_id"], "cause": o["cause"], "gating_items": o["gating_items"][:3]}
                for o in ins["worst_orders"]
            ],
        }
    }


def _ai_extra_context() -> Optional[dict]:
    extra: dict = {}
    for part in (_ai_customer_context(), _ai_po_context(), _ai_wc_dimension_context(), _ai_lateness_context()):
        if part:
            extra.update(part)
    return extra or None


def _order_digest(o, res_by_id: dict, consumers: dict[str, list[str]]) -> dict:
    """Compact grounded facts about one production order for the AI."""
    r = res_by_id.get(o.id)
    info: dict = {
        "type": "production_order",
        "order": o.id,
        "item": o.item_no,
        "description": o.description[:60],
        "qty_remaining": round(o.quantity, 1),
        "due": o.due_date.date().isoformat(),
        "completes": r.completion.date().isoformat() if r else None,
        "late": bool(r.late) if r else None,
        "tardiness_hours": round(r.tardiness_minutes / 60, 1) if r else None,
        "release_date": o.release_date.date().isoformat() if o.release_date else None,
        "work_centers": list(dict.fromkeys(op.work_center_id for op in o.operations)),
    }
    if o.quantity_total > 0:
        info["qty_total"] = round(o.quantity_total, 1)
        info["qty_finished"] = round(o.finished_qty, 1)
        info["percent_complete"] = round(100 * min(o.finished_qty / o.quantity_total, 1.0))
        ops_started = {
            op.id.split(":")[-1]: round(100 * min(op.posted_output_qty / o.quantity_total, 1.0))
            for op in o.operations if op.posted_output_qty > 0
        }
        if ops_started:
            info["open_ops_progress_pct"] = ops_started
    if o.material_gates:
        info["material_gates"] = [
            {"item": g.item_no, "reason": g.reason, "ready": g.ready.date().isoformat(),
             "qty_short": round(g.qty_short, 1)}
            for g in o.material_gates[:5]
        ]
    comps = [
        {"item": c.item_no, "need": round(c.required_qty, 1), "on_hand": round(c.on_hand, 1),
         "on_po": round(c.on_po, 1), "next_po": c.next_receipt_po or None,
         "next_receipt": c.next_receipt_date.date().isoformat() if c.next_receipt_date else None,
         "made_in_house": c.supplied_by_prod_order}
        for c in o.components if c.required_qty > c.on_hand or c.next_receipt_po
    ]
    if comps:
        info["components_at_risk_or_on_po"] = comps[:8]
    if o.demand_links:
        info["feeds_demand"] = [
            {"kind": d.kind, "document": d.document_no, "customer": d.customer or None,
             "qty": round(d.quantity, 1),
             "ship": d.ship_date.date().isoformat() if d.ship_date else None,
             "revenue": round(d.amount, 0)}
            for d in o.demand_links[:6]
        ]
    if o.predecessor_order_ids:
        info["waits_on_prod_orders"] = o.predecessor_order_ids[:6]
    if consumers.get(o.id):
        info["output_consumed_by"] = consumers[o.id][:6]
    return info


def _ai_lookup(query: str) -> dict:
    """Live entity lookup for the AI: production/purchase/sales orders, items,
    customers, work centers. Grounds answers about documents not in the digest."""
    problem: Optional[SchedulingProblem] = _state["problem"]
    result: Optional[ScheduleResult] = _state["result"]
    if problem is None or result is None:
        return {"error": "No schedule loaded yet"}
    q = (query or "").strip()
    ql = q.lower()
    if not ql:
        return {"error": "Empty lookup query"}
    res_by_id = {r.order_id: r for r in result.orders}
    consumers: dict[str, list[str]] = {}
    for o in problem.orders:
        for p in o.predecessor_order_ids:
            consumers.setdefault(p, []).append(o.id)

    out: dict = {"query": q}

    # Production orders (exact id first, then substring)
    po_hits = [o for o in problem.orders if o.id.lower() == ql] or [
        o for o in problem.orders if ql in o.id.lower()
    ]
    if po_hits:
        out["production_orders"] = [_order_digest(o, res_by_id, consumers) for o in po_hits[:5]]

    # Purchase orders: components expecting this PO
    po_orders = []
    for o in problem.orders:
        for c in o.components:
            if c.next_receipt_po and ql in c.next_receipt_po.lower():
                r = res_by_id.get(o.id)
                po_orders.append(
                    {"po": c.next_receipt_po, "brings_item": c.item_no,
                     "receipt_date": c.next_receipt_date.date().isoformat() if c.next_receipt_date else None,
                     "receipt_qty": round(c.next_receipt_qty, 1),
                     "gates_order": o.id,
                     "order_covered_by_stock": c.on_hand >= c.required_qty,
                     "order_due": o.due_date.date().isoformat(),
                     "order_completes": r.completion.date().isoformat() if r else None,
                     "order_late": bool(r.late) if r else None,
                     "order_customers": list(dict.fromkeys(
                         d.customer for d in o.demand_links if d.customer))[:3]}
                )
                break
    if po_orders:
        out["purchase_order_links"] = po_orders[:10]
        out["purchase_order_note"] = (
            "Orders with order_covered_by_stock=true are not gated by this PO. "
            "To simulate a slip, run_scenario with delay_po."
        )

    # Sales orders / customers via demand links
    so_hits, cust_hits = [], []
    for o in problem.orders:
        for d in o.demand_links:
            if ql in d.document_no.lower():
                so_hits.append((o, d))
            elif d.customer and ql in d.customer.lower():
                cust_hits.append((o, d))
    for key, hits in (("sales_demand", so_hits), ("customer_demand", cust_hits)):
        if hits:
            out[key] = [
                {"document": d.document_no, "kind": d.kind, "customer": d.customer or None,
                 "qty": round(d.quantity, 1),
                 "ship": d.ship_date.date().isoformat() if d.ship_date else None,
                 "revenue": round(d.amount, 0), "filled_by_order": o.id,
                 "order_completes": res_by_id[o.id].completion.date().isoformat() if o.id in res_by_id else None,
                 "order_late": bool(res_by_id[o.id].late) if o.id in res_by_id else None}
                for o, d in hits[:10]
            ]

    # Open sales order lines (all of them — including ship-from-stock lines that
    # are NOT reserved against any production order)
    linked_docs = {d.document_no.lower() for o in problem.orders for d in o.demand_links}
    makers_by_item: dict[str, list[str]] = {}
    for o in problem.orders:
        makers_by_item.setdefault(o.item_no.lower(), []).append(o.id)
    sales_line_hits = [
        s for s in problem.open_sales
        if ql in s.document_no.lower() or ql in s.customer.lower() or ql in s.item_no.lower()
    ]
    if sales_line_hits:
        out["open_sales_lines"] = [
            {"document": s.document_no, "line": s.line_no, "customer": s.customer or None,
             "item": s.item_no, "description": s.description[:60],
             "qty_outstanding": round(s.outstanding_qty, 1),
             "ship": s.ship_date.date().isoformat() if s.ship_date else None,
             "revenue": round(s.amount, 0),
             "linked_to_production": s.document_no.lower() in linked_docs,
             "open_prod_orders_for_item": makers_by_item.get(s.item_no.lower(), [])[:5]}
            for s in sales_line_hits[:15]
        ]
        if not any(s.document_no.lower() in linked_docs for s in sales_line_hits):
            out["open_sales_note"] = (
                "These sales lines are not reserved against any open production order — "
                "they ship from stock or are simply not reservation-linked in BC, so "
                "they do not appear on the production schedule."
            )

    # Items: orders producing it or consuming it
    makers = [o for o in problem.orders if ql in o.item_no.lower()]
    users = [o for o in problem.orders if any(ql in c.item_no.lower() for c in o.components)]
    if makers:
        out["orders_producing_item"] = [_order_digest(o, res_by_id, consumers) for o in makers[:5]]
    if users and not makers:
        out["orders_consuming_item"] = [o.id for o in users[:10]]

    # Work centers
    wc_hits = [w for w in problem.work_centers if ql in w.id.lower() or ql in (w.name or "").lower()]
    if wc_hits:
        busy: dict[str, float] = {}
        for op in result.operations:
            busy[op.work_center_id] = busy.get(op.work_center_id, 0) + (op.end - op.start).total_seconds() / 3600
        out["work_centers"] = [
            {"id": w.id, "name": w.name, "machines": "infinite" if w.infinite else w.machines,
             "dimensions": w.dimensions, "scheduled_hours": round(busy.get(w.id, 0), 1)}
            for w in wc_hits[:5]
        ]

    # Work-center dimension code or value (e.g. a facility): the work centers carrying it
    dim_hits = [
        {"dimension": code, "value": value, **s,
         "work_centers": s["work_centers"][:25], "work_center_count": len(s["work_centers"])}
        for code, values in dimension_rollup(problem, result).items()
        for value, s in values.items()
        if ql in (code.lower(), value.lower())
    ]
    if dim_hits:
        out["work_center_dimensions"] = dim_hits[:20]

    if len(out) == 1:
        out["found"] = False
        out["hint"] = (
            "No production order, purchase order, sales order (open or linked), item, "
            "customer, or work center in the current data matches this. If it is a "
            "sales order it has likely been fully shipped/invoiced (closed in BC), "
            "or the number is misspelled — Takt only sees open documents."
        )
    return out


@app.post("/api/ai/explain")
def ai_explain() -> dict:
    result = _require_result()
    return {"answer": foundry.explain_schedule(result, extra_context=_ai_extra_context())}


@app.post("/api/ai/chat")
def ai_chat(req: ChatRequest) -> dict:
    result = _require_result()
    answer, scenario = foundry.chat_with_scenarios(
        req.question,
        result,
        scenario_runner=lambda args: _scenario(ScenarioRequest(**args)),
        extra_context=_ai_extra_context(),
        lookup_runner=_ai_lookup,
    )
    return {"answer": answer, "scenario": scenario}


def _planned_order_ids() -> set[str]:
    problem: Optional[SchedulingProblem] = _state["problem"]
    return {o.id for o in problem.orders if o.nav_status == 1} if problem else set()


@app.post("/api/writeback")
def writeback(req: WritebackRequest) -> dict:
    result = _require_result()
    planned = _planned_order_ids()
    order_dates: dict[str, date] = {
        r.order_id: r.completion.date()
        for r in result.orders
        if r.order_id in req.order_ids and r.order_id not in planned
    }
    if not order_dates:
        raise HTTPException(400, "No matching orders in the current schedule")
    proposal = bc_writeback.propose_writeback(order_dates)
    if req.execute:
        proposal = bc_writeback.execute_writeback(proposal)
    return {
        "dry_run": proposal.dry_run,
        "actions": [
            {
                "kind": a.kind,
                "document_no": a.document_no,
                "new_date": a.new_date.isoformat(),
                "detail": a.detail,
                "sent": a.sent,
            }
            for a in proposal.actions
        ],
    }


@app.get("/api/standards/proposals")
def standards_proposals() -> dict:
    """Routing-time update proposals from completed floor captures.

    Proposes per-unit run minutes measured on the floor for flagged ops
    (actual vs standard outside ±25%). Setup is left unchanged.
    """
    problem: Optional[SchedulingProblem] = _state["problem"]
    if problem is None:
        raise HTTPException(404, "No schedule yet — POST /api/schedule/run first")
    from ..floor import service as floor_service

    rows = floor_service.standards_feedback(problem, floor_api.get_store())
    ops = {op.id: (op, o) for o in problem.orders for op in o.operations}
    proposals = []
    for r in rows:
        if not r["flagged"] or r["operation_id"] not in ops:
            continue
        op, order = ops[r["operation_id"]]
        qty = order.quantity or 0.0
        if qty <= 0:
            continue
        measured_run = max(r["actual_minutes"] - op.setup_minutes, 1.0)
        proposals.append(
            {
                **r,
                "operation_no": r["operation_id"].rsplit(":", 1)[-1],
                "quantity": qty,
                "current_run_minutes_per_unit": round(op.run_minutes / qty, 3),
                "proposed_run_minutes_per_unit": round(measured_run / qty, 3),
            }
        )
    return {"proposals": proposals}


@app.post("/api/standards/apply")
def standards_apply(req: StandardsApplyRequest) -> dict:
    """Write accepted routing-time proposals to BC master routings."""
    if not req.items:
        raise HTTPException(400, "No proposals to apply")
    try:
        results = bc_writeback.apply_routing_times(
            [
                {
                    "item_no": it.item_no,
                    "operation_no": it.operation_no,
                    "new_setup_minutes": it.new_setup_minutes,
                    "new_run_minutes": it.new_run_minutes,
                }
                for it in req.items
            ]
        )
    except RuntimeError as exc:  # BC_* settings missing
        raise HTTPException(503, str(exc))
    return {"results": results, "applied": sum(1 for r in results if r.get("sent"))}


# ---------------------------------------------------------------------------
# Takt Planner — parameter-driven, AI-assisted supply proposals
# ---------------------------------------------------------------------------
def _planner_state() -> dict:
    st = _state.get("planner")
    if not st:
        raise HTTPException(404, "No plan yet — POST /api/planner/run first")
    return st


def _planner_payload() -> dict:
    from ..planner import service as planner_service

    st = _planner_state()
    result = st["result"]
    problem = _state["problem"]
    summary = planner_service.summary(result)
    summary["generated_at"] = st["generated_at"]
    summary["approved"] = st.get("approved", 0)
    whatif = st.get("whatif")
    return {
        "summary": summary,
        "capacity": st.get("capacity"),
        "settings": st.get("settings", {}),
        "by_location": bool(result.stats.get("by_location")),
        "notes": result.stats.get("notes", []),
        "stats": {k: v for k, v in result.stats.items() if k != "notes"},
        "proposals": [p.model_dump(mode="json") for p in result.proposals],
        "actions": [a.model_dump(mode="json") for a in result.actions],
        "exceptions": [x.model_dump(mode="json") for x in result.exceptions],
        "work_centers": [{"id": wc.id, "name": wc.name or wc.id, "machines": wc.machines}
                         for wc in (problem.work_centers if problem is not None else [])],
        "whatif": ({"scenario": whatif["describe"], "name": whatif["name"],
                    "comparison": whatif["comparison"]} if whatif else None),
    }


def _planner_run(inputs, problem, capacity: bool, cache: dict):
    from ..planner import service as planner_service

    live = _state["result"]
    on_board = problem is not None and problem is _state["problem"]
    if problem is not None and not on_board and live is not None:
        # a what-if that changes the plant: the orders on the floor finish at other times too
        from ..engine.scheduler import solve

        live = solve(problem, time_limit_seconds=max(5, min(settings.solver_time_limit, 15)),
                     pins=_locked_lineup())
        on_board = True
    return planner_service.run(
        inputs, problem, capacity=capacity,
        baseline_late={r.order_id for r in (live.orders if live else []) if r.late},
        pins=_locked_lineup(),
        time_limit_seconds=max(5, min(settings.solver_time_limit, 12)),
        order_completion=({r.order_id: r.completion.date() for r in live.orders}
                          if live and on_board else None),
        routing_cache=cache,
    )


@app.post("/api/planner/run")
def planner_run(req: Optional[PlannerRunRequest] = None) -> dict:
    """Net demand against stock and open orders, balance the orders that exist, propose
    what is missing, date it against the schedule and rank what needs a person."""
    req = req or PlannerRunRequest()
    if not bc_client.configured():
        raise HTTPException(503, "Takt Planner needs a Business Central connection (BC_* settings)")
    from ..planner.bc_source import load_planning_inputs

    inputs = load_planning_inputs(
        horizon_days=req.horizon_days,
        bucket_days=req.bucket_days,
        forecast_name=req.forecast_name,
        by_location=req.by_location,
        reschedule_days=req.reschedule_days,
        dampener_days=req.dampener_days,
        lead_time_basis=req.lead_time_basis,
    )
    cache: dict = {}
    result, capacity = _planner_run(inputs, _state["problem"], req.capacity_check, cache)
    _state["planner"] = {
        "result": result,
        "inputs": inputs,
        "capacity": capacity,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "approved": 0,
        "settings": req.model_dump(),
        "routing_cache": cache,
        "whatif": None,
    }
    return _planner_payload()


@app.get("/api/planner/proposals")
def planner_proposals() -> dict:
    return _planner_payload()


def _proposal_row(p) -> dict:
    what = {
        "prod": f"Create a Firm Planned production order: {p.quantity:g} × {p.item_no} due {p.due_date.isoformat()}",
        "purchase": f"Create a purchase order line: {p.quantity:g} × {p.item_no} from vendor "
                    f"{p.vendor_no or '(none)'}, expected {p.due_date.isoformat()}",
        "transfer": f"Create a transfer order: {p.quantity:g} × {p.item_no} from {p.from_location} "
                    f"to {p.location}, shipping {p.order_date.isoformat()}",
    }[p.type] + (f" at {p.location}" if p.location and p.type != "transfer" else "")
    return {
        "id": p.id, "ref": "proposal", "type": p.type, "item_no": p.item_no,
        "description": p.description, "quantity": p.quantity,
        "due_date": p.due_date.isoformat(), "order_date": p.order_date.isoformat(),
        "vendor_no": p.vendor_no, "location": p.location, "from_location": p.from_location,
        "what": what,
    }


def _action_row(a) -> dict:
    word = {"purchase": "purchase order", "prod_order": "production order",
            "transfer": "transfer order"}.get(a.kind, a.kind)
    name = f"{word} {a.document_no}" + (f" line {a.line_no}" if a.line_no else "")
    bits = []
    if a.action == "cancel":
        bits.append(f"Call off {name}: {a.quantity:g} × {a.item_no}")
    if a.new_due_date and a.action != "cancel":
        bits.append(f"Move {name} from {a.due_date.isoformat() if a.due_date else '?'} "
                    f"to {a.new_due_date.isoformat()}")
    if a.new_quantity and a.action != "cancel":
        bits.append(f"Change {name} from {a.quantity:g} to {a.new_quantity:g} × {a.item_no}")
    return {
        "id": a.id, "ref": "action", "action": a.action, "kind": a.kind,
        "document_no": a.document_no, "line_no": a.line_no, "system_id": a.system_id,
        "item_no": a.item_no, "description": a.description, "quantity": a.quantity,
        "new_quantity": a.new_quantity,
        "due_date": a.due_date.isoformat() if a.due_date else None,
        "new_due_date": a.new_due_date.isoformat() if a.new_due_date else None,
        "what": "; ".join(bits),
    }


@app.post("/api/planner/approve")
def planner_approve(req: PlannerApproveRequest) -> dict:
    """Preview (execute=false) or apply (execute=true) proposals and changes to orders."""
    from ..planner.engine import rank_exceptions

    st = _planner_state()
    result = st["result"]
    wanted = set(req.ids)
    new_rows = [_proposal_row(p) for p in result.proposals if p.id in wanted]
    change_rows = [_action_row(a) for a in result.actions if a.id in wanted]
    if not new_rows and not change_rows:
        raise HTTPException(400, "No matching proposal ids")
    if not req.execute:
        return {"dry_run": True, "actions": new_rows + change_rows}
    try:
        results = (bc_writeback.execute_proposals(new_rows) if new_rows else []) + (
            bc_writeback.execute_actions(change_rows) if change_rows else [])
    except RuntimeError as exc:
        raise HTTPException(503, str(exc))
    sent_ids = {r["id"] for r in results if r.get("sent")}
    result.proposals = [p for p in result.proposals if p.id not in sent_ids]
    result.actions = [a for a in result.actions if a.id not in sent_ids]
    rank_exceptions(result)
    st["approved"] = st.get("approved", 0) + len(sent_ids)
    for r in results:
        if r.get("sent"):
            _add_change(
                "planner",
                "new_supply" if r["ref"] == "proposal" else "supply_change",
                f"Planner: {r['what']} — {r['response'][:60]}",
                writable=False,
            )
    return {
        "dry_run": False,
        "results": results,
        "created": sum(1 for r in results if r.get("sent") and r["ref"] == "proposal"),
        "changed": sum(1 for r in results if r.get("sent") and r["ref"] == "action"),
    }


@app.post("/api/planner/whatif")
def planner_whatif(req: PlannerWhatIfRequest) -> dict:
    """Ask the plan a question — more forecast, a longer lead time, a late purchase order,
    one more order, one more machine — and see what changes. Nothing is written anywhere,
    and the plan on screen stays as it is until the scenario is adopted."""
    from ..planner import service as planner_service

    st = _planner_state()
    sc = planner_service.Scenario(**req.model_dump(exclude={"capacity_check"}))
    if not sc.describe():
        raise HTTPException(400, "The scenario changes nothing")
    unknown = [d.get("item_no") for d in sc.extra_demand if d.get("item_no") not in st["inputs"].items]
    if unknown:
        raise HTTPException(400, f"Unknown item {unknown[0]}")
    inputs = planner_service.apply_scenario(st["inputs"], sc)
    problem = planner_service.scenario_problem(_state["problem"], sc)
    result, capacity = _planner_run(inputs, problem, req.capacity_check,
                                    st.setdefault("routing_cache", {}))
    comparison = planner_service.compare(st["result"], result)
    st["whatif"] = {
        "name": sc.name or "; ".join(sc.describe()),
        "describe": sc.describe(),
        "result": result,
        "inputs": inputs,
        "capacity": capacity,
        "comparison": comparison,
    }
    return {
        "name": st["whatif"]["name"],
        "scenario": sc.describe(),
        "comparison": comparison,
        "promises": planner_service.promises(result, sc),
        "capacity": capacity,
        "exceptions": [x.model_dump(mode="json") for x in result.exceptions[:12]],
    }


@app.post("/api/planner/whatif/adopt")
def planner_whatif_adopt() -> dict:
    """Make the last what-if the plan to approve from."""
    st = _planner_state()
    whatif = st.get("whatif")
    if not whatif:
        raise HTTPException(404, "No what-if to adopt — POST /api/planner/whatif first")
    st.update({
        "result": whatif["result"], "inputs": whatif["inputs"], "capacity": whatif["capacity"],
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "adopted": whatif["name"], "whatif": None,
    })
    return _planner_payload()


@app.delete("/api/planner/whatif")
def planner_whatif_discard() -> dict:
    _planner_state()["whatif"] = None
    return {"ok": True}


@app.post("/api/planner/ai/explain")
def planner_ai_explain() -> dict:
    """AI narrative over the current plan, grounded in the plan data."""
    st = _planner_state()
    result = st["result"]
    digest = [
        {
            "type": p.type, "item": p.item_no, "qty": p.quantity,
            "due": p.due_date.isoformat(), "value": p.value, "level": p.level,
            "pegs": [f"{g.kind} {g.document_no} {g.quantity:g}" for g in p.pegs[:4]],
            "trace": p.trace[:2], "warnings": p.warnings, "feasible": p.feasible,
        }
        for p in sorted(result.proposals, key=lambda p: -p.value)[:50]
    ]
    changes = [
        {"action": a.action, "order": f"{a.kind} {a.document_no}", "item": a.item_no,
         "qty": a.quantity, "new_qty": a.new_quantity,
         "due": a.due_date.isoformat() if a.due_date else None,
         "new_due": a.new_due_date.isoformat() if a.new_due_date else None,
         "value": a.value, "why": a.trace[:1], "warnings": a.warnings}
        for a in result.actions[:40]
    ]
    attention = [
        {"kind": x.kind, "severity": x.severity, "title": x.title, "detail": x.detail,
         "sales_orders": x.impact.orders, "revenue": x.impact.revenue,
         "customers": x.impact.customers, "production_orders": x.impact.production_orders}
        for x in result.exceptions[:25]
    ]
    answer = foundry.complete(
        "You are Takt Planner, a supply planning assistant for a manufacturer on "
        "Microsoft Business Central. You receive a machine-generated plan: new supply "
        "proposals (already validated against BC reordering policies and finite capacity), "
        "changes to existing purchase and production orders, and a list of exceptions "
        "ranked by the sales orders and revenue they hold up. Write a concise briefing "
        "for the planner: the three things to deal with first and why (name the customers "
        "and revenue), what the plan buys and makes, which existing orders to move, reduce "
        "or call off, and anything capacity-infeasible. Be specific with item numbers, "
        "order numbers and quantities. Do not invent data.",
        json.dumps({"summary": _planner_payload()["summary"], "needs_attention": attention,
                    "proposals": digest, "changes_to_existing_orders": changes}, default=str),
    )
    return {"answer": answer}


@app.post("/api/planner/ai/critique")
def planner_ai_critique() -> dict:
    """AI review of item planning parameters against current demand reality."""
    st = _planner_state()
    inputs = st["inputs"]
    demand_tot: dict[str, float] = {}
    for d in inputs.demands:
        demand_tot[d.item_no] = demand_tot.get(d.item_no, 0.0) + d.quantity
    rows = []
    for no, tot in sorted(demand_tot.items(), key=lambda x: -x[1])[:40]:
        it = inputs.items.get(no)
        if it is None:
            continue
        rows.append({
            "item": no, "open_demand": tot, "on_hand": it.on_hand,
            "policy": it.policy or "(none)", "reorder_point": it.reorder_point,
            "reorder_qty": it.reorder_qty, "safety_stock": it.safety_stock,
            "lead_days": it.lead_days, "order_multiple": it.multiple,
            "lead_days_from_receipts": it.actual_lead_days, "receipts_counted": it.lead_samples,
            "replenishment": it.replenishment,
        })
    answer = foundry.complete(
        "You are a Business Central planning-parameter specialist. For each item, "
        "judge whether its reordering policy, safety stock, reorder point and order "
        "multiple make sense given its open demand, on-hand and lead time. Call out "
        "items with no policy carrying real demand, safety stocks that are clearly "
        "too low/high, missing order multiples (lot sizes), and lead times on the item "
        "card that receipts contradict. Give concrete new "
        "values with one-line rationale, as a prioritized list of at most 10 changes.",
        json.dumps({"horizon_days": inputs.horizon_days, "items": rows}, default=str),
    )
    return {"answer": answer}


@app.get("/api/changes")
def list_changes() -> dict:
    """Pending (unsaved) schedule changes staged by AI scenarios or manual moves."""
    changes = _state["pending_changes"]
    return {"changes": changes, "count": len(changes)}


@app.post("/api/changes/manual")
def add_manual_change(req: ManualChangeRequest) -> dict:
    return _add_change(
        "manual", "operation_move", req.description,
        order_id=req.order_id or req.operation_id,
        old=req.old, new=req.new, writable=False,
    )


@app.delete("/api/changes/{change_id}")
def discard_change(change_id: str) -> dict:
    changes: list[dict] = _state["pending_changes"]
    before = len(changes)
    changes[:] = [c for c in changes if c["id"] != change_id]
    if len(changes) == before:
        raise HTTPException(404, f"No pending change {change_id}")
    return {"count": len(changes)}


@app.delete("/api/changes")
def discard_all_changes() -> dict:
    _state["pending_changes"] = []
    return {"count": 0}


@app.post("/api/changes/save")
def save_changes(req: SaveChangesRequest) -> dict:
    """Preview (execute=false) or write (execute=true) the pending date changes to BC.

    Date-type changes become BC write-back actions; assumptions and manual
    operation moves are board-only and listed for transparency.
    """
    changes: list[dict] = _state["pending_changes"]
    if not changes:
        raise HTTPException(400, "No pending changes to save")
    order_dates: dict[str, date] = {}
    planned = _planned_order_ids()
    for c in changes:
        if c["writable"] and c["kind"] in ("due_date", "promise_date") and c["new"]:
            if c["order_id"] in planned:
                continue  # MRP owns Planned orders; firm them in BC first
            order_dates[c["order_id"]] = date.fromisoformat(c["new"][:10])
    board_only = [c for c in changes if not (c["writable"] and c["kind"] in ("due_date", "promise_date"))]
    proposal = bc_writeback.propose_writeback(order_dates)
    executed = False
    if req.execute and order_dates:
        try:
            proposal = bc_writeback.execute_writeback(proposal)
        except RuntimeError as exc:
            raise HTTPException(400, str(exc)) from exc
        executed = True
    if req.execute:
        _state["pending_changes"] = []  # board-only changes are acknowledged on save
    return {
        "dry_run": not executed,
        "actions": [
            {
                "kind": a.kind,
                "document_no": a.document_no,
                "new_date": a.new_date.isoformat(),
                "detail": a.detail,
                "sent": a.sent,
            }
            for a in proposal.actions
        ],
        "board_only": board_only,
        "saved": req.execute,
    }


def _require_result() -> ScheduleResult:
    if _state["result"] is None:
        raise HTTPException(404, "No schedule yet — POST /api/schedule/run first")
    return _state["result"]


floor_api.configure(lambda: (_state["problem"], _state["result"]))
app.include_router(floor_api.router)
focus_api.configure(_state, _board_events)
app.include_router(focus_api.router)
warehouse_service.configure(lambda: (_state["problem"], _state["result"]))
app.include_router(warehouse_api.router)
auth_web.configure(worker_lookup=warehouse_service.worker)
app.include_router(auth_web.pages)
app.include_router(auth_web.router)
app.middleware("http")(auth_web.gate)  # sign-in and roles; passes everything when authentication is off

modules()  # a misspelt TAKT_MODULES stops the start instead of serving everything

# Takt Warehouse on its own (TAKT_MODULES=warehouse): the warehouse, the handheld, sign-in
# and their files are served; the scheduler, planner and shop-floor kiosk are not there.
_WAREHOUSE_PATHS = {"/warehouse", "/takt.svg", "/favicon.ico"}
_WAREHOUSE_PREFIXES = ("/warehouse/", "/api/warehouse/", "/api/auth/", "/auth/", "/assets/")


@app.middleware("http")
async def _only_what_is_installed(request: Request, call_next):
    if warehouse_only():
        path = request.url.path
        if path == "/":
            return RedirectResponse("/warehouse", status_code=302)
        if path not in _WAREHOUSE_PATHS and not path.startswith(_WAREHOUSE_PREFIXES):
            return JSONResponse({"detail": "This installation is Takt Warehouse only"}, status_code=404)
    return await call_next(request)

if (_UI_DIST / "assets").exists():
    from fastapi.staticfiles import StaticFiles

    app.mount("/assets", StaticFiles(directory=_UI_DIST / "assets"), name="ui-assets")
