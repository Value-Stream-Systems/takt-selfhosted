"""Warehouse planning settings — everything Business Central does not hold.

Persisted next to the planner settings so they survive restarts.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from pydantic import BaseModel, Field

from .layout import LayoutConfig


class Carrier(BaseModel):
    code: str
    name: str = ""
    cutoff: str = "16:00"  # truck leaves; picks must be packed before this
    pack_minutes: int = 30  # pack + stage buffer ahead of the cut-off


class Carton(BaseModel):
    code: str
    cubage: float  # usable volume, same unit as item cubage
    max_weight: float
    pallet: bool = False


class DoorCfg(BaseModel):
    code: str
    direction: str = "both"  # "in" | "out" | "both"


class Standard(BaseModel):
    """Labour standard: minutes per line plus minutes per unit handled."""

    per_line: float
    per_unit: float = 0.0


def _default_carriers() -> list[Carrier]:
    return [
        Carrier(code="LTL", name="LTL freight", cutoff="13:00", pack_minutes=45),
        Carrier(code="UPS", name="UPS Ground", cutoff="15:00", pack_minutes=30),
        Carrier(code="FEDEX", name="FedEx", cutoff="16:30", pack_minutes=30),
        Carrier(code="WILLCALL", name="Customer pickup", cutoff="17:00", pack_minutes=15),
    ]


def _default_cartons() -> list[Carton]:
    return [
        Carton(code="S", cubage=9.0, max_weight=10.0),
        Carton(code="M", cubage=30.0, max_weight=20.0),
        Carton(code="L", cubage=96.0, max_weight=30.0),
        Carton(code="PALLET", cubage=1500.0, max_weight=800.0, pallet=True),
    ]


def _default_doors() -> list[DoorCfg]:
    return [DoorCfg(code="D1", direction="in"), DoorCfg(code="D2", direction="both"),
            DoorCfg(code="D3", direction="out")]


def _default_standards() -> dict[str, Standard]:
    return {
        "receive": Standard(per_line=3.0, per_unit=0.02),
        "putaway": Standard(per_line=2.5, per_unit=0.01),
        "pick": Standard(per_line=0.6, per_unit=0.05),
        "replen": Standard(per_line=4.0, per_unit=0.01),
        "move": Standard(per_line=4.0, per_unit=0.01),
        "pack": Standard(per_line=0.8, per_unit=0.03),
        "count": Standard(per_line=1.5, per_unit=0.0),
    }


class WarehouseSettings(BaseModel):
    location: str = ""  # BC location code; blank = the first directed put-away and pick location
    layout: LayoutConfig = Field(default_factory=LayoutConfig)
    doors: list[DoorCfg] = Field(default_factory=_default_doors)  # Business Central has no dock doors
    carriers: list[Carrier] = Field(default_factory=_default_carriers)
    default_cutoff: str = "16:00"
    wave_max_lines: int = 60
    wave_group: str = "carrier"  # what a wave is cut from: "carrier" or "customer"
    batch_max_orders: int = 6
    walk_metres_per_minute: float = 60.0
    shift_start: str = "07:00"
    shift_hours: float = 8.0
    work_days: list[int] = Field(default=[0, 1, 2, 3, 4])  # Mon..Fri
    utilisation: float = 0.85  # share of a shift spent on directed work
    picking_share: float = 0.6  # share of operators picking; the rest receive, put away, replenish
    receiving_start: str = "07:00"
    receiving_end: str = "15:00"
    standards: dict[str, Standard] = Field(default_factory=_default_standards)
    cartons: list[Carton] = Field(default_factory=_default_cartons)
    carton_fill: float = 0.85  # usable share of a carton's volume
    counts_per_day: int = 25
    cross_dock_window_days: int = 1
    replen_cover_days_min: float = 1.0
    replen_cover_days_max: float = 5.0
    history_days: int = 60
    staging_lead_minutes: int = 60
    interleave_detour_metres: float = 12.0
    # license plates: Takt's own series is <prefix>000001; with a GS1 company prefix (seven to
    # ten digits) shipping plates are numbered with an SSCC-18 instead
    plate_prefix: str = "LP"
    gs1_company_prefix: str = ""

    def carrier(self, code: str) -> Carrier:
        for c in self.carriers:
            if c.code.upper() == (code or "").upper():
                return c
        return Carrier(code=code or "OTHER", name=code or "Other", cutoff=self.default_cutoff)


def settings_path() -> Path:
    override = os.environ.get("TAKT_WAREHOUSE_SETTINGS")
    if override:
        return Path(override)
    return Path(os.environ.get("HOME") or Path.cwd()) / "takt_warehouse.json"


def load_settings() -> WarehouseSettings:
    try:
        return WarehouseSettings(**json.loads(settings_path().read_text(encoding="utf-8")))
    except Exception:
        return WarehouseSettings()  # missing or malformed file never blocks planning


def save_settings(s: WarehouseSettings) -> None:
    settings_path().write_text(s.model_dump_json(indent=2), encoding="utf-8")
