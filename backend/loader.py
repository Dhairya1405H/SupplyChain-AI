"""Data loading and validation for the Pickup Desk JSON dataset."""

import json
from pathlib import Path
from typing import Any

from backend.config import get_pickups_path

REQUIRED_SCENARIO_KEYS = (
    "name",
    "start",
    "days",
    "product",
    "supplier",
    "budget",
    "locations",
    "orders",
    "deliveries",
    "quotes",
)


class DataLoadError(Exception):
    """Raised when the Pickup Desk dataset cannot be read or is invalid."""


def load_pickups_scenario(path: Path | None = None) -> dict[str, Any]:
    """Load and validate the Pickup Desk scenario from JSON."""
    target = path or get_pickups_path()
    try:
        raw_text = target.read_text(encoding="utf-8")
    except OSError as exc:
        raise DataLoadError(f"Could not read pickup scenario file: {target.name}") from exc

    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise DataLoadError(f"Invalid JSON in {target.name}: {exc.msg} (line {exc.lineno})") from exc

    if not isinstance(data, dict):
        raise DataLoadError(f"Expected a JSON object in {target.name}")

    missing = [key for key in REQUIRED_SCENARIO_KEYS if key not in data]
    if missing:
        raise DataLoadError(f"Missing required scenario fields in {target.name}: {', '.join(missing)}")

    return data
