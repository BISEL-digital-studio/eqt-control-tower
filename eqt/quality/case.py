"""QualityCase: the one object that ties a breached standard to its evidence,
hypotheses, exposure, corrective action, approval and verification.

No timestamps, so a replayed case is identical to the live one.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from eqt.quality.standards import BreachCheck, ExposureBasis
from eqt.sentinel.signal import Evidence

Status = Literal["open", "awaiting_approval", "approved", "rejected", "awaiting_reply",
                 "partially_remediated", "config_verified"]
Verdict = Literal["supported", "refuted", "inconclusive"]


class Hypothesis(BaseModel):
    """A candidate cause, tested by a named deterministic query."""
    name: str
    statement: str
    query_name: str
    sql: str
    verdict: Verdict
    rule: str  # the threshold, fixed before looking at the result
    observed: dict


class ImpactAnalysis(BaseModel):
    """What the breach is associated with. Not a test of why it happens."""
    query_name: str
    sql: str
    observed: dict
    caveat: str = "Observed association between two groups of orders, not proof of cause."


class Exposure(BaseModel):
    """Two separate measures of the same problem. Never summed, never savings."""
    basis: ExposureBasis
    historical_usd: float
    open_orders: int | None = None
    open_order_usd: float | None = None
    note: str = "Estimates of exposure, not guaranteed savings. Do not add the two figures."


class CorrectiveAction(BaseModel):
    description: str
    owner: str
    deal_ids: list[str] = Field(default_factory=list)
    new_policy: str = ""
    caveat: str = ""  # written by code from the hypothesis verdicts


class Approval(BaseModel):
    required: bool = False
    reasons: list[str] = Field(default_factory=list)
    decision: Literal["pending", "approved", "rejected", "not_required"] = "not_required"
    by: str = ""
    role: str = ""
    deal_ids: list[str] = Field(default_factory=list)  # what the approval covers


class Verification(BaseModel):
    configuration: Literal["not_run", "failed", "passed"] = "not_run"
    remaining_breaches: int | None = None
    basis: str = ""
    customer_outcome: Literal["pending"] = "pending"
    customer_outcome_note: str = ("No orders exist after the correction, so no change in "
                                  "refunds or contacts has been measured.")


class QualityCase(BaseModel):
    case_id: str
    standard_id: str
    signal_type: str
    scope: str
    title: str
    severity: str
    status: Status = "open"
    priority: int = 0
    breach: BreachCheck
    evidence: Evidence
    exposure: Exposure
    hypotheses: list[Hypothesis] = Field(default_factory=list)
    impact: ImpactAnalysis | None = None
    action: CorrectiveAction | None = None
    draft: dict | None = None  # the outreach a human approves with the action
    approval: Approval = Field(default_factory=Approval)
    verification: Verification = Field(default_factory=Verification)
    history: list[str] = Field(default_factory=list)
