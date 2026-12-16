"""The contract every detector emits and every agent consumes."""
from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field

ID_CAP = 1000  # ids carried inline; the full set is reproducible from `sql`


class Severity(str, Enum):
    low = "low"
    medium = "medium"
    high = "high"
    critical = "critical"


class Evidence(BaseModel):
    metric: str
    value: float
    merchant_ids: list[str] = Field(default_factory=list)
    deal_ids: list[str] = Field(default_factory=list)
    order_ids: list[str] = Field(default_factory=list)
    escalation_ids: list[str] = Field(default_factory=list)
    row_counts: dict[str, int] = Field(default_factory=dict)
    truncated: bool = False
    sql: str = ""
    details: dict = Field(default_factory=dict)


class Signal(BaseModel):
    type: str
    standard_id: str  # the standard this breaches, see eqt/quality/standards.py
    scope: str  # "platform" or a merchant_id or a root cause label
    title: str
    severity: Severity
    exposure_usd: float
    evidence: Evidence


def capped(ids: list[str]) -> tuple[list[str], bool]:
    return ids[:ID_CAP], len(ids) > ID_CAP


def severity_for(exposure_usd: float) -> Severity:
    if exposure_usd >= 100_000:
        return Severity.critical
    if exposure_usd >= 10_000:
        return Severity.high
    if exposure_usd >= 1_000:
        return Severity.medium
    return Severity.low
