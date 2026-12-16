"""Orchestrator: the model reads a signal and chooses which specialists to run.

The choice is the model's, constrained to a closed set by the output schema.
The default plans below are used only on a dry run or when the model call
fails, and the finding records which of the three decided. A failed call is
never retried on another provider: it is logged in llm.errors and the ledger.
"""
from __future__ import annotations

import json

import duckdb

from eqt.agents import blast_radius, deal_auditor, merchant_comms, root_cause
from eqt.agents.common import facts_json, signal_brief
from eqt.agents.llm import LLM, ProviderError
from eqt.agents.schemas import Finding, OrchestratorDecision, SpecialistCall, SpecialistResult
from eqt.sentinel.signal import Signal

SPECIALISTS = {m.NAME: m for m in (deal_auditor, blast_radius, root_cause, merchant_comms)}

CATALOG = {
    "deal_auditor": "Audits one merchant's catalog for deals wrongly flagged Final Sale and "
                    "proposes the corrected policy. Needs a merchant scope (M-...).",
    "blast_radius": "Counts the still-open orders on misconfigured deals and prices the "
                    "exposure in USD. Merchant or platform scope. Deterministic, costs nothing.",
    "root_cause": "Builds an escalation case file for a recurring root cause and proposes the "
                  "owning team and the upstream fix. Fits repeat_root_cause signals and "
                  "Final Sale misconfiguration.",
    "merchant_comms": "Drafts an email to the merchant using its memory file and the findings "
                      "of specialists run before it. Needs a merchant scope. Run it last.",
}

SYSTEM = (
    "You are the orchestrator of an operations intelligence system for a deals marketplace. "
    "A deterministic detector has raised a signal. Decide which specialists to run and in "
    "what order, so the signal becomes an action someone can approve. Call only specialists "
    "that can act on this signal's scope. Prefer fewer calls when one is enough. Prevention "
    "upstream beats compensation: in this business no refund type moves retention."
)

DEFAULT_PLANS = {
    "policy_misconfig": ["deal_auditor", "blast_radius", "root_cause", "merchant_comms"],
    "merchant_drift": ["deal_auditor", "merchant_comms"],
    "repeat_root_cause": ["root_cause"],
    "silent_value_loss": [],
}


def default_decision(signal: Signal) -> OrchestratorDecision:
    names = DEFAULT_PLANS.get(signal.type, [])
    if signal.scope == "platform":
        names = [n for n in names if n not in ("deal_auditor", "merchant_comms")]
    else:
        names = [n for n in names if n != "root_cause" or signal.type == "repeat_root_cause"]
    return OrchestratorDecision(calls=[SpecialistCall(specialist=n, reason="default plan")
                                       for n in names],
                                rationale="Default plan for this signal type.")


def decide(signal: Signal, llm: LLM) -> tuple[OrchestratorDecision, str]:
    prompt = (f"SIGNAL:\n{facts_json(signal_brief(signal))}\n\n"
              f"SPECIALISTS:\n{json.dumps(CATALOG, indent=1)}")
    try:
        out = llm.structured("orchestrator", "orchestrator", SYSTEM, prompt,
                             OrchestratorDecision, signal=signal.scope)
    except ProviderError as e:
        d = default_decision(signal)
        d.rationale = f"Model call failed ({e}); default plan used."
        return d, "fallback_default"
    if out is None:
        return default_decision(signal), "dry_run_default"
    return out, "orchestrator"


def handle(con: duckdb.DuckDBPyConnection, signal: Signal, llm: LLM) -> Finding:
    decision, decided_by = decide(signal, llm)
    results: list[SpecialistResult] = []
    seen: set[str] = set()
    for call in decision.calls:
        if call.specialist in seen:
            continue
        seen.add(call.specialist)
        try:
            results.append(SPECIALISTS[call.specialist].run(con, signal, llm, results))
        except ProviderError as e:
            results.append(SpecialistResult(specialist=call.specialist, signal_type=signal.type,
                                            scope=signal.scope, status="error", note=str(e)))
    return Finding(signal_type=signal.type, scope=signal.scope, title=signal.title,
                   exposure_usd=signal.exposure_usd, decided_by=decided_by,
                   decision=decision, results=results)
