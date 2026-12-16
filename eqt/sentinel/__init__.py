"""Sentinel: deterministic detectors. No LLM anywhere in this package."""
from __future__ import annotations

import duckdb

from eqt.sentinel import merchant_drift, policy_misconfig, repeat_root_cause, silent_value_loss
from eqt.sentinel.signal import Evidence, Severity, Signal

DETECTORS = {
    "policy_misconfig": policy_misconfig.detect,
    "merchant_drift": merchant_drift.detect,
    "repeat_root_cause": repeat_root_cause.detect,
    "silent_value_loss": silent_value_loss.detect,
}


def run_all(con: duckdb.DuckDBPyConnection) -> list[Signal]:
    signals: list[Signal] = []
    for detect in DETECTORS.values():
        signals.extend(detect(con))
    return signals


__all__ = ["DETECTORS", "Evidence", "Severity", "Signal", "run_all"]
