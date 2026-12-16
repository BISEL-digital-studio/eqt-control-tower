"""Final Sale flag set on deals that should be refundable.

Emits one platform signal (the catalog default problem) and one signal per
merchant for the `top_n` merchants with the largest priced exposure.
"""
from __future__ import annotations

import duckdb

from eqt.config import contact_cost_usd
from eqt.data.db import query
from eqt.sentinel.signal import Evidence, Signal, capped, severity_for

ORDER_STATS = """
WITH oc AS (SELECT order_id, count(*) AS n FROM cs_contacts GROUP BY 1)
SELECT o.is_final_sale_misconfigured AS bad, count(*) AS orders,
       avg(o.refund_amount_usd) AS refund_per_order,
       avg(coalesce(oc.n, 0)) AS contacts_per_order
FROM orders o LEFT JOIN oc USING (order_id) GROUP BY 1
"""

PER_MERCHANT = """
SELECT merchant_id, count(*) AS bad_orders,
       list(DISTINCT deal_id) AS deal_ids, list(order_id) AS order_ids
FROM orders WHERE is_final_sale_misconfigured GROUP BY 1
"""


def detect(con: duckdb.DuckDBPyConnection, top_n: int = 20) -> list[Signal]:
    stats = {r["bad"]: r for r in query(con, ORDER_STATS)}
    if True not in stats or False not in stats:
        return []
    bad, clean = stats[True], stats[False]
    d_refund = bad["refund_per_order"] - clean["refund_per_order"]
    d_contacts = bad["contacts_per_order"] - clean["contacts_per_order"]
    unit_cost = d_refund + d_contacts * contact_cost_usd()

    deals = query(con, """
        SELECT deal_id, merchant_id FROM deals WHERE is_final_sale_misconfigured ORDER BY deal_id
    """)
    fs_total = query(con, "SELECT count(*) AS n FROM deals WHERE sale_policy = 'final_sale'")[0]["n"]
    cat_total = query(con, "SELECT count(*) AS n FROM deals")[0]["n"]
    deal_ids = [r["deal_id"] for r in deals]
    merchants = sorted({r["merchant_id"] for r in deals})
    ids, trunc = capped(deal_ids)
    exposure = bad["orders"] * unit_cost
    platform = Signal(
        type="policy_misconfig", standard_id="STD-CATALOG-01", scope="platform",
        title=f"{len(deal_ids)} of {fs_total} Final Sale deals are misconfigured",
        severity=severity_for(exposure), exposure_usd=round(exposure, 2),
        evidence=Evidence(
            metric="misconfigured_final_sale_deals", value=len(deal_ids),
            merchant_ids=capped(merchants)[0], deal_ids=ids, truncated=trunc,
            row_counts={"deals": len(deal_ids), "merchants": len(merchants),
                        "affected_orders": bad["orders"]},
            sql="SELECT deal_id FROM deals WHERE is_final_sale_misconfigured",
            details={"share_of_final_sale": len(deal_ids) / fs_total,
                     "share_of_catalog": len(deal_ids) / cat_total,
                     "extra_refund_per_order": d_refund,
                     "extra_contacts_per_order": d_contacts,
                     "extra_refunds_usd": bad["orders"] * d_refund,
                     "extra_contacts": bad["orders"] * d_contacts,
                     "unit_cost_usd": unit_cost},
        ),
    )
    out = [platform]
    rows = sorted(query(con, PER_MERCHANT), key=lambda r: -r["bad_orders"])[:top_n]
    for r in rows:
        exp = r["bad_orders"] * unit_cost
        out.append(Signal(
            type="policy_misconfig", standard_id="STD-CATALOG-01", scope=r["merchant_id"],
            title=f"{len(r['deal_ids'])} misconfigured Final Sale deals, {r['bad_orders']} orders",
            severity=severity_for(exp), exposure_usd=round(exp, 2),
            evidence=Evidence(
                metric="misconfigured_orders", value=r["bad_orders"],
                merchant_ids=[r["merchant_id"]], deal_ids=sorted(r["deal_ids"]),
                order_ids=capped(sorted(r["order_ids"]))[0],
                truncated=len(r["order_ids"]) > 1000,
                row_counts={"deals": len(r["deal_ids"]), "orders": r["bad_orders"]},
                sql=f"SELECT order_id FROM orders WHERE is_final_sale_misconfigured "
                    f"AND merchant_id = '{r['merchant_id']}'",
                details={"unit_cost_usd": unit_cost},
            ),
        ))
    return out
