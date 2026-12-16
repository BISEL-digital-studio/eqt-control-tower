"""Escalation root causes that keep coming back and were preventable.

One signal per root cause in the top `top_n` by volume. Exposure = refunds paid
on the escalated orders + the escalated contacts priced at the contact cost.
"""
from __future__ import annotations

import duckdb

from eqt.config import contact_cost_usd
from eqt.data.db import query
from eqt.sentinel.signal import Evidence, Signal, severity_for

SQL = """
SELECT e.root_cause, count(*) AS n,
       avg(e.is_repeat_root_cause::INT) AS repeat_share,
       avg(e.was_preventable::INT) AS preventable_share,
       avg(e.customer_retained::INT) AS retention,
       avg(e.resolution_days) AS resolution_days,
       sum(coalesce(o.refund_amount_usd, 0)) AS refunds,
       list(e.escalation_id ORDER BY e.escalation_id) AS escalation_ids,
       list(DISTINCT e.merchant_id) AS merchant_ids,
       list(DISTINCT o.deal_id) FILTER (WHERE o.deal_id IS NOT NULL) AS deal_ids,
       list(DISTINCT e.order_id) AS order_ids
FROM escalations e LEFT JOIN orders o USING (order_id)
GROUP BY 1 ORDER BY n DESC, root_cause
"""


def detect(con: duckdb.DuckDBPyConnection, top_n: int = 5) -> list[Signal]:
    rows = query(con, SQL)
    total = sum(r["n"] for r in rows)
    if not total:
        return []
    top = rows[:top_n]
    top_share = sum(r["n"] for r in top) / total
    cost = contact_cost_usd()
    out = []
    for rank, r in enumerate(top, 1):
        exp = r["refunds"] + r["n"] * cost
        out.append(Signal(
            type="repeat_root_cause", standard_id="STD-ESCALATION-01", scope=r["root_cause"],
            title=f"#{rank} root cause: {r['root_cause']} ({r['n']} escalations, "
                  f"{r['repeat_share']:.0%} repeat, {r['preventable_share']:.0%} preventable)",
            severity=severity_for(exp), exposure_usd=round(exp, 2),
            evidence=Evidence(
                metric="escalations", value=r["n"],
                merchant_ids=sorted(r["merchant_ids"])[:1000],
                deal_ids=sorted(r["deal_ids"] or [])[:1000],
                order_ids=sorted(r["order_ids"])[:1000],
                escalation_ids=r["escalation_ids"][:1000],
                truncated=r["n"] > 1000,
                row_counts={"escalations": r["n"], "merchants": len(r["merchant_ids"])},
                sql="SELECT escalation_id FROM escalations WHERE root_cause = "
                    f"'{r['root_cause']}'",
                details={"rank": rank, "share_of_escalations": r["n"] / total,
                         "top_n_share": top_share, "top_n_count": sum(x["n"] for x in top),
                         "repeat_share": r["repeat_share"],
                         "preventable_share": r["preventable_share"],
                         "retention": r["retention"], "resolution_days": r["resolution_days"],
                         "refunds_usd": r["refunds"]},
            ),
        ))
    return out
