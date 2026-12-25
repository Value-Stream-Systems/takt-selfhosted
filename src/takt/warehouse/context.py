"""Planning context: one snapshot plus everything derived from it once."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Optional

from .availability import Allocation, allocate
from .layout import Layout
from .models import Index, Snapshot
from .settings import WarehouseSettings


@dataclass
class Velocity:
    picks: int = 0  # pick lines in the history window
    units: float = 0.0
    daily_units: float = 0.0


def at(day: date, hhmm: str) -> datetime:
    h, _, m = hhmm.partition(":")
    return datetime.combine(day, time(int(h or 0), int(m or 0)))


class Ctx:
    def __init__(self, snap: Snapshot, settings: Optional[WarehouseSettings] = None) -> None:
        self.snap = snap
        self.settings = settings or WarehouseSettings()
        self.idx = Index(snap)
        self.layout = Layout(snap, self.settings.layout)
        self._alloc: Optional[Allocation] = None
        self._velocity: Optional[dict[str, Velocity]] = None
        # (bin, item) -> quantity on open replenishment / move tasks heading there
        self.incoming: dict[tuple[str, str], float] = {}
        self._cache: dict = {}

    @property
    def now(self) -> datetime:
        return self.snap.as_of

    @property
    def today(self) -> date:
        return self.snap.as_of.date()

    @property
    def alloc(self) -> Allocation:
        if self._alloc is None:
            self._alloc = allocate(self.snap, self.idx)
        return self._alloc

    def refresh(self) -> None:
        """Call after stock or demand in the snapshot changed."""
        self.idx = Index(self.snap)
        self._alloc = None
        self._cache.clear()

    def cached(self, name: str, build):
        """Memoise a derived plan until the snapshot next changes."""
        if name not in self._cache:
            self._cache[name] = build()
        return self._cache[name]

    @property
    def velocity(self) -> dict[str, Velocity]:
        if self._velocity is None:
            since = self.today - timedelta(days=self.settings.history_days)
            out: dict[str, Velocity] = {}
            days = set()
            for h in self.snap.history:
                if h.kind != "pick" or h.day < since:
                    continue
                v = out.setdefault(h.item_no, Velocity())
                v.picks += 1
                v.units += abs(h.qty)
                days.add(h.day)
            span = max(len(days), 1)  # days the warehouse actually picked
            for v in out.values():
                v.daily_units = v.units / span
            self._velocity = out
        return self._velocity

    def minutes(self, kind: str, lines: float, units: float = 0.0) -> float:
        """Standard minutes for `lines` task lines handling `units` in total."""
        std = self.settings.standards.get(kind)
        if std is None:
            return 0.0
        return lines * std.per_line + units * std.per_unit

    def walk_minutes(self, metres: float) -> float:
        return metres / max(self.settings.walk_metres_per_minute, 1.0)
