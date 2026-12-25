"""Floor views built from the live schedule plus captured sf_* data."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from typing import Optional

from ..models import ScheduleResult, SchedulingProblem
from .store import FloorStore


def _order_meta(problem: SchedulingProblem) -> dict[str, dict]:
    meta: dict[str, dict] = {}
    for o in problem.orders:
        customers = sorted({d.customer for d in o.demand_links if d.customer})
        meta[o.id] = {
            "item_no": o.item_no,
            "description": o.description,
            "quantity": o.quantity,
            "due_date": o.due_date.isoformat(),
            "customers": customers,
        }
    return meta


def _op_standards(problem: SchedulingProblem) -> dict[str, dict]:
    std: dict[str, dict] = {}
    for o in problem.orders:
        for op in o.operations:
            std[op.id] = {
                "setup_minutes": op.setup_minutes,
                "run_minutes": op.run_minutes,
                "std_minutes": op.setup_minutes + op.run_minutes,
                "description": op.description,
                "sequence": op.sequence,
            }
    return std


def _job_status(jobs: list[dict]) -> str:
    if any(j["ended_ts"] is None for j in jobs):
        return "running"
    if any(j["complete"] for j in jobs):
        return "done"
    if jobs:
        return "paused"
    return "pending"


def list_workcenters(
    problem: SchedulingProblem, result: ScheduleResult, store: FloorStore
) -> list[dict]:
    queued: dict[str, int] = defaultdict(int)
    next_start: dict[str, str] = {}
    for sop in sorted(result.operations, key=lambda s: s.start):
        queued[sop.work_center_id] += 1
        next_start.setdefault(sop.work_center_id, sop.start.isoformat())
    active: dict[str, int] = defaultdict(int)
    for j in store.active_jobs():
        active[j["work_center_id"]] += 1
    names = {w.id: (w.name or w.id) for w in problem.work_centers}
    rows = [
        {
            "id": wc_id,
            "name": names.get(wc_id, wc_id),
            "queued_ops": queued[wc_id],
            "active_jobs": active.get(wc_id, 0),
            "next_start": next_start.get(wc_id),
        }
        for wc_id in queued
    ]
    rows.sort(key=lambda r: (r["next_start"] or "9999"))
    return rows


def dispatch_list(
    problem: SchedulingProblem,
    result: ScheduleResult,
    store: FloorStore,
    work_center_id: str,
    limit: int = 50,
) -> list[dict]:
    """The solver's sequence for one work center, overlaid with capture status."""
    wc = work_center_id.upper()
    sops = sorted(
        (s for s in result.operations if s.work_center_id.upper() == wc),
        key=lambda s: s.start,
    )[: max(limit, 1)]
    meta = _order_meta(problem)
    std = _op_standards(problem)
    jobs_by_op: dict[str, list[dict]] = defaultdict(list)
    for j in store.jobs_for_operations([s.operation_id for s in sops]):
        jobs_by_op[j["operation_id"]].append(j)

    rows: list[dict] = []
    for pos, s in enumerate(sops, start=1):
        jobs = jobs_by_op.get(s.operation_id, [])
        om = meta.get(s.order_id, {})
        st = std.get(s.operation_id, {})
        rows.append(
            {
                "position": pos,
                "operation_id": s.operation_id,
                "order_id": s.order_id,
                "description": s.description or st.get("description", ""),
                "item_no": om.get("item_no", ""),
                "item_description": om.get("description", ""),
                "quantity": om.get("quantity", 0.0),
                "due_date": om.get("due_date"),
                "customers": om.get("customers", []),
                "planned_start": s.start.isoformat(),
                "planned_end": s.end.isoformat(),
                "std_minutes": st.get("std_minutes", 0.0),
                "status": _job_status(jobs),
                "qty_good": sum(j["qty_good"] for j in jobs),
                "qty_scrap": sum(j["qty_scrap"] for j in jobs),
                "actual_minutes": sum(j["minutes"] or 0.0 for j in jobs),
                "active_badges": [j["badge_id"] for j in jobs if j["ended_ts"] is None],
            }
        )
    return rows


def day_summary(
    problem: Optional[SchedulingProblem], store: FloorStore, day: str = ""
) -> dict:
    """Supervisor rollup: today's jobs with actual-vs-standard, output and downtime."""
    day = day or datetime.now().strftime("%Y-%m-%d")
    std = _op_standards(problem) if problem else {}
    meta = _order_meta(problem) if problem else {}
    jobs = store.jobs_for_day(day)
    downtime = store.downtime_for_day(day)

    job_rows: list[dict] = []
    for j in jobs:
        st = std.get(j["operation_id"], {})
        om = meta.get(j["order_id"], {})
        job_rows.append(
            {
                **j,
                "op_description": st.get("description", ""),
                "item_no": om.get("item_no", ""),
                "std_minutes": st.get("std_minutes"),
            }
        )

    # variance only where the op is reported complete and a standard is known
    variances: list[dict] = []
    by_op: dict[str, list[dict]] = defaultdict(list)
    for j in job_rows:
        by_op[j["operation_id"]].append(j)
    for op_id, oj in by_op.items():
        if not any(j["complete"] for j in oj):
            continue
        st_min = next((j["std_minutes"] for j in oj if j["std_minutes"]), None)
        if not st_min:
            continue
        actual = sum(j["minutes"] or 0.0 for j in oj)
        variances.append(
            {
                "operation_id": op_id,
                "order_id": oj[0]["order_id"],
                "op_description": oj[0]["op_description"],
                "std_minutes": round(st_min, 1),
                "actual_minutes": round(actual, 1),
                "variance_minutes": round(actual - st_min, 1),
            }
        )
    variances.sort(key=lambda v: -abs(v["variance_minutes"]))

    labor = sum(j["minutes"] or 0.0 for j in job_rows)
    return {
        "day": day,
        "jobs": job_rows,
        "totals": {
            "jobs": len(job_rows),
            "open_jobs": sum(1 for j in job_rows if j["ended_ts"] is None),
            "labor_minutes": round(labor, 1),
            "qty_good": sum(j["qty_good"] for j in job_rows),
            "qty_scrap": sum(j["qty_scrap"] for j in job_rows),
            "downtime_minutes": round(sum(d["minutes"] for d in downtime), 1),
        },
        "variances": variances[:40],
        "downtime": downtime,
    }


def postable_output(problem: Optional[SchedulingProblem], store: FloorStore) -> list[dict]:
    """Ended, unposted jobs grouped per (order, operation) — the BC posting queue."""
    meta = _order_meta(problem) if problem else {}
    groups: dict[tuple[str, str], dict] = {}
    for j in store.postable_jobs():
        op_no = j["operation_id"].rsplit(":", 1)[-1] if ":" in j["operation_id"] else ""
        key = (j["order_id"], op_no)
        g = groups.setdefault(
            key,
            {
                "order_id": j["order_id"],
                "operation_no": op_no,
                "operation_id": j["operation_id"],
                "work_center_id": j["work_center_id"],
                "item_no": meta.get(j["order_id"], {}).get("item_no", ""),
                "item_description": meta.get(j["order_id"], {}).get("description", ""),
                "qty_good": 0.0,
                "qty_scrap": 0.0,
                "run_minutes": 0.0,
                "job_ids": [],
                "badges": [],
            },
        )
        g["qty_good"] += j["qty_good"]
        g["qty_scrap"] += j["qty_scrap"]
        g["run_minutes"] += j["minutes"] or 0.0
        g["job_ids"].append(j["id"])
        if j["badge_id"] not in g["badges"]:
            g["badges"].append(j["badge_id"])
    rows = list(groups.values())
    for g in rows:
        g["run_minutes"] = round(g["run_minutes"], 1)
    rows.sort(key=lambda g: (g["order_id"], g["operation_no"]))
    return rows


def apply_floor_progress(problem: SchedulingProblem, store: FloorStore) -> dict:
    """Overlay live capture onto the problem before a solve.

    done   -> op collapses to ~zero (it already happened; frees its capacity)
    running-> op pinned to start now with only the remaining minutes
    paused -> remaining minutes, scheduled normally
    Returns counts so the caller can retry an infeasible solve without pins.
    """
    jobs_by_op: dict[str, list[dict]] = defaultdict(list)
    for j in store.all_jobs():
        jobs_by_op[j["operation_id"]].append(j)
    counts = {"done": 0, "running": 0, "paused": 0}
    if not jobs_by_op:
        return counts

    now = datetime.now()
    for order in problem.orders:
        for op in order.operations:
            jobs = jobs_by_op.get(op.id)
            if not jobs:
                continue
            std = op.setup_minutes + op.run_minutes
            worked = sum(j["minutes"] or 0.0 for j in jobs)
            open_job = next((j for j in jobs if j["ended_ts"] is None), None)
            if open_job is not None:
                try:
                    t0 = datetime.strptime(open_job["started_ts"], "%Y-%m-%dT%H:%M:%S")
                    worked += max((now - t0).total_seconds() / 60.0, 0.0)
                except ValueError:
                    pass
            if any(j["complete"] for j in jobs):
                op.floor_status = "done"
                op.floor_remaining_minutes = 0.0
            elif open_job is not None:
                op.floor_status = "running"
                op.floor_remaining_minutes = max(std - worked, 1.0)
            else:
                op.floor_status = "paused"
                op.floor_remaining_minutes = max(std - worked, 1.0)
            counts[op.floor_status] += 1
    return counts


def clear_floor_progress(problem: SchedulingProblem) -> None:
    for order in problem.orders:
        for op in order.operations:
            op.floor_status = ""
            op.floor_remaining_minutes = None


def analytics(problem: Optional[SchedulingProblem], store: FloorStore, days: int = 14) -> dict:
    """OEE per work center, downtime/scrap Paretos and a daily trend over `days`."""
    days = max(min(days, 90), 1)
    to_day = datetime.now().strftime("%Y-%m-%d")
    from_day = (datetime.now() - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    jobs = store.jobs_between(from_day, to_day)
    downtime = store.downtime_between(from_day, to_day)
    std = _op_standards(problem) if problem else {}

    # Paretos
    dt_by_reason: dict[str, dict] = defaultdict(lambda: {"minutes": 0.0, "count": 0})
    for d in downtime:
        dt_by_reason[d["reason"]]["minutes"] += d["minutes"]
        dt_by_reason[d["reason"]]["count"] += 1
    scrap_by_reason: dict[str, dict] = defaultdict(lambda: {"qty": 0.0, "count": 0})
    for j in jobs:
        if j["qty_scrap"] > 0:
            reason = j["scrap_reason"] or "Unspecified"
            scrap_by_reason[reason]["qty"] += j["qty_scrap"]
            scrap_by_reason[reason]["count"] += 1
    downtime_pareto = sorted(
        ({"reason": k, **v} for k, v in dt_by_reason.items()), key=lambda r: -r["minutes"]
    )
    scrap_pareto = sorted(
        ({"reason": k, **v} for k, v in scrap_by_reason.items()), key=lambda r: -r["qty"]
    )

    # Daily trend
    trend_by_day: dict[str, dict] = {}
    for i in range(days):
        d = (datetime.now() - timedelta(days=days - 1 - i)).strftime("%Y-%m-%d")
        trend_by_day[d] = {"day": d, "jobs": 0, "qty_good": 0.0, "qty_scrap": 0.0,
                           "labor_minutes": 0.0, "downtime_minutes": 0.0}
    for j in jobs:
        t = trend_by_day.get(j["started_ts"][:10])
        if t:
            t["jobs"] += 1
            t["qty_good"] += j["qty_good"]
            t["qty_scrap"] += j["qty_scrap"]
            t["labor_minutes"] += j["minutes"] or 0.0
    for d in downtime:
        t = trend_by_day.get(d["ts"][:10])
        if t:
            t["downtime_minutes"] += d["minutes"]

    # OEE per work center: availability = run/(run+downtime), performance = std/actual
    # on completed ops, quality = good/(good+scrap). All from captured data only.
    wc_rows: dict[str, dict] = defaultdict(
        lambda: {"run_minutes": 0.0, "downtime_minutes": 0.0, "qty_good": 0.0, "qty_scrap": 0.0,
                 "std_done": 0.0, "actual_done": 0.0, "jobs": 0}
    )
    done_ops: dict[str, list[dict]] = defaultdict(list)
    for j in jobs:
        w = wc_rows[j["work_center_id"]]
        w["jobs"] += 1
        w["run_minutes"] += j["minutes"] or 0.0
        w["qty_good"] += j["qty_good"]
        w["qty_scrap"] += j["qty_scrap"]
        if j["complete"]:
            done_ops[j["operation_id"]].append(j)
    for op_id, oj in done_ops.items():
        st = std.get(op_id, {}).get("std_minutes")
        if not st:
            continue
        w = wc_rows[oj[0]["work_center_id"]]
        w["std_done"] += st
        w["actual_done"] += sum(j["minutes"] or 0.0 for j in oj)
    for d in downtime:
        wc_rows[d["work_center_id"]]["downtime_minutes"] += d["minutes"]

    oee_rows: list[dict] = []
    for wc_id, w in wc_rows.items():
        run, down = w["run_minutes"], w["downtime_minutes"]
        avail = run / (run + down) if (run + down) > 0 else None
        perf = min(w["std_done"] / w["actual_done"], 1.5) if w["actual_done"] > 0 else None
        produced = w["qty_good"] + w["qty_scrap"]
        qual = w["qty_good"] / produced if produced > 0 else None
        factors = [f for f in (avail, perf, qual) if f is not None]
        oee = None
        if len(factors) == 3:
            oee = min(avail, 1.0) * min(perf, 1.0) * qual  # type: ignore[arg-type]
        oee_rows.append(
            {
                "work_center_id": wc_id,
                "jobs": w["jobs"],
                "run_minutes": round(run, 1),
                "downtime_minutes": round(down, 1),
                "qty_good": w["qty_good"],
                "qty_scrap": w["qty_scrap"],
                "availability": round(avail, 3) if avail is not None else None,
                "performance": round(perf, 3) if perf is not None else None,
                "quality": round(qual, 3) if qual is not None else None,
                "oee": round(oee, 3) if oee is not None else None,
            }
        )
    oee_rows.sort(key=lambda r: (r["oee"] is None, r["oee"] or 0.0))

    return {
        "from_day": from_day,
        "to_day": to_day,
        "days": days,
        "oee": oee_rows,
        "downtime_pareto": downtime_pareto,
        "scrap_pareto": scrap_pareto,
        "trend": list(trend_by_day.values()),
    }


def standards_feedback(problem: Optional[SchedulingProblem], store: FloorStore) -> list[dict]:
    """Floor-measured actual vs routing standard for completed ops (planner Standards tab)."""
    if problem is None:
        return []
    std = _op_standards(problem)
    meta = _order_meta(problem)
    wc_by_op = {op.id: op.work_center_id for o in problem.orders for op in o.operations}
    by_op: dict[str, list[dict]] = defaultdict(list)
    for j in store.all_jobs():
        if j["ended_ts"] is not None:
            by_op[j["operation_id"]].append(j)

    rows: list[dict] = []
    for op_id, jobs in by_op.items():
        if not any(j["complete"] for j in jobs):
            continue
        st = std.get(op_id, {}).get("std_minutes")
        if not st:
            continue
        actual = sum(j["minutes"] or 0.0 for j in jobs)
        ratio = actual / st
        order_id = jobs[0]["order_id"]
        rows.append(
            {
                "order_id": order_id,
                "operation_id": op_id,
                "op_description": std.get(op_id, {}).get("description", ""),
                "item_no": meta.get(order_id, {}).get("item_no", ""),
                "work_center": wc_by_op.get(op_id, jobs[0]["work_center_id"]),
                "std_minutes": round(st, 1),
                "actual_minutes": round(actual, 1),
                "ratio": round(ratio, 2),
                "delta_minutes": round(actual - st, 1),
                "flagged": not (0.75 <= ratio <= 1.25),
            }
        )
    rows.sort(key=lambda r: -abs(r["delta_minutes"]))
    return rows[:100]
