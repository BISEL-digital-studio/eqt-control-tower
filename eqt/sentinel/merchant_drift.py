"""Merchants whose quality trajectory is critical but who are still selling.

Exposure per merchant = refunds paid on its orders + its contacts priced at the
contact cost, over the sample window.
"""
from __future__ import annotations

import duckdb

from eqt.config import contact_cost_usd
from eqt.data.db import query
from eqt.data.metrics import platform_refund_rate
from eqt.sentinel.signal import Evidence, Signal, severity_for

SQL = """
WITH m AS (SELECT * FROM merchants WHERE quality_trajectory = 'critical' AND status = 'active'),
d AS (SELECT merchant_id, list(deal_id ORDER BY deal_id) AS deal_ids FROM deals
      WHERE merchant_id IN (SELECT merchant_id FROM m) GROUP BY 1),
o AS (SELECT merchant_id, count(*) AS orders, sum(order_amount_usd) AS gmv,
             sum(refund_amount_usd) AS refunds, sum(is_refunded::INT) AS refunded,
             list(order_id ORDER BY order_id) AS order_ids
      FROM orders WHERE merchant_id IN (SELECT merchant_id FROM m) GROUP BY 1),
c AS (SELECT merchant_id, count(*) AS contacts FROM cs_contacts
      WHERE merchant_id IN (SELECT merchant_id FROM m) GROUP BY 1)
SELECT m.merchant_id, m.merchant_name, m.active_deals, m.avg_response_days,
       coalesce(d.deal_ids, []) AS deal_ids, coalesce(o.order_ids, []) AS order_ids,
       coalesce(o.orders, 0) AS orders, coalesce(o.gmv, 0) AS gmv,
       coalesce(o.refunds, 0) AS refunds, coalesce(o.refunded, 0) AS refunded,
       coalesce(c.contacts, 0) AS contacts
FROM m LEFT JOIN d USING (merchant_id) LEFT JOIN o USING (merchant_id)
LEFT JOIN c USING (merchant_id) ORDER BY m.merchant_id
"""


def detect(con: duckdb.DuckDBPyConnection) -> list[Signal]:
    rows = query(con, SQL)
    if not rows:
        return []
    cost = contact_cost_usd()
    plat_rr = platform_refund_rate(con)
    plat_resp = query(con, "SELECT avg(avg_response_days) AS v FROM merchants")[0]["v"]
    orders = sum(r["orders"] for r in rows)
    refunded = sum(r["refunded"] for r in rows)
    exposure_all = sum(r["refunds"] + r["contacts"] * cost for r in rows)
    out = [Signal(
        type="merchant_drift", standard_id="STD-MERCHANT-01", scope="platform",
        title=f"{len(rows)} critical-trajectory merchants are still active",
        severity=severity_for(exposure_all), exposure_usd=round(exposure_all, 2),
        evidence=Evidence(
            metric="critical_active_merchants", value=len(rows),
            merchant_ids=[r["merchant_id"] for r in rows],
            deal_ids=[d for r in rows for d in r["deal_ids"]][:1000],
            row_counts={"merchants": len(rows), "orders": orders,
                        "deals_in_catalog": sum(len(r["deal_ids"]) for r in rows),
                        "active_deals_reported": sum(r["active_deals"] for r in rows)},
            sql="SELECT merchant_id FROM merchants WHERE quality_trajectory='critical' "
                "AND status='active'",
            details={"refund_rate": refunded / orders if orders else 0.0,
                     "platform_refund_rate": plat_rr,
                     "avg_response_days": sum(r["avg_response_days"] for r in rows) / len(rows),
                     "platform_avg_response_days": plat_resp,
                     "gmv_usd": sum(r["gmv"] for r in rows)},
        ),
    )]
    for r in rows:
        exp = r["refunds"] + r["contacts"] * cost
        out.append(Signal(
            type="merchant_drift", standard_id="STD-MERCHANT-01", scope=r["merchant_id"],
            title=f"{r['merchant_name']} is critical and still active "
                  f"with {len(r['deal_ids'])} live deals",
            severity=severity_for(exp), exposure_usd=round(exp, 2),
            evidence=Evidence(
                metric="refund_rate", value=r["refunded"] / r["orders"] if r["orders"] else 0.0,
                merchant_ids=[r["merchant_id"]], deal_ids=r["deal_ids"],
                order_ids=r["order_ids"][:1000], truncated=len(r["order_ids"]) > 1000,
                row_counts={"orders": r["orders"], "contacts": r["contacts"]},
                sql=f"SELECT * FROM merchants WHERE merchant_id = '{r['merchant_id']}'",
                details={"gmv_usd": r["gmv"], "refunds_usd": r["refunds"],
                         "avg_response_days": r["avg_response_days"],
                         "platform_refund_rate": plat_rr},
            ),
        ))
    return out
