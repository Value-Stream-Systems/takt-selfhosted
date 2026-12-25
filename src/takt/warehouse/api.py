"""/api/warehouse/* — control tower and handheld endpoints.

Wired into the main app via service.configure(), the same way as the floor
module. Every write to Business Central is a dry run unless `execute` is set.
"""
from __future__ import annotations

import threading
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from ..ai import foundry
from ..auth.web import worker_guard
from ..config import warehouse_only
from . import inquiry as inquiry_engine
from . import parts as part_engine
from . import plate_work
from . import plates as plate_engine
from . import receiving
from . import service
from . import tasks as task_engine
from .availability import order_rows
from .crossdock import crossdock_plan
from .health import health_report
from .settings import WarehouseSettings
from .shipments import shipment_plan
from .setup import BinSpec, generate_bins
from .slotting import slotting_plan
from .store import DONE_STATES, OPEN_STATES

router = APIRouter(prefix="/api/warehouse", tags=["warehouse"])

_AI_SYSTEM = (
    "You are a warehouse operations copilot for a mid-size company running Business Central "
    "advanced warehousing with Takt Warehouse on top. Answer from the JSON facts only. Be specific: "
    "name orders, bins, items, quantities and times. Lead with what the supervisor should do first. "
    "Keep it short; plain text, no markdown tables."
)


class WorkerRequest(BaseModel):
    badge: str
    name: str
    role: str = "operator"
    active: bool = True


class ReleaseRequest(BaseModel):
    by: str = ""
    execute: bool = False  # Business Central: create the warehouse picks


class WaveGroupRequest(BaseModel):
    by: str = "carrier"  # carrier | customer


class ShipmentsRequest(BaseModel):
    groups: list[list[str]] = []  # each group of sales order numbers becomes one warehouse shipment
    execute: bool = False


class ClearRequest(BaseModel):
    what: str = "picks"  # picks | shipments
    execute: bool = False
    limit: int = 40  # documents per call: the control tower repeats until none are left
    skip: list[str] = []  # documents Business Central refused to delete on an earlier call


class IdsRequest(BaseModel):
    ids: list[str] = []  # empty = everything proposed
    execute: bool = False


class PartRequest(BaseModel):
    qty: float  # base units
    bin: str = ""  # blank = the task's bin
    to_bin: str = ""
    lot: str = ""  # blank = the lot on the line
    serial: str = ""
    uom: str = ""  # the unit it was taken in, when that is not the line's
    plate: str = ""  # the license plate it was taken off, when one was scanned


class ConfirmRequest(BaseModel):
    badge: str
    qty: float = 0.0
    bin: str = ""
    to_bin: str = ""
    item_no: str = ""
    parts: list[PartRequest] = []  # what was really done, when it is not simply the line
    into_plate: str = ""  # a pick: the shipping plate it was put into
    plates: Optional[list[str]] = None  # a count: the plates seen in the bin; qty is then the loose stock


class PlateRequest(BaseModel):
    badge: str = ""
    kind: str = "pallet"  # pallet | carton | tote
    document_no: str = ""  # the order it is for, when it is a shipping plate
    shipping: bool = False  # numbered with an SSCC when the GS1 company prefix is set
    count: int = 1  # how many, for a sheet of labels to stick on later


class PlateMoveRequest(BaseModel):
    badge: str
    to_bin: str


class PlateCountRequest(BaseModel):
    bin: str
    item_no: str


class PlateNestRequest(BaseModel):
    badge: str = ""
    parent: str = ""  # blank takes the plate off the one it stands on


class CountRequest(BaseModel):
    badge: str
    qty: float  # base units
    line_no: int = 0  # the order line, or leave it to the item scanned
    item_no: str = ""
    lot: str = ""
    serial: str = ""
    expiry: str = ""  # ISO date, for a new lot of an item with expiration dates
    other_lot: bool = False  # the worker confirmed a lot or serial number the order did not expect
    plate: str = ""  # the license plate (pallet) this count was put on


class BadgeRequest(BaseModel):
    badge: str
    reason: str = ""


class PinRequest(BaseModel):
    door: str
    start: str  # ISO datetime


class AskRequest(BaseModel):
    question: str = ""


class PostRequest(BaseModel):
    execute: bool = False


def _fail(e: task_engine.TaskError) -> HTTPException:
    return HTTPException(e.status, e.message)


def _is_bc() -> bool:
    return service.ctx().snap.source == "bc"


_plate_sync = {"busy": False, "again": False, "error": "", "ts": ""}
_plate_lock = threading.Lock()


def _sync_plates_now() -> dict:
    from . import writeback
    from .store import now_ts

    result = writeback.sync_plates(service.get_store(), service.ctx().snap.location)
    _plate_sync.update(error=result["error"], ts=now_ts())
    return result


def _sync_plates_soon() -> None:
    """Mirror changed license plates to Business Central behind the worker's back: the handheld
    does not wait for it. One run at a time; a change made meanwhile gets a run of its own."""
    if not _is_bc() or not service.bc_available():
        return
    with _plate_lock:
        if _plate_sync["busy"]:
            _plate_sync["again"] = True
            return
        _plate_sync["busy"] = True

    def run() -> None:
        while True:
            try:
                _sync_plates_now()
            except Exception as e:  # never let the mirror take the request thread's work down
                _plate_sync["error"] = str(e)[:200]
            with _plate_lock:
                if not _plate_sync["again"]:
                    _plate_sync["busy"] = False
                    return
                _plate_sync["again"] = False

    threading.Thread(target=run, daemon=True).start()


# ---- load / status -------------------------------------------------------------

@router.get("/status")
def status() -> dict:
    c = service.ctx()
    s = c.snap
    return {
        "source": s.source, "location": s.location, "as_of": s.as_of.isoformat(), "directed": s.directed,
        "bc_configured": service.bc_available(), "ai": foundry.ai_available(), "notice": service.notice(),
        "standalone": warehouse_only(),  # Takt Warehouse on its own: there is no scheduler to go to
        "sandbox": s.sandbox, "pending_orders": len({o.document_no for o in s.pending}),
        "counts": {"bins": len(s.bins), "items": len(s.items), "outbound_lines": len(s.outbound),
                   "inbound_lines": len(s.inbound)},
    }


@router.post("/load")
def load(source: str = "auto", reset: bool = False) -> dict:
    if source not in ("auto", "demo", "bc"):
        raise HTTPException(400, "source must be auto, demo or bc")
    try:
        service.load(source, reset=reset)
    except RuntimeError as e:  # Business Central not configured / unreachable
        raise HTTPException(502, str(e))
    return status()


@router.get("/overview")
def overview() -> dict:
    return service.overview(service.ctx())


@router.get("/board")
def board() -> dict:
    return service.board(service.ctx())


@router.get("/map")
def warehouse_map() -> dict:
    return service.map_view(service.ctx())


@router.get("/orders")
def orders() -> dict:
    c = service.ctx()
    rows = order_rows(c.alloc, c.idx)
    return {"orders": rows, "counts": {s: sum(1 for r in rows if r["status"] == s)
                                        for s in ("ready", "partial", "blocked", "released")}}


@router.get("/health")
def health() -> dict:
    c = service.ctx()
    return c.cached("health", lambda: health_report(c))


# ---- waves ---------------------------------------------------------------------

@router.get("/waves")
def waves() -> dict:
    return service.waves_view(service.ctx())


@router.get("/waves/{wave_id}")
def wave(wave_id: str) -> dict:
    out = service.wave_detail(service.ctx(), wave_id)
    if out is None:
        raise HTTPException(404, f"Wave {wave_id} not found")
    return out


@router.post("/waves/group")
def wave_group(req: WaveGroupRequest) -> dict:
    """What waves are cut from: the carrier, or the customer where the carrier says little."""
    if req.by not in ("carrier", "customer"):
        raise HTTPException(400, "by must be carrier or customer")
    service.update_settings(service.ctx().settings.model_copy(update={"wave_group": req.by}))
    return {"group": req.by}


@router.post("/waves/{wave_id}/release")
def release_wave(wave_id: str, req: Optional[ReleaseRequest] = None) -> dict:
    """Release a wave to the floor.

    Demo: pick tasks are created from Takt's allocation. Business Central: the
    warehouse picks are created there first (dry run unless execute), then
    adopted as tasks so Takt and BC agree on every bin."""
    req = req or ReleaseRequest()
    c = service.ctx()
    if _is_bc():
        from . import writeback

        detail = service.wave_detail(c, wave_id)
        if detail is None:
            raise HTTPException(404, f"Wave {wave_id} not found")
        plan = service.release_plan(c, detail["orders"])
        actions = writeback.movement_actions(plan["letdowns"]) + writeback.create_pick_actions(plan["shipments"])
        out = {"wave": wave_id, "held": plan["held"], "letdowns": len(plan["letdowns"]),
               "picks": len(plan["shipments"]), "also": plan["also"]}
        if not req.execute:
            return {**out, "dry_run": True, "actions": writeback.as_rows(actions)}
        writeback.execute(actions, c.snap.location)
        fresh = service.load("bc")  # reads the picks and movements Business Central just created
        adopted = 0
        # a wave is on the floor only once Business Central really created a pick for it; releasing
        # it again only collects what its picks carry that the wave does not have yet
        if any(a.kind == "create_pick" and a.sent for a in actions) or detail.get("state") == "released":
            grp = f"{detail['ship_date'][5:7]}{detail['ship_date'][8:10]}-{detail['carrier']}"
            summary = {k: v for k, v in detail.items() if k not in ("picking", "cartons")}
            adopted = task_engine.adopt_wave(fresh, service.get_store(), wave_id, grp, detail["deadline"],
                                             sorted(set(detail["orders"]) | set(plan["documents"])), summary,
                                             by=req.by)
        made = {k: sum(1 for a in actions if a.kind == k and a.sent) for k in ("create_movement", "create_pick")}
        return {**out, "letdowns": made["create_movement"], "picks_created": made["create_pick"],
                "dry_run": False, "actions": writeback.as_rows(actions), "tasks": adopted}
    try:
        return service.release(c, wave_id, by=req.by)
    except KeyError:
        raise HTTPException(404, f"Wave {wave_id} not found or already released")


# ---- shipments ---------------------------------------------------------------------

@router.get("/shipments")
def shipments() -> dict:
    """Released sales orders not yet on a warehouse shipment, checked against pickable stock."""
    c = service.ctx()
    return c.cached("shipments", lambda: shipment_plan(c))


@router.post("/shipments/create")
def create_shipments(req: ShipmentsRequest) -> dict:
    """Create warehouse shipments, one per group of orders (dry run unless execute)."""
    c = service.ctx()
    waiting = {o.document_no for o in c.snap.pending}
    groups = [[d for d in dict.fromkeys(g) if d in waiting] for g in req.groups]
    groups = [g for g in groups if g]
    if not groups:
        raise HTTPException(400, "None of those orders is waiting for a warehouse shipment")
    if _is_bc():
        from . import writeback

        actions = writeback.shipment_actions(c.snap.location, groups)
        if not req.execute:
            return {"dry_run": True, "actions": writeback.as_rows(actions), "shipments": len(groups),
                    "orders": sum(len(g) for g in groups)}
        writeback.execute(actions, c.snap.location)
        service.load("bc")  # the new shipments are now warehouse demand: Orders, Waves and Replenishment see them
        return {"dry_run": False, "actions": writeback.as_rows(actions),
                "shipments": sum(1 for a in actions if a.sent), "orders": sum(len(g) for g in groups)}
    # demo: the orders simply become warehouse demand for this session
    for n, g in enumerate(groups, start=1):
        no = f"WS-{4000 + len({o.shipment_no for o in c.snap.outbound}) + n}"
        for line in [ln for ln in c.snap.pending if ln.document_no in g]:
            c.snap.pending.remove(line)
            c.snap.outbound.append(line.model_copy(update={"pending": False, "shipment_no": no}))
    c.refresh()
    return {"dry_run": False, "actions": [], "shipments": len(groups), "orders": sum(len(g) for g in groups)}


@router.post("/sandbox/clear")
def sandbox_clear(req: ClearRequest) -> dict:
    """Sandbox only: delete open picks, or warehouse shipments nothing has been picked on, so the
    same orders can be planned again from scratch. Business Central refuses outside a sandbox."""
    c = service.ctx()
    if not _is_bc() or not c.snap.sandbox:
        raise HTTPException(400, "Only available when connected to a Business Central sandbox")
    if req.what not in ("picks", "shipments"):
        raise HTTPException(400, "what must be picks or shipments")
    from . import writeback
    from ..data.bc_client import BCClient

    by = f"locationCode eq '{c.snap.location}'"
    if req.what == "picks":
        nos = sorted(str(r.get("no", "")).strip() for r in BCClient().get_all("taktWhseActivities", filter_=by)
                     if str(r.get("type", "")).strip().lower() == "pick")
    else:
        nos = sorted(str(r.get("no", "")).strip() for r in BCClient().get_all("taktWhseShipments", filter_=by))
    nos = [n for n in nos if n not in set(req.skip)]
    out = {"what": req.what, "found": len(nos), "sample": nos[:8]}
    if not req.execute:
        return {**out, "dry_run": True}
    actions = writeback.delete_actions(req.what, nos[: max(req.limit, 1)])
    writeback.execute(actions, c.snap.location)
    failed = [a for a in actions if not a.sent]
    reasons: dict[str, int] = {}
    for a in failed:
        why = _bc_message(a.response)
        reasons[why] = reasons.get(why, 0) + 1
    remaining = len(nos) - len(actions)  # not tried yet
    if remaining <= 0:
        service.load("bc")  # done: show what is there now
    return {**out, "dry_run": False, "deleted": len(actions) - len(failed), "failed": len(failed),
            "failed_nos": [a.target for a in failed], "reasons": reasons, "remaining": max(remaining, 0)}


def _bc_message(response: str) -> str:
    """Business Central's reason with document numbers masked, so equal reasons count together."""
    import re

    from . import writeback

    text = writeback.reason(response)
    return re.sub(r"\b[A-Z]{2}\d{4,}\b", "…", text)[:160]  # same reason for every document number


# ---- replenishment / slotting / counts -------------------------------------------

@router.get("/replenishment")
def replenishment() -> dict:
    return service.replenishment_view(service.ctx())


@router.post("/replenishment/tasks")
def replenishment_tasks(req: Optional[IdsRequest] = None) -> dict:
    c = service.ctx()
    moves = service.replenishment_view(c)["moves"]
    if req and req.ids:
        moves = [m for m in moves if m["id"] in set(req.ids)]
    created = task_engine.add_moves(c, service.get_store(), moves, kind="replen")
    return {"tasks": len(created)}


@router.post("/replenishment/movements")
def replenishment_movements(req: Optional[IdsRequest] = None) -> dict:
    """Create the proposed let-downs and top-ups as open Business Central movements (dry run
    unless execute), so they can be registered before any pick is created against the stock.
    Demo: the same moves are queued as tasks."""
    req = req or IdsRequest()
    c = service.ctx()
    moves = service.replenishment_view(c)["moves"]
    if req.ids:
        moves = [m for m in moves if m["id"] in set(req.ids)]
    if not _is_bc():
        created = task_engine.add_moves(c, service.get_store(), moves, kind="replen")
        return {"dry_run": False, "actions": [], "created": len(created), "tasks": len(created)}
    from . import writeback

    actions = writeback.movement_actions(moves)
    if not req.execute:
        return {"dry_run": True, "actions": writeback.as_rows(actions), "created": 0}
    return _create_movements(c, actions)


def _create_movements(c, actions: list) -> dict:
    from . import writeback

    before = len(service.get_store().tasks(states=OPEN_STATES, kind="replen"))
    writeback.execute(actions, c.snap.location)
    service.load("bc")  # reads the movements Business Central just created and adopts them as tasks
    after = len(service.get_store().tasks(states=OPEN_STATES, kind="replen"))
    return {"dry_run": False, "actions": writeback.as_rows(actions),
            "created": sum(1 for a in actions if a.sent), "tasks": max(after - before, 0)}


@router.post("/replenishment/limits")
def replenishment_limits(req: Optional[IdsRequest] = None) -> dict:
    """Apply proposed Min./Max. Qty. (ids are 'bin|item')."""
    req = req or IdsRequest()
    c = service.ctx()
    rows = service.replenishment_view(c)["tuning"]
    if req.ids:
        rows = [r for r in rows if f"{r['bin']}|{r['item_no']}" in set(req.ids)]
    return _apply_limits(c, rows, req.execute)


def _apply_limits(c, rows: list[dict], execute: bool) -> dict:
    if _is_bc():
        from . import writeback

        actions = writeback.limit_actions(rows)
        if execute:
            writeback.execute(actions, c.snap.location)
        applied = [a for a in actions if a.sent] if execute else []
        done = {a.target for a in applied}
        rows = [r for r in rows if f"{r['bin']}|{r['item_no']}" in done]
        out = {"dry_run": not execute, "actions": writeback.as_rows(actions)}
    else:
        out = {"dry_run": False, "actions": []}
    if not _is_bc() or execute:
        for r in rows:
            content = c.idx.content(r["bin"], r["item_no"])
            if content is not None:
                content.min_qty, content.max_qty = r["new_min"], r["new_max"]
            if not _is_bc():
                service.get_store().set_override("limits", f"{r['bin']}|{r['item_no']}",
                                                 f"{r['new_min']},{r['new_max']}")
        c.refresh()
    out["applied"] = len(rows) if (not _is_bc() or execute) else 0
    return out


@router.get("/slotting")
def slotting() -> dict:
    c = service.ctx()
    return c.cached("slotting", lambda: slotting_plan(c))


@router.post("/slotting/tasks")
def slotting_tasks(req: Optional[IdsRequest] = None) -> dict:
    """Queue re-slotting moves (ids are item numbers) in their executable order."""
    c = service.ctx()
    moves = slotting()["moves"]
    if req and req.ids:
        moves = [m for m in moves if m["item_no"] in set(req.ids)]
    created = task_engine.add_moves(c, service.get_store(), [m for m in moves if m["qty"] > 0], kind="move")
    return {"tasks": len(created)}


@router.post("/slotting/rankings")
def slotting_rankings(req: Optional[PostRequest] = None) -> dict:
    """Write travel-based Bin Rankings."""
    req = req or PostRequest()
    c = service.ctx()
    rows = slotting()["rankings"]
    if _is_bc():
        from . import writeback

        actions = writeback.ranking_actions(rows)
        if not req.execute:
            return {"dry_run": True, "actions": writeback.as_rows(actions)[:50], "count": len(actions)}
        writeback.execute(actions, c.snap.location)
        done = {a.target for a in actions if a.sent}
        rows = [r for r in rows if r["bin"] in done]
        result = {"dry_run": False, "count": len(actions), "failed": len(actions) - len(done)}
    else:
        result = {"dry_run": False, "count": len(rows), "failed": 0}
    for r in rows:
        if r["bin"] in c.idx.bins:
            c.idx.bins[r["bin"]].ranking = r["proposed"]
        if not _is_bc():
            service.get_store().set_override("ranking", r["bin"], str(r["proposed"]))
    c.refresh()
    result["applied"] = len(rows)
    return result


@router.get("/counts")
def counts() -> dict:
    return service.counts_view(service.ctx())


@router.post("/counts/tasks")
def count_tasks(req: Optional[IdsRequest] = None) -> dict:
    c = service.ctx()
    rows = service.counts_view(c)["today"]
    if req and req.ids:
        rows = [r for r in rows if f"{r['bin']}|{r['item_no']}" in set(req.ids)]
    created = task_engine.add_counts(c, service.get_store(), rows)
    return {"tasks": len(created)}


# ---- labour / dock / cross-dock / production --------------------------------------

@router.get("/labor")
def labor() -> dict:
    return service.labor_view(service.ctx())


@router.get("/dock")
def dock() -> dict:
    c = service.ctx()
    return c.cached("dock", lambda: service.dock_view(c))


@router.put("/dock/appointments/{appt_id}")
def pin_appointment(appt_id: str, req: PinRequest) -> dict:
    c = service.ctx()
    if not any(d.code == req.door for d in c.snap.doors):
        raise HTTPException(400, f"Unknown door {req.door}")
    service.get_store().pin_appointment(appt_id, req.door, req.start)
    c.refresh()
    return dock()


@router.delete("/dock/appointments/{appt_id}")
def unpin_appointment(appt_id: str) -> dict:
    c = service.ctx()
    service.get_store().unpin_appointment(appt_id)
    c.refresh()
    return dock()


@router.get("/crossdock")
def crossdock() -> dict:
    c = service.ctx()
    return c.cached("crossdock", lambda: crossdock_plan(c))


@router.get("/production")
def production() -> dict:
    return service.production_view(service.ctx())


# ---- settings / setup ---------------------------------------------------------------

@router.get("/settings")
def get_settings() -> WarehouseSettings:
    return service.ctx().settings


@router.put("/settings")
def put_settings(req: WarehouseSettings) -> WarehouseSettings:
    return service.update_settings(req)


@router.post("/setup/bins")
def setup_bins(spec: BinSpec) -> dict:
    """Preview a rack of bins with travel-based rankings (import via BC configuration package)."""
    c = service.ctx()
    return generate_bins(spec, existing={b.code for b in c.snap.bins}, layout_cfg=c.settings.layout)


# ---- workers and tasks ----------------------------------------------------------------

@router.get("/workers")
def workers() -> list[dict]:
    return service.workers()


@router.post("/workers")
def upsert_worker(req: WorkerRequest) -> dict:
    return service.get_store().upsert_worker(req.badge.strip(), req.name.strip(), req.role, req.active)


def _worker(badge: str) -> dict:
    w = service.worker(badge.strip())
    if w is None:
        raise HTTPException(404, f"Unknown badge {badge!r}")
    return w


@router.get("/workers/{badge}", dependencies=[Depends(worker_guard)])
def worker(badge: str) -> dict:
    w = _worker(badge)
    store = service.get_store()
    c = service.ctx()
    day = c.today.isoformat() + "T00:00:00"
    done = [t for t in store.tasks(states=DONE_STATES) if t["badge"] == w["badge"] and t["ended_ts"] >= day]
    return {**w, "done_today": len(done), "units_today": sum(t["qty_done"] for t in done)}


@router.get("/tasks")
def list_tasks(state: str = "open") -> dict:
    c = service.ctx()
    store = service.get_store()
    states = {"open": OPEN_STATES, "done": DONE_STATES, "all": ()}.get(state)
    if states is None:
        raise HTTPException(400, "state must be open, done or all")
    rows = store.tasks(states=states)
    if state != "open":
        day = c.today.isoformat() + "T00:00:00"
        rows = [t for t in rows if t["status"] in OPEN_STATES or t["ended_ts"] >= day or not t["posted"]]
    names = {w["badge"]: w["name"] for w in store.workers()}
    for t in rows:
        t["worker"] = names.get(t["badge"], t["badge"])
        t["done_parts"] = part_engine.of(t) if t["status"] in DONE_STATES else []
        t["changes"] = part_engine.changes(t) if t["status"] in DONE_STATES else []
    return {
        "tasks": rows,
        "summary": task_engine.task_summary(c, store),
        "exceptions": store.exceptions(open_only=True),
        "productivity": task_engine.productivity(store, days=1),
    }


@router.get("/tasks/next", dependencies=[Depends(worker_guard)])
def next_task(badge: str) -> dict:
    w = _worker(badge)
    c = service.ctx()
    store = service.get_store()
    t = task_engine.next_task(c, store, w["badge"])
    if t is None:
        return {"task": None, "remaining": 0}
    b = c.idx.bins.get(t["from_bin"])
    t["zone"] = b.zone if b else ""
    content = c.idx.content(t["from_bin"], t["item_no"])
    t["bin_qty"] = content.qty if content else 0.0
    # what the handheld needs to confirm or replace a lot, change the unit, or take from another bin
    t["source"] = part_engine.source_view(c, t, t["from_bin"]) if t["kind"] != "count" else None
    t["other_bins"] = part_engine.other_bins(c, t)
    t["plate_hints"] = plate_work.hints(c, store, t)  # pallets in the bin, whole pallets elsewhere
    left = [x for x in store.tasks(states=OPEN_STATES) if x["badge"] in ("", w["badge"])]
    walk = [x for x in left if x["kind"] == "pick" and x["batch_id"] == t["batch_id"]] if t["kind"] == "pick" else []
    return {"task": t, "remaining": len(left), "walk_remaining": len(walk)}


# ---- receiving ------------------------------------------------------------------------

@router.get("/receiving", dependencies=[Depends(worker_guard)])
def receiving_documents() -> dict:
    """Purchase orders, inbound transfers and sales returns with something to receive, and what
    has been counted but not posted."""
    c = service.ctx()
    store = service.get_store()
    return {"documents": receiving.documents(c, store), "waiting": receiving.waiting(c, store)}


@router.get("/receiving/{document_no}", dependencies=[Depends(worker_guard)])
def receiving_document(document_no: str, source: str = "") -> dict:
    """One order to count. source (purchase | transfer | return) tells two documents with the
    same number apart."""
    found = receiving.document(service.ctx(), service.get_store(), document_no, source)
    if found is None:
        raise HTTPException(404, f"Order {document_no} has nothing to receive here")
    return found


@router.post("/receiving/{document_no}/count", dependencies=[Depends(worker_guard)])
def receiving_count(document_no: str, req: CountRequest, source: str = "") -> dict:
    """Record what was counted for one order line. Nothing is posted yet."""
    _worker(req.badge)
    c = service.ctx()
    store = service.get_store()
    try:
        receiving.add_count(c, store, req.badge.strip(), document_no, req.qty, line_no=req.line_no,
                            item_no=req.item_no, lot=req.lot, serial=req.serial, expiry=req.expiry,
                            source=source, other_lot=req.other_lot, plate_no=req.plate)
    except receiving.ReceivingError as e:
        raise HTTPException(400, str(e))
    _sync_plates_soon()
    return receiving.document(c, store, document_no, source) or {}


@router.delete("/receiving/count/{count_id}", dependencies=[Depends(worker_guard)])
def receiving_uncount(count_id: str) -> dict:
    if not receiving.remove_count(service.get_store(), count_id):
        raise HTTPException(404, "That count is not there, or is already posted")
    _sync_plates_soon()
    return {"deleted": count_id}


@router.post("/receiving/post")
def receiving_post(req: Optional[PostRequest] = None) -> dict:
    """Post the receipts counted on the dock (dry run unless execute). Business Central then
    creates the put-aways, which come back as tasks."""
    req = req or PostRequest()
    c = service.ctx()
    store = service.get_store()
    waiting = receiving.waiting(c, store)
    out = {"documents": len(waiting), "lines": sum(len(d["lines"]) for d in waiting)}
    if not _is_bc():
        if not req.execute:
            return {**out, "dry_run": True, "actions": [
                {"kind": "post_receipt", "target": d["document_no"], "sent": False, "response": "",
                 "detail": f"Receive {d['source_label'].lower()} {d['document_no']}: {len(d['lines'])} lines, "
                           f"{d['qty']:g} units" + "".join(f" — {n}" for n in d["notes"])}
                for d in waiting]}
        return {**out, "dry_run": False, "actions": [], **receiving.post_demo(c, store)}
    from . import writeback

    actions = writeback.receipt_actions(waiting)
    if not req.execute:
        return {**out, "dry_run": True, "actions": writeback.as_rows(actions)}
    before = len(store.tasks(states=OPEN_STATES, kind="putaway"))
    writeback.execute(actions, c.snap.location)
    for a in actions:
        if a.sent:
            receiving.mark_posted(store, a.task_ids)
    service.load("bc")  # the put-aways Business Central created are adopted as tasks
    _sync_plates_soon()
    after = len(store.tasks(states=OPEN_STATES, kind="putaway"))
    return {**out, "dry_run": False, "actions": writeback.as_rows(actions),
            "documents": sum(1 for a in actions if a.sent), "tasks": max(after - before, 0)}


@router.get("/inquiry", dependencies=[Depends(worker_guard)])
def inquiry(code: str) -> dict:
    """Look-up for a scan on the handheld: what is in this bin, where is this item or lot, what
    is on this license plate."""
    found = inquiry_engine.lookup(service.ctx(), service.get_store(), code)
    if found is None:
        raise HTTPException(404, f"{code.strip() or 'That'} is not a bin, an item, a plate or a lot Takt knows")
    return found


# ---- license plates ---------------------------------------------------------------------

def _plate_fail(e: plate_engine.PlateError) -> HTTPException:
    return HTTPException(404 if "not a license plate" in str(e) else 400, str(e))


@router.get("/plates")
def plates(status: str = "", q: str = "") -> dict:
    """Every live plate, where plates and bins disagree, and what Business Central has not seen."""
    out = plate_work.overview(service.ctx(), service.get_store(), status=status, q=q)
    return {**out, "sync_error": _plate_sync["error"], "synced_ts": _plate_sync["ts"]}


@router.post("/plates", dependencies=[Depends(worker_guard)])
def create_plates(req: PlateRequest) -> dict:
    """New plates: one to fill now, or several for a sheet of labels to stick on later."""
    if req.badge.strip():
        _worker(req.badge)
    if not 1 <= req.count <= 200:
        raise HTTPException(400, "Between 1 and 200 plates at a time")
    c = service.ctx()
    store = service.get_store()
    try:
        made = [plate_engine.create(c, store, kind=req.kind, badge=req.badge.strip(),
                                    document_no=req.document_no.strip(), shipping=req.shipping,
                                    source_type="sales" if req.shipping and req.document_no.strip() else "")
                for _ in range(req.count)]
    except plate_engine.PlateError as e:
        raise _plate_fail(e)
    _sync_plates_soon()
    return {"plates": [plate_engine.summary(c, store, p) for p in made]}


def _labels(nos: str) -> list[dict]:
    c = service.ctx()
    store = service.get_store()
    out = [plate_engine.label(c, store, no) for no in nos.split(",") if no.strip()]
    return [x for x in out if x is not None]


@router.get("/plates/labels", dependencies=[Depends(worker_guard)])
def plate_labels(nos: str) -> dict:
    """What the labels of these plates say; the screen draws the barcode."""
    return {"labels": _labels(nos)}


@router.get("/plates/labels.zpl", response_class=PlainTextResponse)
def plate_labels_zpl(nos: str) -> str:
    """The same labels for a Zebra printer (4 x 6 inch at 203 dpi). An SSCC prints as GS1-128."""
    out = []
    for x in _labels(nos):
        code = f">;>8{x['barcode'][1:3]}{x['no']}" if x["sscc"] else f">:{x['no']}"
        rows = [f"{r['item_no']}  {r['qty']:g} {r['uom']}" + (f"  lot {r['lot']}" if r["lot"] else "")
                + (f"  sn {r['serial']}" if r["serial"] else "") for r in x["rows"][:8]]
        if x["more"]:
            rows.append(f"and {x['more']} more")
        body = "".join(f"^FO40,{560 + 44 * n}^A0N,34,34^FD{r}^FS" for n, r in enumerate(rows))
        head = x["ship_to"] or (f"Bin {x['bin']}" if x["bin"] else "")
        out.append(
            "^XA^CI28^PW812^LL1218"
            f"^FO40,40^A0N,48,48^FD{x['kind'].upper()}^FS"
            f"^FO40,100^A0N,90,90^FD{x['no'] if not x['sscc'] else x['no'][-9:]}^FS"
            f"^FO40,210^A0N,40,40^FD{head}^FS"
            f"^FO40,260^A0N,34,34^FD{x['document_no']} {x['ship_to_city']}^FS"
            f"^FO60,320^BY3^BCN,160,N,N,N^FD{code}^FS"
            f"^FO40,500^A0N,34,34^FD{x['human']}^FS"
            f"{body}^XZ")
    return "\n".join(out)


@router.get("/plates/{no}", dependencies=[Depends(worker_guard)])
def plate_detail(no: str) -> dict:
    found = inquiry_engine.plate(service.ctx(), service.get_store(), no)
    if found is None:
        raise HTTPException(404, f"{no.strip() or 'That'} is not a license plate Takt knows")
    return found


@router.post("/plates/{no}/move", dependencies=[Depends(worker_guard)])
def move_plate(no: str, req: PlateMoveRequest) -> dict:
    """Move a plate and everything on it to another bin. The put-away lines that cover it are
    confirmed, and the rest becomes Takt moves; all of it is registered with the other work."""
    _worker(req.badge)
    try:
        out = plate_work.move(service.ctx(), service.get_store(), no, req.to_bin, req.badge.strip())
    except plate_engine.PlateError as e:
        raise _plate_fail(e)
    except task_engine.TaskError as e:
        raise _fail(e)
    _sync_plates_soon()
    return out


@router.post("/plates/{no}/nest", dependencies=[Depends(worker_guard)])
def nest_plate(no: str, req: PlateNestRequest) -> dict:
    """Stand a plate on another (a carton on a pallet), or take it off with a blank parent."""
    store = service.get_store()
    try:
        plate_engine.nest(store, no, req.parent, badge=req.badge.strip())
    except plate_engine.PlateError as e:
        raise _plate_fail(e)
    _sync_plates_soon()
    return plate_detail(no)


@router.post("/plates/{no}/close", dependencies=[Depends(worker_guard)])
def close_plate(no: str, req: BadgeRequest) -> dict:
    """Stop using a plate. What was on it stays in the bin as loose stock."""
    store = service.get_store()
    try:
        plate = plate_engine.need(store, no)
        if plate["status"] == "open":
            raise plate_engine.PlateError(f"Plate {plate['no']} has counts that are not posted: remove those first")
        if store.plates(parent=plate["no"]):
            raise plate_engine.PlateError(f"Plates stand on {plate['no']}: take them off first")
    except plate_engine.PlateError as e:
        raise _plate_fail(e)
    plate_engine.close(store, plate["no"], badge=req.badge.strip(), note=req.reason or "closed by hand")
    _sync_plates_soon()
    return plate_detail(plate["no"])


@router.post("/plates/{no}/ship")
def ship_plate(no: str, req: Optional[BadgeRequest] = None) -> dict:
    """Mark a staged plate as gone with its order. Takt does this itself once Business Central
    has posted the shipment; this is for the demo and for putting a plate right by hand."""
    store = service.get_store()
    try:
        plate = plate_engine.need(store, no)
        if plate["status"] != "staged":
            raise plate_engine.PlateError(f"Plate {plate['no']} is {plate['status']}, not staged for an order")
    except plate_engine.PlateError as e:
        raise _plate_fail(e)
    plate_work.ship(store, plate["no"], badge=req.badge.strip() if req else "", note="marked shipped by hand")
    _sync_plates_soon()
    return plate_detail(plate["no"])


@router.post("/plates/count")
def count_plate_bin(req: PlateCountRequest) -> dict:
    """Queue a count of a bin whose plates hold more than the bin does. Counting it by plate
    puts plates and bin right together."""
    c = service.ctx()
    if req.bin not in c.idx.bins:
        raise HTTPException(404, f"{req.bin} is not a bin")
    made = task_engine.add_counts(c, service.get_store(), [{
        "bin": req.bin, "item_no": req.item_no, "reason": "Plates hold more than the bin does"}], urgent=True)
    return {"tasks": len(made)}


@router.post("/plates/sync")
def sync_plates() -> dict:
    """Send the plates Business Central has not seen yet, now."""
    if not _is_bc():
        return {"sent": 0, "left": 0, "error": "", "note": "Demo warehouse — there is no Business Central to mirror to."}
    return _sync_plates_now()


@router.get("/tasks/{task_id}/source", dependencies=[Depends(worker_guard)])
def task_source(task_id: str, bin: str) -> dict:
    """Can this task's item be taken from another bin? The free quantity, units and lots there,
    or the reason it cannot."""
    t = service.get_store().task(task_id)
    if t is None:
        raise HTTPException(404, "Task not found")
    try:
        return part_engine.source_view(service.ctx(), t, bin)
    except part_engine.PartError as e:
        raise HTTPException(400, str(e))


@router.post("/tasks/{task_id}/start", dependencies=[Depends(worker_guard)])
def start_task(task_id: str, req: BadgeRequest) -> dict:
    _worker(req.badge)
    try:
        return task_engine.start_task(service.get_store(), task_id, req.badge.strip())
    except task_engine.TaskError as e:
        raise _fail(e)


@router.post("/tasks/{task_id}/confirm", dependencies=[Depends(worker_guard)])
def confirm_task(task_id: str, req: ConfirmRequest) -> dict:
    _worker(req.badge)
    try:
        return task_engine.confirm_task(
            service.ctx(), service.get_store(), task_id, req.badge.strip(), req.qty,
            bin_code=req.bin, to_bin=req.to_bin, item_no=req.item_no,
            parts=[p.model_dump() for p in req.parts] or None,
            into_plate=req.into_plate, plates=req.plates,
        )
    except task_engine.TaskError as e:
        raise _fail(e)
    finally:
        _sync_plates_soon()


@router.post("/tasks/{task_id}/skip", dependencies=[Depends(worker_guard)])
def skip_task(task_id: str, req: BadgeRequest) -> dict:
    _worker(req.badge)
    try:
        return task_engine.skip_task(service.get_store(), task_id, req.badge.strip(), req.reason)
    except task_engine.TaskError as e:
        raise _fail(e)


@router.post("/tasks/sync")
def sync_tasks() -> dict:
    """Adopt open Business Central picks, put-aways and movements as tasks."""
    return {"tasks": task_engine.sync_activities(service.ctx(), service.get_store())}


@router.post("/tasks/post")
def post_tasks(req: Optional[PostRequest] = None) -> dict:
    """Register confirmed work in Business Central (dry run unless execute)."""
    req = req or PostRequest()
    store = service.get_store()
    pending = [t for t in store.tasks(states=DONE_STATES) if not t["posted"]]
    if not _is_bc():
        return {"dry_run": True, "pending": len(pending), "actions": [],
                "note": "Demo warehouse — nothing to register in Business Central."}
    from . import writeback
    from .store import now_ts

    actions = writeback.task_actions(pending)
    if req.execute:
        writeback.execute(actions, service.ctx().snap.location)
        # a task done in parts can take several actions: it is registered when all of them are
        failed = {task_id for a in actions if not a.sent for task_id in a.task_ids}
        for task_id in {task_id for a in actions if a.sent for task_id in a.task_ids} - failed:
            store.update_task(task_id, posted=1, posted_ts=now_ts())
        service.load("bc")
    return {"dry_run": not req.execute, "pending": len(pending), "actions": writeback.as_rows(actions)}


# ---- AI -----------------------------------------------------------------------------

@router.post("/ai/ask")
def ai_ask(req: Optional[AskRequest] = None) -> dict:
    """Briefing or free question. Falls back to the built-in briefing without Azure AI."""
    import json

    c = service.ctx()
    question = (req.question if req else "").strip()
    if not foundry.ai_available():
        return {"answer": service.builtin_briefing(c), "ai": False}
    facts = json.dumps(service.briefing_context(c), default=str)
    ask = question or ("Give the shift-start briefing: what will not ship today and why, what to do "
                       "first, and any risk to cut-offs, production staging or labour this week.")
    return {"answer": foundry.complete(_AI_SYSTEM, f"{ask}\n\nFACTS:\n{facts}"), "ai": True}
