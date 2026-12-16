"""Turns the signals a run handled, and what the specialists found, into cases."""
from __future__ import annotations

import duckdb

from eqt.agents.schemas import Finding
from eqt.gate import approval
from eqt.quality import hypotheses
from eqt.quality.case import CorrectiveAction, QualityCase
from eqt.quality.priority import exposure, prioritise
from eqt.quality.standards import STANDARDS, check
from eqt.sentinel.signal import Signal


def case_id(signal: Signal) -> str:
    scope = "".join(ch if ch.isalnum() else "-" for ch in signal.scope)
    return f"QC-{signal.standard_id.removeprefix('STD-')}-{scope}"


def is_final_sale(signal: Signal) -> bool:
    return signal.type == "policy_misconfig" or signal.scope == hypotheses.CAUSE


def _action(signal: Signal, finding: Finding, deal_ids: list[str]) -> CorrectiveAction | None:
    said = {r.specialist: r.narrative for r in finding.results if r.narrative}
    audit, cause = said.get("deal_auditor"), said.get("root_cause")
    owner = STANDARDS[signal.standard_id].owner
    if signal.type == "policy_misconfig" and audit:
        return CorrectiveAction(description=audit["content_team_note"], owner=owner,
                                deal_ids=deal_ids, new_policy=audit["corrected_policy"])
    if cause:
        return CorrectiveAction(description=cause["fix"], owner=cause["owner"])
    return None


def build(con: duckdb.DuckDBPyConnection, signals: list[Signal],
          findings: list[Finding]) -> list[QualityCase]:
    cases = []
    for signal, finding in zip(signals, findings):
        breach = check(con, signal.standard_id, signal.scope)
        if breach.passed:
            continue
        case = QualityCase(
            case_id=case_id(signal), standard_id=signal.standard_id, signal_type=signal.type,
            scope=signal.scope, title=signal.title, severity=signal.severity.value,
            breach=breach, evidence=signal.evidence, exposure=exposure(con, signal),
            action=_action(signal, finding, breach.breaching_ids),
            draft=next((r.narrative for r in finding.results
                        if r.specialist == "merchant_comms" and r.narrative), None))
        if is_final_sale(signal):
            case.hypotheses = hypotheses.test_all(con)
            case.impact = hypotheses.impact(con)
        unproven = [h.name for h in case.hypotheses if h.verdict == "inconclusive"]
        if case.action and unproven:
            case.action.caveat = (f"Cause not established ({', '.join(unproven)} is inconclusive). "
                                  "Any creation-time control is preventive, not a confirmed fix, "
                                  "whatever the model's wording suggests.")
        case.approval = approval.required(case)
        case.status = "awaiting_approval" if case.approval.required else "open"
        case.history.append(f"opened: {breach.standard_id} measured {breach.value:g}, "
                            f"limit {breach.limit:g}")
        cases.append(case)
    return prioritise(cases)
