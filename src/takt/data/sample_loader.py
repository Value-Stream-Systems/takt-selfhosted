"""Load the demo scheduling problem from data/sample/problem.json.

TAKT_SAMPLE_FILE points the sample source at another problem file
(see scripts/make_demo_plant.py).
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from ..models import SchedulingProblem

_SAMPLE_PATH = Path(__file__).resolve().parents[3] / "data" / "sample" / "problem.json"


def load_sample_problem(path: Path | None = None) -> SchedulingProblem:
    override = os.environ.get("TAKT_SAMPLE_FILE")
    path = path or (Path(override) if override else _SAMPLE_PATH)
    raw = json.loads(path.read_text(encoding="utf-8"))
    return SchedulingProblem.model_validate(raw)
