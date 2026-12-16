"""BlastRadius: finds the open orders still exposed and prices them in USD.

Pure computation, so no model call. An LLM adds nothing to a sum, and the
ledger shows this specialist at $0.
"""
from __future__ import annotations

import duckdb

from eqt.agents import tools
from eqt.agents.common import is_merchant
from eqt.agents.llm import LLM
from eqt.agents.schemas import SpecialistResult
from eqt.sentinel.signal import Evidence, Signal

NAME = "blast_radius"


def run(con: duckdb.DuckDBPyConnection, signal: Signal, llm: LLM,
        context: list[SpecialistResult]) -> SpecialistResult:
    base = dict(specialist=NAME, signal_type=signal.type, scope=signal.scope)
    if signal.type not in {"policy_misconfig", "merchant_drift"}:
        return SpecialistResult(**base, status="not_applicable",
                                note="exposure is only priced for misconfigured deals")
    merchant = signal.scope if is_merchant(signal.scope) else None
    unit = tools.misconfig_unit_cost(con)
    exp = tools.open_order_exposure(con, merchant, unit)
    ids = exp.pop("order_ids")
    llm.ledger.record(NAME, "local", "deterministic", signal.scope, source="deterministic")
    ev = Evidence(metric="open_misconfigured_orders", value=exp["open_orders"],
                  merchant_ids=[merchant] if merchant else [], order_ids=ids[:1000],
                  truncated=len(ids) > 1000,
                  sql="SELECT order_id FROM orders WHERE is_final_sale_misconfigured AND NOT "
                      "is_redeemed AND coalesce(refund_type,'') = ''"
                      + (f" AND merchant_id = '{merchant}'" if merchant else ""))
    return SpecialistResult(**base, status="ok", facts=exp, evidence=ev)
