"""Build a warehouse Snapshot live from Business Central through the Takt
Connector warehouse API (taktWhse* entity sets).

Read-only. Field meanings follow the BC tables: quantities are the (Base)
fields, Pick Quantity (Base) is what open pick lines have already claimed.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

from ..data.bc_client import BCClient, fnum as _f, parse_dt as _dt
from .models import (
    ActivityLine,
    Bin,
    BinContent,
    BinType,
    Door,
    HistoryLine,
    ExpectedLot,
    InboundLine,
    Item,
    LotStock,
    OutboundLine,
    Snapshot,
    Worker,
    Zone,
)
from .settings import WarehouseSettings

_ACTIVITY = {"pick": "pick", "put-away": "put-away", "movement": "movement"}
_BLOCK = {"": "", "inbound": "inbound", "outbound": "outbound", "all": "all"}


def _t(value) -> str:
    """BC enum / code -> plain trimmed text ('Put_x002D_away' -> 'Put-away')."""
    return (str(value or "").replace("_x0020_", " ").replace("_x002D_", "-").replace("_x002E_", ".")).strip()


def _q(value: str) -> str:
    return value.replace("'", "''")


def _lots(bc: BCClient, by_loc: str, tracked: set[str]) -> list[LotStock]:
    """Warehouse entries added up per bin, item, lot and serial number."""
    found: dict[tuple, LotStock] = {}
    for r in bc.iter_rows("taktWhseLotBins", filter_=by_loc):
        item, lot, serial = _t(r.get("itemNo")), _t(r.get("lotNo")), _t(r.get("serialNo"))
        if item not in tracked or not (lot or serial):
            continue
        key = (_t(r.get("binCode")), item, lot, serial)
        s = found.setdefault(key, LotStock(bin=key[0], item_no=item, lot_no=lot, serial_no=serial))
        s.qty += _f(r, "qtyBase")
        expiry = _dt(r.get("expirationDate"))
        if expiry and expiry.year > 1900 and (s.expiry is None or expiry.date() > s.expiry):
            s.expiry = expiry.date()
    blocked_lots = {(_t(r.get("itemNo")), _t(r.get("lotNo")))
                    for r in bc.get_all("taktWhseLotInfos", filter_="blocked eq true")}
    blocked_serials = {(_t(r.get("itemNo")), _t(r.get("serialNo")))
                       for r in bc.get_all("taktWhseSerialInfos", filter_="blocked eq true")}
    out = []
    for s in found.values():
        if s.qty <= 1e-9:
            continue
        s.blocked = (s.item_no, s.lot_no) in blocked_lots or (s.item_no, s.serial_no) in blocked_serials
        out.append(s)
    return out


# the tables whose lines a warehouse receipt can receive, as Business Central numbers them
_PURCHASE_LINE, _SALES_LINE, _TRANSFER_LINE = 39, 37, 5741
# how the Source Document of a warehouse receipt line reads for each kind Takt receives
_RECEIPT_SOURCE = {"purchase": "purchase order", "transfer": "inbound transfer", "return": "sales return order"}


def receipt_source(source_document) -> str:
    """purchase | transfer | return for a warehouse receipt line's Source Document, else ''."""
    text = _t(source_document).lower()
    return next((kind for kind, name in _RECEIPT_SOURCE.items() if name == text), "")


def _expected_lots(bc: BCClient, by_loc: str) -> dict[tuple[str, str, int], list[ExpectedLot]]:
    """Lot and serial numbers already on the lines that bring stock in, by (kind, order, line)."""
    try:
        rows = bc.get_all("taktWhseSourceTrackings", filter_=by_loc)
    except Exception:
        return {}  # connector older than v1.0.0.18
    found: dict[tuple, dict[tuple[str, str], ExpectedLot]] = {}
    for r in rows:
        table, subtype = int(_f(r, "sourceType")), int(_f(r, "sourceSubtype"))
        line = int(_f(r, "sourceRefNo"))
        if table == _PURCHASE_LINE and subtype == 1:
            kind = "purchase"
        elif table == _SALES_LINE and subtype == 5:
            kind = "return"
        elif table == _TRANSFER_LINE and subtype == 1 and int(_f(r, "sourceProdOrderLine")):
            # shipped and in transit: the entry hangs on a derived line and names the real one here
            kind, line = "transfer", int(_f(r, "sourceProdOrderLine"))
        else:
            continue
        lot, serial, qty = _t(r.get("lotNo")), _t(r.get("serialNo")), abs(_f(r, "quantityBase"))
        if not (lot or serial) or qty <= 0:
            continue
        e = found.setdefault((kind, _t(r.get("sourceId")), line), {}).setdefault(
            (lot, serial), ExpectedLot(lot_no=lot, serial_no=serial))
        e.qty += qty
        expiry = _dt(r.get("expirationDate"))
        if expiry and expiry.year > 1900 and e.expiry is None:
            e.expiry = expiry.date()
    return {k: sorted(v.values(), key=lambda e: (e.lot_no, e.serial_no)) for k, v in found.items()}


def load_bc_snapshot(
    settings: Optional[WarehouseSettings] = None,
    client: Optional[BCClient] = None,
    as_of: Optional[datetime] = None,
) -> Snapshot:
    settings = settings or WarehouseSettings()
    bc = client or BCClient()
    now = as_of or datetime.now().replace(second=0, microsecond=0)

    locations = bc.get_all("taktWhseLocations")
    wanted = settings.location.strip().upper()
    loc = next((r for r in locations if _t(r.get("code")).upper() == wanted), None) if wanted else None
    if loc is None and not wanted:
        loc = (next((r for r in locations if r.get("directedPutAwayAndPick")), None)
               or next((r for r in locations if r.get("binMandatory")), None))
    if loc is None:
        raise RuntimeError(
            f"Location '{settings.location}' not found in Business Central" if wanted
            else "No Business Central location uses bins — Takt Warehouse needs a bin-mandatory location"
        )
    code = _t(loc.get("code"))
    by_loc = f"locationCode eq '{_q(code)}'"

    snap = Snapshot(
        as_of=now, location=code, source="bc", directed=bool(loc.get("directedPutAwayAndPick")),
        receipt_bin=_t(loc.get("receiptBinCode")), shipment_bin=_t(loc.get("shipmentBinCode")),
        adjustment_bin=_t(loc.get("adjustmentBinCode")), cross_dock_bin=_t(loc.get("crossDockBinCode")),
        to_production_bin=_t(loc.get("toProductionBinCode")),
        doors=[Door(code=d.code, direction=d.direction) for d in settings.doors],
        sandbox=bool(loc.get("sandbox")),
    )
    snap.bin_types = [
        BinType(code=_t(r.get("code")), receive=bool(r.get("receive")), ship=bool(r.get("ship")),
                put_away=bool(r.get("putAway")), pick=bool(r.get("pick")))
        for r in bc.get_all("taktWhseBinTypes")
    ]
    snap.zones = [Zone(code=_t(r.get("code")), description=_t(r.get("description")))
                  for r in bc.get_all("taktWhseZones", filter_=by_loc)]
    snap.bins = [
        Bin(code=_t(r.get("code")), zone=_t(r.get("zoneCode")), bin_type=_t(r.get("binTypeCode")),
            description=_t(r.get("description")), ranking=int(_f(r, "binRanking")),
            max_cubage=_f(r, "maximumCubage"), max_weight=_f(r, "maximumWeight"),
            block=_BLOCK.get(_t(r.get("blockMovement")).lower(), ""),
            dedicated=bool(r.get("dedicated")), cross_dock=bool(r.get("crossDockBin")))
        for r in bc.get_all("taktWhseBins", filter_=by_loc)
    ]

    # ---- history first: it also dates the stock in each bin -------------------
    since = (now - timedelta(days=settings.history_days)).date()
    newest_in: dict[tuple[str, str], datetime] = {}
    for r in bc.iter_rows(
        "taktWhseEntries",
        select="registeringDate,binCode,itemNo,qtyBase,entryType,whseDocumentType,referenceDocument,whseDocumentNo",
        filter_=f"{by_loc} and registeringDate ge {since.isoformat()}",
    ):
        day = _dt(r.get("registeringDate"))
        if day is None:
            continue
        bin_code, item, qty = _t(r.get("binCode")), _t(r.get("itemNo")), _f(r, "qtyBase")
        ref = _t(r.get("referenceDocument")).lower()
        doc_type = _t(r.get("whseDocumentType")).lower()
        entry = _t(r.get("entryType")).lower()
        if qty > 0 and bin_code != snap.adjustment_bin:
            key = (bin_code, item)
            if key not in newest_in or day > newest_in[key]:
                newest_in[key] = day
        if ref == "pick":
            kind = "pick" if qty < 0 else ""  # the Place half lands in the ship bin
        elif ref in ("put-away", "movement"):
            kind = ref if qty > 0 else ""
        elif "adjmt" in entry and doc_type in ("whse. journal", "whse. phys. inventory") \
                and bin_code != snap.adjustment_bin:
            kind = "adjustment"
        else:
            kind = ""
        if kind:
            snap.history.append(HistoryLine(day=day.date(), kind=kind, item_no=item, bin=bin_code, qty=qty,
                                            document_no=_t(r.get("whseDocumentNo"))))

    # ---- stock ------------------------------------------------------------------
    # one row per bin and item: variants and units of measure are added up in base units
    merged: dict[tuple[str, str], BinContent] = {}
    for r in bc.iter_rows("taktWhseBinContents", filter_=by_loc):
        qty = _f(r, "quantityBase")
        fixed = bool(r.get("fixed"))
        if qty == 0 and not fixed:
            continue
        per = _f(r, "qtyPerUnitOfMeasure") or 1.0  # Min./Max. Qty. are in the bin content's UoM
        item = _t(r.get("itemNo"))
        bin_code = _t(r.get("binCode"))
        seen = newest_in.get((bin_code, item))
        row = BinContent(
            bin=bin_code, item_no=item, qty=qty, fixed=fixed, default=bool(r.get("default")),
            min_qty=_f(r, "minQty") * per, max_qty=_f(r, "maxQty") * per,
            pick_qty=_f(r, "pickQuantityBase"), last_inbound=seen.date() if seen else None,
            uom=_t(r.get("unitOfMeasureCode")) if per > 1 else "", per=per,
            loose=qty if per <= 1 else 0.0,
        )
        have = merged.get((bin_code, item))
        if have is None:
            merged[(bin_code, item)] = row
        else:
            if row.per > have.per and qty > 0:  # cases and loose pieces together: the bin is a case bin
                have.uom, have.per = row.uom, row.per
            have.qty += row.qty
            have.loose += row.loose
            have.pick_qty += row.pick_qty
            have.min_qty += row.min_qty
            have.max_qty += row.max_qty
            have.fixed = have.fixed or row.fixed
            have.default = have.default or row.default
    snap.contents = list(merged.values())
    stocked = {c.item_no for c in snap.contents}

    # ---- outbound: warehouse shipments --------------------------------------------
    agent: dict[str, str] = {}
    for r in bc.get_all("taktWhseShipments", select="no,shippingAgentCode", filter_=by_loc):
        agent[_t(r.get("no"))] = _t(r.get("shippingAgentCode"))
    ship_rows = [r for r in bc.iter_rows("taktWhseShipmentLines", filter_=by_loc)
                 if _f(r, "qtyOutstandingBase") > 0]
    # order value comes from the sales line; a sales line on several shipments is shared out by quantity
    try:
        value = {(_t(r.get("documentNo")), int(_f(r, "lineNo"))): _f(r, "outstandingAmount")
                 for r in bc.iter_rows("taktSalesLines", select="documentNo,lineNo,outstandingAmount")}
    except Exception:
        value = {}
    on_shipments: dict[tuple[str, int], float] = {}
    for r in ship_rows:
        key = (_t(r.get("sourceNo")), int(_f(r, "sourceLineNo")))
        on_shipments[key] = on_shipments.get(key, 0.0) + _f(r, "qtyOutstandingBase")
    for r in ship_rows:
        outstanding = _f(r, "qtyOutstandingBase")
        source = (_t(r.get("sourceNo")), int(_f(r, "sourceLineNo")))
        ship = _dt(r.get("shipmentDate")) or _dt(r.get("dueDate")) or now
        no = _t(r.get("no"))
        snap.outbound.append(OutboundLine(
            source_type="transfer" if "transfer" in _t(r.get("sourceDocument")).lower() else "sales",
            document_no=_t(r.get("sourceNo")), line_no=int(_f(r, "sourceLineNo")),
            customer=_t(r.get("destinationName")) or _t(r.get("destinationNo")),
            customer_no=_t(r.get("destinationNo")),
            item_no=_t(r.get("itemNo")), qty=outstanding,
            qty_picked=max(_f(r, "qtyPickedBase") - _f(r, "qtyShippedBase"), 0.0),
            qty_on_pick=_f(r, "pickQtyBase"), ship_date=ship.date(), carrier=agent.get(no, ""),
            ship_complete=_t(r.get("shippingAdvice")).lower() == "complete",
            shipment_no=no, to_bin=_t(r.get("binCode")) or snap.shipment_bin,
            amount=round(value.get(source, 0.0) * outstanding / on_shipments[source], 2),
        ))

    # ---- released sales orders not yet given to the warehouse ----------------------
    try:
        sales = bc.get_all("taktWhseSalesLines", filter_=by_loc)
    except Exception:
        sales = []  # connector older than v1.0.0.12
    for r in sales:
        outstanding = _f(r, "outstandingQtyBase")
        free = outstanding - _f(r, "whseOutstandingQtyBase")
        if _t(r.get("status")).lower() != "released" or free <= 0 or outstanding <= 0:
            continue
        ship = _dt(r.get("shipmentDate")) or now
        snap.pending.append(OutboundLine(
            source_type="sales", document_no=_t(r.get("documentNo")), line_no=int(_f(r, "lineNo")),
            customer=_t(r.get("sellToCustomerName")) or _t(r.get("sellToCustomerNo")),
            customer_no=_t(r.get("sellToCustomerNo")), item_no=_t(r.get("itemNo")), qty=free,
            ship_date=ship.date(), carrier=_t(r.get("shippingAgentCode")),
            ship_complete=_t(r.get("shippingAdvice")).lower() == "complete", pending=True,
            amount=round(_f(r, "outstandingAmountLCY") * free / outstanding, 2),
            ship_to_code=_t(r.get("shipToCode")), ship_to_name=_t(r.get("shipToName")),
            ship_to_city=_t(r.get("shipToCity")), ship_to_region=_t(r.get("shipToCounty")),
            external_no=_t(r.get("externalDocumentNo")), to_bin=snap.shipment_bin,
        ))

    # ---- outbound: released production components at this location -----------------
    try:
        comps = bc.get_all(
            "taktProdOrderComponents",
            select="status,prodOrderNo,lineNo,itemNo,remainingQtyBase,expectedQtyBase,locationCode,binCode,"
                   "dueDate,qtyPickedBase,pickQtyBase",
            filter_=by_loc,
        )
    except Exception:
        comps = []  # connector older than v1.0.0.9
    for r in comps:
        if _t(r.get("status")).lower() != "released" or _f(r, "remainingQtyBase") <= 0:
            continue
        due = _dt(r.get("dueDate")) or now
        remaining = _f(r, "remainingQtyBase")
        consumed = max(_f(r, "expectedQtyBase") - remaining, 0.0)
        staged = min(max(_f(r, "qtyPickedBase") - consumed, 0.0), remaining)  # picked, not yet consumed
        snap.outbound.append(OutboundLine(
            source_type="production", document_no=_t(r.get("prodOrderNo")), line_no=int(_f(r, "lineNo")),
            item_no=_t(r.get("itemNo")), qty=remaining, qty_picked=staged,
            qty_on_pick=_f(r, "pickQtyBase"), ship_date=due.date(), due=due, priority=2,
            to_bin=_t(r.get("binCode")) or snap.to_production_bin,
        ))

    # ---- inbound: purchase orders, transfers from other locations, sales returns ----
    try:
        po_lines = bc.get_all("taktPurchaseLines", filter_=by_loc)
    except Exception:
        po_lines = []  # connector older than v1.0.0.9
    try:
        transfer_lines = bc.get_all("taktWhseTransferLines", filter_=f"transferToCode eq '{_q(code)}'")
        return_lines = bc.get_all("taktWhseReturnLines", filter_=by_loc)
    except Exception:
        transfer_lines, return_lines = [], []  # connector older than v1.0.0.18
    try:
        rcpt_lines = [r for r in bc.get_all("taktWhseReceiptLines", filter_=by_loc) if _f(r, "qtyOutstandingBase") > 0]
    except Exception:
        rcpt_lines = []
    on_receipt = {(receipt_source(r.get("sourceDocument")), _t(r.get("sourceNo")), int(_f(r, "sourceLineNo"))): r
                  for r in rcpt_lines}
    expected_lots = _expected_lots(bc, by_loc)

    def arrival(value):
        """A transfer or a return need not carry a date; it is then expected today."""
        when = _dt(value)
        return when.date() if when and when.year > 1900 else now.date()

    def inbound(kind: str, r: dict, item_no: str, qty: float, expected, **more) -> None:
        doc, line_no = _t(r.get("documentNo")), int(_f(r, "lineNo"))
        per = _f(r, "qtyPerUnitOfMeasure") or 1.0
        rcpt = on_receipt.get((kind, doc, line_no), {})
        snap.inbound.append(InboundLine(
            source_type=kind, document_no=doc, line_no=line_no, item_no=item_no, qty=qty, expected=expected,
            description=_t(r.get("description")), uom=_t(r.get("unitOfMeasureCode")) if per > 1 else "", per=per,
            # a connector before 1.0.0.16 does not say; an order that is not released then fails when posted
            released=_t(r.get("status")).lower() in ("released", ""),
            receipt_no=_t(rcpt.get("no")), receipt_line=int(_f(rcpt, "lineNo")) if rcpt else 0,
            expected_lots=expected_lots.get((kind, doc, line_no), []), **more,
        ))

    for r in po_lines:
        qty = _f(r, "outstandingQtyBase")
        expected = _dt(r.get("expectedReceiptDate"))
        if qty <= 0 or expected is None:
            continue
        inbound("purchase", r, _t(r.get("no")), qty, expected.date(),
                vendor=_t(r.get("buyFromVendorNo")), vendor_name=_t(r.get("buyFromVendorName")))
    for r in transfer_lines:
        # still to be shipped by the other location, plus what is on the road; only the second
        # can be received
        in_transit = _f(r, "qtyInTransitBase")
        qty = _f(r, "outstandingQtyBase") + in_transit
        if qty <= 0:
            continue
        inbound("transfer", r, _t(r.get("itemNo")), qty, arrival(r.get("receiptDate")),
                receivable=in_transit, vendor=_t(r.get("transferFromCode")),
                vendor_name=_t(r.get("transferFromName")) or _t(r.get("transferFromCode")))
    for r in return_lines:
        qty = _f(r, "outstandingQtyBase")
        if qty <= 0:
            continue
        inbound("return", r, _t(r.get("itemNo")), qty, arrival(r.get("shipmentDate")),
                vendor=_t(r.get("sellToCustomerNo")), vendor_name=_t(r.get("sellToCustomerName")))

    # ---- open warehouse activities ---------------------------------------------------
    # Orders in pieces against stock in cases: BC writes "take 1 case, place 12 pieces" (breakbulk)
    # in front of the pick. Those two lines are a unit conversion inside the bin, not a walk, so they
    # are not activities here; they only tell which unit the picker really handles.
    act_rows = list(bc.iter_rows("taktWhseActivityLines", filter_=by_loc))
    opened: dict[tuple, tuple[str, float]] = {}
    for r in act_rows:
        if _f(r, "breakbulkNo") and _t(r.get("actionType")).lower() == "take":
            opened[(_t(r.get("no")), _t(r.get("sourceNo")), int(_f(r, "sourceLineNo")), _t(r.get("itemNo")),
                    _t(r.get("binCode")))] = (_t(r.get("unitOfMeasureCode")), _f(r, "qtyPerUnitOfMeasure"))
    # What open documents have claimed in each bin. Business Central's Pick Quantity (Base) on a
    # bin content adds up the take lines of every unit unless a unit filter is set, so a case
    # opened for a pick counts twice: once as the case, once as its pieces. What really leaves
    # the bin is the take lines that are not a breakbulk.
    claimed: dict[tuple[str, str], float] = {}
    for r in act_rows:
        if _t(r.get("actionType")).lower() == "take" and not _f(r, "breakbulkNo"):
            key = (_t(r.get("binCode")), _t(r.get("itemNo")))
            claimed[key] = claimed.get(key, 0.0) + _f(r, "qtyOutstandingBase")
    for c in snap.contents:
        c.pick_qty = claimed.get((c.bin, c.item_no), 0.0)
    for r in act_rows:
        kind = _ACTIVITY.get(_t(r.get("activityType")).lower())
        qty = _f(r, "qtyOutstandingBase")
        if kind is None or qty <= 0 or _f(r, "breakbulkNo"):
            continue
        per = _f(r, "qtyPerUnitOfMeasure")
        bulk = opened.get((_t(r.get("no")), _t(r.get("sourceNo")), int(_f(r, "sourceLineNo")),
                           _t(r.get("itemNo")), _t(r.get("binCode"))))
        pack = (_t(r.get("unitOfMeasureCode")), per) if per > 1 else bulk or ("", 0.0)
        expiry = _dt(r.get("expirationDate"))
        snap.activities.append(ActivityLine(
            activity_type=kind, no=_t(r.get("no")), line_no=int(_f(r, "lineNo")),
            action=_t(r.get("actionType")).lower() or "take", item_no=_t(r.get("itemNo")),
            bin=_t(r.get("binCode")), qty=qty, source_no=_t(r.get("sourceNo")),
            source_line=int(_f(r, "sourceLineNo")), pack_uom=pack[0], pack_qty=pack[1],
            uom=_t(r.get("unitOfMeasureCode")), breakbulk=per <= 1 and bulk is not None,
            lot_no=_t(r.get("lotNo")), serial_no=_t(r.get("serialNo")),
            expiry=expiry.date() if expiry and expiry.year > 1900 else None,
        ))

    # ---- items: everything stocked, demanded or expected here --------------------------
    active = (stocked | {o.item_no for o in snap.outbound} | {i.item_no for i in snap.inbound}
              | {o.item_no for o in snap.pending})
    dims: dict[tuple[str, str], tuple[float, float]] = {}
    for r in bc.iter_rows("taktWhseItemUnits", select="itemNo,code,cubage,weight"):
        dims[(_t(r.get("itemNo")), _t(r.get("code")))] = (_f(r, "cubage"), _f(r, "weight"))
    try:
        codes = {_t(r.get("code")): r for r in bc.get_all("taktWhseItemTrackingCodes")}
    except Exception:
        codes = {}  # connector older than v1.0.0.14: tracking is not read, Business Central still enforces it
    for r in bc.iter_rows("taktWhseItems"):
        no = _t(r.get("no"))
        if no not in active:
            continue
        code = codes.get(_t(r.get("itemTrackingCode")), {})
        uom = _t(r.get("baseUnitOfMeasure"))
        cubage, weight = dims.get((no, uom), (0.0, 0.0))
        counted = _dt(r.get("lastCountingPeriodUpdate"))
        snap.items.append(Item(
            no=no, description=_t(r.get("description")), base_uom=uom, unit_cubage=cubage,
            unit_weight=weight, unit_cost=_f(r, "unitCost"),
            put_away_template=_t(r.get("putAwayTemplateCode")),
            counting_period=_t(r.get("physInvtCountingPeriodCode")),
            last_counted=counted.date() if counted else None,
            lot_tracked=bool(code.get("lotWarehouseTracking")),
            serial_tracked=bool(code.get("snWarehouseTracking")),
            expiry_dates=bool(code.get("useExpirationDates")),
            strict_expiry=bool(code.get("strictExpirationPosting")),
            lot_receipt=bool(code.get("lotSpecificTracking") or code.get("lotPurchaseInboundTracking")),
            serial_receipt=bool(code.get("snSpecificTracking") or code.get("snPurchaseInboundTracking")),
            lot_return=bool(code.get("lotSpecificTracking") or code.get("lotSalesInboundTracking")),
            serial_return=bool(code.get("snSpecificTracking") or code.get("snSalesInboundTracking")),
            expiry_entry=bool(code.get("manExpirDateEntryReqd")),
        ))

    # ---- lots and serial numbers in each bin, for tracked items -------------------------
    tracked = {i.no for i in snap.items if i.tracking}
    if tracked:
        snap.lots = _lots(bc, by_loc, tracked)

    snap.workers = [
        Worker(badge=_t(r.get("userId")), name=_t(r.get("userId")))
        for r in bc.get_all("taktWhseEmployees", filter_=by_loc)
    ]
    return snap
