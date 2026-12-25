"""Conversion between solver time ("working minutes") and real datetimes.

The CP-SAT model runs on a compressed timeline that only contains working
time; these helpers map that timeline onto the plant calendar.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Optional

from ..models import PlantCalendar

_MAX_DAYS = 3660


def _shift_window(cal: PlantCalendar, d: date) -> Optional[tuple[datetime, datetime]]:
    if d.weekday() not in cal.work_days:
        return None
    start = datetime.combine(d, time(hour=cal.shift_start_hour))
    return start, start + timedelta(hours=cal.shift_hours)


def working_minutes_to_datetime(
    cal: PlantCalendar, horizon_start: datetime, wm: float, roll_forward: bool = False
) -> datetime:
    """Map working-minute offset `wm` (from horizon_start) to a real datetime.

    An offset landing exactly on a shift boundary is ambiguous (shift end ==
    next shift start in working time); `roll_forward=True` resolves it to the
    next shift start, which is the right convention for operation starts.
    """
    remaining = max(wm, 0.0)
    d = horizon_start.date()
    cursor = horizon_start
    for _ in range(_MAX_DAYS):
        win = _shift_window(cal, d)
        if win:
            lo = max(win[0], cursor)
            if lo < win[1]:
                avail = (win[1] - lo).total_seconds() / 60.0
                at_boundary = abs(remaining - avail) <= 1e-6
                if remaining <= avail + 1e-6 and not (roll_forward and at_boundary):
                    return lo + timedelta(minutes=remaining)
                remaining -= avail
        d += timedelta(days=1)
        cursor = datetime.combine(d, time.min)
    raise ValueError("working-minute offset exceeds calendar horizon")


def datetime_to_working_minutes(cal: PlantCalendar, horizon_start: datetime, dt: datetime) -> float:
    """Count working minutes between horizon_start and dt (clamped at 0)."""
    if dt <= horizon_start:
        return 0.0
    total = 0.0
    d = horizon_start.date()
    cursor = horizon_start
    for _ in range(_MAX_DAYS):
        win = _shift_window(cal, d)
        if win:
            lo = max(win[0], cursor)
            hi = min(win[1], dt)
            if hi > lo:
                total += (hi - lo).total_seconds() / 60.0
        if d >= dt.date():
            return total
        d += timedelta(days=1)
        cursor = datetime.combine(d, time.min)
    return total
