"""Standards registry: what "good" means, who owns it and how it is checked.

Each detector breaches exactly one standard. `check` re-runs the standard's own
deterministic query, so a case is verified against the standard and not against
the exposure number that raised it.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import duckdb
from pydantic import BaseModel

from eqt.data.db import query

ExposureBasis = Literal["avoidable_cost", "observed_cost", "customer_value"]


@dataclass(frozen=True)
class Standard:
    id: str
    signal_type: str
    name: str
    owner: str
    limit: float  # breached when the measured value is above this
    basis: ExposureBasis  # what kind of money its exposure figure is
    measure: str  # SQL returning one row per breaching id, or one `value`
    scope_column: str = ""  # column that narrows the check to one scope


class BreachCheck(BaseModel):
    standard_id: str
    scope: str
    value: float
    limit: float
    passed: bool
    breaching_ids: list[str]
    sql: str


STANDARDS = {s.id: s for s in (
    Standard("STD-CATALOG-01", "policy_misconfig",
             "No deal is flagged Final Sale by mistake", "Content", 0, "avoidable_cost",
             "SELECT deal_id AS id FROM deals WHERE is_final_sale_misconfigured", "merchant_id"),
    Standard("STD-MERCHANT-01", "merchant_drift",
             "No merchant on a critical trajectory stays active", "Merchant Ops", 0,
             "observed_cost",
             "SELECT merchant_id AS id FROM merchants WHERE quality_trajectory = 'critical' "
             "AND status = 'active'", "merchant_id"),
    Standard("STD-ESCALATION-01", "repeat_root_cause",
             "A preventable root cause does not recur", "CS Ops", 0, "observed_cost",
             "SELECT escalation_id AS id FROM escalations WHERE was_preventable "
             "AND is_repeat_root_cause", "root_cause"),
    Standard("STD-VALUE-01", "silent_value_loss",
             "Unredeemed vouchers stay at or below 30% of orders", "Product", 0.30,
             "customer_value",
             "SELECT avg((NOT is_redeemed)::INT) AS value FROM orders"),
)}
BY_SIGNAL_TYPE = {s.signal_type: s for s in STANDARDS.values()}


def check(con: duckdb.DuckDBPyConnection, standard_id: str, scope: str = "platform") -> BreachCheck:
    std = STANDARDS[standard_id]
    sql, params = std.measure, []
    if scope != "platform" and std.scope_column:
        sql += f" AND {std.scope_column} = ?"
        params.append(scope)
    rows = query(con, sql + (" ORDER BY id" if " AS id " in sql else ""), params)
    ids = [r["id"] for r in rows if "id" in r]
    value = float(len(ids)) if " AS id " in std.measure else float(rows[0]["value"] or 0)
    shown = sql.replace("?", f"'{scope}'")
    return BreachCheck(standard_id=standard_id, scope=scope, value=value, limit=std.limit,
                       passed=value <= std.limit, breaching_ids=ids[:1000], sql=shown)
