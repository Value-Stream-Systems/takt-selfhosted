"""Warehouse service: holds the loaded snapshot and assembles the views the
API serves. One snapshot at a time (single-site tool, like the scheduler state).
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Callable, Optional

from ..models import ScheduleResult, SchedulingProblem
from . import plate_work
from . import plates as plate_engine
from . import receiving
from . import tasks as task_engine
from .availability import order_rows
from .cartonize import cartonize_documents
from .context import Ctx
from .counting import count_plan
from .crossdock import crossdock_plan
from .demo import build_demo_snapshot
from .dock import schedule_dock
from .health import health_report
from .labor import labor_plan
from .production import apply_schedule, material_reality, output_forecast, staging_plan
from .replenishment import replenishment_plan
from .settings import WarehouseSettings, load_settings, save_settings
from .slotting import abc_classes, slotting_plan
from .store import DONE_STATES, OPEN_STATES, WarehouseStore
from .waves import Wave, plan_waves, summary as wave_summary

_ctx: Optional[Ctx] = None
_notice = ""  # why the demo is showing although Business Central is configured
_store: Optional[WarehouseStore] = None
_schedule: Callable[[], tuple[Optional[SchedulingProblem], Optional[ScheduleResult]]] = lambda: (None, None)


def configure(
    schedule_provider: Optional[Callable[[], tuple[Optional[SchedulingProblem], Optional[ScheduleResult]]]] = None,
    store: Optional[WarehouseStore] = None,
) -> None:
    """Wire in the scheduler state and (for tests) a store. Drops any loaded snapshot."""
    global _schedule, _store, _ctx
    if schedule_provider is not None:
        _schedule = schedule_provider
    _store = store
    _ctx = None


def get_store() -> WarehouseStore:
    global _store
    if _store is None:
        _store = WarehouseStore()
    return _store


def bc_available() -> bool:
    from ..data import bc_client

    return bc_client.configured()


def load(source: str = "auto", reset: bool = False, as_of: Optional[datetime] = None) -> Ctx:
    """(Re)load the warehouse. source: auto | demo | bc."""
    global _ctx, _notice
    settings = load_settings()
    store = get_store()
    auto = source == "auto"
    if auto:
        source = "bc" if bc_available() else "demo"
    _notice = ""
    snap = None
    if source == "bc":
        from .bc_source import load_bc_snapshot

        try:
            snap = load_bc_snapshot(settings=settings)
        except Exception as e:  # connector too old, no bin location, BC unreachable
            if not auto:
                raise RuntimeError(f"Business Central warehouse load failed: {e}") from e
            _notice = (f"Business Central warehouse data could not be loaded ({str(e)[:240]}). "
                       "Showing the demo warehouse. Takt Warehouse needs Takt Connector 1.0.0.12 or later.")
            source = "demo"
    if snap is not None:
        problem, result = _schedule()
        if problem is not None and result is not None:
            apply_schedule(snap.outbound, problem, result)  # components due when the operation really starts
    else:
        snap = build_demo_snapshot(as_of=as_of)
    if reset:
        store.reset_work()
    sync_roster(store, snap)
    ctx = Ctx(snap, settings)
    if snap.source != "bc":
        receiving.apply_posted(ctx, store)  # the demo forgets what was received on every reload
    task_engine.replay(ctx, store)
    task_engine.sync_activities(ctx, store)
    if snap.source == "bc" and store.plate_count() == 0:
        _restore_plates(store, snap.location)
    plate_work.after_load(ctx, store)
    _ctx = ctx
    return ctx


def _restore_plates(store: WarehouseStore, location: str) -> None:
    """A new or restored Takt store has no license plates: take them from Business Central,
    where Takt mirrors them. Without the tables (an older connector) there is nothing to take."""
    from ..data.bc_client import BCClient

    try:
        bc = BCClient()
        plates = bc.get_all("taktLicensePlates", filter_=f"locationCode eq '{location}'")
        nos = {str(p.get("no") or "").strip() for p in plates}
        lines = [r for r in bc.get_all("taktLicensePlateLines") if str(r.get("plateNo") or "").strip() in nos]
        plate_work.import_rows(store, plates, lines)
    except Exception:
        return


def ctx() -> Ctx:
    return _ctx if _ctx is not None else load("auto")


def notice() -> str:
    return _notice


def sync_roster(store: WarehouseStore, snap) -> int:
    """The roster starts as the warehouse employees of the location. On Business Central data
    an employee added there later joins it at the next load. Nobody already on the roster is
    touched: a name changed in Takt, or a worker switched off there, stays as it was set."""
    known = store.worker_badges()
    if known and snap.source != "bc":
        return 0
    added = 0
    for w in snap.workers:
        if w.badge not in known:
            store.upsert_worker(w.badge, w.name, w.role)
            added += 1
    return added


def workers() -> list[dict]:
    ctx()  # the roster is seeded when the warehouse first loads
    return get_store().workers()


def worker(badge: str) -> Optional[dict]:
    ctx()
    return get_store().worker(badge)


def update_settings(new: WarehouseSettings) -> WarehouseSettings:
    """Persist settings and re-derive the layout on the loaded snapshot."""
    global _ctx
    save_settings(new)
    if _ctx is not None:
        fresh = Ctx(_ctx.snap, new)
        fresh.incoming = _ctx.incoming
        _ctx = fresh
    return new


# ---- waves -----------------------------------------------------------------------

def _day_start(c: Ctx) -> str:
    return c.today.isoformat() + "T00:00:00"


def planned_waves(c: Ctx) -> list[Wave]:
    return c.cached("waves", lambda: plan_waves(c, get_store().wave_counts(since=_day_start(c))))


def waves_view(c: Ctx) -> dict:
    store = get_store()
    planned = planned_waves(c)
    rows = [w.to_dict(c) for w in planned]
    tasks = store.tasks(since=_day_start(c), kind="pick")
    for rec in store.waves(since=_day_start(c)):
        mine = [t for t in tasks if t["wave_id"] == rec["id"]]
        done = sum(1 for t in mine if t["status"] in DONE_STATES)
        row = dict(rec["payload"])
        row.update({
            "state": "done" if mine and done == len(mine) else "released",
            "released_ts": rec["released_ts"],
            "tasks": len(mine),
            "tasks_done": done,
            "short": sum(1 for t in mine if t["status"] == "short"),
            "pickers_on": len({t["badge"] for t in mine if t["status"] == "active"}),
        })
        rows.append(row)
    # planned waves keep the order they should be released in; released ones sit among them by time
    place = {w.id: n for n, w in enumerate(planned)}
    rows.sort(key=lambda r: (r["deadline"], place.get(r["id"], -1), r["id"]))
    return {"waves": rows, "summary": wave_summary(c, planned), "group": c.settings.wave_group}


def wave_detail(c: Ctx, wave_id: str) -> Optional[dict]:
    for w in planned_waves(c):
        if w.id == wave_id:
            out = w.to_dict(c, detail=True)
            out["cartons"] = cartonize_documents(c, w.documents)
            return out
    for rec in get_store().waves(since=_day_start(c)):
        if rec["id"] == wave_id:
            out = dict(rec["payload"])
            out["state"] = "released"
            tasks = [t for t in get_store().tasks(since=_day_start(c), kind="pick") if t["wave_id"] == wave_id]
            batches: dict[str, dict] = {}
            for t in sorted(tasks, key=lambda t: (t["batch_id"], t["seq"])):
                b = batches.setdefault(t["batch_id"], {"id": t["batch_id"], "stops": [], "route": [], "orders": []})
                b["stops"].append({
                    "seq": t["seq"], "bin": t["from_bin"], "item_no": t["item_no"],
                    "description": t["description"], "qty": t["qty"], "document_no": t["document_no"],
                    "line_no": t["line_no"], "tote": t["tote"], "to_bin": t["to_bin"],
                    "status": t["status"], "badge": t["badge"],
                })
                if t["from_bin"] not in b["route"]:
                    b["route"].append(t["from_bin"])
                if not any(o["document_no"] == t["document_no"] for o in b["orders"]):
                    b["orders"].append({"document_no": t["document_no"], "tote": t["tote"]})
            for b in batches.values():
                b["distance_m"] = round(c.layout.route_length(b["route"]), 1)
            out["picking"] = {"batches": list(batches.values())}
            out["cartons"] = cartonize_documents(c, out.get("orders", []))
            return out
    return None


def release(c: Ctx, wave_id: str, by: str = "") -> dict:
    wave = next((w for w in planned_waves(c) if w.id == wave_id), None)
    if wave is None:
        raise KeyError(wave_id)
    created = task_engine.release_wave(c, get_store(), wave, by=by)
    return {"wave": wave_id, "tasks": len(created)}


def release_plan(c: Ctx, documents: list[str]) -> dict:
    """What releasing these orders means in Business Central.

    A pick is only created for a shipment when the pick bins can cover it. A shipment with a
    line whose stock is still in reserve is held: its let-downs are created as movements first,
    and it comes back in the release plan once they are registered. Creating the pick now would
    put a pick line with no bin on the shipment, or a pick against a reserve bin that then
    cannot be brought down whole.

    Business Central picks a shipment as a whole, so every order on it counts, including one
    that only shares the shipment with an order asked for here."""
    wanted = set(documents)
    ships = {ls.line.shipment_no for o in c.alloc.orders if o.document_no in wanted
             for ls in o.lines if ls.line.shipment_no}
    waiting: dict[str, set[str]] = {}  # shipment -> items still in reserve
    orders_on: dict[str, set[str]] = {}
    to_pick: set[str] = set()  # shipments with something no pick has been created for yet
    for o in c.alloc.orders:
        for ls in o.lines:
            ship = ls.line.shipment_no
            if ship not in ships:
                continue
            orders_on.setdefault(ship, set()).add(o.document_no)
            if ls.line.to_plan > 0:
                to_pick.add(ship)
            if any(r.code == "bulk" for r in ls.reasons):
                waiting.setdefault(ship, set()).add(ls.line.item_no)
    items = {i for s in waiting.values() for i in s}
    letdowns = [m for m in replenishment_view(c)["moves"] if m["item_no"] in items and m["urgency"] == "urgent"]
    on_the_way = {t["item_no"] for t in get_store().tasks(states=OPEN_STATES, kind="replen")}
    free = sorted(s for s in ships if s not in waiting)
    return {
        "shipments": [s for s in free if s in to_pick],
        "documents": sorted({d for s in free for d in orders_on[s]}),
        "also": sorted({d for s in free for d in orders_on[s]} - wanted),
        "letdowns": letdowns,
        "held": [{"shipment": s, "order": ", ".join(sorted(orders_on[s] & wanted) or sorted(orders_on[s])),
                  "waiting_on": sorted(waiting[s]), "letdowns_open": sorted(waiting[s] & on_the_way)}
                 for s in sorted(waiting)],
    }


# ---- plans that need the store -----------------------------------------------------

def replenishment_view(c: Ctx) -> dict:
    plan = c.cached("replen", lambda: replenishment_plan(c))
    queued = [t for t in get_store().tasks(states=OPEN_STATES, kind="replen")]
    return {**plan, "queued": len(queued)}


def counts_view(c: Ctx) -> dict:
    queued = {(t["from_bin"], t["item_no"]) for t in get_store().tasks(states=OPEN_STATES, kind="count")}
    return count_plan(c, queued)


def labor_view(c: Ctx) -> dict:
    store = get_store()
    problem, result = _schedule()
    waves = planned_waves(c)
    lines = sum(w.picking.get("lines", 0) for w in waves)
    metres = sum(w.picking.get("distance_m", 0.0) for w in waves) / lines if lines else None
    return labor_plan(
        c,
        observed=task_engine.observed_standards(store),
        productivity=task_engine.productivity(store),
        output=output_forecast(problem, result, start=c.now) if c.snap.source == "bc" else None,
        metres_per_pick_line=metres,
    )


def dock_view(c: Ctx) -> dict:
    return schedule_dock(c, pins=get_store().pinned_appointments())


def production_view(c: Ctx) -> dict:
    problem, _result = _schedule()
    out = staging_plan(c)
    out["material_reality"] = material_reality(problem, c) if c.snap.source == "bc" else []
    return out


# ---- map ---------------------------------------------------------------------------

def map_view(c: Ctx) -> dict:
    idx = c.idx
    abc = abc_classes(c)
    today = c.today
    bins = []
    for b in c.snap.bins:
        rows = [x for x in idx.by_bin.get(b.code, []) if x.qty > 0 or x.fixed]
        cube = sum(x.qty * (idx.items[x.item_no].unit_cubage if x.item_no in idx.items else 0.0) for x in rows)
        picks = sum(c.velocity[x.item_no].picks for x in rows if x.item_no in c.velocity and x.fixed)
        ages = [(today - x.last_inbound).days for x in rows if x.qty > 0 and x.last_inbound]
        bins.append({
            "code": b.code, "zone": b.zone, "role": idx.role(b.code), "racked": b.racked,
            "aisle": b.aisle, "bay": b.bay, "level": b.level, "position": b.position, "x": round(b.x, 2), "y": round(b.y, 2),
            "ranking": b.ranking,
            "qty": sum(x.qty for x in rows),
            "fill": round(min(cube / b.max_cubage, 1.0), 2) if b.max_cubage > 0 and cube > 0
            else (0.5 if any(x.qty > 0 for x in rows) else 0.0),
            "picks": picks,
            "age": max(ages) if ages else None,
            "below_min": any(x.fixed and x.max_qty > 0 and x.qty < x.min_qty for x in rows),
            "hold": any(x.hold for x in rows),
            "cost": round(c.layout.pick_cost(b.code), 1) if b.racked else 0.0,
            "items": [{"item_no": x.item_no, "description": idx.item_desc(x.item_no), "qty": x.qty,
                       "fixed": x.fixed, "min": x.min_qty, "max": x.max_qty,
                       "abc": abc.get(x.item_no, "")} for x in rows],
        })
    used = sum(1 for b in bins if b["racked"] and b["qty"] > 0)
    racked = sum(1 for b in bins if b["racked"])
    return {
        "layout": c.layout.dims(),
        "bins": bins,
        "summary": {
            "rack_bins": racked,
            "in_use": used,
            "occupancy_pct": round(100 * used / racked) if racked else 0,
            "max_picks": max((b["picks"] for b in bins), default=0),
        },
    }


# ---- overview ----------------------------------------------------------------------

def overview(c: Ctx) -> dict:
    store = get_store()
    rows = order_rows(c.alloc, c.idx)
    today_iso = c.today.isoformat()
    due = [r for r in rows if r["ship_date"] <= today_iso and r["source_type"] != "production"]
    by_status = {s: sum(1 for r in due if r["status"] == s) for s in ("ready", "partial", "blocked", "released")}
    health = c.cached("health", lambda: health_report(c))
    waves = planned_waves(c)
    wsum = wave_summary(c, waves)
    replen = replenishment_view(c)
    slot = c.cached("slotting", lambda: slotting_plan(c))
    cross = c.cached("crossdock", lambda: crossdock_plan(c))
    stage = staging_plan(c)
    tsum = task_engine.task_summary(c, store)
    dock_stock = [x for x in c.snap.contents if x.qty > 0 and c.idx.role(x.bin) == "receive"]
    oldest = max(((c.today - x.last_inbound).days for x in dock_stock if x.last_inbound), default=0)
    lines_today = [d for r in due for d in r["detail"]]
    to_plan = [d for d in lines_today if d["qty"] > 0]
    fill = (100 * sum(1 for d in to_plan if d["short"] <= 1e-6) / len(to_plan)) if to_plan else 100.0
    at_risk_value = sum(r["amount"] for r in due if r["status"] in ("partial", "blocked"))

    alerts: list[dict] = []

    def alert(severity: str, text: str, tab: str) -> None:
        alerts.append({"severity": severity, "text": text, "tab": tab})

    if wsum["late"]:
        alert("high", f"{wsum['late']} wave{'s' if wsum['late'] != 1 else ''} will miss the carrier cut-off at the current pace", "waves")
    if stage["summary"]["short"]:
        alert("high", f"{stage['summary']['short']} production order{'s' if stage['summary']['short'] != 1 else ''} cannot be fully staged", "production")
    if replen["summary"]["urgent"]:
        n = replen["summary"]["urgent_items"]
        alert("high", f"{n} item{'s' if n != 1 else ''} must be moved from reserve to a pick bin before orders "
                      f"can be picked ({replen['summary']['orders_unlocked']} orders waiting)", "replenishment")
    if by_status["blocked"] or by_status["partial"]:
        alert("medium", f"{by_status['blocked'] + by_status['partial']} orders due today cannot ship in full "
                        f"(${at_risk_value:,.0f})", "orders")
    if dock_stock:
        alert("medium" if oldest < 2 else "high",
              f"{len(dock_stock)} lines on the receiving dock, oldest {oldest} day{'s' if oldest != 1 else ''}", "tasks")
    if cross["summary"]["opportunities"]:
        alert("low", f"{cross['summary']['opportunities']} cross-dock opportunities cover "
                     f"{cross['summary']['orders']} waiting orders", "crossdock")
    if wsum["at_risk"]:
        alert("medium", f"{wsum['at_risk']} wave{'s' if wsum['at_risk'] != 1 else ''} with less than 30 minutes to spare", "waves")
    if tsum["exceptions"]:
        alert("medium", f"{tsum['exceptions']} open exceptions from the floor", "tasks")
    waiting_orders = {o.document_no for o in c.snap.pending}
    if waiting_orders:
        n = len(waiting_orders)
        alert("low", f"{n} released order{'s' if n != 1 else ''} {'are' if n != 1 else 'is'} waiting for a "
                     f"warehouse shipment (${sum(o.amount for o in c.snap.pending):,.0f})", "shipments")
    stuck = task_engine.undirectable(c)
    if stuck["no_bin"]:
        n = stuck["no_bin"]
        alert("medium", f"{n} pick line{'s' if n != 1 else ''} in Business Central {'have' if n != 1 else 'has'} "
                        "no bin: stock was not found when the pick was created, so nobody can be sent for "
                        f"{'them' if n != 1 else 'it'}", "tasks")
    if stuck["no_place"]:
        n = stuck["no_place"]
        alert("low", f"{n} pick line{'s' if n != 1 else ''} in Business Central {'have' if n != 1 else 'has'} "
                     "lost the place line and cannot be registered", "tasks")
    if health["counts"]["high"]:
        alert("medium", f"{health['counts']['high']} high-severity setup problems", "health")
    if slot["summary"]["saved_pct"] >= 10:
        alert("low", f"Re-slotting {len(slot['moves'])} items would cut pick travel by "
                     f"{slot['summary']['saved_pct']:.0f}%", "slotting")
    plate_drift = plate_engine.drift(c, get_store())
    if plate_drift:
        alert("medium", f"{len(plate_drift)} bin{'s hold' if len(plate_drift) != 1 else ' holds'} less than the "
                        "license plates in it say", "plates")
    order = {"high": 0, "medium": 1, "low": 2}
    alerts.sort(key=lambda a: order[a["severity"]])

    return {
        "as_of": c.now.isoformat(),
        "location": c.snap.location,
        "source": c.snap.source,
        "orders": {**by_status, "due": len(due), "total": len(rows), "at_risk_value": round(at_risk_value)},
        "lines": {"today": len(to_plan), "fill_pct": round(fill, 1),
                  "units": sum(d["qty"] for d in to_plan)},
        "waves": wsum,
        "replenishment": replen["summary"],
        "slotting": slot["summary"],
        "crossdock": cross["summary"],
        "staging": stage["summary"],
        "tasks": tsum,
        "dock": {"lines": len(dock_stock), "oldest_days": oldest},
        "picks_undirectable": stuck,
        "shipments": {"orders": len(waiting_orders), "amount": round(sum(o.amount for o in c.snap.pending))},
        "health": {"score": health["score"], **health["counts"]},
        "plates": {"drift": len(plate_drift), "live": len(get_store().plates(statuses=plate_engine.LIVE))},
        "alerts": alerts,
    }


def board(c: Ctx) -> dict:
    """Everything with a clock time today, on one timeline."""
    lanes: list[dict] = []
    dock = c.cached("dock", lambda: dock_view(c))
    today = c.today.isoformat()
    for d in dock["doors"]:
        lanes.append({
            "id": f"door-{d['code']}", "group": "Dock doors", "label": f"Door {d['code']}",
            "hint": {"in": "inbound", "out": "outbound", "both": "shared"}[d["direction"]],
            "bars": [{
                "id": a["id"], "start": a["start"], "end": a["end"], "kind": a["direction"],
                "label": a["label"], "detail": f"{a['lines']} lines · {a['why'] or a['party']}",
                "issue": a["issue"], "tab": "dock",
            } for a in dock["appointments"] if a["door"] == d["code"] and a["day"] == today and a["start"]],
        })
    wave_rows = waves_view(c)["waves"]
    lane: dict[str, dict] = {}
    for w in wave_rows:
        if w["deadline"][:10] != today:
            continue
        name = ("Production staging" if w["kind"] == "production"
                else "By customer" if c.settings.wave_group == "customer" else w["carrier"])
        ln = lane.setdefault(name, {
            "id": f"wave-{name}", "group": "Picking", "label": name,
            "hint": "", "bars": [], "markers": [],
        })
        ln["bars"].append({
            "id": w["id"], "start": w["start"], "end": w["finish"],
            "kind": "released" if w["state"] != "planned" else w["status"],
            "label": w["id"], "detail": f"{w['lines']} lines · {w['order_count']} orders · {w['minutes']:.0f} min",
            "issue": "Misses the cut-off" if w["status"] == "late" and w["state"] == "planned" else "",
            "tab": "waves",
        })
        if not any(m["at"] == w["cutoff"] for m in ln["markers"]):
            ln["markers"].append({"at": w["cutoff"],
                                  "label": "starts" if w["kind"] == "production" else "cut-off"})
    lanes += [lane[k] for k in sorted(lane, key=lambda k: (k == "Production staging", k))]
    start = datetime.combine(c.today, datetime.min.time()) + timedelta(hours=6)
    return {
        "now": c.now.isoformat(),
        "start": start.isoformat(),
        "end": (start + timedelta(hours=13)).isoformat(),
        "lanes": lanes,
    }


# ---- briefing ----------------------------------------------------------------------

def briefing_context(c: Ctx) -> dict:
    """Compact facts for the AI (and for the built-in briefing when AI is off)."""
    ov = overview(c)
    rows = order_rows(c.alloc, c.idx)
    stuck = [r for r in rows if r["status"] in ("blocked", "partial") and r["ship_date"] <= c.today.isoformat()]
    return {
        "overview": ov,
        "orders_not_shipping_in_full": [
            {"order": r["document_no"], "customer": r["customer"], "carrier": r["carrier"],
             "value": r["amount"], "status": r["status"], "reason": r["top_reason"]}
            for r in sorted(stuck, key=lambda r: -r["amount"])[:25]
        ],
        "urgent_replenishment": [
            {"item": m["item_no"], "from": m["from_bin"], "to": m["to_bin"], "qty": m["qty"],
             "orders_waiting": m["orders"], "needed_by": m["needed_by"]}
            for m in replenishment_view(c)["moves"] if m["urgency"] == "urgent"
        ][:20],
        "setup_problems": [
            {"severity": k["severity"], "problem": k["title"], "count": k["count"], "fix": k["fix"]}
            for k in c.cached("health", lambda: health_report(c))["checks"]
        ],
        "labor": labor_view(c)["headline"],
    }


def builtin_briefing(c: Ctx) -> str:
    ov = overview(c)
    o = ov["orders"]
    lines = [
        f"{c.snap.location} — {c.now:%A %d %B, %H:%M}",
        "",
        f"Orders due today: {o['due']} — {o['ready']} ready, {o['partial']} partial, {o['blocked']} blocked"
        + (f", {o['released']} already released" if o["released"] else "") + ".",
        f"Line fill from pickable stock: {ov['lines']['fill_pct']:.0f}%.",
    ]
    if ov["alerts"]:
        lines += ["", "What needs attention:"]
        lines += [f"  • {a['text']}" for a in ov["alerts"]]
    labour = labor_view(c)["headline"]
    if labour:
        lines += ["", f"Labour: {labour}"]
    return "\n".join(lines)
