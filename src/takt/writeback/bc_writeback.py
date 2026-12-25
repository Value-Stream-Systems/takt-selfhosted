"""Write schedule results back to Business Central via the Takt Connector API.

Never write BC SQL directly — the `reschedule` bound action on the
taktProductionOrders API page runs full AL validation (Validate("Due Date")),
so reservations, routing dates and planning stay consistent.

Default is dry-run: payloads are returned but not sent until the planner
approves in the dashboard and execute is requested.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from ..data.bc_client import BCClient


@dataclass
class WritebackAction:
    kind: str  # "prod_order_due_date"
    document_no: str
    new_date: date
    detail: str = ""
    sent: bool = False
    response: str = ""


@dataclass
class WritebackResult:
    dry_run: bool
    actions: list[WritebackAction] = field(default_factory=list)


def propose_writeback(order_dates: dict[str, date]) -> WritebackResult:
    """Build (but do not send) write-back actions from scheduled completions."""
    result = WritebackResult(dry_run=True)
    for order_no, new_due in sorted(order_dates.items()):
        result.actions.append(
            WritebackAction(
                kind="prod_order_due_date",
                document_no=order_no,
                new_date=new_due,
                detail=f"Set production order {order_no} due date to {new_due.isoformat()}",
            )
        )
    return result


def execute_writeback(result: WritebackResult) -> WritebackResult:
    """Send approved actions to BC. Requires BC_* settings."""
    bc = BCClient()  # raises RuntimeError when BC_* env vars are missing
    # Resolve order no -> systemId for the bound-action URL (released orders only).
    id_by_no: dict[str, str] = {}
    for row in bc.iter_rows("taktProductionOrders", select="no,status,systemId"):
        status = str(row.get("status") or "").replace("_x0020_", " ").lower()
        if "released" in status or "firm" in status:
            id_by_no[(row.get("no") or "").strip()] = row.get("systemId", "")
    for action in result.actions:
        if action.kind != "prod_order_due_date":
            continue
        system_id = id_by_no.get(action.document_no)
        if not system_id:
            action.sent = False
            action.response = "order not found or not Released/Firm Planned in BC"
            continue
        resp = bc.invoke_bound_action(
            "taktProductionOrders",
            system_id,
            "reschedule",
            {"newDueDate": action.new_date.isoformat()},
        )
        action.sent = resp.ok
        action.response = resp.text[:500]
    result.dry_run = False
    return result


def post_floor_output(groups: list[dict]) -> list[dict]:
    """Post Takt Floor captured quantities as BC output journal lines.

    groups: [{order_id, operation_no, qty_good, qty_scrap, run_minutes}].
    Returns the groups annotated with sent/response. Quantities only by
    default — runMinutes participates only when > 0.
    """
    bc = BCClient()
    id_by_no: dict[str, str] = {}
    for row in bc.iter_rows("taktProductionOrders", select="no,status,systemId"):
        status = str(row.get("status") or "").replace("_x0020_", " ").lower()
        if "released" in status:
            id_by_no[(row.get("no") or "").strip()] = row.get("systemId", "")
    out: list[dict] = []
    for g in groups:
        system_id = id_by_no.get(g["order_id"])
        if not system_id:
            out.append({**g, "sent": False, "response": "order not found or not Released in BC"})
            continue
        resp = bc.invoke_bound_action(
            "taktProductionOrders",
            system_id,
            "postOutput",
            {
                "operationNo": g.get("operation_no", ""),
                "outputQuantity": g.get("qty_good", 0) or 0,
                "scrapQuantity": g.get("qty_scrap", 0) or 0,
                "runMinutes": g.get("run_minutes", 0) or 0,
            },
        )
        out.append({**g, "sent": resp.ok, "response": resp.text[:300]})
    return out


def apply_routing_times(proposals: list[dict]) -> list[dict]:
    """Write floor-measured time standards to BC master routing lines.

    proposals: [{item_no, operation_no, new_setup_minutes|None, new_run_minutes|None}]
    (run minutes are per unit, master-routing semantics). A None time is kept
    unchanged (-1 sentinel for the AL action). Times are converted into each
    routing line's own unit of measure before sending.
    """
    from ..data.semantics import minutes_to_time

    bc = BCClient()
    routing_by_item: dict[str, str] = {}
    for row in bc.iter_rows("taktItems", select="no,routingNo"):
        rn = (row.get("routingNo") or "").strip()
        if rn:
            routing_by_item[(row.get("no") or "").strip()] = rn
    lines: dict[tuple[str, str], dict] = {}
    for row in bc.iter_rows(
        "taktRoutingLines",
        select=(
            "systemId,routingNo,versionCode,operationNo,setupTime,runTime,lotSize,"
            "setupTimeUnitOfMeasCode,runTimeUnitOfMeasCode"
        ),
    ):
        if (row.get("versionCode") or "").strip():
            continue  # base version lines only
        key = ((row.get("routingNo") or "").strip(), (row.get("operationNo") or "").strip())
        lines[key] = row

    out: list[dict] = []
    for p in proposals:
        item_no = (p.get("item_no") or "").strip()
        op_no = (p.get("operation_no") or "").strip()
        routing_no = routing_by_item.get(item_no)
        if not routing_no:
            out.append({**p, "sent": False, "response": f"no routing on item {item_no}"})
            continue
        line = lines.get((routing_no, op_no))
        if line is None:
            out.append({**p, "sent": False, "response": f"routing {routing_no} has no operation {op_no}"})
            continue
        setup = p.get("new_setup_minutes")
        run = p.get("new_run_minutes")
        # master Run Time is per Lot Size units (one multi-cavity mold cycle)
        try:
            line_lot = max(float(line.get("lotSize") or 0), 1.0)
        except (TypeError, ValueError):
            line_lot = 1.0
        payload = {
            "newSetupTime": (
                round(minutes_to_time(float(setup), line.get("setupTimeUnitOfMeasCode") or ""), 5)
                if setup is not None
                else -1
            ),
            "newRunTime": (
                round(
                    minutes_to_time(float(run) * line_lot, line.get("runTimeUnitOfMeasCode") or ""),
                    5,
                )
                if run is not None
                else -1
            ),
        }
        resp = bc.invoke_bound_action("taktRoutingLines", line["systemId"], "updateTimes", payload)
        out.append({**p, "routing_no": routing_no, "sent": resp.ok, "response": resp.text[:300]})
    return out


def _missing(resp) -> bool:
    """The connector in this company is older than the action asked for."""
    text = resp.text or ""
    return resp.status_code == 404 or "BadRequest_NotFound" in text or "No HTTP resource" in text


def _error(resp) -> str:
    try:
        return str(resp.json().get("error", {}).get("message") or resp.text)[:300]
    except Exception:
        return (resp.text or f"HTTP {resp.status_code}")[:300]


def _created(bc: BCClient, resp) -> dict:
    """The record a create action points at (the Location of its answer), or {}."""
    try:
        if resp.ok and resp.content:
            body = resp.json()
            if isinstance(body, dict) and (body.get("documentNo") or body.get("no")):
                return body
        url = resp.headers.get("Location") or resp.headers.get("OData-EntityId") or ""
        return bc.get_url(url) if url else {}
    except Exception:
        return {}


def execute_proposals(proposals: list[dict]) -> list[dict]:
    """Create BC documents from approved Takt Planner proposals.

    prod proposals      -> Firm Planned production orders (bound action on the item,
                           full AL validation + refresh), at the proposal's location
    purchase proposals  -> purchase order lines with the proposal's expected receipt
                           date and location, one order per vendor and location per run
    transfer proposals  -> transfer orders between the two locations

    A company whose connector is older than 1.0.0.21 gets production orders without a
    location and purchase orders through the standard API, as before.
    """
    bc = BCClient()
    item_sid = {
        (r.get("no") or "").strip(): r.get("systemId", "")
        for r in bc.iter_rows("taktItems", select="no,systemId")
    }
    results: list[dict] = []

    def item_id(p: dict) -> str:
        sid = item_sid.get(p["item_no"], "")
        if not sid:
            results.append({**p, "sent": False, "response": "item not found in BC"})
        return sid

    # --- production: one Firm Planned order per proposal -------------------
    for p in [x for x in proposals if x.get("type") == "prod"]:
        sid = item_id(p)
        if not sid:
            continue
        resp = bc.invoke_bound_action(
            "taktItems", sid, "createProductionOrderAt",
            {"quantity": p["quantity"], "dueDate": p["due_date"], "locationCode": p.get("location") or ""})
        older = _missing(resp)
        if older and p.get("location"):
            results.append({**p, "sent": False, "response":
                            "a production order at a location needs Takt Connector 1.0.0.21"})
            continue
        if older:  # the older action answers with the item, not with the order it made
            resp = bc.invoke_bound_action(
                "taktItems", sid, "createProductionOrder",
                {"quantity": p["quantity"], "dueDate": p["due_date"]})
        made = _created(bc, resp).get("no", "") if resp.ok and not older else ""
        results.append({**p, "sent": resp.ok, "document_no": made,
                        "response": (f"Production order {made}".strip() if resp.ok else _error(resp))})

    # --- transfers ----------------------------------------------------------
    for p in [x for x in proposals if x.get("type") == "transfer"]:
        sid = item_id(p)
        if not sid:
            continue
        resp = bc.invoke_bound_action(
            "taktItems", sid, "createTransferOrder",
            {"fromLocation": p.get("from_location", ""), "toLocation": p.get("location", ""),
             "quantity": p["quantity"], "shipmentDate": p.get("order_date") or p["due_date"]})
        if _missing(resp):
            results.append({**p, "sent": False,
                            "response": "transfer orders need Takt Connector 1.0.0.21"})
            continue
        made = _created(bc, resp).get("documentNo", "") if resp.ok else ""
        results.append({**p, "sent": resp.ok, "document_no": made,
                        "response": (f"Transfer order {made}".strip() if resp.ok else _error(resp))})

    # --- purchases: one order per vendor and location -----------------------
    groups: dict[tuple[str, str], list[dict]] = {}
    for p in [x for x in proposals if x.get("type") == "purchase"]:
        if not p.get("vendor_no"):
            results.append({**p, "sent": False, "response": "no default vendor on item"})
            continue
        groups.setdefault((p["vendor_no"], p.get("location", "")), []).append(p)
    for (vendor, location), rows in groups.items():
        document_no = ""
        standard = None  # the order made through the standard API when the connector is older
        for p in rows:
            sid = item_id(p)
            if not sid:
                continue
            if standard is None:
                resp = bc.invoke_bound_action(
                    "taktItems", sid, "createPurchaseLine",
                    {"vendorNo": vendor, "quantity": p["quantity"],
                     "expectedReceiptDate": p["due_date"], "locationCode": location,
                     "documentNo": document_no})
                if not _missing(resp):
                    line = _created(bc, resp) if resp.ok else {}
                    document_no = line.get("documentNo", "") or document_no
                    results.append({**p, "sent": resp.ok, "document_no": line.get("documentNo", ""),
                                    "response": (f"PO {line.get('documentNo', '')}".strip()
                                                 if resp.ok else _error(resp))})
                    continue
                hdr = bc.post_standard("purchaseOrders", {"vendorNumber": vendor})
                if not hdr.ok:
                    results.append({**p, "sent": False, "response": f"PO header: {_error(hdr)}"})
                    continue
                standard = hdr.json()
            lr = bc.post_standard(
                f"purchaseOrders({standard['id']})/purchaseOrderLines",
                {"lineType": "Item", "lineObjectNumber": p["item_no"], "quantity": p["quantity"]})
            results.append({**p, "sent": lr.ok, "document_no": standard.get("number", ""),
                            "response": f"PO {standard.get('number', '')}" if lr.ok else _error(lr)})
    return results


_ACTION_SETS = {"purchase": "taktPurchaseLines", "prod_order": "taktProductionOrders"}


def execute_actions(actions: list[dict]) -> list[dict]:
    """Apply approved changes to orders that already exist: a new date, a new quantity,
    or calling the order off. Each goes through a bound action that runs the same AL
    validation a buyer or planner changing the document would."""
    bc = BCClient()
    results: list[dict] = []
    for a in actions:
        entity = _ACTION_SETS.get(a.get("kind", ""))
        if entity is None:
            results.append({**a, "sent": False,
                            "response": "change this transfer order in Business Central"})
            continue
        sid = a.get("system_id") or ""
        if not sid:
            results.append({**a, "sent": False, "response": "the order was not found in BC"})
            continue
        purchase = a["kind"] == "purchase"
        steps: list[tuple[str, dict]] = []
        if a["action"] == "cancel":
            steps.append(("cancelRemaining" if purchase else "cancelOrder", {}))
        else:
            if a["action"] in ("reschedule", "reschedule_change") and a.get("new_due_date"):
                steps.append(("reschedule", {"newDate" if purchase else "newDueDate": a["new_due_date"]}))
            if a["action"] in ("change_qty", "reschedule_change") and a.get("new_quantity"):
                steps.append(("changeQuantity", {"newQuantity": a["new_quantity"]}))
        sent, said = bool(steps), []
        for name, body in steps:
            resp = bc.invoke_bound_action(entity, sid, name, body)
            if _missing(resp):
                sent = False
                said.append("this change needs Takt Connector 1.0.0.21 in Business Central")
                break
            if not resp.ok:
                sent = False
                said.append(_error(resp))
                break
            said.append({"reschedule": "date changed", "changeQuantity": "quantity changed",
                         "cancelRemaining": "called off", "cancelOrder": "deleted"}[name])
        results.append({**a, "sent": sent, "response": "; ".join(said) or "nothing to change"})
    return results
