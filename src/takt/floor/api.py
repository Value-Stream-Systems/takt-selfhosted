"""/api/floor/* — kiosk + supervisor endpoints. Wired into the main app via configure()."""
from __future__ import annotations

from typing import Callable, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..models import ScheduleResult, SchedulingProblem
from . import service
from .store import FloorStore

router = APIRouter(prefix="/api/floor", tags=["floor"])

# injected by the main app to avoid a circular import on its _state dict
_state_provider: Callable[[], tuple[Optional[SchedulingProblem], Optional[ScheduleResult]]] = (
    lambda: (None, None)
)
_store: Optional[FloorStore] = None


def configure(
    state_provider: Callable[[], tuple[Optional[SchedulingProblem], Optional[ScheduleResult]]],
    store: Optional[FloorStore] = None,
) -> None:
    global _state_provider, _store
    _state_provider = state_provider
    if store is not None:
        _store = store


def get_store() -> FloorStore:
    global _store
    if _store is None:
        _store = FloorStore()
    return _store


def _require_schedule() -> tuple[SchedulingProblem, ScheduleResult]:
    problem, result = _state_provider()
    if problem is None or result is None:
        raise HTTPException(404, "No schedule yet — POST /api/schedule/run first")
    return problem, result


def _require_supervisor(badge_id: str) -> dict:
    emp = get_store().get_employee(badge_id)
    if emp is None:
        raise HTTPException(404, f"Unknown badge {badge_id!r}")
    if emp.get("role") != "supervisor":
        raise HTTPException(403, "Supervisor badge required")
    return emp


class EmployeeRequest(BaseModel):
    badge_id: str
    name: str
    active: bool = True
    role: str = "operator"  # "operator" | "supervisor"


class ClockRequest(BaseModel):
    badge_id: str
    action: str  # "in" | "out"


class StartJobRequest(BaseModel):
    badge_id: str
    order_id: str
    operation_id: str
    work_center_id: str


class StopJobRequest(BaseModel):
    job_id: str
    qty_good: float = 0.0
    qty_scrap: float = 0.0
    scrap_reason: str = ""
    complete: bool = False
    note: str = ""


class DowntimeRequest(BaseModel):
    work_center_id: str
    reason: str
    minutes: float
    badge_id: str = ""
    note: str = ""


class VoidRequest(BaseModel):
    kind: str  # "job" | "clock" | "downtime"
    id: str
    badge_id: str  # supervisor performing the void


class PostOutputRequest(BaseModel):
    badge_id: str  # supervisor approving the posting
    job_ids: list[str] = []  # empty = post everything postable
    include_times: bool = False  # also post captured run minutes (else qty only)


@router.get("/employees")
def list_employees() -> dict:
    return {"employees": get_store().list_employees()}


@router.post("/employees")
def upsert_employee(req: EmployeeRequest) -> dict:
    if not req.badge_id.strip() or not req.name.strip():
        raise HTTPException(400, "badge_id and name are required")
    if req.role not in ("operator", "supervisor"):
        raise HTTPException(400, "role must be 'operator' or 'supervisor'")
    return get_store().upsert_employee(req.badge_id.strip(), req.name.strip(), req.active, req.role)


@router.delete("/employees/{badge_id}")
def deactivate_employee(badge_id: str, by: str = "") -> dict:
    _require_supervisor(by)
    if not get_store().deactivate_employee(badge_id):
        raise HTTPException(404, f"Unknown badge {badge_id!r}")
    return {"badge_id": badge_id, "active": False}


@router.get("/clock/{badge_id}")
def clock_status(badge_id: str) -> dict:
    return get_store().clock_status(badge_id)


@router.post("/clock")
def clock(req: ClockRequest) -> dict:
    if req.action not in ("in", "out"):
        raise HTTPException(400, "action must be 'in' or 'out'")
    store = get_store()
    if store.get_employee(req.badge_id) is None:
        raise HTTPException(404, f"Unknown badge {req.badge_id!r} — register the employee first")
    status = store.clock_status(req.badge_id)
    if status["clocked_in"] == (req.action == "in"):
        raise HTTPException(409, f"Already clocked {req.action}")
    return store.clock(req.badge_id, req.action)


@router.get("/workcenters")
def floor_workcenters() -> dict:
    problem, result = _require_schedule()
    return {"work_centers": service.list_workcenters(problem, result, get_store())}


@router.get("/dispatch/{work_center_id}")
def dispatch(work_center_id: str, limit: int = 50) -> dict:
    problem, result = _require_schedule()
    rows = service.dispatch_list(problem, result, get_store(), work_center_id, limit=limit)
    return {"work_center_id": work_center_id, "operations": rows}


@router.post("/jobs/start")
def start_job(req: StartJobRequest) -> dict:
    store = get_store()
    if store.get_employee(req.badge_id) is None:
        raise HTTPException(404, f"Unknown badge {req.badge_id!r} — register the employee first")
    open_job = store.active_job_for(req.badge_id)
    if open_job is not None:
        raise HTTPException(
            409, f"Badge {req.badge_id} already has an open job on {open_job['order_id']} — stop it first"
        )
    return store.start_job(req.badge_id, req.order_id, req.operation_id, req.work_center_id)


@router.post("/jobs/stop")
def stop_job(req: StopJobRequest) -> dict:
    if req.qty_scrap > 0 and not req.scrap_reason.strip():
        raise HTTPException(400, "scrap_reason is required when reporting scrap")
    job = get_store().stop_job(
        req.job_id,
        qty_good=req.qty_good,
        qty_scrap=req.qty_scrap,
        scrap_reason=req.scrap_reason.strip(),
        complete=req.complete,
        note=req.note,
    )
    if job is None:
        raise HTTPException(404, "No open job with that id")
    return job


@router.get("/jobs/active")
def active_jobs(work_center: str = "") -> dict:
    return {"jobs": get_store().active_jobs(work_center)}


@router.post("/downtime")
def add_downtime(req: DowntimeRequest) -> dict:
    if req.minutes <= 0:
        raise HTTPException(400, "minutes must be positive")
    return get_store().add_downtime(
        req.work_center_id, req.reason, req.minutes, badge_id=req.badge_id, note=req.note
    )


@router.get("/postable")
def postable_output() -> dict:
    """Completed, unposted floor output grouped per order+operation."""
    problem, _ = _state_provider()
    return {"groups": service.postable_output(problem, get_store())}


@router.post("/post-output")
def post_output(req: PostOutputRequest) -> dict:
    """Post selected groups' quantities to BC as output journal lines (supervisor)."""
    _require_supervisor(req.badge_id)
    problem, _ = _state_provider()
    store = get_store()
    groups = service.postable_output(problem, store)
    if req.job_ids:
        wanted = set(req.job_ids)
        groups = [g for g in groups if wanted.intersection(g["job_ids"])]
    if not groups:
        raise HTTPException(404, "Nothing to post — no completed unposted output")
    from ..writeback import bc_writeback

    try:
        results = bc_writeback.post_floor_output(
            [
                {
                    "order_id": g["order_id"],
                    "operation_no": g["operation_no"],
                    "qty_good": g["qty_good"],
                    "qty_scrap": g["qty_scrap"],
                    "run_minutes": g["run_minutes"] if req.include_times else 0,
                }
                for g in groups
            ]
        )
    except RuntimeError as exc:  # BC_* settings missing
        raise HTTPException(503, str(exc))
    posted = 0
    for g, r in zip(groups, results):
        r["job_ids"] = g["job_ids"]
        if r.get("sent"):
            posted += get_store().mark_posted(g["job_ids"])
    return {"results": results, "jobs_marked_posted": posted}


@router.get("/summary")
def summary(day: str = "") -> dict:
    problem, _ = _state_provider()  # summary degrades gracefully without a schedule
    return service.day_summary(problem, get_store(), day)


@router.get("/punches")
def punches(day: str = "") -> dict:
    from datetime import datetime

    day = day or datetime.now().strftime("%Y-%m-%d")
    return {"day": day, "punches": get_store().punches_for_day(day)}


@router.post("/void")
def void_record(req: VoidRequest) -> dict:
    _require_supervisor(req.badge_id)
    store = get_store()
    if req.kind == "job":
        ok = store.void_job(req.id, req.badge_id)
    elif req.kind == "clock":
        ok = store.void_clock_event(req.id, req.badge_id)
    elif req.kind == "downtime":
        ok = store.void_downtime(req.id, req.badge_id)
    else:
        raise HTTPException(400, "kind must be 'job', 'clock' or 'downtime'")
    if not ok:
        raise HTTPException(404, f"No open {req.kind} record with that id")
    return {"kind": req.kind, "id": req.id, "voided": True, "voided_by": req.badge_id}


@router.get("/analytics")
def floor_analytics(days: int = 14) -> dict:
    problem, _ = _state_provider()  # degrades without a schedule (no performance factor)
    return service.analytics(problem, get_store(), days=days)
