"""Voucher value customers paid for and never redeemed, which almost never
reaches CS. Exposure = unredeemed order value in the sample.
"""
from __future__ import annotations

import duckdb

from eqt.data.db import query
from eqt.sentinel.signal import Evidence, Signal, severity_for

TOTALS = """
SELECT count(*) AS orders, count(*) FILTER (WHERE NOT is_redeemed) AS unredeemed,
       sum(order_amount_usd) FILTER (WHERE NOT is_redeemed) AS unredeemed_usd
FROM orders
"""
BY_POLICY = """
SELECT sale_policy, count(*) AS orders, avg(is_redeemed::INT) AS redemption_rate
FROM orders GROUP BY 1 ORDER BY redemption_rate
"""
EXPIRY = "SELECT count(*) AS n FROM cs_contacts WHERE contact_reason ILIKE '%expir%'"
WORST = """
SELECT merchant_id, list(order_id ORDER BY order_id) AS order_ids,
       list(DISTINCT deal_id) AS deal_ids, sum(order_amount_usd) AS usd
FROM orders WHERE NOT is_redeemed GROUP BY 1 ORDER BY usd DESC LIMIT 50
"""


def detect(con: duckdb.DuckDBPyConnection) -> list[Signal]:
    t = query(con, TOTALS)[0]
    if not t["unredeemed"]:
        return []
    by_policy = query(con, BY_POLICY)
    expiry = query(con, EXPIRY)[0]["n"]
    worst = query(con, WORST)
    exposure = float(t["unredeemed_usd"])
    return [Signal(
        type="silent_value_loss", standard_id="STD-VALUE-01", scope="platform",
        title=f"${exposure:,.0f} of voucher value never redeemed, "
              f"only {expiry} contacts mention expiry",
        severity=severity_for(exposure), exposure_usd=round(exposure, 2),
        evidence=Evidence(
            metric="unredeemed_value_usd", value=exposure,
            merchant_ids=[w["merchant_id"] for w in worst],
            deal_ids=sorted({d for w in worst for d in w["deal_ids"]})[:1000],
            order_ids=[o for w in worst for o in w["order_ids"]][:1000],
            truncated=True,
            row_counts={"orders": t["orders"], "unredeemed_orders": t["unredeemed"],
                        "expiry_contacts": expiry},
            sql="SELECT order_id FROM orders WHERE NOT is_redeemed",
            details={"unredeemed_share": t["unredeemed"] / t["orders"],
                     "redemption_by_policy": {r["sale_policy"]: r["redemption_rate"]
                                              for r in by_policy},
                     "evidence_scope": "ids are the top 50 merchants by unredeemed value"},
        ),
    )]
