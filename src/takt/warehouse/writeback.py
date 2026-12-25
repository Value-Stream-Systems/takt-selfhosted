"""Write warehouse decisions back to Business Central through the Takt Connector.

Nothing here touches warehouse tables directly. Rankings and Min./Max. Qty.
are PATCHes on API pages (field validation runs); picks, movements and
registrations go through bound actions that call the same reports and
codeunits as the buttons in the Business Central client.

Default is dry run: callers build actions, show them, and call execute()
only after the supervisor approves.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Optional

import requests

from ..data.bc_client import BCClient
from . import parts as part_engine
from . import plate_work
from .bc_source import receipt_source
from .store import WarehouseStore


@dataclass
class Action:
    # bin_ranking | limits | create_shipment | create_pick | register | movement | create_movement
    # | delete_pick | delete_shipment | manual
    kind: str
    target: str
    detail: str
    entity: str = ""
    match: dict[str, Any] = field(default_factory=dict)  # field values identifying the record
    body: dict[str, Any] = field(default_factory=dict)
    action: str = ""  # bound action name; blank = PATCH
    lines: list[dict] = field(default_factory=list)  # register: [{line_no, qty_base}]
    task_ids: list[str] = field(default_factory=list)
    sent: bool = False
    response: str = ""


def reason(text: str) -> str:
    """The sentence Business Central gave for a refusal, without the JSON wrapper and correlation id."""
    try:
        text = json.loads(text)["error"]["message"]
    except Exception:
        pass
    return re.sub(r"\s*CorrelationId:.*$", "", str(text), flags=re.S).strip()[:300]


def as_rows(actions: list[Action]) -> list[dict]:
    return [{"kind": a.kind, "target": a.target, "detail": a.detail, "sent": a.sent,
             "response": a.response} for a in actions]


def ranking_actions(rows: list[dict]) -> list[Action]:
    return [Action(kind="bin_ranking", target=r["bin"],
                   detail=f"Bin {r['bin']}: Bin Ranking {r['current']} → {r['proposed']}",
                   entity="taktWhseBins", match={"code": r["bin"]}, body={"binRanking": r["proposed"]})
            for r in rows]


def limit_actions(rows: list[dict]) -> list[Action]:
    return [Action(kind="limits", target=f"{r['bin']}|{r['item_no']}",
                   detail=f"{r['bin']} · {r['item_no']}: Min. {r['min_qty']:g} → {r['new_min']:g}, "
                          f"Max. {r['max_qty']:g} → {r['new_max']:g}",
                   entity="taktWhseBinContents", match={"binCode": r["bin"], "itemNo": r["item_no"]},
                   body={"minQty": r["new_min"], "maxQty": r["new_max"]})
            for r in rows]


def shipment_actions(location: str, groups: list[list[str]]) -> list[Action]:
    """One warehouse shipment per group of released sales orders."""
    out = []
    for g in groups:
        names = ", ".join(g[:4]) + (f" and {len(g) - 4} more" if len(g) > 4 else "")
        out.append(Action(kind="create_shipment", target=g[0],
                          detail=f"Warehouse shipment for {len(g)} order{'s' if len(g) != 1 else ''}: {names}",
                          entity="taktWhseLocations", match={"code": location}, action="createShipment",
                          body={"sourceNos": "|".join(g)}))
    return out


def delete_actions(what: str, nos: list[str]) -> list[Action]:
    """Sandbox only (the connector refuses elsewhere): delete open picks or warehouse shipments."""
    if what == "picks":
        return [Action(kind="delete_pick", target=no, detail=f"Delete pick {no}", entity="taktWhseActivities",
                       match={"no": no, "type": "Pick"}, action="deleteActivity") for no in nos]
    return [Action(kind="delete_shipment", target=no, detail=f"Delete warehouse shipment {no}",
                   entity="taktWhseShipments", match={"no": no}, action="deleteShipment") for no in nos]


def create_pick_actions(shipment_nos: list[str]) -> list[Action]:
    return [Action(kind="create_pick", target=no, detail=f"Create warehouse pick for shipment {no}",
                   entity="taktWhseShipments", match={"no": no}, action="createPick")
            for no in shipment_nos]


def movement_actions(moves: list[dict]) -> list[Action]:
    """Planned let-downs and top-ups -> open Business Central movements. They are created, not
    registered: the worker registers each one when the stock is really in the pick bin."""
    return [Action(kind="create_movement", target=f"{m['from_bin']}>{m['to_bin']}>{m['item_no']}",
                   detail=f"Movement {m['item_no']}: {m['qty']:g} from {m['from_bin']} to {m['to_bin']}"
                          + (" (whole bin)" if m.get("whole_bin") else ""),
                   entity="taktWhseBinContents", match={"binCode": m["from_bin"], "itemNo": m["item_no"]},
                   action="createMovement", body={"toBinCode": m["to_bin"], "quantity": m["qty"]})
            for m in moves]


_RECEIVE = {"purchase": "purchase order", "transfer": "transfer order", "return": "sales return"}


def receipt_actions(waiting: list[dict]) -> list[Action]:
    """Counts made on the dock -> one posted warehouse receipt for each order: a purchase order,
    an inbound transfer or a sales return. The warehouse receipt is created first when the order
    has none. A lot or serial number the order did not expect is said, because posting writes
    what was scanned."""
    out = []
    for d in waiting:
        lots = sum(len(ln["tracking"]) for ln in d["lines"])
        source = d.get("source") or "purchase"
        out.append(Action(
            kind="post_receipt", target=d["document_no"],
            detail=f"Receive {_RECEIVE.get(source, 'order')} {d['document_no']}"
                   + (f" ({d['vendor']})" if d.get("vendor") else "")
                   + f": {len(d['lines'])} line{'s' if len(d['lines']) != 1 else ''}, {d['qty']:g} units"
                   + (f", {lots} lot or serial number{'s' if lots != 1 else ''}" if lots else "")
                   + ("" if d.get("receipt_no") else " — the warehouse receipt is created first")
                   + "".join(f" — {n}" for n in d.get("notes", [])),
            entity="taktWhseReceipts", action="postReceipt", body={"lines": d["lines"], "source": source},
            task_ids=list(d["ids"]),
        ))
    return out


def task_actions(tasks: list[dict]) -> list[Action]:
    """Confirmed, unregistered tasks -> BC registrations.

    Tasks adopted from a BC activity register that activity for the confirmed
    quantities. Takt's own replenishment and re-slotting moves first create a
    BC movement, then register it. Counts are listed for the physical
    inventory journal, which stays a deliberate, manual posting.
    """
    actions: list[Action] = []
    by_activity: dict[str, list[dict]] = {}
    for t in tasks:
        if t["bc_no"]:
            by_activity.setdefault(t["bc_no"], []).append(t)
    for no, group in sorted(by_activity.items()):
        lines: dict[int, float] = {}
        for t in group:
            for line_no in (t["bc_line"], t["bc_place_line"]):
                if line_no:
                    lines[line_no] = lines.get(line_no, 0.0) + t["qty_done"]
        detail = (f"Register {group[0]['kind']} {no}: {len(group)} line{'s' if len(group) != 1 else ''}, "
                  f"{sum(t['qty_done'] for t in group):g} units")
        # done differently from the lines (another lot, bin or unit, or in parts): the connector
        # changes and splits the lines to match, then registers, in one transaction
        differ = [t for t in group if part_engine.differs(t)]
        if differ:
            notes = [f"{t['item_no']} {', '.join(part_engine.changes(t))}" for t in differ]
            # two tasks can be halves of one line (two pallets put away to two bins): one handle
            merged: dict[tuple, dict] = {}
            for h in (part_engine.handle(t) for t in group):
                if h is not None:
                    merged.setdefault((h["take"], h["place"]), {**h, "parts": []})["parts"] += h["parts"]
            handles = list(merged.values())
            actions.append(Action(
                kind="register", target=no, detail=f"{detail} — {'; '.join(notes)}",
                entity="taktWhseActivities", match={"no": no}, action="registerParts",
                body={"parts": json.dumps(handles, separators=(",", ":"))},
                task_ids=[t["id"] for t in group],
            ))
            continue
        actions.append(Action(
            kind="register", target=no, detail=detail,
            entity="taktWhseActivities", match={"no": no}, action="register",
            lines=[{"line_no": k, "qty_base": v} for k, v in sorted(lines.items())],
            task_ids=[t["id"] for t in group],
        ))
    for t in tasks:
        if t["bc_no"]:
            continue
        if t["kind"] in ("replen", "move") and t["qty_done"] > 0:
            # one movement per part: each is its own bin, and for a tracked item its own lot
            for p in part_engine.of(t):
                lot = p.get("serial") or p.get("lot") or ""
                actions.append(Action(
                    kind="movement", target=f"{p['bin']}>{p['to_bin']}>{t['item_no']}",
                    detail=f"Movement {t['item_no']}: {p['qty']:g} from {p['bin']} to {p['to_bin']}"
                           + (f" ({'serial' if p.get('serial') else 'lot'} {lot})" if lot else ""),
                    entity="taktWhseBinContents", match={"binCode": p["bin"], "itemNo": t["item_no"]},
                    action="createMovement",
                    body={"toBinCode": p["to_bin"], "quantity": p["qty"], "lot": p.get("lot", ""),
                          "serial": p.get("serial", "")},
                    task_ids=[t["id"]],
                ))
        elif t["kind"] == "count":
            actions.append(Action(
                kind="manual", target=f"{t['from_bin']}|{t['item_no']}",
                detail=f"Count {t['from_bin']} · {t['item_no']}: {t['qty_done']:g} counted"
                       + _by_lot(t) + " — enter in the Whse. Phys. Invt. Journal",
                task_ids=[t["id"]],
            ))
        else:
            actions.append(Action(
                kind="manual", target=t["id"],
                detail=f"{t['kind']} {t['item_no']} {t['from_bin']} has no Business Central document",
                task_ids=[t["id"]],
            ))
    return actions


class _Resolver:
    """Finds a record's systemId (and row) by field values, one read per entity set."""

    def __init__(self, bc: BCClient, location: str) -> None:
        self.bc = bc
        self.location = location.replace("'", "''")
        self._rows: dict[str, list[dict]] = {}

    def rows(self, entity: str, refresh: bool = False) -> list[dict]:
        if refresh or entity not in self._rows:
            by = "code" if entity == "taktWhseLocations" else "locationCode"  # the location page is keyed by code
            self._rows[entity] = self.bc.get_all(entity, filter_=f"{by} eq '{self.location}'")
        return self._rows[entity]

    def find(self, entity: str, match: dict[str, Any]) -> Optional[dict]:
        for r in self.rows(entity):
            if all(str(r.get(k, "")).strip().upper() == str(v).strip().upper() for k, v in match.items()):
                return r
        return None


def execute(actions: list[Action], location: str, client: Optional[BCClient] = None) -> list[Action]:
    """Send approved actions. Each action records whether BC accepted it and why not."""
    bc = client or BCClient()
    res = _Resolver(bc, location)
    for a in actions:
        if a.kind == "manual":
            a.response = "not sent — manual step"
            continue
        if a.kind in ("movement", "create_movement"):
            _movement(bc, res, a, register=a.kind == "movement")
            continue
        if a.kind == "post_receipt":
            try:
                _receipt(bc, res, a)
            except requests.RequestException as e:  # the entity sets do not exist before connector 1.0.0.16
                a.response = _needs(f"postReceipt not found: {str(e)[:160]}", "postReceipt", "1.0.0.16")
            continue
        row = res.find(a.entity, a.match)
        if row is None:
            a.response = "record not found in Business Central"
            continue
        # Takt works in base units; Min./Max. Qty. are in the bin content's UoM
        per = float(row.get("qtyPerUnitOfMeasure") or 1) or 1.0
        if a.kind == "limits":
            a.body = {k: round(v / per, 5) for k, v in a.body.items()}
        if a.kind == "register" and a.action == "registerParts":
            resp = bc.invoke_bound_action(a.entity, row["systemId"], a.action, a.body)
            a.sent = resp.ok
            a.response = "" if resp.ok else _needs(reason(resp.text), "registerParts", "1.0.0.14")
        elif a.kind == "register":
            _register(bc, res, a, row)
        elif a.action:
            resp = bc.invoke_bound_action(a.entity, row["systemId"], a.action, a.body)
            a.sent, a.response = resp.ok, "" if resp.ok else reason(resp.text)
        else:
            resp = bc.patch_entity(a.entity, row["systemId"], a.body)
            a.sent, a.response = resp.ok, "" if resp.ok else reason(resp.text)
    return actions


def _by_lot(task: dict) -> str:
    """A tracked item's count, lot by lot, as the journal wants it."""
    lots = [f"{'serial ' + p['serial'] if p.get('serial') else 'lot ' + p['lot']}"
            + ("" if p.get("serial") else f" × {p['qty']:g}") for p in part_engine.of(task) if p.get("lot") or p.get("serial")]
    return f" ({', '.join(lots)})" if lots else ""


def _receipt(bc: BCClient, res: _Resolver, a: Action) -> None:
    """Create the warehouse receipt when the order has none, then post what was counted."""
    doc = a.target.upper()
    source = a.body.get("source") or "purchase"

    def open_lines() -> dict[int, dict]:
        # an order number can be used by a purchase order and a transfer alike: the receipt
        # line says which document it receives
        return {int(r.get("sourceLineNo") or 0): r for r in res.rows("taktWhseReceiptLines", refresh=True)
                if str(r.get("sourceNo", "")).strip().upper() == doc and float(r.get("qtyOutstandingBase") or 0) > 0
                and receipt_source(r.get("sourceDocument")) == source}

    lines = open_lines()
    wanted = [ln["line_no"] for ln in a.body["lines"]]
    if any(n not in lines for n in wanted):
        location = res.find("taktWhseLocations", {"code": res.location})
        if location is None:
            a.response = "location not found in Business Central"
            return
        if source == "purchase":  # the action every connector from 1.0.0.16 has
            made = bc.invoke_bound_action("taktWhseLocations", location["systemId"], "createReceipt", {"sourceNos": doc})
            needs = ("createReceipt", "1.0.0.16")
        else:
            made = bc.invoke_bound_action("taktWhseLocations", location["systemId"], "createReceiptFrom",
                                          {"sourceDocument": source, "sourceNos": doc})
            needs = ("createReceiptFrom", "1.0.0.18")
        if not made.ok:
            a.response = _needs(reason(made.text), *needs)
            return
        lines = open_lines()
    missing = [n for n in wanted if n not in lines]
    if missing:
        a.response = f"order line {missing[0]} is not on a warehouse receipt"
        return
    by_receipt: dict[str, list[dict]] = {}
    for ln in a.body["lines"]:
        row = lines[ln["line_no"]]
        by_receipt.setdefault(str(row.get("no", "")).strip(), []).append(
            {"line": int(row["lineNo"]), "qtyBase": ln["qty"], "tracking": ln["tracking"]})
    headers = res.rows("taktWhseReceipts", refresh=True)
    posted = []
    for no, body in sorted(by_receipt.items()):
        header = next((h for h in headers if str(h.get("no", "")).strip() == no), None)
        if header is None:
            a.response = f"warehouse receipt {no} not found in Business Central"
            return
        resp = bc.invoke_bound_action("taktWhseReceipts", header["systemId"], "postReceipt",
                                      {"lines": json.dumps(body, separators=(",", ":"))})
        if not resp.ok:
            a.response = f"receipt {no}: {_needs(reason(resp.text), 'postReceipt', '1.0.0.16')}"
            return
        posted.append(no)
    a.sent = True
    a.response = f"receipt {', '.join(posted)} posted"


def sync_plates(store: WarehouseStore, location: str, client: Optional[BCClient] = None, rounds: int = 25) -> dict:
    """Send the license plates Business Central has not seen in their present state. They are
    Takt's own records there (tables of the Takt Connector): nothing in inventory changes."""
    if not store.plates(dirty=True):
        return {"sent": 0, "left": 0, "error": ""}
    bc = client or BCClient()
    res = _Resolver(bc, location)
    try:
        row = res.find("taktWhseLocations", {"code": res.location})
        if row is None:
            return {"sent": 0, "left": len(store.plates(dirty=True)), "error": "location not found in Business Central"}
        sent = 0
        for _ in range(rounds):
            batch, body = plate_work.sync_payload(store)
            if not batch:
                break
            resp = bc.invoke_bound_action("taktWhseLocations", row["systemId"], "syncPlates", {"plates": body})
            if not resp.ok:
                return {"sent": sent, "left": len(store.plates(dirty=True)),
                        "error": _needs(reason(resp.text), "syncPlates", "1.0.0.19")}
            for p in batch:
                store.mark_plate_synced(p["no"], p["updated_ts"])
            sent += len(batch)
    except requests.RequestException as e:
        return {"sent": 0, "left": len(store.plates(dirty=True)), "error": str(e)[:200]}
    return {"sent": sent, "left": len(store.plates(dirty=True)), "error": ""}


def _needs(why: str, action: str, version: str) -> str:
    """Business Central's answer when the published connector is older than the action."""
    if action.lower() in why.lower() and ("not found" in why.lower() or "no http resource" in why.lower()
                                           or "not exist" in why.lower()):
        return f"needs Takt Connector {version} or later — {why}"
    return why


def _register(bc: BCClient, res: _Resolver, a: Action, header: dict) -> None:
    """Set Qty. to Handle on every line of the activity (confirmed quantity, else zero), then register."""
    want = {ln["line_no"]: ln["qty_base"] for ln in a.lines}
    no = str(header.get("no", "")).strip()
    for line in res.rows("taktWhseActivityLines", refresh=True):
        if str(line.get("no", "")).strip() != no:
            continue
        if line.get("breakbulkNo"):
            continue  # the connector's register action sets these to open only the packs that were picked
        per = float(line.get("qtyPerUnitOfMeasure") or 1) or 1.0
        qty = round(want.get(int(line.get("lineNo") or 0), 0.0) / per, 5)
        if abs(float(line.get("qtyToHandle") or 0) - qty) < 1e-9:
            continue
        resp = bc.patch_entity("taktWhseActivityLines", line["systemId"], {"qtyToHandle": qty})
        if not resp.ok:
            a.response = f"line {line.get('lineNo')}: {reason(resp.text)}"
            return
    resp = bc.invoke_bound_action(a.entity, header["systemId"], "register", {})
    a.sent, a.response = resp.ok, "" if resp.ok else reason(resp.text)


def _split(rows: list[dict], qty_base: float) -> tuple[list[tuple[dict, float]], float]:
    """Share a base quantity over a bin's content rows for one item, cases before loose pieces.
    Returns (row, quantity in that row's unit) pairs and what could not be found."""
    parts: list[tuple[dict, float]] = []
    left = qty_base
    for r in sorted(rows, key=lambda r: -(float(r.get("qtyPerUnitOfMeasure") or 1) or 1.0)):
        per = float(r.get("qtyPerUnitOfMeasure") or 1) or 1.0
        free = float(r.get("quantityBase") or 0) - float(r.get("pickQuantityBase") or 0)
        take = min(free, left)
        if take <= 1e-9:
            continue
        parts.append((r, round(take / per, 5)))
        left -= take
    return parts, max(left, 0.0)


def _movement(bc: BCClient, res: _Resolver, a: Action, register: bool) -> None:
    """Create the BC movement for a move. register=True: the move is already done on the
    floor, so the movement is registered straight away."""
    want = {k: str(v).strip().upper() for k, v in a.match.items()}
    rows = [r for r in res.rows(a.entity) if all(str(r.get(k, "")).strip().upper() == v for k, v in want.items())]
    parts, missing = _split(rows, float(a.body["quantity"]))
    if not parts:
        a.response = "record not found in Business Central" if not rows else "nothing free to move in that bin"
        return
    before = ({str(r.get("no", "")).strip() for r in res.rows("taktWhseActivityLines", refresh=True)}
              if register else set())
    lot, serial = str(a.body.get("lot") or ""), str(a.body.get("serial") or "")
    for content, qty in parts:
        resp = bc.invoke_bound_action(a.entity, content["systemId"], "createMovement",
                                      {"toBinCode": a.body["toBinCode"], "quantity": qty})
        if not resp.ok:
            a.response = reason(resp.text)
            return
    if not register:
        a.sent = True
        a.response = "movement created" + (f"; {missing:g} more was not free to move" if missing > 1e-9 else "")
        return
    item = str(a.match["itemNo"]).upper()
    after = res.rows("taktWhseActivityLines", refresh=True)
    created = sorted({
        str(r.get("no", "")).strip()
        for r in after
        if str(r.get("no", "")).strip() not in before
        and str(r.get("itemNo", "")).strip().upper() == item
        and "movement" in str(r.get("activityType", "")).lower()
    })
    if len(created) != len(parts):
        a.response = "movement created; register it in Business Central (could not identify it uniquely)"
        return
    headers = res.rows("taktWhseActivities", refresh=True)
    for no in created:
        header = next((r for r in headers if str(r.get("no", "")).strip() == no), None)
        if header is None:
            a.response = f"movement {no} created; register it in Business Central"
            return
        if lot or serial:
            # Business Central chose the lot when it created the movement (FEFO) or left it blank:
            # register what was scanned
            mine = sorted((r for r in after if str(r.get("no", "")).strip() == no and not r.get("breakbulkNo")),
                          key=lambda r: int(r.get("lineNo") or 0))
            takes = [r for r in mine if str(r.get("actionType", "")).lower() == "take"]
            places = [r for r in mine if str(r.get("actionType", "")).lower() == "place"]
            if len(takes) != 1 or len(places) != 1:
                a.response = (f"movement {no} created; register it in Business Central "
                              "(it was written as several lines, so the lot scanned cannot be matched to one)")
                return
            handles = [{"take": int(takes[0]["lineNo"]), "place": int(places[0]["lineNo"]), "parts": [
                {"qtyBase": float(takes[0].get("qtyOutstandingBase") or 0), "bin": "", "toBin": "",
                 "lot": lot, "serial": serial, "uom": ""}]}]
            reg = bc.invoke_bound_action("taktWhseActivities", header["systemId"], "registerParts",
                                         {"parts": json.dumps(handles, separators=(",", ":"))})
            if not reg.ok:
                a.response = f"movement {no}: {_needs(reason(reg.text), 'registerParts', '1.0.0.14')}"
                return
            continue
        for line in after:  # a new movement has nothing in Qty. to Handle: this move is done, so all of it
            if str(line.get("no", "")).strip() == no and line.get("qtyToHandle") != line.get("qtyOutstanding"):
                resp = bc.patch_entity("taktWhseActivityLines", line["systemId"],
                                       {"qtyToHandle": line.get("qtyOutstanding")})
                if not resp.ok:
                    a.response = f"movement {no} line {line.get('lineNo')}: {reason(resp.text)}"
                    return
        reg = bc.invoke_bound_action("taktWhseActivities", header["systemId"], "register", {})
        if not reg.ok:
            a.response = f"movement {no}: {reason(reg.text)}"
            return
    a.sent = True
    a.response = f"movement {', '.join(created)} registered"
