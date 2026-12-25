"""Builds PlanningInputs from live Business Central via the Takt Connector.

All fields read here are standard BC planning data — this works on any BC
manufacturing tenant with the Takt Connector installed, no customization.

Everything a newer connector adds is asked for first and done without when the
connector in the company is older; `PlanningInputs.notes` says what was missing.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from statistics import median
from typing import Optional

from ..data.bc_client import BCClient
from ..data.materials import parse_lead_time_days
from ..data.semantics import time_to_minutes  # noqa: F401 (re-exported for planner uses)
from .engine import BomLine, Demand, PlanItem, PlanningInputs, StockLot, Supply


def _f(row: dict, key: str) -> float:
    try:
        return float(row.get(key) or 0)
    except (TypeError, ValueError):
        return 0.0


def _d(value) -> date | None:
    if not value:
        return None
    try:
        found = datetime.fromisoformat(str(value)[:10]).date()
    except ValueError:
        return None
    return found if found.year > 1900 else None  # Business Central's empty date is year 1


def _s(row: dict, key: str) -> str:
    return str(row.get(key) or "").strip()


_ENCODED = re.compile(r"_x([0-9A-Fa-f]{4})_")


def _norm_enum(value) -> str:
    """A Business Central enum as OData names it, back to its caption:
    'Fixed_x0020_Reorder_x0020_Qty_x002E_' is 'Fixed Reorder Qty.', 'Lot_x002D_for_x002D_Lot'
    is 'Lot-for-Lot'."""
    return _ENCODED.sub(lambda m: chr(int(m.group(1), 16)), str(value or "")).strip()


def _period_days(value) -> Optional[int]:
    """A planning period ('1W', '30D') in days; None when the item does not set one."""
    return parse_lead_time_days(value) if str(value or "").strip() else None


_ITEM_FIELDS = (
    "no,description,inventory,unitCost,leadTimeCalculation,routingNo,"
    "productionBOMNo,replenishmentSystem,manufacturingPolicy,reorderingPolicy,"
    "reorderPoint,reorderQuantity,maximumInventory,safetyStockQuantity,"
    "safetyLeadTime,minimumOrderQuantity,maximumOrderQuantity,orderMultiple,vendorNo"
)
_PERIOD_FIELDS = ",lotAccumulationPeriod,reschedulingPeriod,dampenerPeriod,dampenerQuantity,overflowLevel"


def _rows(bc: BCClient, entity: str, select: str, older: Optional[str] = None,
          filter_: Optional[str] = None) -> tuple[list[dict], bool]:
    """The rows, and whether the connector had everything asked for. `older` is what a
    connector before this one can answer; None means the entity itself is new."""
    try:
        return bc.get_all(entity, select=select, filter_=filter_), True
    except Exception:
        if older is None:
            return [], False
    try:
        return bc.get_all(entity, select=older, filter_=filter_), False
    except Exception:
        return [], False


ASSUMED_LEAD_DAYS = 14  # a purchased item whose card has no lead time and no receipts to go by


def _replenishment(value) -> str:
    text = _norm_enum(value).lower()
    return "prod" if "prod" in text else "transfer" if "transfer" in text else "purchase"


def _plan_item(r: dict, no: str) -> PlanItem:
    replenishment = _replenishment(r.get("replenishmentSystem"))
    lead = _period_days(r.get("leadTimeCalculation"))
    assumed = lead is None and replenishment == "purchase"
    return PlanItem(
        no=no,
        description=_s(r, "description"),
        on_hand=_f(r, "inventory"),
        unit_cost=_f(r, "unitCost"),
        replenishment=replenishment,
        policy=_norm_enum(r.get("reorderingPolicy")),
        manufacturing_policy=_norm_enum(r.get("manufacturingPolicy")),
        reorder_point=_f(r, "reorderPoint"),
        reorder_qty=_f(r, "reorderQuantity"),
        maximum_inventory=_f(r, "maximumInventory"),
        safety_stock=_f(r, "safetyStockQuantity"),
        safety_lead_days=_period_days(r.get("safetyLeadTime")) or 0,
        lead_days=ASSUMED_LEAD_DAYS if assumed else (lead or 0),
        lead_assumed=assumed,
        min_qty=_f(r, "minimumOrderQuantity"),
        max_qty=_f(r, "maximumOrderQuantity"),
        multiple=_f(r, "orderMultiple"),
        vendor_no=_s(r, "vendorNo"),
        routing_no=_s(r, "routingNo"),
        bom_no=_s(r, "productionBOMNo"),
        lot_accum_days=_period_days(r.get("lotAccumulationPeriod")),
        reschedule_days=_period_days(r.get("reschedulingPeriod")),
        dampener_days=_period_days(r.get("dampenerPeriod")),
        dampener_qty=_f(r, "dampenerQuantity"),
        overflow_level=_f(r, "overflowLevel"),
    )


def observed_lead_times(rows: list[dict], today: date, days: int = 365) -> dict[str, tuple[int, int]]:
    """Item -> (typical days from order to receipt, receipts counted), from posted receipts
    of the last year. The median, so one order placed months ahead does not skew it."""
    seen: dict[str, dict[str, int]] = {}
    for r in rows:
        ordered, received = _d(r.get("orderDate")), _d(r.get("postingDate"))
        item_no = _s(r, "itemNo")
        if not item_no or ordered is None or received is None or received < ordered:
            continue
        if (today - received).days > days:
            continue
        # several lines of one receipt are one delivery
        seen.setdefault(item_no, {})[_s(r, "documentNo") or f"{ordered}{received}"] = (received - ordered).days
    return {no: (int(round(median(v.values()))), len(v)) for no, v in seen.items()}


def in_transit_locations(stock: dict[tuple[str, str], float], transfer_rows: list[dict],
                         used: set[str]) -> set[str]:
    """Locations that hold nothing but what transfer orders have on the road. Business
    Central keeps a shipped transfer in an in-transit location until it is received; the
    transfer line already counts it as arriving, so it is not stock to plan. Nothing can be
    sold, bought, made or stored in bins there, and no transfer starts or ends there."""
    moving: dict[str, float] = {}
    ends: set[str] = set()
    for r in transfer_rows:
        moving[_s(r, "itemNo")] = moving.get(_s(r, "itemNo"), 0.0) + _f(r, "qtyInTransitBase")
        ends |= {_s(r, "transferFromCode").upper(), _s(r, "transferToCode").upper()}
    held: dict[str, dict[str, float]] = {}
    for (no, code), qty in stock.items():
        if abs(qty) > 1e-9:
            held.setdefault(code, {})[no] = qty
    return {code for code, at in held.items()
            if code and code not in ends and code not in used
            and all(0 < qty <= moving.get(no, 0.0) + 1e-6 for no, qty in at.items())}


def load_planning_inputs(
    client: BCClient | None = None,
    horizon_days: int = 90,
    bucket_days: int = 7,
    forecast_name: str = "",
    today: date | None = None,
    by_location: Optional[bool] = None,
    reschedule_days: Optional[int] = None,
    dampener_days: int = 5,
    lead_time_basis: str = "observed",
) -> PlanningInputs:
    bc = client or BCClient()
    today = today or date.today()
    notes: list[str] = []

    # ---- items, and stockkeeping units where a location plans differently ----
    item_rows, full = _rows(bc, "taktItems", _ITEM_FIELDS + _PERIOD_FIELDS, _ITEM_FIELDS)
    if not full:
        notes.append("Items' own lot accumulation, rescheduling and dampener periods are not "
                     "read: Takt Connector 1.0.0.21 adds them")
    items: dict[str, PlanItem] = {}
    for r in item_rows:
        no = _s(r, "no")
        if no:
            items[no] = _plan_item(r, no)

    sku_rows, has_skus = _rows(bc, "taktStockkeepingUnits", "itemNo,locationCode,variantCode,"
                               + _ITEM_FIELDS.replace("no,", "", 1).replace(",manufacturingPolicy", "")
                               + _PERIOD_FIELDS + ",transferFromCode")
    skus: dict[tuple[str, str], PlanItem] = {}
    for r in sku_rows:
        no, code = _s(r, "itemNo"), _s(r, "locationCode").upper()
        base = items.get(no)
        if base is None or _s(r, "variantCode"):
            continue
        sku = _plan_item(r, no)
        sku.location = code
        sku.transfer_from = _s(r, "transferFromCode").upper()
        sku.manufacturing_policy = base.manufacturing_policy
        # what a stockkeeping unit leaves blank comes from the item card
        sku.description = sku.description or base.description
        sku.unit_cost = sku.unit_cost or base.unit_cost
        sku.vendor_no = sku.vendor_no or base.vendor_no
        sku.routing_no = sku.routing_no or base.routing_no
        sku.bom_no = sku.bom_no or base.bom_no
        if not _s(r, "leadTimeCalculation") and sku.replenishment != "transfer":
            sku.lead_days, sku.lead_assumed = base.lead_days, base.lead_assumed
        elif sku.replenishment == "transfer":
            sku.lead_assumed = False
        skus[(no, code)] = sku

    # ---- stock: by location, and which of it cannot be used ----
    stock_rows, has_stock = _rows(bc, "taktItemStocks",
                                  "itemNo,locationCode,lotNo,expirationDate,remainingQuantity")
    stock: dict[tuple[str, str], float] = {}
    for r in stock_rows:
        key = (_s(r, "itemNo"), _s(r, "locationCode").upper())
        stock[key] = stock.get(key, 0.0) + _f(r, "remainingQuantity")

    blocked_lots: set[tuple[str, str]] = set()
    lot_info, _ = _rows(bc, "taktWhseLotInfos", "itemNo,lotNo,blocked")
    for r in lot_info:
        if r.get("blocked"):
            blocked_lots.add((_s(r, "itemNo"), _s(r, "lotNo")))
    blocked_bins: set[tuple[str, str]] = set()
    bin_rows, _ = _rows(bc, "taktWhseBins", "locationCode,code,blockMovement")
    for r in bin_rows:
        if _norm_enum(r.get("blockMovement")).lower() in ("outbound", "all"):
            blocked_bins.add((_s(r, "locationCode").upper(), _s(r, "code")))
    stock_lots: list[StockLot] = []
    whse_rows, _ = _rows(bc, "taktWhseLotBins",
                         "locationCode,itemNo,binCode,lotNo,expirationDate,qtyBase")
    whse_locations = {_s(r, "locationCode").upper() for r in whse_rows}
    for r in whse_rows:  # a location with bins: the warehouse knows the bin as well as the lot
        no, code, lot, qty = _s(r, "itemNo"), _s(r, "locationCode").upper(), _s(r, "lotNo"), _f(r, "qtyBase")
        if qty <= 0 or no not in items:
            continue
        expires = _d(r.get("expirationDate"))
        hold = (f"in blocked bin {_s(r, 'binCode')}" if (code, _s(r, "binCode")) in blocked_bins
                else "lot blocked" if lot and (no, lot) in blocked_lots else "")
        if hold or expires:
            stock_lots.append(StockLot(no, qty, location=code, lot_no=lot, expires=expires, hold=hold))
    for r in stock_rows:  # a location without bins: the item ledger knows the lot
        no, code, lot, qty = _s(r, "itemNo"), _s(r, "locationCode").upper(), _s(r, "lotNo"), _f(r, "remainingQuantity")
        if qty <= 0 or code in whse_locations or no not in items:
            continue
        expires = _d(r.get("expirationDate"))
        hold = "lot blocked" if lot and (no, lot) in blocked_lots else ""
        if hold or expires:
            stock_lots.append(StockLot(no, qty, location=code, lot_no=lot, expires=expires, hold=hold))

    # ---- demand: open sales, forecast net of them, components of orders that exist ----
    sales_rows, sales_located = _rows(
        bc, "taktSalesLines",
        "documentNo,itemNo,outstandingQty,shipmentDate,customerName,outstandingAmount,locationCode",
        "documentNo,itemNo,outstandingQty,shipmentDate,customerName,outstandingAmount",
        filter_="outstandingQty gt 0")
    order_rows, orders_located = _rows(bc, "taktProductionOrders",
                                       "no,status,dueDate,systemId,locationCode", "no,status,dueDate,systemId")
    line_rows, _ = _rows(bc, "taktProdOrderLines",
                         "status,prodOrderNo,itemNo,remainingQuantity,dueDate,locationCode",
                         "status,prodOrderNo,itemNo,remainingQuantity,dueDate")

    tr_rows: list[dict] = []
    if has_stock:
        tr_rows, _ = _rows(
            bc, "taktWhseTransferLines",
            "documentNo,lineNo,itemNo,transferFromCode,transferToCode,outstandingQtyBase,"
            "qtyInTransitBase,receiptDate,shipmentDate,systemId",
            "documentNo,lineNo,itemNo,transferFromCode,transferToCode,outstandingQtyBase,"
            "qtyInTransitBase,receiptDate,systemId")
        loc_rows, flagged = _rows(bc, "taktWhseLocations", "code,useAsInTransit", "code")
        if flagged:  # Takt Connector 1.0.0.22 says which locations are in-transit
            on_the_road = {_s(r, "code").upper() for r in loc_rows if r.get("useAsInTransit")}
            on_the_road &= {code for _, code in stock}
        else:
            on_the_road = in_transit_locations(
                stock, tr_rows,
                used={_s(r, "locationCode").upper() for r in [*sales_rows, *order_rows, *line_rows]}
                | {code for _, code in skus} | whse_locations)
        if on_the_road:
            stock = {key: qty for key, qty in stock.items() if key[1] not in on_the_road}
            stock_lots = [sl for sl in stock_lots if sl.location not in on_the_road]
            notes.append(f"Stock at {', '.join(sorted(on_the_road))} is on its way between locations: "
                         "it is counted as arriving on its transfer order, not as stock on hand")

    located = has_stock and sales_located and orders_located
    if by_location is None:
        places = {code for (_, code), qty in stock.items() if qty > 0}
        places |= {_s(r, "locationCode").upper() for r in sales_rows}
        by_location = located and len(places) > 1
    elif by_location and not located:
        notes.append("Planning by location needs Takt Connector 1.0.0.21 in Business Central; "
                     "this plan treats the company's stock as one pool")
        by_location = False
    if not located:
        notes.append("Stock by location, stockkeeping units and transfers are not read: "
                     "Takt Connector 1.0.0.21 adds them")

    def where(r: dict, key: str = "locationCode") -> str:
        return _s(r, key).upper() if by_location else ""

    demands: list[Demand] = []
    sales_by_bucket: dict[tuple[str, str, str], float] = {}
    for r in sales_rows:
        item_no = _s(r, "itemNo")
        due = _d(r.get("shipmentDate")) or today
        qty = _f(r, "outstandingQty")
        demands.append(Demand(item_no=item_no, due=max(due, today), quantity=qty,
                              kind="sales", document_no=_s(r, "documentNo"),
                              detail=_s(r, "customerName"), customer=_s(r, "customerName"),
                              amount=_f(r, "outstandingAmount"), location=where(r)))
        bucket = (item_no, where(r), due.strftime("%Y-%m"))
        sales_by_bucket[bucket] = sales_by_bucket.get(bucket, 0.0) + qty

    # forecast net of open sales in the same month (standard consumption logic)
    fc_rows, _ = _rows(bc, "taktForecastEntries",
                       "forecastName,itemNo,forecastDate,forecastQuantityBase,componentForecast,locationCode",
                       "forecastName,itemNo,forecastDate,forecastQuantityBase,componentForecast")
    for r in fc_rows:
        if forecast_name and _norm_enum(r.get("forecastName")).upper() != forecast_name.upper():
            continue
        if r.get("componentForecast"):
            continue
        item_no = _s(r, "itemNo")
        due = _d(r.get("forecastDate"))
        if due is None or due < today:
            continue
        qty = _f(r, "forecastQuantityBase")
        consumed = sales_by_bucket.get((item_no, where(r), due.strftime("%Y-%m")), 0.0)
        net = max(qty - consumed, 0.0)
        if net > 1e-9:
            demands.append(Demand(item_no=item_no, due=due, quantity=net, kind="forecast",
                                  document_no=_norm_enum(r.get("forecastName")),
                                  detail=f"forecast {qty:g} − open sales {consumed:g}",
                                  location=where(r)))

    # ---- supply: purchase orders, production orders, transfers ----
    supplies: list[Supply] = []
    po_rows, _ = _rows(
        bc, "taktPurchaseLines",
        "documentNo,lineNo,no,outstandingQtyBase,whseOutstandingQtyBase,expectedReceiptDate,"
        "locationCode,buyFromVendorNo,status,systemId",
        "documentNo,no,outstandingQtyBase,expectedReceiptDate")
    for r in po_rows:
        expected = _d(r.get("expectedReceiptDate"))
        supplies.append(Supply(
            item_no=_s(r, "no"),
            due=max(expected or today, today),
            quantity=_f(r, "outstandingQtyBase"),
            kind="purchase",
            document_no=_s(r, "documentNo"),
            location=where(r),
            line_no=int(_f(r, "lineNo")),
            system_id=_s(r, "systemId"),
            status=_norm_enum(r.get("status")),
            vendor_no=_s(r, "buyFromVendorNo"),
            firm=_f(r, "whseOutstandingQtyBase") > 0,  # already on a warehouse receipt
            original_due=expected,
        ))

    live: dict[tuple[str, str], dict] = {}  # (status, no) -> order
    for r in order_rows:
        st = _norm_enum(r.get("status")).lower()
        if st in ("released", "firm planned"):
            live[(st, _s(r, "no"))] = r
    item_of_order: dict[str, str] = {}
    for r in line_rows:
        st, no = _norm_enum(r.get("status")).lower(), _s(r, "prodOrderNo")
        order = live.get((st, no))
        if order is None:
            continue
        due = _d(r.get("dueDate")) or _d(order.get("dueDate")) or today
        item_of_order.setdefault(no, _s(r, "itemNo"))
        supplies.append(Supply(
            item_no=_s(r, "itemNo"),
            due=max(due, today),
            quantity=_f(r, "remainingQuantity"),
            kind="prod_order",
            document_no=no,
            location=where(r) or where(order),
            system_id=_s(order, "systemId"),
            status=_norm_enum(order.get("status")),
            firm=st == "released",
            original_due=due,
        ))

    comp_rows, _ = _rows(bc, "taktProdOrderComponents",
                         "status,prodOrderNo,itemNo,remainingQtyBase,dueDate,locationCode")
    for r in comp_rows:
        st, no = _norm_enum(r.get("status")).lower(), _s(r, "prodOrderNo")
        order = live.get((st, no))
        qty = _f(r, "remainingQtyBase")
        if order is None or qty <= 1e-9:
            continue
        due = _d(r.get("dueDate")) or _d(order.get("dueDate")) or today
        parent = item_of_order.get(no, "")
        demands.append(Demand(
            item_no=_s(r, "itemNo"), due=max(due, today), quantity=qty, kind="component",
            document_no=no, detail=f"for {parent} on production order {no}" if parent else f"production order {no}",
            location=where(r), parent=f"order:{no}"))

    if by_location:
        for r in tr_rows:
            waiting, moving = _f(r, "outstandingQtyBase"), _f(r, "qtyInTransitBase")
            arrives = _d(r.get("receiptDate")) or today
            if waiting + moving > 1e-9:
                supplies.append(Supply(
                    item_no=_s(r, "itemNo"), due=max(arrives, today), quantity=waiting + moving,
                    kind="transfer", document_no=_s(r, "documentNo"), location=_s(r, "transferToCode").upper(),
                    line_no=int(_f(r, "lineNo")), system_id=_s(r, "systemId"),
                    flexible=moving <= 1e-9, firm=moving > 1e-9, original_due=arrives))
            if waiting > 1e-9:  # still to leave the location it ships from
                demands.append(Demand(
                    item_no=_s(r, "itemNo"), due=max(_d(r.get("shipmentDate")) or arrives, today),
                    quantity=waiting, kind="transfer", document_no=_s(r, "documentNo"),
                    detail=f"to {_s(r, 'transferToCode')}", location=_s(r, "transferFromCode").upper()))

    if by_location:
        # a line without a location belongs where its item is kept, when that is one place
        kept: dict[str, set[str]] = {}
        for (no, code), qty in stock.items():
            if qty > 0 and code:
                kept.setdefault(no, set()).add(code)
        for (no, code) in skus:
            if code:
                kept.setdefault(no, set()).add(code)
        for row in [*demands, *supplies]:
            if row.location:
                kept.setdefault(row.item_no, set()).add(row.location)
        settled = 0
        for row in [*demands, *supplies]:
            if not row.location and len(kept.get(row.item_no, ())) == 1:
                row.location = next(iter(kept[row.item_no]))
                settled += 1
        if settled:
            notes.append(f"{settled} demand and supply lines without a location are planned at the "
                         "one location their item is kept")

    # ---- what vendors actually take ----
    receipt_rows, _ = _rows(
        bc, "taktPurchReceiptLines", "documentNo,itemNo,orderDate,postingDate",
        filter_=f"postingDate ge {(today - timedelta(days=365)).isoformat()}")
    for no, (days, count) in observed_lead_times(receipt_rows, today).items():
        for it in [items.get(no), *[s for (i, _), s in skus.items() if i == no]]:
            if it is not None:
                it.actual_lead_days, it.lead_samples = days, count

    bom_lines: list[BomLine] = []
    bom_rows, _ = _rows(bc, "taktProdBOMLines", "productionBOMNo,versionCode,type,no,quantityPer,scrapPct")
    for r in bom_rows:
        if _s(r, "versionCode"):
            continue
        if _norm_enum(r.get("type")).lower() != "item":
            continue
        bom_lines.append(BomLine(
            bom_no=_s(r, "productionBOMNo"),
            component_no=_s(r, "no"),
            quantity_per=_f(r, "quantityPer"),
            scrap_pct=_f(r, "scrapPct"),
        ))

    return PlanningInputs(
        today=today,
        items=items,
        demands=demands,
        supplies=supplies,
        bom_lines=bom_lines,
        horizon_days=horizon_days,
        bucket_days=bucket_days,
        stock_lots=stock_lots,
        by_location=bool(by_location),
        stock=stock if by_location else {},
        skus=skus if by_location else {},
        reschedule_days=reschedule_days,
        dampener_days=dampener_days,
        lead_time_basis=lead_time_basis,
        notes=notes,
    )
