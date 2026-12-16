"""MerchantComms: reads the merchant's memory and drafts the outreach email."""
from __future__ import annotations

import duckdb

from eqt.agents import tools
from eqt.agents.common import facts_json, is_merchant, unverified_numbers, llm_model
from eqt.agents.llm import LLM
from eqt.agents.schemas import MerchantEmailDraft, SpecialistResult
from eqt.memory import store as memory_store
from eqt.sentinel.signal import Evidence, Signal

NAME = "merchant_comms"
SYSTEM = (
    "You write to a merchant on behalf of the marketplace's merchant operations team. "
    "Be specific and short, ask for concrete changes, and keep the relationship intact. "
    "If a memory file is given, follow its 'Tone that works' and avoid what it lists under "
    "'What failed'. If the memory file shows an earlier email, this is a follow-up: "
    "acknowledge what the merchant already did, answer their stated reason and ask only "
    "about what remains. Every number you write must appear in the facts. Plain text, no markdown."
)


FOLLOW_UP_SYSTEM = (
    "You write a follow-up email to a merchant on behalf of the marketplace's merchant "
    "operations team, after they changed some deals and held others back. Thank them for "
    "what they changed. Acknowledge the financial concern they stated and answer it "
    "directly: it is reasonable to want to know the cost before agreeing; we do not have an "
    "estimate of what a refundable policy would cost them; the figures under your message "
    "show what the open deals have recorded so far, for their finance lead to review. Ask "
    "only about the open deals, for the outcome of that review. Do not forecast costs or "
    "savings, do not claim a policy change will reduce refunds or contacts, do not say Final "
    "Sale caused them, and offer no compensation or new terms. The only figures you may write "
    "are the number of deals changed and the number still open. No amounts, rates, order "
    "counts or contact counts. Professional and constructive. Plain text, no markdown."
)


def figures_block(audit: dict) -> str:
    """Written by code, from the audit of the still-open deals only."""
    rows = "\n".join(f"- {d['deal_id']}: {d['orders']} orders, ${d['refunds_usd']:,.2f} refunded, "
                     f"{int(d['contacts'])} contacts" for d in audit["deals"])
    return (f"Recorded to date on the deals still open:\n{rows}\n"
            f"Total: {int(audit['orders_on_these_deals'])} orders, "
            f"${audit['refunds_usd_on_these_deals']:,.2f} refunded, "
            f"{int(audit['contacts_on_these_deals'])} contacts.\n"
            "These are past figures, not an estimate of what a refundable policy would cost.")


def follow_up(con: duckdb.DuckDBPyConnection, signal: Signal, llm: LLM, heard: SpecialistResult,
              audit: SpecialistResult) -> SpecialistResult:
    """Second email. Merchant-wide totals are deliberately not in its facts."""
    facts = {"merchant_name": tools.merchant_profile(con, signal.scope)["merchant_name"],
             "deals_changed": int(heard.facts["deals_confirmed"]),
             "deals_still_open": int(heard.facts["deals_still_open"]),
             "open_deal_ids": audit.evidence.deal_ids,
             "merchant_financial_concern": heard.narrative["declined_reason"],
             "how_to_write_to_them": heard.narrative["tone_note"]}
    prompt = (f"FACTS:\n{facts_json(facts)}\n\n"
              f"MEMORY FILE:\n{memory_store.read(signal.scope)}")
    out = llm.structured(NAME, "specialist", FOLLOW_UP_SYSTEM, prompt, MerchantEmailDraft,
                         signal=signal.scope)
    narrative, note = None, ""
    if out is not None:
        bad = unverified_numbers(out.body, facts)
        note = f"unverified numbers in body: {bad}" if bad else "all numbers traced to facts"
        narrative = out.model_dump()
        narrative["body"] = f"{out.body.strip()}\n\n{figures_block(audit.facts)}"
    return SpecialistResult(specialist=NAME, signal_type=signal.type, scope=signal.scope,
                            status="dry_run" if out is None else "ok",
                            model=llm_model("specialist"), facts=facts, narrative=narrative,
                            evidence=audit.evidence, note=note)


def run(con: duckdb.DuckDBPyConnection, signal: Signal, llm: LLM,
        context: list[SpecialistResult]) -> SpecialistResult:
    base = dict(specialist=NAME, signal_type=signal.type, scope=signal.scope)
    if not is_merchant(signal.scope):
        return SpecialistResult(**base, status="not_applicable", note="needs a merchant scope")
    profile = tools.merchant_profile(con, signal.scope)
    facts = {"merchant": profile, "outcomes": tools.merchant_outcomes(con, signal.scope),
             "issue": signal.title,
             "earlier_findings": {r.specialist: {"facts": {k: v for k, v in r.facts.items()
                                                           if k not in ("deals", "merchant")},
                                                 "narrative": r.narrative}
                                  for r in context if r.status == "ok"}}
    memory = memory_store.read(signal.scope)
    prompt = f"FACTS:\n{facts_json(facts)}\n\nMEMORY FILE:\n{memory or '(none yet, first contact)'}"
    out = llm.structured(NAME, "specialist", SYSTEM, prompt, MerchantEmailDraft,
                         signal=signal.scope)
    note = ""
    if out is not None:
        bad = unverified_numbers(out.body, facts)
        note = f"unverified numbers in body: {bad}" if bad else "all numbers traced to facts"
    ev = Evidence(metric="merchant_outreach", value=1, merchant_ids=[signal.scope],
                  sql=f"SELECT * FROM merchants WHERE merchant_id = '{signal.scope}'")
    return SpecialistResult(**base, status="dry_run" if out is None else "ok",
                            model=llm_model("specialist"),
                            facts=facts, narrative=out.model_dump() if out else None,
                            evidence=ev, note=note)


REQUESTS = {
    "initial": "Please review the finding and describe any corrective steps and timing.",
    "clarification": "Could you clarify the scope of your response and any intended dates?",
    "follow-up": "Please share your latest update and any blockers.",
    "reminder": "Please confirm whether the recorded timeline is still feasible.",
    "missed": "The recorded date has passed. Please clarify the status and any revised timing.",
    "evidence": "Please provide supporting records so we can independently check the outcome.",
}


def operations_draft(case, band, plan, messages, promises, kind):
    """Use pinned facts and local history only. No provider or external transport."""
    lines = [f"Hello {case.scope},", "",
             f"Our review of {case.standard_id} recorded {case.evidence.metric} = {case.evidence.value}.",
             f"Snapshot classification · {band or 'unclassified'}. These observations do not establish cause."]
    if plan:
        lines.append("Review objective · " + plan.objective)
        lines.extend("Open review item · " + t.title for t in plan.tasks
                     if t.status not in {"verified", "cancelled"})
    if messages:
        lines.append("Regarding our previous message · " + messages[-1]["subject"])
    for p in promises:
        lines.append("Recorded statement · " + p["quote"])
    lines.extend(["", REQUESTS[kind], "Thank you,", "Merchant Operations"])
    return MerchantEmailDraft(subject=f"{case.standard_id} · {kind.capitalize()} request",
                              body="\n".join(lines), tone="collaborative", asks=[REQUESTS[kind]])
