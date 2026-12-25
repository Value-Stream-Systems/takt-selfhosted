"""Directed work: tasks for the handheld, a next-best-task queue with
interleaving, and the bookkeeping that keeps the planning snapshot in step
with what workers have confirmed.

Business Central records a pick when the whole document is registered. Takt
records each confirmation with who and when, which is what labour standards,
interleaving and short-pick handling need. Confirmed work is registered in
Business Central afterwards through the connector.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from typing import Optional

from . import parts as part_engine
from . import plates as plate_engine
from .context import Ctx
from .models import BinContent, LotStock, OutboundLine
from .picking import Stop, batch_stops
from .store import DONE_STATES, ISO, OPEN_STATES, WarehouseStore, now_ts
from .waves import Wave

P_URGENT, P_PICK, P_PUTAWAY, P_REPLEN, P_MOVE, P_COUNT = 1, 2, 3, 4, 5, 6
_MOVE_KINDS = ("putaway", "replen", "move")
_INTERLEAVE_SLACK_MINUTES = 20


class TaskError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


# ---- snapshot bookkeeping ------------------------------------------------------

def _content(ctx: Ctx, bin_code: str, item_no: str, create: bool = False) -> Optional[BinContent]:
    c = ctx.idx.content(bin_code, item_no)
    if c is None and create and bin_code:
        c = BinContent(bin=bin_code, item_no=item_no)
        ctx.snap.contents.append(c)
        ctx.idx.by_bin.setdefault(bin_code, []).append(c)
        ctx.idx.by_item.setdefault(item_no, []).append(c)
    return c


def _line(ctx: Ctx, task: dict) -> Optional[OutboundLine]:
    for o in ctx.snap.outbound:
        if o.document_no == task["document_no"] and o.line_no == task["line_no"]:
            return o
    return None


def _bc_owned(ctx: Ctx, task: dict) -> bool:
    """A task backed by a BC activity line: BC's own pick quantities already reserve it."""
    return bool(task["bc_no"]) and ctx.snap.source == "bc"


def reserve(ctx: Ctx, task: dict, sign: float = 1.0) -> None:
    """Hold (or with sign=-1 release) the stock an open task is going to move."""
    kind, qty = task["kind"], task["qty"] * sign
    if kind == "count":
        return
    if not _bc_owned(ctx, task):
        src = _content(ctx, task["from_bin"], task["item_no"])
        if src is not None:
            src.pick_qty = max(src.pick_qty + qty, 0.0)
        if kind == "pick":
            line = _line(ctx, task)
            if line is not None:
                line.qty_on_pick = max(line.qty_on_pick + qty, 0.0)
    if kind in _MOVE_KINDS:
        key = (task["to_bin"], task["item_no"])
        ctx.incoming[key] = max(ctx.incoming.get(key, 0.0) + qty, 0.0)


def apply_done(ctx: Ctx, task: dict) -> None:
    """Move the confirmed quantity in the snapshot."""
    kind, done, item = task["kind"], task["qty_done"], task["item_no"]
    if kind == "count":
        c = _content(ctx, task["from_bin"], item, create=done > 0)
        if c is not None:
            c.qty, c.hold = done, ""
            c.loose = min(c.loose, c.qty)
        if part_engine.tracking(ctx, item):
            # counted lot by lot: the bin holds exactly the lots that were found
            ctx.snap.lots = [s for s in ctx.snap.lots if (s.bin, s.item_no) != (task["from_bin"], item)]
            for p in part_engine.of(task):
                ctx.snap.lots.append(LotStock(
                    bin=task["from_bin"], item_no=item, lot_no=p["lot"], serial_no=p["serial"], qty=p["qty"],
                    expiry=date.fromisoformat(p["expiry"]) if p.get("expiry") else None))
        it = ctx.idx.items.get(item)
        if it is not None:
            it.last_counted = ctx.today
        return
    face = _content(ctx, task["from_bin"], item)
    if face is not None and task["status"] == "short":
        face.hold = "short pick"
    # part by part: some of it may have come from another bin, or be another lot
    for p in part_engine.of(task):
        src = _content(ctx, p["bin"], item)
        if src is not None:
            src.qty = max(src.qty - p["qty"], 0.0)
            src.loose = min(src.loose, src.qty)
        dst = _content(ctx, p["to_bin"], item, create=True)
        if dst is not None:
            dst.qty += p["qty"]
            if kind != "pick":
                dst.last_inbound = ctx.today
            if kind == "move" and src is not None and src.fixed:
                # re-slotting: the pick face moves with the stock
                dst.fixed, dst.default, dst.min_qty, dst.max_qty = True, src.default, src.min_qty, src.max_qty
                src.fixed, src.default, src.min_qty, src.max_qty = False, False, 0.0, 0.0
        if p.get("lot") or p.get("serial"):
            _move_lot(ctx, item, p)
    if kind == "pick":
        line = _line(ctx, task)
        if line is not None:
            line.qty_picked += done


def _move_lot(ctx: Ctx, item_no: str, part: dict) -> None:
    """Take a part's lot or serial number out of its bin and put it where the part went."""
    lot, serial = part.get("lot", ""), part.get("serial", "")
    expiry: Optional[date] = date.fromisoformat(part["expiry"]) if part.get("expiry") else None

    def stock(bin_code: str, create: bool) -> Optional[LotStock]:
        for s in ctx.snap.lots:
            if (s.bin, s.item_no, s.lot_no.upper(), s.serial_no.upper()) == (bin_code, item_no, lot, serial):
                return s
        if not create or not bin_code:
            return None
        s = LotStock(bin=bin_code, item_no=item_no, lot_no=lot, serial_no=serial, expiry=expiry)
        ctx.snap.lots.append(s)
        return s

    src = stock(part["bin"], False)
    if src is not None:
        src.qty = max(src.qty - part["qty"], 0.0)
        expiry = expiry or src.expiry
    dst = stock(part["to_bin"], True)
    if dst is not None:
        dst.qty += part["qty"]
        dst.expiry = dst.expiry or expiry


def replay(ctx: Ctx, store: WarehouseStore) -> None:
    """Re-apply stored work to a freshly loaded snapshot.

    Demo snapshots are rebuilt from scratch, so today's confirmed tasks are
    replayed onto them. For Business Central, only work not yet registered
    there is applied — BC already shows the rest.
    """
    ctx.incoming.clear()
    day_start = ctx.today.isoformat() + "T00:00:00"
    demo = ctx.snap.source != "bc"
    if demo:
        # rankings and limits applied in the demo live only in the store
        for code, value in store.overrides("ranking").items():
            if code in ctx.idx.bins:
                ctx.idx.bins[code].ranking = int(value)
        for key, value in store.overrides("limits").items():
            bin_code, _, item = key.partition("|")
            c = ctx.idx.content(bin_code, item)
            if c is not None:
                lo, _, hi = value.partition(",")
                c.min_qty, c.max_qty = float(lo), float(hi)
    for t in store.tasks(states=OPEN_STATES):
        if demo and t["created_ts"] < day_start:
            store.update_task(t["id"], status="cancelled", note="stale demo task")
            continue
        reserve(ctx, t)
    # confirmed work in the order it happened: a count after a short pick must win
    for t in sorted(store.tasks(states=DONE_STATES), key=lambda t: (t["done_seq"], t["ended_ts"])):
        if demo and t["ended_ts"] < day_start:
            continue
        if not demo and t["posted"]:
            continue
        apply_done(ctx, t)
    for e in store.exceptions(open_only=True):
        if e["kind"] == "short_pick":
            c = _content(ctx, e["bin"], e["item_no"])
            if c is not None:
                c.hold = "short pick"
    ctx.refresh()


# ---- creating tasks ------------------------------------------------------------

def units(ctx: Ctx, item_no: str, bin_code: str, pack: tuple[str, float] = ("", 0.0)) -> dict:
    """Unit fields for a task. Quantities stay in base units; the handheld shows whole packs
    (2 CA rather than 24 EA) when the stock in the bin is held in packs."""
    it = ctx.idx.items.get(item_no)
    uom, per = pack if pack[1] > 1 else ctx.idx.pack(bin_code, item_no)
    return {"uom": it.base_uom if it else "", "pack_uom": uom, "pack_qty": per,
            "tracking": it.tracking if it else ""}


def _first_lots(ctx: Ctx, bin_code: str, item_no: str, taken: set[tuple]) -> list[LotStock]:
    """Lots and serial numbers Business Central would offer from a bin: usable, first to expire
    first. Only the demo warehouse chooses here; with Business Central the pick line says."""
    it = ctx.idx.items.get(item_no)
    strict = bool(it and it.strict_expiry)
    return [s for s in ctx.idx.lots_at(bin_code, item_no)
            if s.qty > 1e-9 and not s.blocked and not (strict and part_engine.expired(ctx, s.expiry))
            and (s.bin, s.item_no, s.lot_no, s.serial_no) not in taken]


def release_wave(ctx: Ctx, store: WarehouseStore, wave: Wave, by: str = "") -> list[dict]:
    """Turn a planned wave into pick tasks, one per stop, in route order."""
    tasks: list[dict] = []
    taken: set[tuple] = set()  # serial numbers already given to a stop
    for batch in wave.picking.get("batches", []):
        for stop in batch["stops"]:
            fields = units(ctx, stop["item_no"], stop["bin"])
            lots = _first_lots(ctx, stop["bin"], stop["item_no"], taken) if fields["tracking"] else []
            # as Business Central does: a serial-tracked item is one line per unit, each with its number
            each = "serial" in fields["tracking"]
            for n in range(int(round(stop["qty"])) if each else 1):
                lot = lots[n] if each and n < len(lots) else lots[0] if lots and not each else None
                if each and lot is not None:
                    taken.add((lot.bin, lot.item_no, lot.lot_no, lot.serial_no))
                t = store.add_task(
                    kind="pick", priority=P_PICK, due_ts=wave.deadline.strftime(ISO), wave_id=wave.id,
                    batch_id=batch["id"], seq=stop["seq"], item_no=stop["item_no"],
                    description=stop["description"], from_bin=stop["bin"], to_bin=stop["to_bin"],
                    qty=1.0 if each else stop["qty"], document_no=stop["document_no"], line_no=stop["line_no"],
                    tote=stop["tote"], lot_no=lot.lot_no if lot else "", serial_no=lot.serial_no if lot else "",
                    expiry=lot.expiry.isoformat() if lot and lot.expiry else "", **fields,
                )
                reserve(ctx, t)
                tasks.append(t)
    grp = f"{wave.ship_date:%m%d}-{wave.carrier}"
    store.add_wave(wave.id, grp, wave.deadline.strftime(ISO), wave.to_dict(ctx), by=by)
    ctx.refresh()
    return tasks


def _activity_groups(ctx: Ctx) -> dict[tuple, dict[str, list]]:
    groups: dict[tuple, dict[str, list]] = {}
    for a in ctx.snap.activities:
        g = groups.setdefault((a.activity_type, a.no, a.item_no, a.source_no, a.source_line),
                              {"take": [], "place": []})
        g.setdefault(a.action, []).append(a)
    return groups


def _pairs(g: dict[str, list]) -> list[tuple]:
    """Each take line of an activity with its place line and the quantity that goes there: the
    place for the same lot and serial number, else the next in order.

    Business Central can put one take away to several bins (the pick face up to its maximum,
    the rest to reserve): one take line, several place lines. Each of those is a trip of its
    own, so the take is paired with every place it feeds, for that place's quantity."""
    places = sorted(g["place"], key=lambda a: a.line_no)
    takes = sorted(g["take"], key=lambda a: a.line_no)
    unpaired = list(places)
    out = []
    for n, take in enumerate(takes):
        if len(unpaired) > len(takes) - n:
            same = [p for p in unpaired if (p.lot_no, p.serial_no) == (take.lot_no, take.serial_no)] or unpaired
            mine, left = [], take.qty
            for p in same:
                if mine and (left <= 1e-6 or len(unpaired) - len(mine) <= len(takes) - n - 1):
                    break  # the take is covered, or the places left are for the takes that follow
                mine.append(p)
                left -= p.qty
            if len(mine) > 1:
                for p in mine:
                    unpaired.remove(p)
                    out.append((take, p, p.qty))
                continue
        place = next((p for p in unpaired if (p.lot_no, p.serial_no) == (take.lot_no, take.serial_no)),
                     unpaired[0] if unpaired else places[-1] if places else None)
        if place in unpaired:
            unpaired.remove(place)
        out.append((take, place, take.qty))
    return out


def _places_of(ctx: Ctx) -> dict[tuple, list]:
    """The place lines each take line feeds, as Business Central has them now."""
    out: dict[tuple, list] = {}
    for g in _activity_groups(ctx).values():
        for take, place, _qty in _pairs(g):
            if place is not None:
                out.setdefault((take.no, take.line_no), []).append(place)
    return out


def undirectable(ctx: Ctx) -> dict:
    """Business Central pick lines nobody can be sent for: the take has no bin (the pick was
    created without finding stock) or no place line (it was deleted), so it could not register."""
    no_bin, no_place, docs = 0, 0, set()
    for (atype, no, *_), g in _activity_groups(ctx).items():
        if atype != "pick":
            continue
        for take in g["take"]:
            if not take.bin:
                no_bin += 1
                docs.add(no)
            elif not g["place"]:
                no_place += 1
                docs.add(no)
    return {"no_bin": no_bin, "no_place": no_place, "documents": len(docs)}


def sync_activities(ctx: Ctx, store: WarehouseStore) -> int:
    """Adopt open Business Central activities (picks, put-aways, movements) as tasks."""
    kinds = {"pick": ("pick", P_PICK), "put-away": ("putaway", P_PUTAWAY), "movement": ("replen", P_REPLEN)}
    groups = _activity_groups(ctx)
    waiting = {o.item_no for o in ctx.snap.outbound if o.to_plan > 1e-6}  # demand with no pick yet
    if ctx.snap.source == "bc":
        _reconcile(ctx, store)
    added = 0
    for (atype, no, item, source_no, source_line), g in sorted(groups.items()):
        if atype not in kinds:
            continue
        kind, prio = kinds[atype]
        pairs = _pairs(g)
        for take, place, qty in pairs:
            # a take put away to several bins is a task for each of them
            several = sum(1 for other, _p, _q in pairs if other is take) > 1
            if store.has_bc_line(no, take.line_no, place.line_no if several else None) or not take.bin:
                continue  # no bin: BC created the line without finding stock, so nobody can be sent
            if place is None and kind == "pick":
                continue  # its place line is gone: BC could not register it
            # a let-down into a pick bin for an item orders are waiting on goes ahead of the picks
            letdown = (kind == "replen" and place is not None and item in waiting
                       and ctx.idx.role(place.bin) == "pick" and ctx.idx.role(take.bin) != "pick")
            t = store.add_task(
                kind=kind, priority=P_URGENT if letdown else prio, batch_id=no if kind == "pick" else "",
                seq=take.line_no, note="pick waiting on this face" if letdown else "",
                item_no=item, description=ctx.idx.item_desc(item), from_bin=take.bin,
                to_bin=place.bin if place else "", qty=qty, document_no=source_no, line_no=source_line,
                bc_no=no, bc_line=take.line_no, bc_place_line=place.line_no if place else 0,
                lot_no=take.lot_no, serial_no=take.serial_no,
                expiry=take.expiry.isoformat() if take.expiry else "",
                line_uom=take.uom, breakbulk=int(take.breakbulk),
                **units(ctx, item, take.bin, (take.pack_uom, take.pack_qty)),
            )
            reserve(ctx, t)
            added += 1
    if added:
        ctx.refresh()
    return added


def _reconcile(ctx: Ctx, store: WarehouseStore) -> None:
    """Close tasks whose Business Central line is gone: someone registered or
    deleted the document there, so Takt must stop offering or re-applying it."""
    live = {(a.no, a.line_no): a for a in ctx.snap.activities}
    places_of = _places_of(ctx)
    tasks = store.tasks(states=OPEN_STATES + DONE_STATES)
    for t in tasks:
        if not t["bc_no"]:
            continue
        line = live.get((t["bc_no"], t["bc_line"]))
        if line is not None:
            if t["status"] in OPEN_STATES:
                # the line as it is now: someone may have changed its lot in Business Central
                now = {"lot_no": line.lot_no, "serial_no": line.serial_no,
                       "expiry": line.expiry.isoformat() if line.expiry else "", "line_uom": line.uom,
                       "breakbulk": int(line.breakbulk), "tracking": part_engine.tracking(ctx, t["item_no"])}
                places = places_of.get((t["bc_no"], t["bc_line"]), [])
                mine = next((p for p in places if p.line_no == t["bc_place_line"]), None)
                if mine is None and places and t["bc_place_line"]:
                    # a place line gets a new number when part of it was registered: the rest of
                    # the task follows it, to the place no other task of this take is going to
                    taken = {o["bc_place_line"] for o in tasks
                             if o["id"] != t["id"] and (o["bc_no"], o["bc_line"]) == (t["bc_no"], t["bc_line"])
                             and o["status"] in OPEN_STATES}
                    mine = next((p for p in places if p.line_no not in taken), places[0])
                    now["bc_place_line"] = mine.line_no
                if (mine is not None and len(places) > 1 and t["status"] == "open" and not t["qty_done"]
                        and t["qty"] > mine.qty + 1e-6):
                    # adopted before Takt knew the take went to several bins: it is this bin's share
                    now["qty"] = mine.qty
                    now["to_bin"] = mine.bin
                if any(t[k] != v for k, v in now.items()):
                    store.update_task(t["id"], **now)
            continue
        if t["status"] in OPEN_STATES:
            store.update_task(t["id"], status="cancelled", note="no longer open in Business Central")
        elif not t["posted"]:
            store.update_task(t["id"], posted=1, posted_ts=now_ts(),
                              note="registered in Business Central outside Takt")


def adopt_wave(
    ctx: Ctx, store: WarehouseStore, wave_id: str, grp: str, deadline: str, documents: list[str],
    payload: dict, by: str = "",
) -> int:
    """After Business Central created the picks for a released wave: group the
    adopted pick tasks into walks and put the stops in route order. Bins stay
    exactly as Business Central chose them.

    A pick belongs to the wave whole: Business Central makes one per warehouse shipment, so an
    order that only shares a shipment with one of these comes along. Calling this again for a
    released wave walks whatever has not been started, with anything new on its picks."""
    wanted = set(documents)
    free = [t for t in store.tasks(states=("open",), kind="pick")
            if t["bc_no"] and not t["badge"] and (t["wave_id"] or wave_id) == wave_id]
    picks = {t["bc_no"] for t in free if t["document_no"] in wanted}
    tasks = [t for t in free if t["bc_no"] in picks]
    if not any(not t["wave_id"] for t in tasks):
        return 0  # nothing new: Business Central created no pick for these orders
    payload = {**payload, "orders": sorted(set(payload.get("orders") or []) | {t["document_no"] for t in tasks})}
    if "order_count" in payload:
        payload["order_count"] = len(payload["orders"])
    ids: dict[tuple, list[str]] = {}
    stops: list[Stop] = []
    for t in tasks:
        ids.setdefault((t["document_no"], t["line_no"], t["from_bin"], t["item_no"]), []).append(t["id"])
        stops.append(Stop(bin=t["from_bin"], item_no=t["item_no"], qty=t["qty"], document_no=t["document_no"],
                          line_no=t["line_no"], to_bin=t["to_bin"]))
    plan = batch_stops(ctx, stops, prefix=f"{wave_id}/")
    for batch in plan["batches"]:
        for stop in batch["stops"]:
            task_id = ids[(stop["document_no"], stop["line_no"], stop["bin"], stop["item_no"])].pop(0)
            store.update_task(task_id, wave_id=wave_id, batch_id=batch["id"], seq=stop["seq"],
                              tote=stop["tote"], due_ts=deadline[:19])
    store.add_wave(wave_id, grp, deadline[:19], payload, by=by)
    return len(tasks)


def add_moves(ctx: Ctx, store: WarehouseStore, moves: list[dict], kind: str = "replen") -> list[dict]:
    """Replenishment or re-slotting moves -> tasks (skips ones already queued)."""
    out: list[dict] = []
    for m in moves:
        if m["qty"] <= 0 or store.has_open(kind, m["from_bin"], m["to_bin"], m["item_no"]):
            continue
        urgent = m.get("urgency") == "urgent"
        fields = units(ctx, m["item_no"], m["from_bin"])
        # a tracked item moves lot by lot (serial by serial), first to expire first
        pieces: list[tuple[float, Optional[LotStock]]] = []
        left = m["qty"]
        for s in _first_lots(ctx, m["from_bin"], m["item_no"], set()) if fields["tracking"] else []:
            take = min(s.qty, left)
            if take > 1e-9:
                pieces.append((take, s))
                left -= take
        if left > 1e-9:
            pieces.append((left, None))  # untracked, or the lot is not known here: scanned on the floor
        for qty, lot in pieces:
            t = store.add_task(
                kind=kind, priority=P_URGENT if urgent else (P_REPLEN if kind == "replen" else P_MOVE),
                due_ts=(m.get("needed_by") or "")[:19], item_no=m["item_no"],
                description=m.get("description", ""), from_bin=m["from_bin"], to_bin=m["to_bin"], qty=qty,
                note="pick waiting on this face" if urgent else "",
                lot_no=lot.lot_no if lot else "", serial_no=lot.serial_no if lot else "",
                expiry=lot.expiry.isoformat() if lot and lot.expiry else "", **fields,
            )
            reserve(ctx, t)
            out.append(t)
    if out:
        ctx.refresh()
    return out


def add_counts(ctx: Ctx, store: WarehouseStore, rows: list[dict], urgent: bool = False) -> list[dict]:
    out: list[dict] = []
    for r in rows:
        if store.has_open("count", r["bin"], "", r["item_no"]):
            continue
        out.append(store.add_task(
            kind="count", priority=P_URGENT if urgent else P_COUNT, item_no=r["item_no"],
            description=r.get("description") or ctx.idx.item_desc(r["item_no"]), from_bin=r["bin"],
            qty=0.0, note=r.get("reason", ""), **units(ctx, r["item_no"], r["bin"]),
        ))
    return out


# ---- the directed queue ----------------------------------------------------------

def _position(ctx: Ctx, store: WarehouseStore, badge: str) -> str:
    last = store.last_done(badge)
    if last is None:
        return ctx.snap.shipment_bin
    return last["from_bin"] if last["kind"] in ("pick", "count") else (last["to_bin"] or last["from_bin"])


def _mine(tasks: list[dict], badge: str) -> list[dict]:
    return [t for t in tasks
            if t["badge"] in ("", badge) and not t["note"].startswith(f"skipped by {badge}")]


def next_task(ctx: Ctx, store: WarehouseStore, badge: str) -> Optional[dict]:
    """The best thing for this worker to do now.

    1. Finish what is in hand.
    2. A replenishment that a queued pick is waiting on.
    3. The next stop of the worker's own pick walk, else the most urgent open walk.
    4. On the way there, one put-away, top-up or count that is practically on the
       route — if the wave has time to spare.
    5. Otherwise the highest-priority remaining task, nearest first.
    """
    active = [t for t in store.tasks(states=("active",)) if t["badge"] == badge]
    if active:
        return {**active[0], "why": "In progress"}
    pool = _mine(store.tasks(states=("open",)), badge)
    if not pool:
        return None
    lay = ctx.layout
    pos = _position(ctx, store, badge)

    def near(t: dict) -> float:
        return lay.distance(pos, t["from_bin"])

    urgent = [t for t in pool if t["priority"] == P_URGENT]
    if urgent:
        t = min(urgent, key=lambda t: (t["due_ts"] or "9", near(t)))
        if t["kind"] != "count":
            return {**t, "why": "A pick is waiting on this"}
        return {**t, "why": "Bin on hold after a short pick" if t["note"].startswith("Short pick") else "Count asked for now"}

    picks = [t for t in pool if t["kind"] == "pick"]
    primary: Optional[dict] = None
    if picks:
        own = sorted((t for t in picks if t["badge"] == badge), key=lambda t: (t["due_ts"], t["batch_id"], t["seq"]))
        if own:
            primary = own[0]
        else:
            free = sorted((t for t in picks if t["badge"] == ""), key=lambda t: (t["due_ts"], t["batch_id"], t["seq"]))
            if free:
                primary = free[0]
                store.claim_batch(primary["batch_id"], badge)

    others = [t for t in pool if t["kind"] != "pick"]
    if primary is None:
        if not others:
            return None
        t = min(others, key=lambda t: (t["priority"], near(t)))
        return {**t, "why": "Highest priority open task"}

    last = store.last_done(badge)
    just_interleaved = bool(last and last["interleaved"])  # one side task between picks, not a string of them
    if others and not just_interleaved and _slack_minutes(ctx, store, primary) >= _INTERLEAVE_SLACK_MINUTES:
        direct = lay.distance(pos, primary["from_bin"])

        def detour(t: dict) -> float:
            leave = t["to_bin"] or t["from_bin"]
            return near(t) + lay.distance(leave, primary["from_bin"]) - direct

        best = min(others, key=lambda t: (detour(t), t["priority"]))
        if detour(best) <= ctx.settings.interleave_detour_metres:
            store.update_task(best["id"], interleaved=1)
            return {**best, "interleaved": 1, "why": "On your way to the next pick"}
    return {**primary, "why": f"Pick walk {primary['batch_id']}"}


def _slack_minutes(ctx: Ctx, store: WarehouseStore, pick: dict) -> float:
    """Time to spare on the pick's walk before its deadline."""
    if not pick["due_ts"]:
        return 1e9
    left = [t for t in store.tasks(states=OPEN_STATES, kind="pick") if t["batch_id"] == pick["batch_id"]]
    need = ctx.minutes("pick", len(left), sum(t["qty"] for t in left))
    due = datetime.strptime(pick["due_ts"][:19], ISO)
    return (due - ctx.now).total_seconds() / 60.0 - need


def start_task(store: WarehouseStore, task_id: str, badge: str) -> dict:
    t = store.task(task_id)
    if t is None:
        raise TaskError(404, "Task not found")
    if t["status"] == "active" and t["badge"] == badge:
        return t
    if t["status"] != "open" or t["badge"] not in ("", badge):
        raise TaskError(409, "Task is not available")
    store.update_task(task_id, status="active", badge=badge, started_ts=now_ts())
    return store.task(task_id) or t


def _same(a: str, b: str) -> bool:
    return a.strip().upper() == b.strip().upper()


def split_task(ctx: Ctx, store: WarehouseStore, t: dict, qty: float) -> dict:
    """Cut an open task in two: this one for qty, a new open one for the rest. Two pallets of
    one put-away line are put away one after the other, each to its own bin; both halves are
    still the same Business Central line and register together."""
    if qty >= t["qty"] - 1e-9:
        return t
    reserve(ctx, t, sign=-1.0)
    rest = {k: v for k, v in t.items() if k != "id"}
    rest.update(qty=t["qty"] - qty, status="open", badge="", started_ts="")
    store.update_task(t["id"], qty=qty)
    t = {**t, "qty": qty}
    reserve(ctx, t)
    reserve(ctx, store.add_task(**rest))
    return t


def confirm_task(
    ctx: Ctx, store: WarehouseStore, task_id: str, badge: str, qty: float,
    bin_code: str = "", to_bin: str = "", item_no: str = "", parts: Optional[list[dict]] = None,
    into_plate: str = "", plates: Optional[list[str]] = None, plate_ops: bool = True,
) -> dict:
    """Confirm a task with what was scanned. Wrong bin or item is rejected;
    a smaller quantity on a pick is a short pick and puts the face on count hold.

    parts says what was really done when that is not simply "the line": another lot or serial
    number, some of it from another bin, or in another unit. Without parts the task is one
    part that follows its line. A part may name the license plate it was taken off.

    into_plate: the shipping plate a pick was put into. plates: at a count, the plates the
    worker saw in the bin; qty (or parts) is then only what stands loose beside them.
    plate_ops=False leaves the plates alone: the caller is moving a plate and does that itself."""
    t = store.task(task_id)
    if t is None:
        raise TaskError(404, "Task not found")
    if t["status"] not in OPEN_STATES or t["badge"] not in ("", badge):
        raise TaskError(409, "Task is not available")
    kind = t["kind"]
    if item_no and not _same(item_no, t["item_no"]):
        raise TaskError(400, f"Wrong item: scanned {item_no}, expected {t['item_no']}")
    tracked_count = kind == "count" and bool(part_engine.tracking(ctx, t["item_no"]))
    if parts and kind == "count" and not tracked_count:
        raise TaskError(400, "A count is one quantity for the bin")
    if tracked_count and not parts and qty > 0:
        raise TaskError(400, "Count this item by lot or serial number")
    if plates is not None and kind != "count":
        raise TaskError(400, "Plates are named at a count")
    for p in parts or []:
        # a plate scanned in place of its bin: the plate says which bin
        if p.get("plate") and not p.get("bin"):
            known = plate_engine.get(store, p["plate"])
            if known is not None and known["bin"]:
                p["bin"] = known["bin"]
    if not parts:
        if bin_code and not _same(bin_code, t["from_bin"]):
            raise TaskError(400, f"Wrong bin: scanned {bin_code}, expected {t['from_bin']}")
        if to_bin and t["to_bin"] and not _same(to_bin, t["to_bin"]):
            raise TaskError(400, f"Wrong bin: scanned {to_bin}, expected {t['to_bin']}")
        if qty < 0:
            raise TaskError(400, "Quantity cannot be negative")
        if kind != "count" and qty > t["qty"] + 1e-9:
            raise TaskError(400, f"Quantity {qty:g} is more than the task quantity {t['qty']:g}")
    done: list[dict] = []
    variances: list[tuple[str, float, float]] = []
    takes: list[dict] = []
    count_plan: Optional[dict] = None
    try:
        if kind == "count" and plates is not None:
            count_plan = plate_engine.plan_count(ctx, store, t, plates)
        if tracked_count:
            on_plates = [{"qty": r["qty"], "lot": r["lot_no"], "serial": r["serial_no"]}
                         for r in (count_plan["lines"] if count_plan else [])]
            done = part_engine.count_parts(ctx, t, (parts or []) + on_plates)
            qty = sum(p["qty"] for p in done)
            variances = part_engine.count_variances(ctx, t, done)
        elif kind == "count":
            qty += sum(r["qty"] for r in (count_plan["lines"] if count_plan else []))
        else:
            done = part_engine.normalise(ctx, t, parts or [{"qty": qty}])
            qty = sum(p["qty"] for p in done)
            if plate_ops:
                takes = plate_engine.plan_takes(ctx, store, t, done)
                if into_plate:
                    into_plate = plate_engine.check_into(store, t, into_plate)["no"]
    except (part_engine.PartError, plate_engine.PlateError) as e:
        raise TaskError(400, str(e))

    short = kind != "count" and qty < t["qty"] - 1e-9
    reserve(ctx, t, sign=-1.0)
    expected = None
    if kind == "count":
        c = ctx.idx.content(t["from_bin"], t["item_no"])
        expected = c.qty if c else 0.0
    update = {
        "status": "short" if short else "done", "qty_done": qty, "badge": badge,
        "started_ts": t["started_ts"] or now_ts(), "ended_ts": now_ts(), "done_seq": store.next_done_seq(),
        "parts": json.dumps(done) if done else "",
        **({"tote": into_plate} if into_plate and plate_ops else {}),
    }
    store.update_task(task_id, **update)
    t = {**t, **update}
    apply_done(ctx, t)
    if plate_ops and (takes or into_plate):
        plate_engine.apply_takes(ctx, store, t, done, takes, into=into_plate, badge=badge)
    if count_plan is not None:
        plate_engine.apply_count(store, t, count_plan, badge=badge)

    if short:
        store.add_exception("short_pick", bin=t["from_bin"], item_no=t["item_no"], qty=t["qty"] - qty,
                            task_id=task_id, badge=badge,
                            note=f"{kind} asked for {t['qty']:g}, found {qty:g}")
        add_counts(ctx, store, [{"bin": t["from_bin"], "item_no": t["item_no"],
                                 "reason": "Short pick — verify the bin"}], urgent=True)
    if kind == "count":
        store.resolve_exceptions("short_pick", t["from_bin"], t["item_no"])
        for what, was, now in variances:  # a tracked item: one finding for each lot or serial number
            store.add_exception("count_variance", bin=t["from_bin"], item_no=t["item_no"], qty=now - was,
                                task_id=task_id, badge=badge,
                                note=f"{what}: expected {was:g}, counted {now:g}")
        if not variances and abs(qty - (expected or 0.0)) > 1e-9:
            store.add_exception("count_variance", bin=t["from_bin"], item_no=t["item_no"],
                                qty=qty - (expected or 0.0), task_id=task_id, badge=badge,
                                note=f"expected {expected:g}, counted {qty:g}")
    ctx.refresh()
    return t


def skip_task(store: WarehouseStore, task_id: str, badge: str, reason: str = "") -> dict:
    t = store.task(task_id)
    if t is None:
        raise TaskError(404, "Task not found")
    if t["status"] not in OPEN_STATES:
        raise TaskError(409, "Task is already closed")
    store.update_task(task_id, status="open", badge="", started_ts="",
                      note=f"skipped by {badge}: {reason}".strip(": "))
    store.add_exception("skipped", bin=t["from_bin"], item_no=t["item_no"], task_id=task_id,
                        badge=badge, note=reason or "skipped")
    return store.task(task_id) or t


# ---- reporting -------------------------------------------------------------------

def _minutes(t: dict) -> Optional[float]:
    if not t["started_ts"] or not t["ended_ts"]:
        return None
    a = datetime.strptime(t["started_ts"][:19], ISO)
    b = datetime.strptime(t["ended_ts"][:19], ISO)
    return max((b - a).total_seconds() / 60.0, 0.0)


def observed_standards(store: WarehouseStore, min_samples: int = 15, days: int = 30) -> dict[str, dict]:
    """Median minutes per completed task, by kind, from the last `days` of confirmations."""
    since = (datetime.now() - timedelta(days=days)).strftime(ISO)
    by_kind: dict[str, list[float]] = {}
    for t in store.tasks(states=DONE_STATES, since=since):
        m = _minutes(t)
        if m is not None and 0 < m < 120:
            by_kind.setdefault(t["kind"], []).append(m)
    out: dict[str, dict] = {}
    for kind, vals in by_kind.items():
        if len(vals) >= min_samples:
            vals.sort()
            out[kind] = {"minutes_per_task": round(vals[len(vals) // 2], 2), "samples": len(vals)}
    return out


def productivity(store: WarehouseStore, days: int = 7) -> list[dict]:
    since = (datetime.now() - timedelta(days=days)).strftime(ISO)
    names = {w["badge"]: w["name"] for w in store.workers()}
    rows: dict[str, dict] = {}
    for t in store.tasks(states=DONE_STATES, since=since):
        r = rows.setdefault(t["badge"], {"badge": t["badge"], "name": names.get(t["badge"], t["badge"]),
                                         "tasks": 0, "units": 0.0, "minutes": 0.0, "short": 0,
                                         "interleaved": 0})
        r["tasks"] += 1
        r["units"] += t["qty_done"]
        r["minutes"] += _minutes(t) or 0.0
        r["short"] += 1 if t["status"] == "short" else 0
        r["interleaved"] += t["interleaved"]
    out = []
    for r in rows.values():
        hours = r["minutes"] / 60.0
        out.append({**r, "minutes": round(r["minutes"], 1),
                    "tasks_per_hour": round(r["tasks"] / hours, 1) if hours > 0.02 else None})
    out.sort(key=lambda r: -r["tasks"])
    return out


def task_summary(ctx: Ctx, store: WarehouseStore) -> dict:
    day_start = ctx.today.isoformat() + "T00:00:00"
    open_tasks = store.tasks(states=OPEN_STATES)
    done = [t for t in store.tasks(states=DONE_STATES) if t["ended_ts"] >= day_start or not t["posted"]]
    by_kind: dict[str, dict] = {}
    for t in open_tasks:
        by_kind.setdefault(t["kind"], {"open": 0, "active": 0, "done": 0})[t["status"]] += 1
    for t in done:
        by_kind.setdefault(t["kind"], {"open": 0, "active": 0, "done": 0})["done"] += 1
    return {
        "open": len(open_tasks),
        "active": sum(1 for t in open_tasks if t["status"] == "active"),
        "done_today": sum(1 for t in done if t["ended_ts"] >= day_start),
        "unposted": sum(1 for t in done if not t["posted"]),
        "by_kind": by_kind,
        "exceptions": len(store.exceptions(open_only=True)),
    }
