"""Finite-capacity forward scheduler built on OR-Tools CP-SAT.

Constraints modeled:
  * operation precedence within each production order (routing sequence),
    with NAV time semantics: queue time before an op, wait+move after,
    send-ahead overlap (successor starts once the first batch clears)
  * order-to-order precedence (multi-level: prerequisite prod orders must
    finish before the consuming order's first operation starts)
  * material availability (order release date)
  * finite work-center capacity (cumulative, `machines` parallel slots;
    an op with Concurrent Capacities occupies that many slots and runs
    proportionally faster)

Objective: minimize weighted tardiness first, schedule compactness second,
which keeps bottleneck work centers packed.
"""
from __future__ import annotations

import math
import time
from datetime import datetime
from typing import Optional

from ortools.sat.python import cp_model

from ..models import (
    OrderResult,
    ScheduledOperation,
    ScheduleResult,
    SchedulingProblem,
)
from .calendar import datetime_to_working_minutes, working_minutes_to_datetime
from .campaign import (
    DEFAULT_SHADES,
    allowed_machines,
    changeover_minutes,
    is_matrix_wc,
    item_color,
)
from .campaign import earliest_on_machine as _arm_earliest

_TARDINESS_WEIGHT = 1000  # dominates the compactness term
_PIN_WEIGHT = 20_000  # a planner's pin outranks lateness elsewhere
_JIT_WEIGHT = 2  # feeders of pinned ops finish just in time (beats compactness)


def _as_dt(value) -> datetime:
    return value if isinstance(value, datetime) else datetime.fromisoformat(str(value))


def effective_machines(wc, cal) -> int:
    """Machine count scaled by the WC's synced calendar vs the plant calendar.

    A center running twice the plant's weekly hours behaves like twice the
    machines on the plant-wide timeline. Ratio clamped to keep bad calendar
    data from exploding capacity.
    """
    base = max(wc.machines, 1)
    if wc.daily_hours and wc.days_week:
        plant_week = cal.shift_hours * len(cal.work_days)
        if plant_week > 0:
            ratio = min(max((wc.daily_hours * wc.days_week) / plant_week, 0.25), 4.0)
            return max(1, round(base * ratio))
    return base


def _earliest_fit(booked: list[tuple[int, int, int]], est: int, dur: int, d: int, cap: int) -> int:
    """Earliest t >= est where demand d fits under cap for [t, t+dur)."""
    candidates = sorted({est, *(e for _, e, _ in booked if e > est)})
    for t in candidates:
        end = t + dur
        overlap = [(s, e, q) for s, e, q in booked if s < end and e > t]
        if sum(q for _, _, q in overlap) + d <= cap:
            return t
        points = sorted({t, *(s for s, _, _ in overlap if s > t)})
        if all(sum(q for s, e, q in overlap if s <= p < e) + d <= cap for p in points):
            return t
    return candidates[-1]


def capacity_slots(wc, cal) -> int:
    """Parallel slots the solver gives a work center: its machines when it is
    scheduled machine by machine, else the calendar-scaled count."""
    return max(len(wc.machine_ids), 1) if is_matrix_wc(wc) else effective_machines(wc, cal)


def _greedy_schedule(
    problem,
    op_info,
    caps: dict[str, int],
    matrix_op_info: dict[str, tuple] | None = None,
    matrix_rules: dict | None = None,
    arm_counts: dict[str, int] | None = None,
    pin_seed: dict[str, tuple[int, int | None]] | None = None,
) -> tuple[dict[str, tuple[int, int]], dict[str, int]]:
    """Due-date-ordered serial dispatch honoring every model constraint.

    Matrix work centers get explicit arm assignment with color-changeover
    gaps so the warm start also seeds the machine variables.
    `pin_seed` maps a planner-pinned op to (start, machine or None): those
    slots are reserved first and other work is packed around them, so the
    seed already honors the lineup the solver is asked to keep.
    Used as a CP-SAT warm start and as the fallback when CP-SAT times out.
    Returns ({}, {}) if order links form a cycle.
    """
    import heapq

    matrix_op_info = matrix_op_info or {}
    matrix_rules = matrix_rules or {}
    pin_seed = pin_seed or {}
    arms: dict[str, list[list]] = {
        wc: [[0, None] for _ in range(n)] for wc, n in (arm_counts or {}).items()
    }
    greedy_arm: dict[str, int] = {}
    booked: dict[str, list[tuple[int, int, int]]] = {}

    # With pins, each machine keeps its booked intervals so a pinned slot can
    # be reserved and gaps before it reused. Without pins the append-only
    # dispatch below runs exactly as before.
    arm_booked: dict[str, list[list[tuple[int, int, str]]]] = {
        wc: [[] for _ in range(n)] for wc, n in (arm_counts or {}).items()
    }

    def _co(wc_id: str):
        rule, palette = matrix_rules[wc_id]
        return lambda a, b: changeover_minutes(rule, a, b, palette)

    reserved: dict[str, tuple[int, int | None]] = {}  # op -> (start, machine)
    for op_id, (target, lane) in pin_seed.items():
        if op_id not in op_info or op_info[op_id][5]:
            continue
        dur, _, _, cc, wc, _ = op_info[op_id]
        if op_id in matrix_op_info:
            wc_id, allowed, color = matrix_op_info[op_id]
            if lane not in allowed:
                continue
            if _arm_earliest(arm_booked[wc_id][lane], target, dur, color, _co(wc_id)) == target:
                arm_booked[wc_id][lane].append((target, target + dur, color))
                reserved[op_id] = (target, lane)
        elif wc in caps:
            d = min(cc, caps[wc])
            if _earliest_fit(booked.setdefault(wc, []), target, dur, d, caps[wc]) == target:
                booked[wc].append((target, target + dur, d))
                reserved[op_id] = (target, None)

    orders = {o.id: o for o in problem.orders if o.operations}
    preds = {oid: {p for p in o.predecessor_order_ids if p in orders and p != oid} for oid, o in orders.items()}
    succs: dict[str, list[str]] = {}
    for oid, ps in preds.items():
        for p in ps:
            succs.setdefault(p, []).append(oid)
    waiting = {oid: len(ps) for oid, ps in preds.items()}
    heap = [(o.due_date, oid) for oid, o in orders.items() if not waiting[oid]]
    heapq.heapify(heap)

    done_at: dict[str, int] = {}
    out: dict[str, tuple[int, int]] = {}
    while heap:
        _, oid = heapq.heappop(heap)
        ops = sorted(orders[oid].operations, key=lambda op: op.sequence)
        prev = None
        prev_end = 0
        for op in ops:
            dur, release, queue, cc, wc, floor = op_info[op.id]
            if floor == "running":
                est = 0
            elif floor:
                est = release
            elif prev is None:
                est = release + queue
                if not ops[0].floor_status:
                    est = max([est, *(done_at[p] for p in preds[oid])])
            else:
                gap = queue if prev.floor_status == "done" else int(math.ceil(prev.wait_minutes + prev.move_minutes)) + queue
                est = max(release, prev_end + gap)
            hold = reserved.pop(op.id, None)
            if hold is not None and est > hold[0]:
                # routing or material makes the pinned time unreachable: free the slot
                if hold[1] is not None:
                    wc_id, _, color = matrix_op_info[op.id]
                    arm_booked[wc_id][hold[1]].remove((hold[0], hold[0] + dur, color))
                else:
                    booked[wc].remove((hold[0], hold[0] + dur, min(cc, caps[wc])))
                hold = None
            if hold is None and op.id in pin_seed and not floor:
                est = max(est, pin_seed[op.id][0])
            if hold is not None:
                s = hold[0]
                if hold[1] is not None:
                    greedy_arm[op.id] = hold[1]
            elif op.id in matrix_op_info and floor != "done" and pin_seed:
                wc_id, allowed, color = matrix_op_info[op.id]
                want = pin_seed[op.id][1] if op.id in pin_seed else None
                best_t, best_arm = None, allowed[0]
                for a in ([want] if want in allowed else allowed):
                    t = _arm_earliest(arm_booked[wc_id][a], est, dur, color, _co(wc_id))
                    if best_t is None or t < best_t:
                        best_t, best_arm = t, a
                s = 0 if floor == "running" else best_t
                arm_booked[wc_id][best_arm].append((s, s + dur, color))
                greedy_arm[op.id] = best_arm
            elif op.id in matrix_op_info and floor != "done":
                wc_id, allowed, color = matrix_op_info[op.id]
                rule, palette = matrix_rules[wc_id]
                best_t, best_arm = None, allowed[0]
                for a in allowed:
                    last_end, last_color = arms[wc_id][a]
                    co = (
                        changeover_minutes(rule, last_color, color, palette)
                        if last_color is not None
                        else 0
                    )
                    t = max(est, last_end + co)
                    if best_t is None or t < best_t:
                        best_t, best_arm = t, a
                s = 0 if floor == "running" else best_t
                arms[wc_id][best_arm] = [s + dur, color]
                greedy_arm[op.id] = best_arm
            elif wc in caps and floor != "done":
                cap = caps[wc]
                d = min(cc, cap)
                s = est if floor == "running" else _earliest_fit(booked.setdefault(wc, []), est, dur, d, cap)
                booked.setdefault(wc, []).append((s, s + dur, d))
            else:
                s = est
            out[op.id] = (s, s + dur)
            prev, prev_end = op, s + dur
        done_at[oid] = prev_end
        for nxt in succs.get(oid, []):
            waiting[nxt] -= 1
            if not waiting[nxt]:
                heapq.heappush(heap, (orders[nxt].due_date, nxt))
    return (out, greedy_arm) if len(done_at) == len(orders) else ({}, {})


def solve(
    problem: SchedulingProblem,
    time_limit_seconds: int = 30,
    pins: Optional[dict[str, dict]] = None,
) -> ScheduleResult:
    """Solve the schedule. `pins` maps op id -> {mode: 'time'|'order', start, lane}
    for planner-locked operations (work-center lineups)."""
    pins = pins or {}
    cal = problem.calendar
    start = problem.horizon_start
    order_by_id = {o.id: o for o in problem.orders}
    wc_machines = {wc.id: effective_machines(wc, cal) for wc in problem.work_centers}
    # work centers with a changeover matrix get per-machine (arm) scheduling
    # with sequence-dependent setups instead of anonymous cumulative slots
    matrix_wcs = {wc.id: wc for wc in problem.work_centers if is_matrix_wc(wc)}

    model = cp_model.CpModel()

    # Horizon in working minutes: everything could run in sequence, plus slack.
    total_minutes = sum(
        math.ceil(op.total_minutes) + math.ceil(op.wait_minutes + op.move_minutes + op.queue_minutes)
        for o in problem.orders
        for op in o.operations
    )
    max_due = max(
        (datetime_to_working_minutes(cal, start, o.due_date) for o in problem.orders),
        default=0,
    )
    max_release = max(
        (
            datetime_to_working_minutes(cal, start, o.release_date)
            for o in problem.orders
            if o.release_date
        ),
        default=0,
    )
    changeover_slack = 0  # worst case: every matrix op pays the worst changeover
    for wc_id, wc in matrix_wcs.items():
        n_ops = sum(1 for o in problem.orders for op in o.operations if op.work_center_id == wc_id)
        rule = wc.changeover
        worst = max(rule.same_minutes, rule.darken_minutes, rule.lighten_minutes, rule.unknown_minutes)
        changeover_slack += int(n_ops * worst)
    horizon = int(total_minutes + changeover_slack + max(max_due, max_release)) + 1

    op_vars: dict[str, tuple[cp_model.IntVar, cp_model.IntVar, cp_model.IntervalVar]] = {}
    intervals_by_wc: dict[str, list[cp_model.IntervalVar]] = {}
    demands_by_wc: dict[str, list[int]] = {}
    matrix_ops: dict[str, list[tuple]] = {}  # wc_id -> [(op, order)] for matrix WCs
    first_op_start: dict[str, cp_model.IntVar] = {}
    completion: dict[str, cp_model.IntVar] = {}
    # per-op data for the greedy warm start: (dur, release, queue, cc, wc, floor_status)
    op_info: dict[str, tuple[int, int, int, int, str, str | None]] = {}
    prev_of: dict[str, str] = {}  # op -> previous routing op in its order
    order_of: dict[str, str] = {}
    gap_before: dict[str, int] = {}  # wait+move+queue between prev op and this op
    release_of: dict[str, int] = {}

    for order in problem.orders:
        ops = sorted(order.operations, key=lambda op: op.sequence)
        if not ops:
            continue
        release = int(math.ceil(datetime_to_working_minutes(cal, start, order.release_date))) if order.release_date else 0
        prev_op = None
        for op in ops:
            cc = max(int(op.concurrent_capacities or 1), 1)
            if op.floor_status == "done":
                dur = 1  # already finished on the floor — collapses to a marker
            elif op.floor_status in ("running", "paused") and op.floor_remaining_minutes is not None:
                dur = max(int(math.ceil(op.floor_remaining_minutes)), 1)
            else:
                dur = max(int(math.ceil(op.setup_minutes + op.run_minutes / cc)), 1)
            # floor capture overrides: a started op ignores the material release gate
            op_release = 0 if op.floor_status else release
            s = model.NewIntVar(op_release, horizon, f"s_{op.id}")
            e = model.NewIntVar(op_release, horizon, f"e_{op.id}")
            iv = model.NewIntervalVar(s, dur, e, f"iv_{op.id}")
            op_vars[op.id] = (s, e, iv)
            op_info[op.id] = (dur, op_release, int(math.ceil(op.queue_minutes)), cc, op.work_center_id, op.floor_status)
            order_of[op.id] = order.id
            release_of[op.id] = op_release
            if op.floor_status == "running":
                model.Add(s == 0)  # physically on the machine right now
            if op.floor_status != "done":  # done ops consume no future capacity
                if op.work_center_id in matrix_wcs:
                    matrix_ops.setdefault(op.work_center_id, []).append((op, order))
                else:
                    intervals_by_wc.setdefault(op.work_center_id, []).append(iv)
                    demands_by_wc.setdefault(op.work_center_id, []).append(cc)
            queue = int(math.ceil(op.queue_minutes))
            if op.floor_status:
                pass  # already started/finished on the floor: routing precedence is history
            elif prev_op is None:
                if queue:
                    model.Add(s >= op_release + queue)
            else:
                ps, pe, _ = op_vars[prev_op.id]
                # NAV semantics: wait + move elapse after the feeder, queue before this op
                # (a floor-done feeder's wait/move already elapsed in the real world)
                if prev_op.floor_status == "done":
                    gap = queue
                else:
                    gap = int(math.ceil(prev_op.wait_minutes + prev_op.move_minutes)) + queue
                prev_of[op.id] = prev_op.id
                gap_before[op.id] = gap
                lot = order.quantity
                if 0 < prev_op.send_ahead_qty < lot:
                    # send-ahead: start once the first batch clears the feeder,
                    # but never finish before the feeder does
                    pcc = max(int(prev_op.concurrent_capacities or 1), 1)
                    frac = prev_op.send_ahead_qty / lot
                    head = int(math.ceil(prev_op.setup_minutes + (prev_op.run_minutes / pcc) * frac))
                    model.Add(s >= ps + head + gap)
                    model.Add(e >= pe)
                else:
                    model.Add(s >= pe + gap)
            prev_op = op
        first_op_start[order.id] = op_vars[ops[0].id][0]
        completion[order.id] = op_vars[ops[-1].id][1]

    # Multi-level order-to-order precedence.
    for order in problem.orders:
        if order.id not in first_op_start:
            continue
        ops = sorted(order.operations, key=lambda op: op.sequence)
        if ops and ops[0].floor_status:
            continue  # already started on the floor — predecessor gating is history
        for pred_id in order.predecessor_order_ids:
            if pred_id in completion and pred_id != order.id:
                model.Add(first_op_start[order.id] >= completion[pred_id])

    # Finite capacity per work center (infinite-marked centers are unconstrained).
    wc_infinite = {wc.id for wc in problem.work_centers if wc.infinite}
    for wc_id, ivs in intervals_by_wc.items():
        if wc_id in wc_infinite:
            continue
        cap = wc_machines.get(wc_id, 1)
        # concurrent-capacities demand clamped to the center's slot count
        demands = [min(d, cap) for d in demands_by_wc[wc_id]]
        model.AddCumulative(ivs, demands, cap)

    # Matrix work centers: assign each op to one machine (mold compatibility
    # permitting); ops sharing a machine are disjunctive with a
    # sequence-dependent color-changeover gap between them.
    machine_vars: dict[str, cp_model.IntVar] = {}
    op_color: dict[str, str] = {}
    matrix_op_info: dict[str, tuple] = {}  # op_id -> (wc_id, allowed_arm_indices, color)
    matrix_palette: dict[str, dict[str, int]] = {}  # wc_id -> merged shade palette
    for wc_id, ops_here in matrix_ops.items():
        wc = matrix_wcs[wc_id]
        rule = wc.changeover
        palette = {**DEFAULT_SHADES, **{k.upper(): int(v) for k, v in rule.shades.items()}}
        matrix_palette[wc_id] = palette
        for op, order in ops_here:
            allowed = allowed_machines(order.item_no, wc.machine_ids, rule.mold_compat)
            machine_vars[op.id] = model.NewIntVarFromDomain(
                cp_model.Domain.FromValues(allowed), f"m_{op.id}"
            )
            op_color[op.id] = item_color(order.item_no, palette)
            matrix_op_info[op.id] = (wc_id, tuple(allowed), op_color[op.id])
        for i in range(len(ops_here)):
            for j in range(i + 1, len(ops_here)):
                op_i, op_j = ops_here[i][0], ops_here[j][0]
                si, ei, _ = op_vars[op_i.id]
                sj, ej, _ = op_vars[op_j.id]
                mi, mj = machine_vars[op_i.id], machine_vars[op_j.id]
                same = model.NewBoolVar(f"sm_{op_i.id}_{op_j.id}")
                model.Add(mi == mj).OnlyEnforceIf(same)
                model.Add(mi != mj).OnlyEnforceIf(same.Not())
                before = model.NewBoolVar(f"bf_{op_i.id}_{op_j.id}")
                co_ij = changeover_minutes(rule, op_color[op_i.id], op_color[op_j.id], palette)
                co_ji = changeover_minutes(rule, op_color[op_j.id], op_color[op_i.id], palette)
                model.Add(ei + co_ij <= sj).OnlyEnforceIf([same, before])
                model.Add(ej + co_ji <= si).OnlyEnforceIf([same, before.Not()])

    # Weighted tardiness objective + compactness.
    tardiness_terms = []
    end_terms = []
    for order in problem.orders:
        if order.id not in completion:
            continue
        due = int(datetime_to_working_minutes(cal, start, order.due_date))
        tard = model.NewIntVar(0, horizon, f"tard_{order.id}")
        model.Add(tard >= completion[order.id] - due)
        tardiness_terms.append(order.weight * tard)
        end_terms.append(completion[order.id])

    # Planner pins (work-center lineups): soft but heavily weighted, so an
    # impossible pin moves as little as it must and gets reported instead of
    # making the whole model infeasible.
    pin_targets: dict[str, int] = {}
    pin_terms = []
    jit_terms = []
    order_chains: dict[tuple[str, int], list[tuple[datetime, str]]] = {}
    pinned_machine: dict[str, int] = {}  # op -> machine index the planner chose
    machine_rejects: dict[str, int] = {}  # op -> machine its mold cannot run on
    for op_id, pin in pins.items():
        if op_id not in op_vars or op_info[op_id][5]:
            continue  # unknown or already on the floor: reality wins
        s, e, _ = op_vars[op_id]
        target = min(max(int(datetime_to_working_minutes(cal, start, _as_dt(pin["start"]))), 0), horizon)
        pin_targets[op_id] = target
        if op_id in machine_vars:
            # on a machine-by-machine work center the pinned lane IS the machine
            lane = int(pin.get("lane", -1))
            if lane in matrix_op_info[op_id][1]:
                model.Add(machine_vars[op_id] == lane)
                pinned_machine[op_id] = lane
            else:
                machine_rejects[op_id] = lane
        if pin.get("mode", "time") == "time":
            dev = model.NewIntVar(0, horizon, f"pindev_{op_id}")
            model.Add(dev >= s - target)
            model.Add(dev >= target - s)
            pin_terms.append(dev)
        else:
            # order by the pinned wall-clock time: off-shift times share one working minute
            order_chains.setdefault((op_info[op_id][4], int(pin.get("lane", 0))), []).append((_as_dt(pin["start"]), op_id))
        feeders = [prev_of[op_id]] if op_id in prev_of else []
        order = order_by_id[order_of[op_id]]
        feeders += [last for last in (completion.get(p) for p in order.predecessor_order_ids) if last is not None]
        for f in feeders:
            fe = op_vars[f][1] if isinstance(f, str) else f
            slack = model.NewIntVar(0, horizon, f"jit_{op_id}_{len(jit_terms)}")
            model.Add(slack >= s - fe)
            jit_terms.append(slack)
    for chain in order_chains.values():
        chain.sort()
        for (_, a), (_, b) in zip(chain, chain[1:]):
            viol = model.NewIntVar(0, horizon, f"pinseq_{a}_{b}")
            model.Add(viol >= op_vars[a][1] - op_vars[b][0])
            pin_terms.append(viol)

    model.Minimize(
        _PIN_WEIGHT * sum(pin_terms)
        + _TARDINESS_WEIGHT * sum(tardiness_terms)
        + sum(end_terms)
        + _JIT_WEIGHT * sum(jit_terms)
    )

    finite_caps = {wc_id: wc_machines.get(wc_id, 1) for wc_id in intervals_by_wc if wc_id not in wc_infinite}
    matrix_rules = {
        wc_id: (matrix_wcs[wc_id].changeover, matrix_palette[wc_id]) for wc_id in matrix_ops
    }
    arm_counts = {wc_id: max(len(matrix_wcs[wc_id].machine_ids), 1) for wc_id in matrix_ops}
    pin_seed = {op_id: (target, pinned_machine.get(op_id)) for op_id, target in pin_targets.items()}
    greedy, greedy_arm = _greedy_schedule(
        problem, op_info, finite_caps, matrix_op_info, matrix_rules, arm_counts, pin_seed
    )
    for op_id, (gs, ge) in greedy.items():
        s, e, _ = op_vars[op_id]
        model.AddHint(s, gs)
        model.AddHint(e, ge)
    for op_id, arm in greedy_arm.items():
        if op_id in machine_vars:
            model.AddHint(machine_vars[op_id], arm)

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = float(time_limit_seconds)
    solver.parameters.num_workers = 8
    t0 = time.monotonic()
    status = solver.Solve(model)
    elapsed = time.monotonic() - t0

    status_name = solver.StatusName(status)
    if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        def val(v: cp_model.IntVar) -> int:
            return solver.Value(v)
        objective = solver.ObjectiveValue()
    elif greedy:
        # CP-SAT found nothing in time (large problem / slow host): ship the dispatch plan
        by_var = {}
        for op_id, (gs, ge) in greedy.items():
            s, e, _ = op_vars[op_id]
            by_var[s.Index()] = gs
            by_var[e.Index()] = ge

        def val(v: cp_model.IntVar) -> int:
            return by_var[v.Index()]
        status_name = "HEURISTIC"
        objective = 0.0
    else:
        return ScheduleResult(status=status_name, solve_seconds=elapsed, horizon_start=start)

    # machine (arm) assignments + realized changeover time for matrix WCs;
    # the HEURISTIC fallback reuses the greedy arm assignment
    cp_sol = status in (cp_model.OPTIMAL, cp_model.FEASIBLE)
    machine_of: dict[str, str] = {}
    changeover_minutes_by_wc: dict[str, float] = {}
    for wc_id, ops_here in matrix_ops.items():
        wc = matrix_wcs[wc_id]
        rule = wc.changeover
        per_machine: dict[int, list] = {}
        for op, _order in ops_here:
            if cp_sol:
                m_idx = solver.Value(machine_vars[op.id])
            elif op.id in greedy_arm:
                m_idx = greedy_arm[op.id]
            else:
                continue
            machine_of[op.id] = wc.machine_ids[m_idx]
            per_machine.setdefault(m_idx, []).append(op)
        total_co = 0
        for mops in per_machine.values():
            mops.sort(key=lambda op: val(op_vars[op.id][0]))
            for a, b in zip(mops, mops[1:]):
                total_co += changeover_minutes(
                    rule, op_color[a.id], op_color[b.id], matrix_palette[wc_id]
                )
        changeover_minutes_by_wc[wc_id] = total_co

    scheduled_ops: list[ScheduledOperation] = []
    for order in problem.orders:
        for op in order.operations:
            if op.id not in op_vars:
                continue
            s, e, _ = op_vars[op.id]
            scheduled_ops.append(
                ScheduledOperation(
                    operation_id=op.id,
                    order_id=order.id,
                    work_center_id=op.work_center_id,
                    description=op.description,
                    start=working_minutes_to_datetime(cal, start, val(s), roll_forward=True),
                    end=working_minutes_to_datetime(cal, start, val(e)),
                    setup_minutes=op.setup_minutes,
                    run_minutes=op.run_minutes,
                    machine_id=machine_of.get(op.id, ""),
                )
            )
    scheduled_ops.sort(key=lambda so: so.start)

    def _machine_name(op_id: str, lane: int) -> str:
        ids = matrix_wcs[matrix_op_info[op_id][0]].machine_ids
        return ids[lane] if 0 <= lane < len(ids) else f"lane {lane + 1}"

    pin_report = _pin_report(
        problem, pins, pin_targets, order_chains, op_vars, val, prev_of, gap_before, release_of, order_of,
        completion, order_by_id, op_info,
        pinned_on={op_id: _machine_name(op_id, lane) for op_id, lane in pinned_machine.items()},
        machine_rejects={op_id: _machine_name(op_id, lane) for op_id, lane in machine_rejects.items()},
    )

    order_results: list[OrderResult] = []
    for order_id, comp_var in completion.items():
        order = order_by_id[order_id]
        comp_dt = working_minutes_to_datetime(cal, start, val(comp_var))
        due_wm = datetime_to_working_minutes(cal, start, order.due_date)
        tard_wm = max(val(comp_var) - due_wm, 0.0)
        order_results.append(
            OrderResult(
                order_id=order_id,
                item_no=order.item_no,
                description=order.description,
                due_date=order.due_date,
                completion=comp_dt,
                tardiness_minutes=tard_wm,
                late=tard_wm > 0,
                weight=order.weight,
            )
        )
    order_results.sort(key=lambda r: (not r.late, r.due_date))

    busy: dict[str, float] = {}
    for so in scheduled_ops:
        op = next(op for o in problem.orders for op in o.operations if op.id == so.operation_id)
        busy[so.work_center_id] = busy.get(so.work_center_id, 0.0) + op.total_minutes
    makespan_wm = max((val(v) for v in completion.values()), default=0)
    kpis = {
        "orders_total": len(order_results),
        "orders_late": sum(1 for r in order_results if r.late),
        "total_tardiness_hours": round(sum(r.tardiness_minutes for r in order_results) / 60.0, 1),
        "makespan_end": working_minutes_to_datetime(cal, start, makespan_wm).isoformat() if makespan_wm else None,
        "work_center_busy_hours": {k: round(v / 60.0, 1) for k, v in sorted(busy.items())},
        "work_center_utilization_pct": {
            k: round(100.0 * v / (makespan_wm * wc_machines.get(k, 1)), 1) if makespan_wm else 0.0
            for k, v in sorted(busy.items())
        },
    }
    if changeover_minutes_by_wc:
        kpis["changeover_hours"] = {
            k: round(v / 60.0, 1) for k, v in sorted(changeover_minutes_by_wc.items())
        }
    if pin_report["total"]:
        kpis["pins"] = pin_report

    return ScheduleResult(
        status=status_name,
        objective=objective,
        solve_seconds=round(elapsed, 2),
        horizon_start=start,
        operations=scheduled_ops,
        orders=order_results,
        kpis=kpis,
    )


def _pin_report(
    problem, pins, pin_targets, order_chains, op_vars, val, prev_of, gap_before, release_of, order_of,
    completion, order_by_id, op_info, pinned_on: dict[str, str] | None = None,
    machine_rejects: dict[str, str] | None = None,
) -> dict:
    """Which pins the solve honored, and for the rest the likely reason.

    `pinned_on` names the machine a pin fixed its op to; `machine_rejects`
    names a machine the op's mold cannot run on (the pin's machine was ignored).
    """
    cal, start = problem.calendar, problem.horizon_start
    when = lambda wm: working_minutes_to_datetime(cal, start, wm).strftime("%b %d %H:%M")  # noqa: E731
    # an earliest start at a shift boundary reads as the next shift's start, not last night's close
    soonest = lambda wm: working_minutes_to_datetime(cal, start, wm, roll_forward=True).strftime("%b %d %H:%M")  # noqa: E731
    conflicts: list[dict] = []
    skipped = [op_id for op_id in pins if op_id not in pin_targets]
    pinned_on = pinned_on or {}

    def reason(op_id: str, target: int) -> str:
        order = order_by_id[order_of[op_id]]
        if release_of[op_id] > target:
            gate = max(order.material_gates, key=lambda g: g.ready, default=None)
            what = f"{gate.item_no} " if gate else ""
            return f"material {what}not available until {soonest(release_of[op_id])}"
        prev = prev_of.get(op_id)
        if prev and val(op_vars[prev][1]) + gap_before[op_id] > target:
            return f"previous step {prev} on {op_info[prev][4]} finishes {when(val(op_vars[prev][1]))}"
        for p in order.predecessor_order_ids:
            if p in completion and val(completion[p]) > target:
                return f"feeder order {p} finishes {when(val(completion[p]))}"
        if op_id in pinned_on:
            return (f"{pinned_on[op_id]} is taken at that time "
                    "(other pinned or running work, or a color changeover next to it)")
        return f"{op_info[op_id][4]} is full at that time (conflicts with other pins or running work)"

    for op_id, target in pin_targets.items():
        if pins[op_id].get("mode", "time") != "time":
            continue
        actual = val(op_vars[op_id][0])
        if abs(actual - target) > 1:
            conflicts.append({
                "op_id": op_id,
                "order_id": order_of[op_id],
                "mode": "time",
                "wanted": working_minutes_to_datetime(cal, start, target, roll_forward=True).isoformat(),
                "got": working_minutes_to_datetime(cal, start, actual, roll_forward=True).isoformat(),
                "shift_hours": round((actual - target) / 60.0, 1),
                "reason": reason(op_id, target) if actual > target else "pulled earlier to stay in sequence",
            })
    for chain in order_chains.values():
        chain.sort()
        for (_, a), (_, b) in zip(chain, chain[1:]):
            if val(op_vars[a][1]) > val(op_vars[b][0]):
                conflicts.append({
                    "op_id": b,
                    "order_id": order_of[b],
                    "mode": "order",
                    "after": a,
                    "reason": f"could not follow {order_of[a]}: {reason(b, val(op_vars[a][1]))}",
                })
    for op_id, machine in (machine_rejects or {}).items():
        conflicts.append({
            "op_id": op_id,
            "order_id": order_of[op_id],
            "mode": pins[op_id].get("mode", "time"),
            "reason": f"this item's mold cannot run on {machine}; another machine was used",
        })
    return {
        "total": len(pins),
        "honored": len(pin_targets) - len({c["op_id"] for c in conflicts}),
        "conflicts": conflicts,
        "skipped": skipped,  # unknown op or already running/done on the floor
    }
