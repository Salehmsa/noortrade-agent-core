"""
Facts about the current data version, read from data/MANIFEST.json.

The schema description, the grounding check and the demo text all need the
date range and the order count. Reading them from the manifest means a data
update does not need a code change.
"""

from __future__ import annotations

import json
from pathlib import Path

MANIFEST = Path(__file__).resolve().parents[1] / "data" / "MANIFEST.json"

_coverage = json.loads(MANIFEST.read_text(encoding="utf-8"))["coverage"]

FIRST_DATE: str = _coverage["first_order"]
LAST_DATE: str = _coverage["last_order"]
ORDERS: int = _coverage["orders"]
YEARS: tuple[int, ...] = tuple(range(int(FIRST_DATE[:4]), int(LAST_DATE[:4]) + 1))
