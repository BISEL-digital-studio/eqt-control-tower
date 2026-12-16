"""Read-only access to one committed run. Nothing here writes."""
from __future__ import annotations

import json
import os
from pathlib import Path

from eqt.config import ROOT

DEMO_RUN = "20261214T010210Z-live"  # the committed end-to-end run


def run_dir() -> Path:
    raw = Path(os.environ.get("EQT_RUN_DIR", ROOT / "runs" / DEMO_RUN))
    return raw if raw.is_absolute() else ROOT / raw


def load(name: str):
    value = json.loads((run_dir() / name).read_text())
    expected = list if name in {"cases.json", "findings.json", "signals.json"} else dict
    if not value or not isinstance(value, expected) or (
        expected is list and not all(isinstance(row, dict) for row in value)
    ):
        raise ValueError("Missing or invalid recorded artifact")
    return value


def cases() -> list[dict]:
    return sorted(load("cases.json"), key=lambda c: c["priority"])
