"""Build a SchedulingProblem live from Business Central via the Takt Connector
custom API (api/vss/takt/v1.0).

Mirrors the NAV staging-loader semantics: BC kept NAV's manufacturing tables,
so field meanings (times in the routing UoM, Capacity (Effective), scrap
accumulation, reservation pegging) carry over unchanged.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta

from ..config import settings
from ..models import (
    ComponentInfo,
    DemandLink,
    OpenSalesLine,
    Operation,
    ProductionOrder,
    SchedulingProblem,
    WorkCenter,
)
from .bc_client import BCClient, parse_dt as _dt, fnum as _f
from .materials import ComponentDemand, SupplySchedule, compute_release_dates, parse_lead_time_days
from .semantics import (
    MS_PER_MINUTE,
    SRC_PROD_ORDER_COMPONENT,
    SRC_PROD_ORDER_LINE,
    SRC_SALES_LINE,
    SRC_TRANSFER_LINE,
    apply_wc_dimensions,
    cap_to_hours,
    derive_plant_calendar,
    lot_size,
    prune_unpegged_planned,
    soft_peg_sales,
    time_to_minutes,
)

_STATUS_INT = {"simulated": 0, "planned": 1, "firm planned": 2, "released": 3, "finished": 4}

# BC's Work Center Group, offered beside real dimensions as a board grouping
WC_GROUP_DIMENSION = "WC GROUP"


def _status_int(value) -> int:
    """BC enum -> NAV option int (handles 'Firm Planned', 'Firm_x0020_Planned', ints)."""
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value or "").replace("_x0020_", " ").replace("_", " ").strip().lower()
    return _STATUS_INT.get(text, 3)


def _time_hours(start, end) -> float:
    """'HH:MM:SS[.fff]' pair -> window hours (0 when unparseable)."""
    def _h(t) -> float | None:
        if not t or not isinstance(t, str):
            return None
        parts = t.split(":")
        try:
            return int(parts[0]) + int(parts[1]) / 60.0 + float(parts[2] or 0) / 3600.0
        except (ValueError, IndexError):
            return None

    s, e = _h(start), _h(end)
    if s is None or e is None or e <= s:
        return 0.0
    return e - s


def load_bc_problem(
    horizon_start: datetime | None = None,
    statuses: tuple[int, ...] = (1, 2, 3),
    max_orders: int | None = None,
    client: BCClient | None = None,
) -> SchedulingProblem:
    start = horizon_start or datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    bc = client or BCClient()

    # ---- work centers / machine centers ---------------------------------
    try:
        mc_rows = bc.get_all("taktMachineCenters", select="no,name,workCenterNo")
    except Exception:
        mc_rows = bc.get_all("taktMachineCenters", select="no,workCenterNo")  # a connector without the name
    mc_to_wc = {r["no"].strip(): (r.get("workCenterNo") or "").strip() for r in mc_rows}
    mc_name = {r["no"].strip(): (r.get("name") or "").strip() for r in mc_rows}
    machines_per_wc: dict[str, int] = defaultdict(int)
    machine_ids_per_wc: dict[str, list[str]] = defaultdict(list)
    for mc_no, wc_no in sorted(mc_to_wc.items()):
        machines_per_wc[wc_no] += 1
        machine_ids_per_wc[wc_no].append(mc_no)

    work_centers: list[WorkCenter] = []
    wc_eff: dict[str, float] = {}
    wc_uom: dict[str, str] = {}
    wc_queue_min: dict[str, float] = {}
    wc_select = "no,name,efficiency,unitOfMeasureCode,queueTime,queueTimeUnitOfMeasCode"
    try:
        wc_rows = bc.get_all("taktWorkCenters", select=wc_select + ",workCenterGroupCode")
    except Exception:
        wc_rows = bc.get_all("taktWorkCenters", select=wc_select)  # connector older than v1.0.0.8
    group_rows: list[tuple[str, str, str]] = []
    for r in wc_rows:
        wid = r["no"].strip()
        work_centers.append(
            WorkCenter(id=wid, name=(r.get("name") or "").strip(),
                       machines=max(machines_per_wc.get(wid, 0), 1),
                       machine_ids=machine_ids_per_wc.get(wid, []))
        )
        wc_eff[wid] = _f(r, "efficiency")
        wc_uom[wid] = (r.get("unitOfMeasureCode") or "").strip()
        wc_queue_min[wid] = time_to_minutes(_f(r, "queueTime"), r.get("queueTimeUnitOfMeasCode") or "")
        group_rows.append((wid, WC_GROUP_DIMENSION, r.get("workCenterGroupCode") or ""))

    # ---- work-center grouping: BC default dimensions + the work center group ----
    # Every BC tenant has work center groups; dimensions are there when the
    # client set them up. Both become board group/filter options.
    try:
        dim_rows = bc.get_all("taktWorkCenterDimensions", select="no,dimensionCode,dimensionValueCode")
    except Exception:
        dim_rows = []  # connector older than v1.0.0.8
    apply_wc_dimensions(
        work_centers,
        group_rows + [(r.get("no"), r.get("dimensionCode"), r.get("dimensionValueCode")) for r in dim_rows],
    )

    def _queue_minutes(center_id: str) -> float:
        # routing lines may point at a machine center; inherit its WC's queue time
        return wc_queue_min.get(center_id) or wc_queue_min.get(mc_to_wc.get(center_id, ""), 0.0)

    # ---- per-work-center shop calendar profile (Calendar Entry) ----------
    cal_to = start + timedelta(days=settings.horizon_days)
    cal_profile: dict[str, dict] = defaultdict(
        lambda: {"dates": set(), "weekdays": set(), "window_hours": 0.0, "cap_effective": 0.0}
    )
    for r in bc.get_all(
        "taktCalendarEntries",
        select="capacityType,no,date,startingTime,endingTime,capacityEffective",
        filter_=f"date ge {start.date().isoformat()} and date le {cal_to.date().isoformat()}",
    ):
        if str(r.get("capacityType") or "").replace("_x0020_", " ").strip().lower() not in (
            "work center", "workcenter", "0",
        ):
            continue
        d = _dt(r.get("date"))
        if d is None:
            continue
        p = cal_profile[(r.get("no") or "").strip()]
        p["dates"].add(d.date())
        p["weekdays"].add(d.weekday())
        p["window_hours"] += _time_hours(r.get("startingTime"), r.get("endingTime"))
        p["cap_effective"] += _f(r, "capacityEffective")
    wc_machine_daily: dict[str, float] = {}
    for wc in work_centers:
        p = cal_profile.get(wc.id)
        if not p or not p["dates"]:
            continue
        wc.days_week = len(p["weekdays"])
        total_days = len(p["dates"])
        # Capacity (Effective) = window x Capacity x Efficiency — real throughput
        # hours. Skip it when machine centers carry the parallelism (their count
        # is already in wc.machines; CapEffective would double it).
        eff_hours = cap_to_hours(p["cap_effective"], wc_uom.get(wc.id, ""))
        if wc.machines <= 1 and eff_hours > 0:
            daily = eff_hours / total_days
        elif wc_eff.get(wc.id):
            daily = p["window_hours"] / total_days * wc_eff[wc.id] / 100.0
        else:
            daily = p["window_hours"] / total_days
        wc.daily_hours = round(daily, 2)
        # what one machine of this work center can run in a day: its shifts at its efficiency
        wc_machine_daily[wc.id] = round(
            p["window_hours"] / total_days * (wc_eff.get(wc.id) or 100.0) / 100.0, 2)

    # ---- production orders + lines ---------------------------------------
    wanted = {s for s in statuses}
    po_headers = {
        (r["no"].strip(), _status_int(r.get("status"))): r
        for r in bc.get_all("taktProductionOrders", select="no,description,status,dueDate,systemId")
        if _status_int(r.get("status")) in wanted
    }
    orders: dict[str, ProductionOrder] = {}
    line_scrap_pct: dict[str, float] = {}
    line_rows = sorted(
        bc.get_all(
            "taktProdOrderLines",
            select="status,prodOrderNo,lineNo,itemNo,remainingQuantity,quantity,scrapPct",
        ),
        key=lambda r: (str(r.get("prodOrderNo")), int(r.get("lineNo") or 0)),
    )
    for r in line_rows:
        no = (r.get("prodOrderNo") or "").strip()
        st = _status_int(r.get("status"))
        header = po_headers.get((no, st))
        if header is None or _f(r, "remainingQuantity") <= 0:
            continue
        due = _dt(header.get("dueDate")) or start + timedelta(days=14)
        # BC due dates are date-only; treat as due END of that day so an order
        # completing the same afternoon isn't scored hours late.
        if due.hour == 0 and due.minute == 0:
            due = due + timedelta(hours=23, minutes=59)
        remaining = _f(r, "remainingQuantity")
        total = _f(r, "quantity")
        orders[no] = ProductionOrder(
            id=no,
            item_no=(r.get("itemNo") or "").strip(),
            description=(header.get("description") or "").strip(),
            nav_status=st,
            quantity=remaining,
            quantity_total=total,
            finished_qty=max(total - remaining, 0.0),
            due_date=due,
        )
        line_scrap_pct[no] = _f(r, "scrapPct")
    if max_orders:
        keep = sorted(orders.values(), key=lambda o: o.due_date)[: int(max_orders)]
        orders = {o.id: o for o in keep}

    # ---- posted output / consumption -------------------------------------
    posted_output: dict[tuple[str, str], float] = defaultdict(float)
    for r in bc.get_all("taktCapacityLedgerEntries", select="orderNo,operationNo,outputQuantity"):
        posted_output[((r.get("orderNo") or "").strip(), (r.get("operationNo") or "").strip())] += _f(
            r, "outputQuantity"
        )
    consumed: dict[tuple[str, str], float] = defaultdict(float)
    for r in bc.get_all(
        "taktItemLedgerEntries",
        select="orderNo,itemNo,quantity",
        filter_="entryType eq 'Consumption'",
    ):
        consumed[((r.get("orderNo") or "").strip(), (r.get("itemNo") or "").strip())] += -_f(
            r, "quantity"
        )

    # ---- routing lines -> operations --------------------------------------
    for r in bc.get_all(
        "taktProdOrderRoutingLines",
        select=(
            "status,prodOrderNo,operationNo,no,description,setupTime,runTime,"
            "setupTimeUnitOfMeasCode,runTimeUnitOfMeasCode,lotSize,"
            "expectedCapacityNeed,moveTime,waitTime,moveTimeUnitOfMeasCode,"
            "waitTimeUnitOfMeasCode,scrapFactorPct,sendAheadQuantity,"
            "concurrentCapacities,scrapFactorPctAccumulated,fixedScrapQtyAccum,"
            "startingDateTime,endingDateTime"
        ),
    ):
        order = orders.get((r.get("prodOrderNo") or "").strip())
        if order is None or _status_int(r.get("status")) != order.nav_status:
            continue
        op_no = (r.get("operationNo") or "").strip()
        setup_min = time_to_minutes(_f(r, "setupTime"), r.get("setupTimeUnitOfMeasCode") or "")
        capacity_need_ms = _f(r, "expectedCapacityNeed")
        if capacity_need_ms > 0:
            run_min = max(capacity_need_ms / MS_PER_MINUTE - setup_min, 0.0)
        else:
            # scrap inflates the quantity that must actually be run; Run Time
            # is per Lot Size units (e.g. one multi-cavity mold cycle)
            run_min = time_to_minutes(
                _f(r, "runTime")
                * lot_size(
                    order.quantity,
                    r.get("scrapFactorPctAccumulated"),
                    line_scrap_pct.get(order.id),
                    r.get("fixedScrapQtyAccum"),
                    max(_f(r, "scrapFactorPct"), 0.0),
                )
                / max(_f(r, "lotSize"), 1.0),
                r.get("runTimeUnitOfMeasCode") or "",
            )
        try:
            seq = int(op_no)
        except ValueError:
            seq = len(order.operations) * 10 + 10
        center = (r.get("no") or "").strip()
        order.operations.append(
            Operation(
                id=f"{order.id}:{op_no}",
                order_id=order.id,
                sequence=seq,
                work_center_id=center,
                description=(r.get("description") or "").strip(),
                setup_minutes=setup_min,
                run_minutes=run_min,
                move_minutes=time_to_minutes(_f(r, "moveTime"), r.get("moveTimeUnitOfMeasCode") or ""),
                wait_minutes=time_to_minutes(_f(r, "waitTime"), r.get("waitTimeUnitOfMeasCode") or ""),
                queue_minutes=_queue_minutes(center),
                send_ahead_qty=max(_f(r, "sendAheadQuantity"), 0.0),
                concurrent_capacities=max(int(_f(r, "concurrentCapacities")), 1),
                scrap_pct=max(_f(r, "scrapFactorPct"), 0.0),
                posted_output_qty=posted_output.get((order.id, op_no), 0.0),
                nav_start=_dt(r.get("startingDateTime")),
                nav_end=_dt(r.get("endingDateTime")),
            )
        )
    for o in orders.values():
        o.operations.sort(key=lambda op: op.sequence)

    # ---- pegging: reservation entries -> order links + demand links -------
    res_rows = bc.get_all(
        "taktReservationEntries",
        select=(
            "entryNo,positive,sourceType,sourceId,sourceRefNo,sourceProdOrderLine,"
            "itemNo,quantityBase,shipmentDate"
        ),
    )
    by_entry: dict[int, dict[bool, dict]] = defaultdict(dict)
    for r in res_rows:
        by_entry[int(r.get("entryNo") or 0)][bool(r.get("positive"))] = r

    open_sales_rows = bc.get_all(
        "taktSalesLines",
        select=(
            "documentNo,lineNo,customerName,customerTier,itemNo,description,"
            "outstandingQty,shipmentDate,outstandingAmount"
        ),
        filter_="outstandingQty gt 0",
    )
    sales_by_key = {
        ((r.get("documentNo") or "").strip(), int(r.get("lineNo") or 0)): r
        for r in open_sales_rows
    }

    order_supplied: set[tuple[str, str]] = set()
    reserved_sales: dict[tuple[str, int], float] = defaultdict(float)
    for pair in by_entry.values():
        pos, neg = pair.get(True), pair.get(False)
        if not pos or not neg:
            continue
        if int(pos.get("sourceType") or 0) != SRC_PROD_ORDER_LINE:
            continue  # supply side must be a prod order line
        supplier = (pos.get("sourceId") or "").strip()
        neg_type = int(neg.get("sourceType") or 0)
        item_no = (pos.get("itemNo") or "").strip()
        if neg_type == SRC_PROD_ORDER_COMPONENT:
            consumer = (neg.get("sourceId") or "").strip()
            order_supplied.add((consumer, item_no))
            order = orders.get(consumer)
            if (
                order is not None
                and supplier in orders
                and supplier != consumer
                and supplier not in order.predecessor_order_ids
            ):
                order.predecessor_order_ids.append(supplier)
                orders[supplier].demand_links.append(
                    DemandLink(kind="prod_order", document_no=consumer)
                )
        elif neg_type in (SRC_SALES_LINE, SRC_TRANSFER_LINE):
            order = orders.get(supplier)
            if order is None:
                continue
            doc_no = (neg.get("sourceId") or "").strip()
            line_no = int(neg.get("sourceRefNo") or 0)
            if neg_type == SRC_SALES_LINE:
                reserved_sales[(doc_no, line_no)] += abs(_f(neg, "quantityBase"))
            sl = sales_by_key.get((doc_no, line_no), {})
            order.demand_links.append(
                DemandLink(
                    kind="sales" if neg_type == SRC_SALES_LINE else "transfer",
                    document_no=doc_no,
                    line_no=line_no,
                    quantity=abs(_f(neg, "quantityBase")),
                    ship_date=_dt(neg.get("shipmentDate")) or _dt(sl.get("shipmentDate")),
                    customer=(sl.get("customerName") or "").strip(),
                    amount=_f(sl, "outstandingAmount"),
                    tier=(sl.get("customerTier") or "").strip(),
                )
            )

    # ---- components + supply ----------------------------------------------
    demands: list[ComponentDemand] = []
    demand_items: set[str] = set()
    for r in bc.get_all(
        "taktProdOrderComponents", select="status,prodOrderNo,itemNo,remainingQuantity"
    ):
        order_no = (r.get("prodOrderNo") or "").strip()
        order = orders.get(order_no)
        if order is None or _status_int(r.get("status")) != order.nav_status:
            continue
        qty = _f(r, "remainingQuantity")
        if qty <= 0:
            continue
        item_no = (r.get("itemNo") or "").strip()
        demands.append(
            ComponentDemand(
                order_id=order_no,
                item_no=item_no,
                qty=qty,
                supplied_by_prod_order=(order_no, item_no) in order_supplied,
            )
        )
        demand_items.add(item_no)

    supply: dict[str, SupplySchedule] = {}
    po_lines: dict[str, list[tuple[datetime, float, str]]] = {}
    item_desc: dict[str, str] = {}
    produced_items = {o.item_no for o in orders.values() if o.item_no}
    produced_on_hand: dict[str, float] = {}
    if demand_items or produced_items:
        for r in bc.get_all("taktItems", select="no,description,leadTimeCalculation,inventory"):
            item = (r.get("no") or "").strip()
            if item in produced_items:
                produced_on_hand[item] = _f(r, "inventory")
            if item not in demand_items:
                continue
            sched = supply.setdefault(item, SupplySchedule())
            sched.on_hand = _f(r, "inventory")
            sched.lead_days = parse_lead_time_days(r.get("leadTimeCalculation"))
            item_desc[item] = (r.get("description") or "").strip()

    if demand_items:
        for r in bc.get_all(
            "taktPurchaseLines",
            select="documentNo,no,outstandingQtyBase,expectedReceiptDate",
        ):
            item = (r.get("no") or "").strip()
            if item not in demand_items:
                continue
            qty = _f(r, "outstandingQtyBase")
            if qty <= 0:
                continue  # fully received line on a PO that is still open: nothing more is coming
            rec_date = max(_dt(r.get("expectedReceiptDate")) or start, start)
            supply.setdefault(item, SupplySchedule()).receipts.append((rec_date, qty))
            po_lines.setdefault(item, []).append((rec_date, qty, (r.get("documentNo") or "").strip()))

    open_sales = [
        OpenSalesLine(
            document_no=(r.get("documentNo") or "").strip(),
            line_no=int(r.get("lineNo") or 0),
            customer=(r.get("customerName") or "").strip(),
            item_no=(r.get("itemNo") or "").strip(),
            description=(r.get("description") or "").strip(),
            outstanding_qty=_f(r, "outstandingQty"),
            ship_date=_dt(r.get("shipmentDate")),
            amount=_f(r, "outstandingAmount"),
            tier=(r.get("customerTier") or "").strip(),
        )
        for r in open_sales_rows
    ]

    # Fallback pegging when the tenant doesn't use reservations: infer
    # sales<->order links by item + ship-date FIFO, netting stock first.
    soft_peg_sales(orders, open_sales, produced_on_hand, reserved_sales)
    prune_unpegged_planned(orders)
    demands = [d for d in demands if d.order_id in orders]

    compute_release_dates(list(orders.values()), demands, supply, start)

    for d in demands:
        order = orders.get(d.order_id)
        if order is None:
            continue
        sched = supply.get(d.item_no)
        pos = sorted(po_lines.get(d.item_no, []))
        nxt = pos[0] if pos else None
        order.components.append(
            ComponentInfo(
                item_no=d.item_no,
                description=item_desc.get(d.item_no, ""),
                required_qty=d.qty,
                on_hand=sched.on_hand if sched else 0.0,
                on_po=sum(q for _, q, _ in pos),
                next_receipt_date=nxt[0] if nxt else None,
                next_receipt_qty=nxt[1] if nxt else 0.0,
                next_receipt_po=nxt[2] if nxt else "",
                supplied_by_prod_order=d.supplied_by_prod_order,
                lead_days=sched.lead_days if sched else 0,
                consumed_qty=consumed.get((d.order_id, d.item_no), 0.0),
            )
        )

    kept = [o for o in orders.values() if sum(op.total_minutes for op in o.operations) > 0]
    kept_ids = {o.id for o in kept}

    # A routing can name one machine center instead of its work center: that operation runs
    # on that machine and no other. Such a machine is a center of its own on the board, with
    # its name, one machine, and the shifts of the work center it belongs to.
    by_id = {wc.id: wc for wc in work_centers}
    for center in sorted({op.work_center_id for o in kept for op in o.operations}):
        parent = by_id.get(mc_to_wc.get(center, ""))
        if center in by_id or center not in mc_to_wc:
            continue
        work_centers.append(WorkCenter(
            id=center, name=mc_name.get(center) or center, machines=1,
            daily_hours=wc_machine_daily.get(parent.id) if parent else None,
            days_week=parent.days_week if parent else None,
            dimensions=dict(parent.dimensions) if parent else {},
        ))
    for o in kept:
        o.predecessor_order_ids = [p for p in o.predecessor_order_ids if p in kept_ids]

    return SchedulingProblem(
        horizon_start=start,
        calendar=derive_plant_calendar(work_centers),
        work_centers=work_centers,
        orders=kept,
        open_sales=open_sales,
    )
