"""Causal hypotheses for Final Sale misconfiguration, each a named query with a
rule fixed in advance, plus the impact analysis, which is kept separate.

Verdicts are computed here. No model produces or changes them.
"""
from __future__ import annotations

import duckdb

from eqt.data.db import query
from eqt.quality.case import Hypothesis, ImpactAnalysis
from eqt.sentinel.policy_misconfig import ORDER_STATS

CAUSE = "Final Sale misconfiguration"

MERCHANT_SQL = """
SELECT merchant_id, count(*) AS bad FROM deals WHERE is_final_sale_misconfigured
GROUP BY 1 ORDER BY bad DESC, 1
"""
CATEGORY_SQL = """
SELECT category, avg(is_final_sale_misconfigured::INT) AS rate
FROM deals GROUP BY 1 ORDER BY rate, 1
"""
MONTH_SQL = """
SELECT strftime(created_date, '%Y-%m') AS month, count(*) AS n,
       count(*) FILTER (WHERE is_final_sale_misconfigured) AS bad
FROM deals WHERE sale_policy = 'final_sale' OR is_final_sale_misconfigured
GROUP BY 1 ORDER BY 1
"""
COLUMNS_SQL = """
SELECT column_name FROM information_schema.columns WHERE table_name = 'deals' ORDER BY 1
"""
PROVENANCE_HINTS = ("set_by", "source", "created_by", "default", "changed", "audit", "history")
MIN_MONTH_DEALS = 100


def merchant_concentration(con) -> Hypothesis:
    rows = query(con, MERCHANT_SQL)
    merchants = query(con, "SELECT count(*) AS n FROM merchants")[0]["n"]
    top = max(1, merchants // 10)
    bad = sum(r["bad"] for r in rows)
    share = sum(r["bad"] for r in rows[:top]) / bad if bad else 0.0
    return Hypothesis(
        name="merchant_concentration", query_name="misconfigured_deals_by_merchant",
        statement="A small group of merchants produces the misconfigured deals.",
        sql=MERCHANT_SQL.strip(), rule="Supported if the top 10% of merchants hold 50% or more.",
        verdict="supported" if share >= 0.5 else "refuted",
        observed={"top_10pct_share": share, "merchants_affected": len(rows),
                  "merchants_total": merchants})


def category_concentration(con) -> Hypothesis:
    rows = query(con, CATEGORY_SQL)
    spread = rows[-1]["rate"] - rows[0]["rate"]
    return Hypothesis(
        name="category_concentration", query_name="misconfiguration_rate_by_category",
        statement="The problem is specific to certain deal categories.",
        sql=CATEGORY_SQL.strip(),
        rule="Supported if category rates differ by 15 points or more.",
        verdict="supported" if spread >= 0.15 else "refuted",
        observed={"lowest_rate": rows[0]["rate"], "highest_rate": rows[-1]["rate"],
                  "spread": spread, "categories": len(rows)})


def recent_regression(con) -> Hypothesis:
    months = [r for r in query(con, MONTH_SQL) if r["n"] >= MIN_MONTH_DEALS]
    base = dict(name="recent_regression", query_name="misconfiguration_rate_by_creation_month",
                statement="A recent change introduced it: newer deals are flagged wrongly more often.",
                sql=MONTH_SQL.strip(),
                rule="Supported if the latest 3 months (100+ Final Sale deals each) run 10 points "
                     "or more above the earlier ones.")
    if len(months) < 4:
        return Hypothesis(**base, verdict="inconclusive", observed={"usable_months": len(months)})
    rate = lambda ms: sum(m["bad"] for m in ms) / sum(m["n"] for m in ms)
    recent, earlier = rate(months[-3:]), rate(months[:-3])
    return Hypothesis(**base, verdict="supported" if recent - earlier >= 0.10 else "refuted",
                      observed={"recent_rate": recent, "earlier_rate": earlier,
                                "recent_months": [m["month"] for m in months[-3:]]})


def product_default(con) -> Hypothesis:
    """Always inconclusive on this data: nothing records how the flag was set.
    If a provenance column ever appears, it still needs a real test written."""
    cols = [r["column_name"] for r in query(con, COLUMNS_SQL)]
    found = [c for c in cols if any(h in c.lower() for h in PROVENANCE_HINTS)]
    return Hypothesis(
        name="product_default_at_creation", query_name="flag_provenance_fields",
        statement="A product default sets the Final Sale flag when a deal is created.",
        sql=COLUMNS_SQL.strip(), verdict="inconclusive",
        rule="Needs a record of how or by whom the flag was set.",
        observed={"provenance_columns": found, "deal_columns": len(cols),
                  "next_step": "Instrument deal creation: log the flag's source and default."})


def test_all(con: duckdb.DuckDBPyConnection) -> list[Hypothesis]:
    return [merchant_concentration(con), category_concentration(con),
            recent_regression(con), product_default(con)]


def impact(con: duckdb.DuckDBPyConnection) -> ImpactAnalysis:
    s = {r["bad"]: r for r in query(con, ORDER_STATS)}
    observed = {}
    if True in s and False in s:
        for k in ("orders", "refund_per_order", "contacts_per_order"):
            observed[k] = {"misconfigured": s[True][k], "clean": s[False][k]}
    return ImpactAnalysis(query_name="refunds_and_contacts_by_flag", sql=ORDER_STATS.strip(),
                          observed=observed)
