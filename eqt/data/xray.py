"""Read-only Final Sale snapshot at deal grain."""
import json

from eqt.agents.tools import OPEN, misconfig_unit_cost
from eqt.config import ROOT, contact_cost_usd
from eqt.data.db import query
from eqt.quality.standards import STANDARDS

RUN = "20261214T010210Z-live"
STANDARD = STANDARDS["STD-CATALOG-01"]
DEALS = f"""
WITH breaches AS ({STANDARD.measure}),
activity AS (
    SELECT o.deal_id, count(*) AS orders,
           count(*) FILTER (WHERE {OPEN}) AS pending,
           round(sum(o.refund_amount_usd), 2) AS refunds
    FROM orders o GROUP BY o.deal_id
)
SELECT d.deal_id, d.deal_title, d.category, d.merchant_id, m.merchant_name,
       d.country, d.sale_policy, b.id IS NOT NULL AS flagged,
       coalesce(a.orders, 0) AS orders, coalesce(a.pending, 0) AS pending,
       coalesce(a.refunds, 0) AS refunds
FROM deals d
LEFT JOIN merchants m USING (merchant_id)
LEFT JOIN activity a USING (deal_id)
LEFT JOIN breaches b ON b.id = d.deal_id
WHERE d.sale_policy = 'final_sale'
ORDER BY d.deal_id
"""


def snapshot(con):
    rows = query(con, DEALS)
    cases = json.loads((ROOT / "runs" / RUN / "cases.json").read_text())
    case = next(c for c in cases if c["standard_id"] == STANDARD.id and c["scope"] == "platform")
    unit = misconfig_unit_cost(con)
    bad = [r for r in rows if r["flagged"]]
    exposure = case["exposure"]
    matches = (
        len(bad) == case["breach"]["value"]
        and set(case["breach"]["breaching_ids"]).issubset(r["deal_id"] for r in bad)
        and round(sum(r["orders"] for r in bad) * unit, 2) == exposure["historical_usd"]
        and sum(r["pending"] for r in bad) == exposure["open_orders"]
        and round(exposure["open_orders"] * unit, 2) == exposure["open_order_usd"]
    )
    return dict(deals=rows, unit=unit, contact_cost=contact_cost_usd(), run=RUN,
                matches=matches, standard=vars(STANDARD))
