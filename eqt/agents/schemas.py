"""Validated output contracts.

LLM-facing schemas hold decisions and prose only, never statistics. Every number
lives in `SpecialistResult.facts`, which code fills from DuckDB.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from eqt.sentinel.signal import Evidence

SpecialistName = Literal["deal_auditor", "blast_radius", "root_cause", "merchant_comms"]
Owner = Literal["Content", "Product", "Payments", "Merchant Ops", "CS Ops", "Engineering"]


class SpecialistCall(BaseModel):
    specialist: SpecialistName
    reason: str = Field(description="One sentence: what this specialist adds for this signal.")


class OrchestratorDecision(BaseModel):
    calls: list[SpecialistCall] = Field(
        description="Specialists to run, in order. Empty if the signal needs no action.")
    rationale: str = Field(description="Two sentences at most on why this set and this order.")


class DealAuditNarrative(BaseModel):
    corrected_policy: Literal["refundable", "partial_refund", "bucks_only"]
    rationale: str = Field(description="Why this policy fits these deals, citing only given facts.")
    content_team_note: str = Field(description="Instruction to the Content team, under 60 words.")


class RootCauseNarrative(BaseModel):
    owner: Owner
    fix: str = Field(description="The upstream change that stops this cause recurring.")
    case_summary: str = Field(description="Case file summary for an exec reader, under 90 words.")
    success_metric: str = Field(description="One measurable leading indicator for the fix.")


class MerchantEmailDraft(BaseModel):
    subject: str
    body: str = Field(description="Plain text email. Only numbers present in the facts.")
    tone: Literal["collaborative", "formal", "firm"]
    asks: list[str] = Field(description="Concrete things we ask the merchant to do.")


class SpecialistResult(BaseModel):
    specialist: SpecialistName | Literal["reply_reader"]
    signal_type: str
    scope: str
    status: Literal["ok", "not_applicable", "dry_run", "error"]
    model: str = "deterministic"
    facts: dict = Field(default_factory=dict)
    narrative: dict | None = None
    evidence: Evidence | None = None
    note: str = ""


class Finding(BaseModel):
    signal_type: str
    scope: str
    title: str
    exposure_usd: float
    decided_by: Literal["orchestrator", "dry_run_default", "fallback_default"]
    decision: OrchestratorDecision
    results: list[SpecialistResult]
