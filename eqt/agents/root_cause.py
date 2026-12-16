"""RootCause: builds the case file for a recurring cause and proposes an owner."""
from __future__ import annotations

import duckdb

from eqt.agents import tools
from eqt.agents.common import facts_json, signal_brief, llm_model
from eqt.agents.llm import LLM
from eqt.agents.schemas import RootCauseNarrative, SpecialistResult
from eqt.quality import hypotheses
from eqt.sentinel.signal import Evidence, Signal

NAME = "root_cause"
SYSTEM = (
    "You write case files for recurring customer escalations at a deals marketplace. "
    "Escalations here are repeat and preventable, so the fix belongs upstream of customer "
    "service. Name the owning team, the upstream fix, and one leading indicator. Use only "
    "the facts given and do not add numbers that are not in them. Compensation does not "
    "move retention in this business, so do not propose more refunds as the fix."
)
CAUSE_FOR_TYPE = {"policy_misconfig": "Final Sale misconfiguration"}


def run(con: duckdb.DuckDBPyConnection, signal: Signal, llm: LLM,
        context: list[SpecialistResult]) -> SpecialistResult:
    base = dict(specialist=NAME, signal_type=signal.type, scope=signal.scope)
    cause = signal.scope if signal.type == "repeat_root_cause" else CAUSE_FOR_TYPE.get(signal.type)
    if not cause:
        return SpecialistResult(**base, status="not_applicable",
                                note="no escalation root cause maps to this signal")
    case = tools.root_cause_case(con, cause)
    if not case["escalations"]:
        return SpecialistResult(**base, status="not_applicable", note=f"no escalations for {cause}")
    facts = {"root_cause": cause, "signal": signal_brief(signal), "case": case}
    if cause == hypotheses.CAUSE:
        facts["tested_hypotheses"] = [h.model_dump(exclude={"sql"})
                                      for h in hypotheses.test_all(con)]
        facts["association_not_cause"] = hypotheses.impact(con).model_dump(exclude={"sql"})
        facts["how_to_read"] = ("Only a supported hypothesis may be stated as a cause. Refuted "
                                "ones are ruled out. An inconclusive one is unproven: say so and "
                                "propose how to test it. The association is not proof of cause. "
                                "Ruling out merchant concentration, category concentration and a "
                                "recent regression gives no support to the product default "
                                "hypothesis or any other. Never write that the evidence points to, "
                                "suggests or leaves deal creation, setup or a default as the cause. "
                                "In case_summary say plainly that how the flag gets set is not "
                                "established. In fix, begin with how to find out (log the source of "
                                "the flag); any creation-time check is a precaution, not a fix of a "
                                "known cause.")
    out = llm.structured(NAME, "specialist", SYSTEM, f"FACTS:\n{facts_json(facts)}",
                         RootCauseNarrative, signal=cause)
    ev = signal.evidence if signal.type == "repeat_root_cause" else Evidence(
        metric="escalations", value=case["escalations"],
        sql=f"SELECT escalation_id FROM escalations WHERE root_cause = '{cause}'")
    return SpecialistResult(**base, status="dry_run" if out is None else "ok",
                            model=llm_model("specialist"),
                            facts=facts, narrative=out.model_dump() if out else None, evidence=ev)
