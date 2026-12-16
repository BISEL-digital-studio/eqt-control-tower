"""DealAuditor: audits one merchant's catalog and proposes the policy correction."""
from __future__ import annotations

import duckdb

from eqt.agents import tools
from eqt.agents.common import facts_json, is_merchant, llm_model
from eqt.agents.llm import LLM
from eqt.agents.schemas import DealAuditNarrative, SpecialistResult
from eqt.sentinel.signal import Evidence, Signal

NAME = "deal_auditor"
SYSTEM = (
    "You audit a marketplace merchant's deal catalog. Deals flagged Final Sale by mistake "
    "generate refund requests and contacts. Choose the policy the deals should carry and "
    "write a short instruction for the Content team. Use only the facts given. Do not "
    "introduce numbers that are not in the facts."
)


def run(con: duckdb.DuckDBPyConnection, signal: Signal, llm: LLM,
        context: list[SpecialistResult]) -> SpecialistResult:
    base = dict(specialist=NAME, signal_type=signal.type, scope=signal.scope)
    if not is_merchant(signal.scope):
        return SpecialistResult(**base, status="not_applicable", note="needs a merchant scope")
    deals = tools.misconfigured_deals(con, signal.scope)
    if not deals:
        return SpecialistResult(**base, status="not_applicable",
                                note="merchant has no misconfigured deals")
    facts = {"merchant": tools.merchant_profile(con, signal.scope),
             "misconfigured_deals": len(deals), "deals": deals[:15],
             "orders_on_these_deals": sum(d["orders"] for d in deals),
             "refunds_usd_on_these_deals": round(sum(d["refunds_usd"] for d in deals), 2),
             "contacts_on_these_deals": sum(d["contacts"] for d in deals)}
    out = llm.structured(NAME, "specialist", SYSTEM, f"FACTS:\n{facts_json(facts)}",
                         DealAuditNarrative, signal=signal.scope)
    ev = Evidence(metric="misconfigured_deals", value=len(deals), merchant_ids=[signal.scope],
                  deal_ids=[d["deal_id"] for d in deals],
                  sql="SELECT deal_id FROM deals WHERE is_final_sale_misconfigured "
                      f"AND merchant_id = '{signal.scope}'")
    return SpecialistResult(**base, status="dry_run" if out is None else "ok",
                            model=llm_model("specialist"),
                            facts=facts, narrative=out.model_dump() if out else None, evidence=ev)
