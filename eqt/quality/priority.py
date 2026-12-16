"""Exposure and ordering. Deterministic.

Cases are ranked by the kind of money first, because the figures are not
comparable: a measured avoidable cost, then a cost observed but not shown to be
avoidable, then value the customer lost. Within a kind, open-order exposure
where it exists, else historical. Cases overlap, so nothing here sums them.
"""
from __future__ import annotations

import duckdb

from eqt.agents import tools
from eqt.agents.common import is_merchant
from eqt.quality.case import Exposure, QualityCase
from eqt.quality.standards import STANDARDS
from eqt.sentinel.signal import Signal

TIER = {"avoidable_cost": 0, "observed_cost": 1, "customer_value": 2}


def exposure(con: duckdb.DuckDBPyConnection, signal: Signal) -> Exposure:
    out = Exposure(basis=STANDARDS[signal.standard_id].basis,
                   historical_usd=signal.exposure_usd)
    if signal.type == "policy_misconfig":
        merchant = signal.scope if is_merchant(signal.scope) else None
        o = tools.open_order_exposure(con, merchant, tools.misconfig_unit_cost(con))
        out.open_orders, out.open_order_usd = o["open_orders"], o["priced_exposure_usd"]
    return out


def prioritise(cases: list[QualityCase]) -> list[QualityCase]:
    def key(c: QualityCase):
        e = c.exposure
        current = e.historical_usd if e.open_order_usd is None else e.open_order_usd
        return (TIER[e.basis], -current, -e.historical_usd, c.case_id)

    ranked = sorted(cases, key=key)
    for i, c in enumerate(ranked, 1):
        c.priority = i
    return ranked
