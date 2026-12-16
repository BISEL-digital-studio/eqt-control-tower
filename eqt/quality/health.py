"""Merchant review policy v1. All outcomes belong to the order's purchase cohort."""
from datetime import date

from eqt.data import query
from eqt.quality.case import Exposure, QualityCase, Verification
from eqt.quality.standards import BreachCheck, STANDARDS
from eqt.sentinel.signal import Evidence

MIN_ORDERS = 10
# Maximum points deducted and incidence at which the deduction saturates.
WEIGHTS = {"refunds": (40, .50), "contacts": (35, 1.), "escalations": (25, .25)}
REVIEW = 55
BANDS = [(70, "Healthy"), (REVIEW, "Watchlist"), (40, "At Risk"), (0, "Critical")]
CHANGE = 15
RATE_CHANGE = 10
POLICY = "health-v1"

# Aggregate to order grain before joining. Count each affected order once per metric.
SQL = f"""
WITH breaches AS ({STANDARDS['STD-CATALOG-01'].measure}),
catalog AS (
    SELECT merchant_id, count(*) deals, count(b.id) flagged
    FROM deals d LEFT JOIN breaches b ON b.id=d.deal_id GROUP BY 1
), cohorts AS (
    SELECT o.merchant_id, o.order_date >= $split AS recent,
           count(*) orders, countif(o.is_refunded) refunds,
           count(c.order_id) contacts, count(e.order_id) escalations,
           list(o.order_id ORDER BY o.order_id) FILTER (
               WHERE o.is_refunded OR c.order_id IS NOT NULL OR e.order_id IS NOT NULL
           ) affected_ids,
           round(sum(o.refund_amount_usd),2) refunded_usd
    FROM orders o
    LEFT JOIN (SELECT DISTINCT order_id FROM cs_contacts) c USING(order_id)
    LEFT JOIN (SELECT DISTINCT order_id FROM escalations) e USING(order_id)
    WHERE o.order_date >= $start
    GROUP BY 1,2
)
SELECT m.merchant_id, m.merchant_name, m.status, m.avg_response_days,
       coalesce(d.deals,0) deals, coalesce(d.flagged,0) flagged,
       a.recent, a.orders, a.refunds, a.contacts, a.escalations, a.refunded_usd, a.affected_ids
FROM merchants m LEFT JOIN catalog d USING(merchant_id)
LEFT JOIN cohorts a USING(merchant_id) ORDER BY m.merchant_id
"""


def score(row):
    n = row.get("orders") or 0
    metrics = {}
    total = 0
    for name, (weight, cap) in WEIGHTS.items():
        count = row.get(name) or 0
        rate = count / n if n else None
        loss = weight * min(1, rate / cap) if n >= MIN_ORDERS else None
        total += loss or 0
        metrics[name] = dict(count=count, rate=rate, points=round(loss, 2) if loss is not None else None)
    value = round(100 - total, 1) if n >= MIN_ORDERS else None
    band = ("Insufficient data" if value is None else
            next(label for floor, label in BANDS if value >= floor))
    return dict(orders=n, metrics=metrics, score=value, band=band,
                refunded_usd=row.get("refunded_usd") or 0, affected_ids=row.get("affected_ids") or [])


def compare(current, previous):
    if current["score"] is None or previous["score"] is None:
        return dict(change="Insufficient data", delta=None, rates={}, change_drivers=[])
    delta = round(current["score"] - previous["score"], 1)
    rates = {k: round(100 * (m["rate"] - previous["metrics"][k]["rate"]), 2)
             for k, m in current["metrics"].items()}
    direction = -1 if delta > 0 else 1
    drivers = [k for k, v in rates.items() if direction * v >= RATE_CHANGE
               and direction * (current["metrics"][k]["points"] -
                                previous["metrics"][k]["points"]) > 0]
    change = "Below threshold"
    if abs(delta) >= CHANGE and drivers:
        change = "Deterioration" if delta < 0 else "Improvement"
    return dict(change=change, delta=delta, rates=rates,
                change_drivers=drivers if abs(delta) >= CHANGE else [])


def snapshot(con):
    end = con.execute("SELECT max(order_date) FROM orders").fetchone()[0]
    if end is None:
        raise ValueError("No order dates available")

    # Include the latest observed calendar month, even when it is partial.
    def month_back(offset):
        year, month = divmod(end.year * 12 + end.month - 1 - offset, 12)
        return date(year, month + 1, 1)

    start, split = month_back(5), month_back(2)
    periods = dict(start=start.isoformat(), split=split.isoformat(), end=end.isoformat())
    merchants = {}
    for row in query(con, SQL, {"start": start, "split": split}):
        mid = row["merchant_id"]
        if mid not in merchants:
            merchants[mid] = {k: row[k] for k in ("merchant_id", "merchant_name", "status",
                                                   "avg_response_days", "deals", "flagged")}
            merchants[mid].update(previous=score({}), current=score({}))
        if row["recent"] is not None:
            merchants[mid]["current" if row["recent"] else "previous"] = score(row)
    for m in merchants.values():
        now = m["current"]
        m.update(compare(now, m["previous"]))
        m["eligible"] = (m["status"] == "active" and now["score"] is not None
                         and now["score"] < REVIEW)
        m["drivers"] = sorted((k for k, v in now["metrics"].items() if v["points"]),
                              key=lambda k: -now["metrics"][k]["points"])
    return dict(periods=periods, policy=POLICY, merchants=merchants, weights=WEIGHTS,
                bands=BANDS, minimum=MIN_ORDERS, review=REVIEW, change=CHANGE, rate_change=RATE_CHANGE)


def review_case(data, mid):
    m = data["merchants"][mid]
    if not m["eligible"]:
        raise ValueError("No review trigger")
    current = m["current"]
    # Express the review rule as a risk exceeding a limit, like other BreachChecks.
    standard = "STD-HEALTH-01"
    breach = BreachCheck(standard_id=standard, scope=mid, value=round(100 - current["score"], 1),
                         limit=100 - REVIEW, passed=False, breaching_ids=[mid], sql=SQL)
    evidence = Evidence(metric="merchant_health_score", value=current["score"], merchant_ids=[mid],
                        order_ids=current["affected_ids"],
                        row_counts={"orders": current["orders"], "affected_orders": len(current["affected_ids"])},
                        sql=SQL,
                        details=dict(policy=POLICY, periods=data["periods"], merchant=m,
                                     weights=WEIGHTS, minimum=MIN_ORDERS, bands=BANDS,
                                     change=CHANGE, rate_change=RATE_CHANGE))
    title = f"{m['merchant_name']} · {current['band']} · review {', '.join(m['drivers'])}"
    return QualityCase(
        case_id=f"QC-HEALTH-01-{mid}", scope=mid, standard_id=standard,
        signal_type="merchant_health", title=title,
        severity="critical" if current["band"] == "Critical" else "high",
        breach=breach, evidence=evidence,
        exposure=Exposure(basis="observed_cost", historical_usd=current["refunded_usd"],
                          note="Recent cohort refunds only. No incremental exposure or savings inferred."),
        verification=Verification(customer_outcome_note="Review only. No intervention measured."),
        history=[f"{data['periods']['end']} cohort end · {title} · score {current['score']}"])
