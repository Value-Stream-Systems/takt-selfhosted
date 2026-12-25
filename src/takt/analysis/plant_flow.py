"""Plant flow: problem materials -> work centers -> customers.

One payload for the plant flow view: the three columns, the bands between
them (hours and order counts, with the late share), the risk callouts, and
the work that moves between plants for the map.
"""
from __future__ import annotations

from collections import defaultdict

from ..models import ScheduleResult, SchedulingProblem

OTHER_MATERIALS = "mat:__other"
OTHER_CUSTOMERS = "cust:__other"
STOCK = "cust:__stock"
_CALLOUTS = 3
_LATE_LIST = 10
_ORDER_IDS = 400


def _inherited_sales(problem: SchedulingProblem) -> dict[str, dict[tuple[str, int], tuple[str, float]]]:
    """Sales lines each order serves: its own, else those of the orders it feeds."""
    orders = {o.id: o for o in problem.orders}
    consumers: dict[str, list[str]] = defaultdict(list)
    for o in problem.orders:
        for p in o.predecessor_order_ids:
            consumers[p].append(o.id)
    memo: dict[str, dict[tuple[str, int], tuple[str, float]]] = {}

    def lines(oid: str, stack: frozenset[str]) -> dict[tuple[str, int], tuple[str, float]]:
        if oid in memo:
            return memo[oid]
        if oid in stack or oid not in orders:  # cycle guard
            return {}
        own = {
            (d.document_no, d.line_no): (d.customer, d.amount)
            for d in orders[oid].demand_links
            if d.kind == "sales" and d.customer
        }
        if not own:
            for c in consumers.get(oid, ()):
                own.update(lines(c, stack | {oid}))
        memo[oid] = own
        return own

    return {o.id: lines(o.id, frozenset()) for o in problem.orders}


def _problem_materials(order) -> dict[str, dict]:
    """Materials holding this order up: waiting on a PO, or short with nothing on order."""
    comps = {c.item_no: c for c in order.components if not c.supplied_by_prod_order}
    out: dict[str, dict] = {}
    for g in order.material_gates:
        c = comps.get(g.item_no)
        out[g.item_no] = {
            "state": "po" if g.reason == "po_receipt" else "short",
            "ready": g.ready,
            "comp": c,
        }
    for item, c in comps.items():
        if item not in out and c.on_hand < c.required_qty and c.on_po <= 0:
            out[item] = {"state": "short", "ready": None, "comp": c}
    return out


def build_plant_flow(
    problem: SchedulingProblem,
    result: ScheduleResult,
    max_materials: int = 14,
    max_customers: int = 14,
) -> dict:
    orders = {o.id: o for o in problem.orders}
    res = {r.order_id: r for r in result.orders}
    centers = {w.id: w for w in problem.work_centers}
    sales = _inherited_sales(problem)
    is_late = lambda oid: bool(res.get(oid) and res[oid].late)  # noqa: E731

    ops_by_order: dict[str, list] = defaultdict(list)
    for so in result.operations:
        if so.order_id in orders:
            ops_by_order[so.order_id].append(so)
    for ops in ops_by_order.values():
        ops.sort(key=lambda s: (s.start, s.operation_id))

    # hours each order spends on each work center
    order_wc_hours: dict[str, dict[str, float]] = {}
    for oid, ops in ops_by_order.items():
        by_wc: dict[str, float] = defaultdict(float)
        for so in ops:
            by_wc[so.work_center_id] += (so.setup_minutes + so.run_minutes) / 60.0
        order_wc_hours[oid] = by_wc

    # A sales line is at risk when the order that fills it finishes after the promised ship date,
    # the same rule as the Customers tab. An order can be late against its own due date and
    # still ship on time.
    late_lines: set[tuple[str, int]] = set()
    for oid, o in orders.items():
        r = res.get(oid)
        if r is None:
            continue
        for d in o.demand_links:
            if d.kind == "sales" and d.customer and r.completion.date() > (d.ship_date or r.due_date).date():
                late_lines.add((d.document_no, d.line_no))

    def at_risk(order_ids) -> float:
        lines: dict[tuple[str, int], float] = {}
        for oid in order_ids:
            for key, (_, amount) in sales[oid].items():
                if key in late_lines:
                    lines[key] = amount
        return round(sum(lines.values()), 0)

    def late_list(order_ids) -> list[dict]:
        late = sorted((oid for oid in order_ids if is_late(oid)), key=lambda oid: -res[oid].tardiness_minutes)
        rows = []
        for oid in late[:_LATE_LIST]:
            o = orders[oid]
            customers = sorted({c for c, _ in sales[oid].values()})
            rows.append({
                "id": oid,
                "item": o.item_no,
                "due": o.due_date.date().isoformat(),
                "daysLate": round(res[oid].tardiness_minutes / 1440.0, 1),
                "customer": customers[0] if customers else "",
            })
        return rows

    new_bands = lambda: defaultdict(lambda: {"hours": 0.0, "lateHours": 0.0, "orders": set(), "late": set()})  # noqa: E731
    links = new_bands()

    def band(src: str, dst: str, oid: str, hours: float, into: dict | None = None) -> None:
        b = (links if into is None else into)[(src, dst)]
        b["hours"] += hours
        b["orders"].add(oid)
        if is_late(oid):
            b["lateHours"] += hours
            b["late"].add(oid)

    # ---- work centers ----
    wc_orders: dict[str, set[str]] = defaultdict(set)
    wc_hours: dict[str, float] = defaultdict(float)
    wc_ops: dict[str, int] = defaultdict(int)
    for so in result.operations:
        if so.order_id not in orders:
            continue
        wc_orders[so.work_center_id].add(so.order_id)
        wc_hours[so.work_center_id] += (so.setup_minutes + so.run_minutes) / 60.0
        wc_ops[so.work_center_id] += 1

    # ---- materials ----
    mats: dict[str, dict] = {}
    for oid, o in orders.items():
        if oid not in ops_by_order:
            continue
        for item, m in _problem_materials(o).items():
            c = m["comp"]
            node = mats.setdefault(item, {
                "item": item, "desc": (c.description if c else "")[:60], "state": m["state"], "ready": None,
                "po": "", "poDate": None, "onHand": c.on_hand if c else 0.0, "onPo": c.on_po if c else 0.0,
                "leadDays": c.lead_days if c else 0, "orders": set(), "by_po": defaultdict(set),
            })
            if m["state"] == "short":
                node["state"] = "short"
            if m["ready"] and (node["ready"] is None or m["ready"] > node["ready"]):
                node["ready"] = m["ready"]
            if c and c.next_receipt_po:
                node["by_po"][c.next_receipt_po].add(oid)
                if not node["po"]:
                    node["po"] = c.next_receipt_po
                    node["poDate"] = c.next_receipt_date
            node["orders"].add(oid)

    mat_rank = sorted(mats.values(), key=lambda m: (-len(m["orders"]), -sum(is_late(o) for o in m["orders"]), m["item"]))
    shown_mats = {m["item"] for m in mat_rank[:max_materials]}
    mat_id = lambda item: f"mat:{item}" if item in shown_mats else OTHER_MATERIALS  # noqa: E731
    for m in mats.values():
        for oid in m["orders"]:
            for wc_id, hours in order_wc_hours[oid].items():
                band(mat_id(m["item"]), f"wc:{wc_id}", oid, hours)

    # ---- customers ----
    cust_orders: dict[str, set[str]] = defaultdict(set)
    cust_lines: dict[str, dict[tuple[str, int], float]] = defaultdict(dict)
    cust_risk_lines: dict[str, dict[tuple[str, int], float]] = defaultdict(dict)
    order_split: dict[str, dict[str, float]] = {}
    for oid in ops_by_order:
        by_cust: dict[str, float] = defaultdict(float)
        for key, (customer, amount) in sales[oid].items():
            by_cust[customer] += amount
            cust_lines[customer][key] = amount
            if key in late_lines:
                cust_risk_lines[customer][key] = amount
        for customer in by_cust:
            cust_orders[customer].add(oid)
        total = sum(by_cust.values())
        if not by_cust:
            order_split[oid] = {"": 1.0}
        elif total > 0:
            order_split[oid] = {c: a / total for c, a in by_cust.items()}
        else:
            order_split[oid] = {c: 1.0 / len(by_cust) for c in by_cust}

    cust_rank = sorted(
        cust_orders,
        key=lambda c: (-sum(cust_risk_lines[c].values()), -sum(cust_lines[c].values()), -len(cust_orders[c]), c),
    )
    shown_custs = set(cust_rank[:max_customers])
    cust_id = lambda c: STOCK if not c else (f"cust:{c}" if c in shown_custs else OTHER_CUSTOMERS)  # noqa: E731
    stock_orders: set[str] = set()
    cust_hours: dict[str, float] = defaultdict(float)
    for oid, split in order_split.items():
        if "" in split:
            stock_orders.add(oid)
        for customer, share in split.items():
            for wc_id, hours in order_wc_hours[oid].items():
                band(f"wc:{wc_id}", cust_id(customer), oid, hours * share)
                cust_hours[cust_id(customer)] += hours * share

    # ---- nodes ----
    util = result.kpis.get("work_center_utilization_pct", {})
    nodes: list[dict] = []
    for wc_id, oids in wc_orders.items():
        wc = centers.get(wc_id)
        late = [o for o in oids if is_late(o)]
        nodes.append({
            "id": f"wc:{wc_id}", "type": "wc", "wcId": wc_id, "label": (wc.name if wc and wc.name else wc_id),
            "machines": wc.machines if wc else 1, "infinite": bool(wc.infinite) if wc else False,
            "dimensions": dict(wc.dimensions) if wc else {},
            "hours": round(wc_hours[wc_id], 1), "ops": wc_ops[wc_id], "orders": len(oids), "lateOrders": len(late),
            "utilizationPct": util.get(wc_id, 0.0), "revenueAtRisk": at_risk(oids), "late": late_list(oids),
        })

    def material_node(node_id: str, items: list[dict]) -> dict:
        oids = set().union(*(m["orders"] for m in items))
        one = items[0] if len(items) == 1 and node_id != OTHER_MATERIALS else None
        gated_by_po = max((len(v) for m in items for v in m["by_po"].values()), default=0)
        return {
            "id": node_id, "type": "material",
            "label": one["item"] if one else f"{len(items)} more materials",
            "desc": one["desc"] if one else "",
            "state": "short" if any(m["state"] == "short" for m in items) else "po",
            "po": one["po"] if one else "",
            "poDate": one["poDate"].date().isoformat() if one and one["poDate"] else None,
            "ready": one["ready"].date().isoformat() if one and one["ready"] else None,
            "onHand": round(one["onHand"], 1) if one else None, "onPo": round(one["onPo"], 1) if one else None,
            "leadDays": one["leadDays"] if one else None,
            "hours": round(sum(order_wc_hours[o][w] for o in oids for w in order_wc_hours[o]), 1),
            "orders": len(oids), "lateOrders": sum(is_late(o) for o in oids), "ordersOnPo": gated_by_po,
            "revenueAtRisk": at_risk(oids), "late": late_list(oids), "orderIds": sorted(oids)[:_ORDER_IDS],
        }

    for m in mat_rank[:max_materials]:
        nodes.append(material_node(f"mat:{m['item']}", [m]))
    if len(mat_rank) > max_materials:
        nodes.append(material_node(OTHER_MATERIALS, mat_rank[max_materials:]))

    def customer_node(node_id: str, label: str, names: list[str], oids: set[str]) -> dict:
        lines: dict[tuple[str, int], float] = {}
        risk: dict[tuple[str, int], float] = {}
        for c in names:
            lines.update(cust_lines[c])
            risk.update(cust_risk_lines[c])
        return {
            "id": node_id, "type": "customer", "label": label,
            "hours": round(cust_hours[node_id], 1),
            "orders": len(oids), "lateOrders": sum(is_late(o) for o in oids),
            "revenue": round(sum(lines.values()), 0), "revenueAtRisk": round(sum(risk.values()), 0),
            "late": late_list(oids), "orderIds": sorted(oids)[:_ORDER_IDS],
        }

    for c in cust_rank[:max_customers]:
        nodes.append(customer_node(f"cust:{c}", c, [c], cust_orders[c]))
    rest = cust_rank[max_customers:]
    if rest:
        nodes.append(customer_node(OTHER_CUSTOMERS, f"{len(rest)} more customers", rest,
                                   set().union(*(cust_orders[c] for c in rest))))
    if stock_orders:
        nodes.append(customer_node(STOCK, "Stock (no customer)", [], stock_orders))

    by_id = {n["id"]: n for n in nodes}

    def as_links(bands: dict, keep=lambda s, t: True) -> list[dict]:
        return [
            {"source": s, "target": t, "hours": round(b["hours"], 1), "lateHours": round(b["lateHours"], 1),
             "orders": len(b["orders"]), "lateOrders": len(b["late"])}
            for (s, t), b in bands.items()
            if keep(s, t)
        ]

    out_links = as_links(links, lambda s, t: s in by_id and t in by_id)

    # the same bands with a whole lane (one value of a work-center dimension) as the middle card,
    # counted per order so an order crossing three work centers of a lane is one order, not three
    codes = sorted({code for w in problem.work_centers for code in w.dimensions})
    lane_links: dict[str, list[dict]] = {}
    for code in codes:
        bands = new_bands()
        for oid, by_wc in order_wc_hours.items():
            by_lane: dict[str, float] = defaultdict(float)
            for wc_id, hours in by_wc.items():
                value = centers[wc_id].dimensions.get(code, "") if wc_id in centers else ""
                if value:
                    by_lane[value] += hours
            for value, hours in by_lane.items():
                lane = f"lane:{code}:{value}"
                for item in _problem_materials(orders[oid]):
                    band(mat_id(item), lane, oid, hours, bands)
                for customer, share in order_split[oid].items():
                    band(lane, cust_id(customer), oid, hours * share, bands)
        lane_links[code] = as_links(bands)

    # ---- risk callouts ----
    single = sorted(
        (n for n in nodes if n["type"] == "wc" and n["machines"] == 1 and not n["infinite"] and n["lateOrders"] > 0),
        key=lambda n: (-n["lateOrders"], -n["hours"]),
    )[:_CALLOUTS]
    gating = sorted(
        (n for n in nodes if n["type"] == "material" and n["id"] != OTHER_MATERIALS and n["po"] and n["ordersOnPo"] >= 2),
        key=lambda n: (-n["ordersOnPo"], -n["lateOrders"]),
    )[:_CALLOUTS]
    exposed = sorted(
        (n for n in nodes if n["type"] == "customer" and n["id"] not in (OTHER_CUSTOMERS, STOCK) and n["revenueAtRisk"] > 0),
        key=lambda n: -n["revenueAtRisk"],
    )[:_CALLOUTS]
    risks = {
        "singleMachine": [{"id": n["id"], "label": n["label"], "lateOrders": n["lateOrders"], "hours": n["hours"]} for n in single],
        "poGates": [{"id": n["id"], "label": n["label"], "po": n["po"], "poDate": n["poDate"],
                     "orders": n["ordersOnPo"], "lateOrders": n["lateOrders"]} for n in gating],
        "customers": [{"id": n["id"], "label": n["label"], "revenueAtRisk": n["revenueAtRisk"],
                       "lateOrders": n["lateOrders"]} for n in exposed],
    }

    return {
        "dimensions": codes,
        "nodes": nodes,
        "links": out_links,
        "laneLinks": lane_links,
        "risks": risks,
        "sites": _sites(problem, orders, ops_by_order, wc_orders, wc_hours, is_late, at_risk, late_list),
        "meta": {
            "orders": len(ops_by_order),
            "lateOrders": sum(is_late(o) for o in ops_by_order),
            "workCenters": len(wc_orders),
            "materials": len(mats),
            "customers": len(cust_orders),
            "revenueAtRisk": at_risk(ops_by_order),
        },
    }


def _sites(problem, orders, ops_by_order, wc_orders, wc_hours, is_late, at_risk, late_list) -> dict:
    """Per work-center dimension: load per value, and the orders that move between values."""
    codes = sorted({code for w in problem.work_centers for code in w.dimensions})
    centers = {w.id: w for w in problem.work_centers}
    out: dict[str, dict] = {}
    for code in codes:
        value_of = {wc_id: (centers[wc_id].dimensions.get(code, "") if wc_id in centers else "") for wc_id in wc_orders}
        values: dict[str, dict] = {}
        for wc_id, value in value_of.items():
            if not value:
                continue
            v = values.setdefault(value, {"wcs": [], "hours": 0.0, "orders": set()})
            v["wcs"].append(wc_id)
            v["hours"] += wc_hours[wc_id]
            v["orders"] |= wc_orders[wc_id]

        moves: dict[tuple[str, str], dict] = defaultdict(lambda: {"orders": set(), "late": set()})

        def move(a: str, b: str, oid: str) -> None:
            if a and b and a != b:
                moves[(a, b)]["orders"].add(oid)
                if is_late(oid):
                    moves[(a, b)]["late"].add(oid)

        for oid, ops in ops_by_order.items():
            for prev, nxt in zip(ops, ops[1:]):
                move(value_of.get(prev.work_center_id, ""), value_of.get(nxt.work_center_id, ""), oid)
            for p in orders[oid].predecessor_order_ids:  # a feeder made in another plant
                if p in ops_by_order:
                    move(value_of.get(ops_by_order[p][-1].work_center_id, ""), value_of.get(ops[0].work_center_id, ""), oid)

        out[code] = {
            "values": [
                {"value": value, "workCenters": sorted(v["wcs"]), "hours": round(v["hours"], 1), "orders": len(v["orders"]),
                 "lateOrders": sum(is_late(o) for o in v["orders"]), "revenueAtRisk": at_risk(v["orders"]),
                 "late": late_list(v["orders"])}
                for value, v in sorted(values.items())
            ],
            "transfers": [
                {"from": a, "to": b, "orders": len(m["orders"]), "lateOrders": len(m["late"])}
                for (a, b), m in sorted(moves.items())
            ],
        }
    return out
