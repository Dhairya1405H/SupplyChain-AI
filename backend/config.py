"""Configuration for the Pickup Desk backend."""

import os
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_PICKUPS_PATH = ROOT_DIR / "data" / "pickups.json"


def get_pickups_path() -> Path:
    """Return the path to the Pickup Desk JSON dataset."""
    override = os.environ.get("PICKUPS_DATA_PATH")
    return Path(override) if override else DEFAULT_PICKUPS_PATH
