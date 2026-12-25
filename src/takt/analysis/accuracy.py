"""Compare configured planning standards against actual history.

Two datapoints for planners:
- Item lead times: configured "Lead Time Calculation" vs actual PO
  order-to-receipt days (posted purchase receipt lines).
- Routing times: standard expected capacity vs actual posted setup+run
  minutes on finished production orders (capacity ledger joined to the
  finished prod-order routing lines).
"""
from __future__ import annotations

import time
from typing import Optional

from ..config import settings
from ..data.materials import parse_lead_time_days

_MIN_RECEIPTS = 3  # samples needed before we trust an actual lead time
_MIN_OPS = 3  # finished operations needed before suggesting a routing change
_LEAD_FLAG_DAYS = 3  # |configured - actual| below this is noise
_RATIO_LOW, _RATIO_HIGH = 0.8, 1.25  # actual/standard band considered accurate
# outside this band the cause is almost certainly a unit-of-measure mismatch
# (run time per 100/1000 pcs, hours vs minutes), not standards drift
_RATIO_PLAUSIBLE_LOW, _RATIO_PLAUSIBLE_HIGH = 0.05, 20.0

_CACHE_TTL_SECONDS = 900
_cache: dict = {"at": 0.0, "payload": None}


def build_lead_rows(rows: list[tuple]) -> list[dict]:
    """rows: (item_no, description, lead_time_calc, receipts, avg_days, min_days, max_days, last_receipt, vendor)."""
    out = []
    for item_no, desc, calc, receipts, avg_days, min_days, max_days, last_rcpt, vendor in rows:
        if not receipts or receipts < _MIN_RECEIPTS or avg_days is None:
            continue
        configured = parse_lead_time_days(calc or "")
        actual = round(float(avg_days), 1)
        delta = round(actual - configured, 1)
        if abs(delta) < _LEAD_FLAG_DAYS:
            continue
        out.append(
            {
                "item_no": (item_no or "").strip(),
                "description": (desc or "").strip(),
                "vendor": (vendor or "").strip(),
                "configured_days": configured,
                "actual_avg_days": actual,
                "min_days": int(min_days or 0),
                "max_days": int(max_days or 0),
                "receipts": int(receipts),
                "last_receipt": last_rcpt.date().isoformat() if last_rcpt else None,
                "delta_days": delta,
                "suggested_days": max(int(round(actual)), 1),
                # configured shorter than reality = schedule optimism = late surprises
                "risk": "under" if delta > 0 else "over",
            }
        )
    out.sort(key=lambda r: -abs(r["delta_days"]))
    return out


def build_routing_rows(rows: list[tuple]) -> list[dict]:
    """rows: (work_center, item_no, ops, act_setup, act_run, output_qty, scrap_qty, std_total)."""
    out = []
    for wc, item_no, ops, act_setup, act_run, output_qty, scrap_qty, std_total in rows:
        ops = int(ops or 0)
        std = float(std_total or 0.0)
        actual = float(act_setup or 0.0) + float(act_run or 0.0)
        if ops < _MIN_OPS or std <= 0 or actual <= 0:
            continue
        ratio = actual / std
        if _RATIO_LOW <= ratio <= _RATIO_HIGH:
            continue
        if not (_RATIO_PLAUSIBLE_LOW <= ratio <= _RATIO_PLAUSIBLE_HIGH):
            continue  # UoM mismatch, not a fixable standard
        if ratio >= 2:
            suggestion = f"increase times ~{ratio:.1f}×"
        elif ratio > 1:
            suggestion = f"increase times ~{round((ratio - 1) * 100)}%"
        else:
            suggestion = f"decrease times ~{round((1 - ratio) * 100)}%"
        out.append(
            {
                "work_center": (wc or "").strip(),
                "item_no": (item_no or "").strip(),
                "operations": ops,
                "std_minutes": round(std, 0),
                "actual_minutes": round(actual, 0),
                "ratio": round(ratio, 2),
                "delta_minutes": round(actual - std, 0),
                "output_qty": round(float(output_qty or 0.0), 0),
                "scrap_qty": round(float(scrap_qty or 0.0), 0),
                "suggestion": suggestion,
            }
        )
    out.sort(key=lambda r: -abs(r["actual_minutes"] - r["std_minutes"]))
    return out


def summarize(lead_rows: list[dict], routing_rows: list[dict]) -> dict:
    under = [r for r in lead_rows if r["risk"] == "under"]
    slow = [r for r in routing_rows if r["ratio"] > 1]
    return {
        "lead_items_flagged": len(lead_rows),
        "lead_items_under": len(under),  # configured too short → optimistic plan
        "lead_items_over": len(lead_rows) - len(under),
        "lead_worst_delta_days": lead_rows[0]["delta_days"] if lead_rows else 0,
        "routing_flagged": len(routing_rows),
        "routing_understated": len(slow),  # standards faster than reality
        "routing_overstated": len(routing_rows) - len(slow),
        "routing_extra_hours": round(
            sum(r["delta_minutes"] for r in routing_rows if r["delta_minutes"] > 0) / 60.0, 1
        ),
    }


def _fetch_bc() -> tuple[list[tuple], list[tuple]]:
    """Pull actuals from the Takt Connector API and shape them like the old
    staging SQL aggregates (see build_lead_rows / build_routing_rows)."""
    from collections import defaultdict

    from ..data.bc_client import BCClient, fnum, parse_dt
    from ..data.semantics import time_to_minutes

    bc = BCClient()

    # --- item lead times: purch receipt lines + header order date ---------
    per_item: dict[str, dict] = defaultdict(
        lambda: {"days": [], "last": None, "vendor": ""}
    )
    for r in bc.iter_rows(
        "taktPurchReceiptLines",
        select="itemNo,quantity,orderDate,postingDate,vendorNo",
    ):
        if fnum(r, "quantity") <= 0:
            continue
        ordered, received = parse_dt(r.get("orderDate")), parse_dt(r.get("postingDate"))
        if not ordered or not received or received < ordered:
            continue
        agg = per_item[(r.get("itemNo") or "").strip()]
        agg["days"].append((received - ordered).days)
        if agg["last"] is None or received > agg["last"]:
            agg["last"] = received
        agg["vendor"] = (r.get("vendorNo") or "").strip() or agg["vendor"]

    item_meta: dict[str, tuple[str, str]] = {}
    if per_item:
        for r in bc.iter_rows("taktItems", select="no,description,leadTimeCalculation"):
            no = (r.get("no") or "").strip()
            if no in per_item:
                item_meta[no] = ((r.get("description") or "").strip(),
                                 (r.get("leadTimeCalculation") or "").strip())
    lead_raw = []
    for item_no, agg in per_item.items():
        days = agg["days"]
        if not days:
            continue
        desc, calc = item_meta.get(item_no, ("", ""))
        lead_raw.append(
            (item_no, desc, calc, len(days), sum(days) / len(days),
             min(days), max(days), agg["last"], agg["vendor"])
        )

    # --- routing standards vs capacity-ledger actuals ----------------------
    std_by_op: dict[tuple[str, str], tuple[float, float]] = {}
    for r in bc.iter_rows(
        "taktProdOrderRoutingLines",
        select=(
            "status,prodOrderNo,operationNo,setupTime,runTime,"
            "setupTimeUnitOfMeasCode,runTimeUnitOfMeasCode"
        ),
        filter_="status eq 'Finished'",
    ):
        std_by_op[((r.get("prodOrderNo") or "").strip(), (r.get("operationNo") or "").strip())] = (
            time_to_minutes(fnum(r, "setupTime"), r.get("setupTimeUnitOfMeasCode") or ""),
            time_to_minutes(fnum(r, "runTime"), r.get("runTimeUnitOfMeasCode") or ""),
        )
    routing_agg: dict[tuple[str, str], list[float]] = defaultdict(lambda: [0, 0.0, 0.0, 0.0, 0.0, 0.0])
    for r in bc.iter_rows(
        "taktCapacityLedgerEntries",
        select=(
            "orderNo,operationNo,workCenterNo,itemNo,setupTime,runTime,"
            "capUnitOfMeasureCode,outputQuantity,scrapQuantity"
        ),
    ):
        out_qty = fnum(r, "outputQuantity")
        if out_qty <= 0:
            continue
        key = ((r.get("workCenterNo") or "").strip(), (r.get("itemNo") or "").strip())
        std = std_by_op.get(
            ((r.get("orderNo") or "").strip(), (r.get("operationNo") or "").strip())
        )
        if std is None:
            continue
        cap_uom = r.get("capUnitOfMeasureCode") or ""
        agg = routing_agg[key]
        agg[0] += 1
        agg[1] += time_to_minutes(fnum(r, "setupTime"), cap_uom)
        agg[2] += time_to_minutes(fnum(r, "runTime"), cap_uom)
        agg[3] += out_qty
        agg[4] += fnum(r, "scrapQuantity")
        # standard minutes = setup + run-per-unit * actual output
        agg[5] += std[0] + std[1] * out_qty
    routing_raw = [
        (wc, item, a[0], a[1], a[2], a[3], a[4], a[5])
        for (wc, item), a in routing_agg.items()
    ]
    return lead_raw, routing_raw


def standards_accuracy(max_rows: int = 100) -> dict:
    """Live standards-vs-actuals comparison from Business Central (15 min cache)."""
    now = time.time()
    if _cache["payload"] is not None and now - _cache["at"] < _CACHE_TTL_SECONDS:
        return _cache["payload"]

    if not settings.bc_configured():
        return {"available": False, "reason": "Business Central not configured"}

    try:
        lead_raw, routing_raw = _fetch_bc()
    except Exception as exc:  # API not published yet, transient network, …
        return {"available": False, "reason": str(exc)[:300]}

    lead_rows = build_lead_rows(lead_raw)
    routing_rows = build_routing_rows(routing_raw)
    payload = {
        "available": True,
        "summary": summarize(lead_rows, routing_rows),
        "lead_times": lead_rows[:max_rows],
        "routing_times": routing_rows[:max_rows],
        "samples": {"receipt_items": len(lead_raw), "routing_groups": len(routing_raw)},
    }
    _cache.update(at=now, payload=payload)
    return payload


def invalidate_cache() -> None:
    _cache.update(at=0.0, payload=None)
