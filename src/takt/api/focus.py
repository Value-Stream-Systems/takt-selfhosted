"""Work-center focus mode: machine lanes, auto-align, pins, saved presets."""
from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Callable, Literal, Optional

from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import BaseModel, Field

from ..engine import align
from ..engine.campaign import lane_rules
from ..engine.lanes import assign_lanes
from ..engine.scheduler import capacity_slots, effective_machines
from ..models import ScheduleResult, SchedulingProblem

router = APIRouter(prefix="/api/focus", tags=["focus"])

_state: dict = {}
_cards: Callable[..., list[dict]] = lambda *a, **k: []
_MAX_LANES = 64
_presets_lock = threading.Lock()
_pins_lock = threading.Lock()


def configure(state: dict, card_builder: Callable[..., list[dict]]) -> None:
    global _state, _cards
    _state = state
    _cards = card_builder
    if "pins" not in _state:
        _state["pins"] = _load_pins()


def _presets_file() -> Path:
    return Path(os.environ.get("HOME") or Path.cwd()) / "takt_align_presets.json"


def _pins_file() -> Path:
    # pins are planner decisions: they must outlive a container restart
    override = os.environ.get("TAKT_PINS_FILE")
    return Path(override) if override else Path(os.environ.get("HOME") or Path.cwd()) / "takt_pins.json"


def _load_pins() -> dict[str, dict]:
    try:
        data = json.loads(_pins_file().read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict) and "op_id" in v} if isinstance(data, dict) else {}


def save_pins() -> None:
    """Write the current pins to disk; a failed write never breaks planning."""
    with _pins_lock:
        try:
            _pins_file().write_text(json.dumps(_pins(), indent=1), encoding="utf-8")
        except OSError:
            pass


def after_solve(problem: SchedulingProblem) -> int:
    """Drop pins whose operation is no longer open (finished or closed in BC),
    then persist. Returns how many were dropped."""
    pins = _pins()
    dropped = 0
    if problem.orders:  # never wipe the lineup because a load came back empty
        open_ops = {op.id for o in problem.orders for op in o.operations}
        for op_id in [op_id for op_id in pins if op_id not in open_ops]:
            del pins[op_id]
            dropped += 1
    save_pins()
    return dropped


def _require() -> tuple[SchedulingProblem, ScheduleResult]:
    problem, result = _state.get("problem"), _state.get("result")
    if problem is None or result is None or not result.operations:
        raise HTTPException(404, "No schedule yet \u2014 run the schedule first")
    return problem, result


def _pins() -> dict[str, dict]:
    return _state.setdefault("pins", {})


def _user(principal: Optional[str], client_user: Optional[str]) -> str:
    # Easy Auth identity when sign-in is on; otherwise the browser's own id
    return (principal or client_user or "anonymous").strip()[:120]


def _wc_ops(result: ScheduleResult, wc_id: str):
    return [op for op in result.operations if op.work_center_id == wc_id]


def _center(problem: SchedulingProblem, wc_id: str):
    center = next((w for w in problem.work_centers if w.id == wc_id), None)
    if center is None:
        raise HTTPException(404, f"Unknown work center: {wc_id}")
    return center


def _lane_count(problem: SchedulingProblem, center) -> int:
    # match the solver's own slot count, or pinned lineups can't be honored
    return 1 if center.infinite else capacity_slots(center, problem.calendar)


def _current_lineup(problem: SchedulingProblem, result: ScheduleResult, wc_id: str) -> dict[str, tuple[int, datetime, datetime]]:
    """op_id -> (lane, start, end): solver times once a pin has been planned,
    the pin's own times while it is still a suggestion or awaiting a re-plan.

    Where the solver schedules machine by machine, the lane is the machine it
    chose; elsewhere lanes are a display partition (BC only records the work
    center)."""
    ops = _wc_ops(result, wc_id)
    previous: dict[str, int] = _state.setdefault("lanes", {})
    lanes = assign_lanes(ops, previous)
    previous.update(lanes)
    rules = lane_rules(_center(problem, wc_id))
    machine_lane = {m: i for i, m in enumerate(rules.machine_ids)} if rules else {}
    pins = _pins()
    out = {}
    for op in ops:
        pin = pins.get(op.operation_id)
        actual = machine_lane.get(op.machine_id)
        if pin and pin["locked"] and pin.get("planned"):
            out[op.operation_id] = (pin["lane"] if actual is None else actual, op.start, op.end)
        elif pin:
            out[op.operation_id] = (pin["lane"], datetime.fromisoformat(pin["start"]), datetime.fromisoformat(pin["end"]))
        else:
            out[op.operation_id] = (lanes[op.operation_id] if actual is None else actual, op.start, op.end)
    return out


@router.get("/workcenters")
def focus_workcenters() -> dict:
    """Work centers on the board, busiest first (focus-mode picker)."""
    problem, result = _require()
    late_orders = {o.order_id for o in result.orders if o.late}
    pinned_by_wc: dict[str, int] = {}
    for pin in _pins().values():
        pinned_by_wc[pin["wc"]] = pinned_by_wc.get(pin["wc"], 0) + 1
    stats: dict[str, dict] = {}
    for op in result.operations:
        s = stats.setdefault(op.work_center_id, {"ops": 0, "late_ops": 0, "hours": 0.0})
        s["ops"] += 1
        s["late_ops"] += op.order_id in late_orders
        s["hours"] += (op.setup_minutes + op.run_minutes) / 60.0
    rows = [
        {
            "id": wc.id,
            "name": wc.name or wc.id,
            "machines": wc.machines,
            "infinite": wc.infinite,
            **stats[wc.id],
            "hours": round(stats[wc.id]["hours"], 1),
            "pinned": pinned_by_wc.get(wc.id, 0),
        }
        for wc in problem.work_centers
        if wc.id in stats
    ]
    rows.sort(key=lambda r: -r["hours"])
    return {"workCenters": rows}


@router.get("")
def focus_view(wc: list[str] = Query(...)) -> dict:
    """Selected work centers split into machine lanes: lanes, cards and which card sits on which lane."""
    problem, result = _require()
    resources, assignments, op_ids = [], [], set()
    overrides: dict[str, dict] = {}
    pins = _pins()
    conflicts = {c["op_id"]: c["reason"] for c in (result.kpis.get("pins") or {}).get("conflicts", [])}
    for wc_id in wc:
        center = _center(problem, wc_id)
        rules = lane_rules(center)
        lineup = _current_lineup(problem, result, wc_id)
        base = _lane_count(problem, center)
        n_lanes = max([base, *(lane + 1 for lane, _, _ in lineup.values())])
        effective = effective_machines(center, problem.calendar)
        if center.infinite:
            label = "unlimited capacity"
        elif rules:
            label = f"{len(rules.machine_ids)} machines \u00b7 color changeovers"
        elif effective != center.machines:
            label = f"{center.machines} mach. \u00b7 calendar \u2248 {effective} in parallel"
        else:
            label = f"{center.machines} mach."
        for lane in range(n_lanes):
            if rules:
                lane_name = rules.machine_name(lane)
            elif center.infinite or lane >= center.machines:
                lane_name = f"Lane {lane + 1}"
            else:
                lane_name = f"Machine {lane + 1}"
            resources.append(
                {
                    "id": f"{wc_id}::{lane}",
                    "name": lane_name,
                    "wcId": wc_id,
                    "wcName": center.name or wc_id,
                    "wcInfo": label,
                    "lane": lane,
                    "cls": "fc-wc-first" if lane == 0 else "",
                }
            )
        for op_id, (lane, start, end) in lineup.items():
            assignments.append({"id": len(assignments) + 1, "event": op_id, "resource": f"{wc_id}::{lane}"})
            op_ids.add(op_id)
            pin = pins.get(op_id)
            overrides[op_id] = {
                "startDate": start.isoformat(),
                "endDate": end.isoformat(),
                "pinned": bool(pin and pin["locked"]),
                "suggested": bool(pin and not pin["locked"]),
                "pinMode": pin["mode"] if pin else "",
                "pinSource": pin["source"] if pin else "",
                "pinPending": bool(pin and pin["locked"] and not pin.get("planned")),
                "pinConflict": conflicts.get(op_id, "") if pin and pin.get("planned") else "",
            }
    events = [{**e, **overrides.get(e["id"], {})} for e in _cards(result, problem, op_ids)]
    report = result.kpis.get("pins") or {}
    cal = problem.calendar
    return {
        "success": True,
        "calendar": {"shiftStartHour": cal.shift_start_hour, "shiftHours": cal.shift_hours, "workDays": cal.work_days},
        "resources": {"rows": resources},
        "events": {"rows": events},
        "assignments": {"rows": assignments},
        "dependencies": {"rows": []},
        "pending": sum(1 for p in pins.values() if p["locked"] and not p.get("planned")),
        "pinReport": report,
    }


# ---------------- auto-align ----------------

class SortKey(BaseModel):
    key: str
    dir: Optional[Literal["asc", "desc"]] = None


class AlignRequest(BaseModel):
    wc: str
    keys: list[SortKey] = Field(default_factory=list)
    order: Optional[list[str]] = None  # explicit sequence (hand-ordered list) instead of keys
    mode: Literal["backfill", "strict"] = "backfill"
    keep_manual: bool = True


@router.get("/keys")
def align_keys(
    x_ms_client_principal_name: Optional[str] = Header(None),
    x_takt_user: Optional[str] = Header(None),
) -> dict:
    user = _user(x_ms_client_principal_name, x_takt_user)
    saved = [p for p in _load_presets() if p["shared"] or p["owner"] == user]
    keys, builtin = align.available_keys(_state.get("problem"))
    return {
        "keys": [{"key": k, "label": label, "dir": d} for k, (label, d) in keys.items()],
        "builtin": builtin,
        "saved": [{**p, "mine": p["owner"] == user} for p in saved],
        "user": user,
    }


@router.post("/align")
def align_preview(req: AlignRequest) -> dict:
    """Propose a lineup for one work center (nothing is saved)."""
    problem, result = _require()
    center = _center(problem, req.wc)
    wc_ops = {op.operation_id for op in _wc_ops(result, req.wc)}
    try:
        if req.order is not None:
            unknown = [o for o in req.order if o not in wc_ops]
            if unknown:
                raise HTTPException(400, f"Operations not on {req.wc}: {', '.join(unknown[:5])}")
            ranked = list(req.order) + sorted(wc_ops - set(req.order))
        else:
            ranked = align.rank_ops(problem, result, req.wc, [k.model_dump() for k in req.keys])
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    current = _current_lineup(problem, result, req.wc)
    fixed = {}
    if req.keep_manual:
        fixed = {
            oid: (p["lane"], datetime.fromisoformat(p["start"]))
            for oid, p in _pins().items()
            if p["wc"] == req.wc and p["locked"] and p["source"] == "manual"
        }
    n_lanes = max([_lane_count(problem, center), *(lane + 1 for lane, _, _ in current.values())])
    rules = lane_rules(center)
    proposed = align.place(problem, result, req.wc, ranked, n_lanes, req.mode, fixed, rules)
    current_pl = [
        align.Placement(oid, lane, align._wm(problem, s), align._wm(problem, e))
        for oid, (lane, s, e) in current.items()
    ]
    return {
        "ranked": ranked,
        "placements": align.to_rows(problem, proposed),
        "kept": sorted(fixed),
        "metrics": {
            "current": align.lineup_metrics(problem, result, current_pl, ranked, rules),
            "proposed": align.lineup_metrics(problem, result, proposed, ranked, rules),
        },
    }


# ---------------- pins ----------------

class PinIn(BaseModel):
    op_id: str
    lane: int = Field(ge=0, lt=_MAX_LANES)
    start: datetime
    mode: Literal["time", "order"] = "time"
    locked: bool = True
    source: str = Field("manual", max_length=60)


class PinsRequest(BaseModel):
    pins: list[PinIn]


class ApplyRequest(BaseModel):
    wc: str
    placements: list[PinIn]
    source: str = Field(..., max_length=60)


class LockRequest(BaseModel):
    wc: str
    mode: Literal["time", "order"] = "time"
    locked: bool = True


def _make_pin(problem: SchedulingProblem, result: ScheduleResult, p: PinIn, user: str) -> dict:
    so = next((op for op in result.operations if op.operation_id == p.op_id), None)
    if so is None:
        raise HTTPException(404, f"Unknown operation: {p.op_id}")
    # on a machine-by-machine work center the lane is a real machine: refuse a
    # drop where the mold does not fit, with the machines it does fit
    rules = lane_rules(_center(problem, so.work_center_id))
    if rules is not None:
        order = next((o for o in problem.orders if o.id == so.order_id), None)
        item_no = order.item_no if order else ""
        allowed = rules.allowed(item_no)
        if p.lane not in allowed:
            if p.lane >= len(rules.machine_ids):
                raise HTTPException(400, f"{so.work_center_id} has {len(rules.machine_ids)} machines")
            fits = ", ".join(rules.machine_name(i) for i in allowed[:6]) + (" \u2026" if len(allowed) > 6 else "")
            raise HTTPException(
                400, f"{item_no or so.order_id} cannot run on {rules.machine_name(p.lane)} \u2014 its mold fits: {fits}"
            )
    # schedule times are naive plant-local; the browser sends local wall-clock
    start_wm = align._wm(problem, p.start.replace(tzinfo=None))
    dur = align.op_minutes(problem, so)
    return {
        "op_id": p.op_id,
        "order_id": so.order_id,
        "wc": so.work_center_id,
        "lane": p.lane,
        "start": align._dt(problem, start_wm, start=True).isoformat(),
        "end": align._dt(problem, start_wm + dur, start=False).isoformat(),
        "mode": p.mode,
        "locked": p.locked,
        "source": p.source,
        "by": user,
        "at": datetime.now().isoformat(timespec="seconds"),
    }


@router.get("/pins")
def list_pins(wc: Optional[str] = None) -> dict:
    pins = [p for p in _pins().values() if wc is None or p["wc"] == wc]
    return {"pins": pins, "count": len(pins)}


@router.put("/pins")
def upsert_pins(
    req: PinsRequest,
    x_ms_client_principal_name: Optional[str] = Header(None),
    x_takt_user: Optional[str] = Header(None),
) -> dict:
    problem, result = _require()
    user = _user(x_ms_client_principal_name, x_takt_user)
    made = [_make_pin(problem, result, p, user) for p in req.pins]
    for pin in made:
        _pins()[pin["op_id"]] = pin
    save_pins()
    return {"pins": made}


@router.post("/apply")
def apply_lineup(
    req: ApplyRequest,
    x_ms_client_principal_name: Optional[str] = Header(None),
    x_takt_user: Optional[str] = Header(None),
) -> dict:
    """Replace a work center's suggestions with a proposed lineup (manual pins are kept)."""
    problem, result = _require()
    _center(problem, req.wc)
    user = _user(x_ms_client_principal_name, x_takt_user)
    pins = _pins()
    for oid in [oid for oid, p in pins.items() if p["wc"] == req.wc and p["source"] != "manual"]:
        del pins[oid]
    count = 0
    for p in req.placements:
        if pins.get(p.op_id, {}).get("source") == "manual":
            continue
        pin = _make_pin(problem, result, p.model_copy(update={"source": req.source}), user)
        if pin["wc"] != req.wc:
            raise HTTPException(400, f"{p.op_id} is not on {req.wc}")
        pins[pin["op_id"]] = pin
        count += 1
    save_pins()
    return {"applied": count}


@router.post("/pins/lock")
def lock_lineup(
    req: LockRequest,
    x_ms_client_principal_name: Optional[str] = Header(None),
    x_takt_user: Optional[str] = Header(None),
) -> dict:
    """Pin (or unpin) a work center's whole current lineup in one mode."""
    problem, result = _require()
    _center(problem, req.wc)
    user = _user(x_ms_client_principal_name, x_takt_user)
    pins = _pins()
    if not req.locked:
        for p in pins.values():
            if p["wc"] == req.wc:
                p["locked"] = False
        save_pins()
        return {"count": sum(p["wc"] == req.wc for p in pins.values())}
    for oid, (lane, start, _) in _current_lineup(problem, result, req.wc).items():
        existing = pins.get(oid)
        if existing:
            # a hand-placed start time is a promise: locking the lineup by sequence keeps it
            keep_time = (
                req.mode == "order" and existing["locked"] and existing["source"] == "manual" and existing["mode"] == "time"
            )
            existing.update(mode="time" if keep_time else req.mode, locked=True, by=user, planned=False)
        else:
            pins[oid] = _make_pin(problem, result, PinIn(op_id=oid, lane=lane, start=start, mode=req.mode, source="lineup"), user)
    save_pins()
    return {"count": sum(p["wc"] == req.wc for p in pins.values())}


@router.delete("/pins")
def clear_pins(wc: Optional[str] = None, op: Optional[str] = None) -> dict:
    if not wc and not op:
        raise HTTPException(400, "Pass wc or op")
    pins = _pins()
    drop = [oid for oid, p in pins.items() if (op and oid == op) or (wc and p["wc"] == wc)]
    for oid in drop:
        del pins[oid]
    save_pins()
    return {"removed": len(drop)}


# ---------------- saved presets ----------------

class PresetIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=60)
    keys: list[SortKey] = Field(..., min_length=1, max_length=len(align.SORT_KEYS))
    mode: Literal["backfill", "strict"] = "backfill"
    shared: bool = False


def _load_presets() -> list[dict]:
    try:
        return json.loads(_presets_file().read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def _save_presets(rows: list[dict]) -> None:
    _presets_file().write_text(json.dumps(rows, indent=1), encoding="utf-8")


@router.post("/presets")
def save_preset(
    req: PresetIn,
    x_ms_client_principal_name: Optional[str] = Header(None),
    x_takt_user: Optional[str] = Header(None),
) -> dict:
    for k in req.keys:
        if k.key not in align.SORT_KEYS:
            raise HTTPException(400, f"Unknown sort key: {k.key}")
    user = _user(x_ms_client_principal_name, x_takt_user)
    row = {
        "id": uuid.uuid4().hex[:12],
        "name": req.name.strip(),
        "keys": [k.model_dump() for k in req.keys],
        "mode": req.mode,
        "shared": req.shared,
        "owner": user,
    }
    with _presets_lock:
        rows = _load_presets()
        rows.append(row)
        _save_presets(rows)
    return row


@router.delete("/presets/{preset_id}")
def delete_preset(
    preset_id: str,
    x_ms_client_principal_name: Optional[str] = Header(None),
    x_takt_user: Optional[str] = Header(None),
) -> dict:
    user = _user(x_ms_client_principal_name, x_takt_user)
    with _presets_lock:
        rows = _load_presets()
        row = next((r for r in rows if r["id"] == preset_id), None)
        if row is None:
            raise HTTPException(404, "Preset not found")
        if row["owner"] != user:
            raise HTTPException(403, "Only the planner who saved this preset can delete it")
        _save_presets([r for r in rows if r["id"] != preset_id])
    return {"deleted": preset_id}
