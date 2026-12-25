"""Warehouse geometry derived from bin codes.

Business Central has no bin coordinates. Takt reads them out of the bin code
(aisle / bay / level / position tokens) and models a classic parallel-aisle
layout: aisles run away from the dock wall, with a cross aisle at the front and
at the back. All distances are in metres.

A code is split into runs of letters and runs of digits, so "03-12-2", "A-01-B3",
"S01A07" and "A 1 C2" all read the same way whatever the punctuation. The shape
most of a location's bins share is its rack; everything else (RECEIVE, SHIP,
"C ROW") is a floor bin on the dock wall.
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Iterable, Optional

from pydantic import BaseModel

from .models import Bin, Snapshot


class LayoutConfig(BaseModel):
    # which token of the bin code is which, e.g. "03-12-2" -> aisle 03, bay 12, level 2.
    # Tokens: aisle, bay, level, position. Empty = read it from the shape of the codes:
    # two tokens are aisle-bay, three add the level, four add the position in the bay.
    token_order: list[str] = []
    aisle_pitch: float = 3.6  # centre-to-centre distance between aisles
    bay_pitch: float = 1.4  # width of one bin position along the aisle
    front_gap: float = 3.0  # dock wall to first bay
    dock_bin: str = ""  # where pickers start and finish; default = shipment bin


_TOKEN = re.compile(r"[A-Za-z]+|\d+")


def _num(token: str) -> int:
    """'12' -> 12, 'B' -> 2, 'AB' -> 28."""
    if token.isdigit():
        return int(token)
    n = 0
    for ch in token.upper():
        n = n * 26 + (ord(ch) - 64)
    return n


_AUTO_ORDER = {2: ["aisle", "bay"], 3: ["aisle", "bay", "level"], 4: ["aisle", "bay", "level", "position"]}


def _runs(code: str) -> list[str]:
    """'A-01-B3' -> ['A', '01', 'B', '3']; [] if the code has other characters."""
    text = code.strip()
    if not re.fullmatch(r"[A-Za-z0-9\-._ /]+", text):
        return []
    return _TOKEN.findall(text)


def _shape(runs: list[str]) -> str:
    return "".join("9" if r.isdigit() else "A" for r in runs)


def parse_code(code: str, token_order: Iterable[str]) -> Optional[dict]:
    """Split a rack bin code into aisle / bay / level / position, or None for floor bins."""
    runs = _runs(code)
    order = list(token_order)
    if len(runs) != len(order) or len(runs) < 2:
        return None
    out = dict(zip(order, runs))
    if "aisle" not in out or "bay" not in out:
        return None
    # a word is a name, not a coordinate: "A-B ROW" is not aisle A, bay B, level ROW
    if any(not out[k].isdigit() and len(out[k]) > 2 for k in ("bay", "level", "position") if k in out):
        return None
    return {"aisle": out["aisle"], "bay": _num(out["bay"]), "level": _num(out.get("level", "1")),
            "position": _num(out.get("position", "1"))}


def rack_shape(codes: Iterable[str], token_order: Iterable[str] = ()) -> tuple[str, list[str]]:
    """The code shape that is this location's rack, and which token is which.

    With no token order given, the commonest shape that has a number in it wins,
    as long as at least four bins and a tenth of the location share it.
    """
    codes = list(codes)
    shapes: Counter[str] = Counter()
    for c in codes:
        r = _runs(c)
        if len(r) >= 2:
            shapes[_shape(r)] += 1
    order = list(token_order)
    if order:
        fits = [(n, s) for s, n in shapes.items()
                if len(s) == len(order) and any(parse_code(c, order) for c in codes if _shape(_runs(c)) == s)]
        if fits:
            return max(fits)[1], order
    auto = [(n, s) for s, n in shapes.items()
            if len(s) in _AUTO_ORDER and "9" in s and n >= max(4, len(codes) / 10)]
    if not auto:
        return "", []
    shape = max(auto)[1]
    return shape, _AUTO_ORDER[len(shape)]


class Layout:
    def __init__(self, snap: Snapshot, cfg: Optional[LayoutConfig] = None) -> None:
        self.cfg = cfg or LayoutConfig()
        self.shape, self.token_order = rack_shape((b.code for b in snap.bins), self.cfg.token_order)
        parsed: dict[str, dict] = {}
        for b in snap.bins:
            p = parse_code(b.code, self.token_order) if _shape(_runs(b.code)) == self.shape else None
            if p:
                parsed[b.code] = p
        self.aisles: list[str] = sorted({p["aisle"] for p in parsed.values()}, key=lambda a: (_num(a), a))
        aisle_x = {a: i * self.cfg.aisle_pitch for i, a in enumerate(self.aisles)}
        self.max_bay = max((p["bay"] for p in parsed.values()), default=1)
        self.max_level = max((p["level"] for p in parsed.values()), default=1)
        self.max_position = max((p["position"] for p in parsed.values()), default=1)
        bay_len = self.cfg.bay_pitch * self.max_position  # a bay is as long as its positions
        self.length = self.cfg.front_gap * 2 + self.max_bay * bay_len
        self.width = max(len(self.aisles) - 1, 0) * self.cfg.aisle_pitch

        staging = sorted((b for b in snap.bins if b.code not in parsed), key=lambda s: (s.zone, s.code))
        step = self.width / (len(staging) - 1) if len(staging) > 1 else 0.0
        for b in snap.bins:
            p = parsed.get(b.code)
            if p:
                b.aisle, b.bay, b.level, b.racked = p["aisle"], p["bay"], p["level"], True
                b.position = p["position"]
                b.x = aisle_x[p["aisle"]]
                b.y = self.cfg.front_gap + (p["bay"] - 1) * bay_len + (p["position"] - 0.5) * self.cfg.bay_pitch
        # staging bins sit on the dock wall, spread left to right in a stable order
        for i, b in enumerate(staging):
            b.aisle, b.bay, b.level, b.position, b.racked = "", 0, 0, 0, False
            b.x, b.y = i * step, 0.0

        self._bins = {b.code: b for b in snap.bins}
        dock = self._bins.get(self.cfg.dock_bin) or self._bins.get(snap.shipment_bin)
        self.dock = (dock.x, dock.y) if dock else (0.0, 0.0)

    # ---- travel ------------------------------------------------------------

    def _pos(self, code: str) -> tuple[float, float, str]:
        b = self._bins.get(code)
        if b is None:
            return (self.dock[0], self.dock[1], "")
        return (b.x, b.y, b.aisle if b.racked else "")

    def distance(self, a: str, b: str) -> float:
        """Walking distance between two bins along aisles and cross aisles."""
        return self._dist(self._pos(a), self._pos(b))

    def from_dock(self, code: str) -> float:
        return self._dist((self.dock[0], self.dock[1], ""), self._pos(code))

    def _dist(self, p: tuple[float, float, str], q: tuple[float, float, str]) -> float:
        (x1, y1, a1), (x2, y2, a2) = p, q
        dx = abs(x1 - x2)
        if a1 == a2:
            return abs(y1 - y2) + dx  # same aisle, or both on the dock wall
        front = y1 + y2
        if a1 and a2:  # two different aisles: leave by the nearer cross aisle
            return dx + min(front, (self.length - y1) + (self.length - y2))
        return dx + front

    def route_length(self, stops: list[str]) -> float:
        """Dock -> stops in order -> dock."""
        if not stops:
            return 0.0
        d = self.from_dock(stops[0]) + self.from_dock(stops[-1])
        for a, b in zip(stops, stops[1:]):
            d += self.distance(a, b)
        return d

    def best_route(self, stops: list[str]) -> list[str]:
        """Order distinct stops for a short tour: nearest neighbour, then 2-opt."""
        uniq = list(dict.fromkeys(stops))
        if len(uniq) < 3:
            return sorted(uniq, key=lambda s: (self.from_dock(s), s))
        route: list[str] = []
        left = set(uniq)
        cur: Optional[str] = None
        while left:
            nxt = min(left, key=lambda s: (self.from_dock(s) if cur is None else self.distance(cur, s), s))
            route.append(nxt)
            left.remove(nxt)
            cur = nxt
        best = self.route_length(route)
        improved = True
        while improved:
            improved = False
            for i in range(len(route) - 1):
                for j in range(i + 1, len(route)):
                    cand = route[:i] + route[i : j + 1][::-1] + route[j + 1 :]
                    d = self.route_length(cand)
                    if d < best - 1e-6:
                        route, best, improved = cand, d, True
        return route

    def reach_penalty(self, b: Bin) -> float:
        """Extra effort, in metre-equivalents, for bins above easy reach."""
        if not b.racked or b.level <= 2:
            return 0.0
        return 6.0 * (b.level - 2)

    def pick_cost(self, code: str) -> float:
        """Round trip from the dock plus reach penalty: how costly a pick face is."""
        b = self._bins.get(code)
        if b is None:
            return 0.0
        return 2 * self.from_dock(code) + self.reach_penalty(b)

    def dims(self) -> dict:
        return {
            "aisles": self.aisles,
            "max_bay": self.max_bay,
            "max_level": self.max_level,
            "max_position": self.max_position,
            "token_order": self.token_order,
            "width": round(self.width, 2),
            "length": round(self.length, 2),
            "aisle_pitch": self.cfg.aisle_pitch,
            "bay_pitch": self.cfg.bay_pitch,
            "front_gap": self.cfg.front_gap,
            "dock": {"x": round(self.dock[0], 2), "y": round(self.dock[1], 2)},
        }
