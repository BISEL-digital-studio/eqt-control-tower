"""Deterministic headline metrics. Every number the product shows comes from here."""
from __future__ import annotations

import duckdb

from eqt.data.db import query, scalar


def baseline(con: duckdb.DuckDBPyConnection) -> dict:
    return query(con, """
        SELECT (SELECT count(*) FROM cs_contacts) AS contacts,
               (SELECT count(*) FROM orders) AS orders,
               (SELECT count(*) FROM cs_contacts) / (SELECT count(*) FROM orders) AS contacts_per_order,
               (SELECT avg(is_refunded::INT) FROM orders) AS refund_rate,
               (SELECT avg(is_redeemed::INT) FROM orders) AS redemption_rate,
               (SELECT avg(is_repeat_root_cause::INT) FROM escalations) AS escalation_repeat_share,
               (SELECT avg(was_preventable::INT) FROM escalations) AS escalation_preventable_share
    """)[0]


def fcr(con: duckdb.DuckDBPyConnection) -> dict:
    """Reported FCR versus true FCR (first-contact resolutions that were not reopened)."""
    return query(con, """
        SELECT count(*) AS contacts,
               count(*) FILTER (WHERE resolution_outcome = 'resolved_first_contact') AS reported_fcr_n,
               count(*) FILTER (WHERE resolution_outcome = 'resolved_first_contact'
                                AND NOT was_reopened) AS true_fcr_n,
               reported_fcr_n / contacts AS reported_fcr,
               true_fcr_n / contacts AS true_fcr,
               1 - true_fcr_n / nullif(reported_fcr_n, 0) AS fcr_reopen_rate
        FROM cs_contacts
    """)[0]


def retention_by_action(con: duckdb.DuckDBPyConnection) -> list[dict]:
    return query(con, """
        SELECT resolution_action, count(*) AS n, avg(customer_retained::INT) AS retention
        FROM escalations GROUP BY 1 ORDER BY retention DESC
    """)


def csat_by_outcome(con: duckdb.DuckDBPyConnection) -> list[dict]:
    return query(con, """
        SELECT resolution_outcome, count(*) AS n, avg(csat_score) AS csat
        FROM cs_contacts GROUP BY 1 ORDER BY csat DESC
    """)


def platform_refund_rate(con: duckdb.DuckDBPyConnection) -> float:
    return scalar(con, "SELECT avg(is_refunded::INT) FROM orders")
