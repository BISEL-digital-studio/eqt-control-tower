"""Deterministic data tools the specialists call. Every number an agent shows
comes from one of these functions, with the row ids that justify it.
"""
from __future__ import annotations

import duckdb

from eqt.config import contact_cost_usd
from eqt.data.db import query

OPEN = "NOT o.is_redeemed AND (o.refund_type IS NULL OR o.refund_type = '')"


def merchant_profile(con: duckdb.DuckDBPyConnection, merchant_id: str) -> dict | None:
    rows = query(con, """
        SELECT merchant_id, merchant_name, country, category, status, quality_trajectory,
               active_deals, avg_rating, avg_response_days, months_on_platform
        FROM merchants WHERE merchant_id = ?""", [merchant_id])
    return rows[0] if rows else None


def misconfigured_deals(con: duckdb.DuckDBPyConnection, merchant_id: str, limit: int = 50) -> list[dict]:
    return query(con, f"""
        WITH oc AS (SELECT order_id, count(*) AS n FROM cs_contacts GROUP BY 1)
        SELECT d.deal_id, d.deal_title, d.category, d.price_usd, d.units_sold_30d,
               count(o.order_id) AS orders,
               coalesce(sum(o.refund_amount_usd), 0) AS refunds_usd,
               coalesce(sum(oc.n), 0) AS contacts
        FROM deals d LEFT JOIN orders o USING (deal_id) LEFT JOIN oc USING (order_id)
        WHERE d.merchant_id = ? AND d.is_final_sale_misconfigured
        GROUP BY ALL ORDER BY orders DESC, d.deal_id LIMIT {int(limit)}""", [merchant_id])


def misconfig_unit_cost(con: duckdb.DuckDBPyConnection) -> float:
    """Extra refund + extra contacts (priced) per misconfigured order versus a clean one."""
    from eqt.sentinel.policy_misconfig import ORDER_STATS

    s = {r["bad"]: r for r in query(con, ORDER_STATS)}
    if True not in s or False not in s:
        return 0.0
    return (s[True]["refund_per_order"] - s[False]["refund_per_order"]
            + (s[True]["contacts_per_order"] - s[False]["contacts_per_order"]) * contact_cost_usd())


def open_order_exposure(con: duckdb.DuckDBPyConnection, merchant_id: str | None,
                        unit_cost_usd: float) -> dict:
    """Orders on misconfigured deals that are still open (not redeemed, no refund asked).
    merchant_id None means the whole platform."""
    rows = query(con, f"""
        SELECT o.order_id, o.order_amount_usd FROM orders o
        WHERE (?::VARCHAR IS NULL OR o.merchant_id = ?) AND o.is_final_sale_misconfigured
          AND {OPEN} ORDER BY o.order_id""", [merchant_id, merchant_id])
    n = len(rows)
    return {"open_orders": n, "open_order_value_usd": round(sum(r["order_amount_usd"] for r in rows), 2),
            "unit_cost_usd": round(unit_cost_usd, 4),
            "priced_exposure_usd": round(n * unit_cost_usd, 2),
            "order_ids": [r["order_id"] for r in rows]}


def merchant_outcomes(con: duckdb.DuckDBPyConnection, merchant_id: str) -> dict:
    return query(con, """
        SELECT count(*) AS orders, avg(is_refunded::INT) AS refund_rate,
               avg(is_redeemed::INT) AS redemption_rate,
               (SELECT count(*) FROM cs_contacts WHERE merchant_id = ?) AS contacts,
               (SELECT count(*) FROM escalations WHERE merchant_id = ?) AS escalations
        FROM orders WHERE merchant_id = ?""", [merchant_id] * 3)[0]


def root_cause_case(con: duckdb.DuckDBPyConnection, root_cause: str) -> dict:
    head = query(con, """
        SELECT count(*) AS escalations, avg(customer_retained::INT) AS retention,
               avg(resolution_days) AS resolution_days,
               avg((escalation_type = 'executive')::INT) AS executive_share
        FROM escalations WHERE root_cause = ?""", [root_cause])[0]
    cats = query(con, """SELECT category, count(*) AS n FROM escalations WHERE root_cause = ?
                         GROUP BY 1 ORDER BY n DESC, 1 LIMIT 3""", [root_cause])
    actions = query(con, """SELECT resolution_action, count(*) AS n FROM escalations
                            WHERE root_cause = ? GROUP BY 1 ORDER BY n DESC, 1 LIMIT 3""", [root_cause])
    reasons = query(con, """
        SELECT c.contact_reason, count(*) AS n FROM escalations e JOIN cs_contacts c USING (contact_id)
        WHERE e.root_cause = ? GROUP BY 1 ORDER BY n DESC, 1 LIMIT 3""", [root_cause])
    return {**head, "top_categories": cats, "top_actions": actions, "top_contact_reasons": reasons,
            "contact_cost_usd": contact_cost_usd()}
