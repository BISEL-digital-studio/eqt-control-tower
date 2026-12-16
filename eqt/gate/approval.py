"""Human approval. No action on the catalog or above the money threshold runs
without it.

Roles are a flag passed by the operator, not authentication.
"""
from __future__ import annotations

from eqt.config import approval_threshold_usd
from eqt.quality.case import Approval, QualityCase

APPROVER_ROLES = {"ops_lead"}


class ApprovalError(RuntimeError):
    pass


def required(case: QualityCase) -> Approval:
    reasons = []
    if case.action and case.action.deal_ids:
        reasons.append("corrects the deal catalog")
    money = max(case.exposure.historical_usd, case.exposure.open_order_usd or 0)
    limit = approval_threshold_usd()
    if case.action and money > limit:
        reasons.append(f"exposure ${money:,.0f} is above the ${limit:,.0f} threshold")
    if not reasons:
        return Approval()
    return Approval(required=True, reasons=reasons, decision="pending")


def decide(case: QualityCase, approve: bool, by: str, role: str) -> QualityCase:
    if role not in APPROVER_ROLES:
        raise ApprovalError(f"role {role!r} cannot approve; needs one of {sorted(APPROVER_ROLES)}")
    if case.approval.decision != "pending":
        raise ApprovalError(f"{case.case_id} is not waiting for approval")
    a = case.approval
    a.decision, a.by, a.role = "approved" if approve else "rejected", by, role
    a.deal_ids = list(case.action.deal_ids) if approve and case.action else []
    case.status = "approved" if approve else "rejected"
    case.history.append(f"{a.decision} by {by} ({role})")
    return case


def covers(case: QualityCase, deal_ids: list[str]) -> bool:
    """True if this case's approval allows acting on every one of `deal_ids`."""
    a = case.approval
    if not a.required:
        return not (case.action and case.action.deal_ids)
    return a.decision == "approved" and set(deal_ids) <= set(a.deal_ids)
