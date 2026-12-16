"""Deterministic before and after measurement of a Final Sale correction.

Rates are shares of orders. The verdict rests on how the target deals changed
relative to untouched misconfigured deals. It describes what was observed after
the correction and never attributes it to the correction.

The baseline cohort and its outcomes come from the baseline snapshot alone.
The follow-up snapshot supplies only the later orders.
"""
from __future__ import annotations

from datetime import date, timedelta
from math import sqrt

from eqt.data.db import query

PROTOCOL = "final-sale-outcome-v2"
LEGACY_PROTOCOL = "final-sale-outcome-v1"
MIN_SAMPLE = 30  # mature orders per cell. Provisional and uncalibrated.
MATURITY_DAYS = 21  # contacts arrive within 14 days of an order, escalations within 7 more
Z = 1.959964  # two-sided 95%
SIMULATED_EFFECTIVE = date(2026, 4, 1)  # where the synthetic follow-up orders start
CHANGE = "final_sale_policy_correction"
UNFAVOURABLE = {"worsened", "inconclusive", "not_observed", "unknown"}
METRICS = (("refunded", "Orders refunded", "primary"),
           ("contacted", "Orders with a customer contact", "secondary"))
SYNTHETIC_LABEL = "Synthetic demonstration — not a real-world outcome."
ATTESTATION_LABEL = "Operator-attested intervention — not independently verified."
COMPARISON_RULE = ("Deals flagged Final Sale by mistake in the baseline snapshot, in the target "
                   "deals' categories, excluding every deal of this case. A deal with an order inside "
                   "the follow-up window that is no longer flagged that way is dropped from both "
                   "windows. Later orders and the current catalog do not count.")
LIMITATIONS = [
    "Completeness is declared by the snapshot's author. It is not proof that every record arrived.",
    "Baseline outcomes are as recorded in the baseline snapshot. Later changes are shown as drift, "
    "not applied.",
    "Refund dates are unavailable, so the two windows had different time to collect refunds.",
    "Redemption is not measured. Redemption dates do not set the observation cut-off.",
    "Orders may cluster by deal and customer, so the intervals are likely too narrow.",
    "Concurrent changes are uncontrolled. The result does not show what caused a difference.",
    "The verdict is relative to the comparison deals. It can differ from the target's own change.",
    "Synthetic data is not real operational evidence.",
    f"The minimum of {MIN_SAMPLE} mature orders per cell is provisional and uncalibrated.",
]


def wilson(x: int, n: int) -> tuple[float, float]:
    p, z2 = x / n, Z * Z
    centre = (p + z2 / (2 * n)) / (1 + z2 / n)
    half = Z * sqrt(p * (1 - p) / n + z2 / (4 * n * n)) / (1 + z2 / n)
    return max(0.0, centre - half), min(1.0, centre + half)


def change(before: tuple[int, int], after: tuple[int, int]) -> dict:
    """After minus before for two (events, orders) pairs, with Newcombe's hybrid score interval."""
    p1, p2 = before[0] / before[1], after[0] / after[1]
    (l1, u1), (l2, u2) = wilson(*before), wilson(*after)
    d = p2 - p1
    return dict(difference=d, low=d - sqrt((p2 - l2) ** 2 + (u1 - p1) ** 2),
                high=d + sqrt((u2 - p2) ** 2 + (p1 - l1) ** 2))


def difference(target: dict, comparison: dict) -> dict:
    """Target change minus comparison change, recovering variance from both intervals (MOVER)."""
    t, c = target["difference"], comparison["difference"]
    d = t - c
    return dict(difference=d,
                low=d - sqrt((t - target["low"]) ** 2 + (comparison["high"] - c) ** 2),
                high=d + sqrt((target["high"] - t) ** 2 + (c - comparison["low"]) ** 2))


def reading(interval: dict) -> str:
    """Fewer refunds or contacts than the comparison is an improvement."""
    if interval["high"] < 0:
        return "improved"
    if interval["low"] > 0:
        return "worsened"
    return "inconclusive"


def marks(values) -> str:
    return ",".join("?" * len(values))


def baseline_plan(con, breaching_ids: list[str], target_ids: list[str], effective: date,
                  followup_days: int) -> dict:
    """Everything fixed before any follow-up result is seen."""
    rows = query(con, f"SELECT DISTINCT category FROM deals WHERE deal_id IN ({marks(target_ids)}) "
                      "ORDER BY 1", target_ids)
    categories = [r["category"] for r in rows]
    comparison = query(
        con, f"SELECT deal_id FROM deals WHERE is_final_sale_misconfigured "
             f"AND category IN ({marks(categories)}) AND deal_id NOT IN ({marks(breaching_ids)}) "
             "ORDER BY 1", categories + breaching_ids)
    start, last = con.execute("SELECT min(order_date), max(order_date) FROM orders").fetchone()
    return dict(
        categories=categories, comparison_rule=COMPARISON_RULE,
        comparison_deal_ids=[r["deal_id"] for r in comparison],
        windows=dict(baseline_start=start.isoformat(),
                     baseline_end=min(effective - timedelta(days=1), last).isoformat(),
                     followup_start=effective.isoformat(),
                     followup_end=(effective + timedelta(days=followup_days - 1)).isoformat()))


def configuration(con, target_ids: list[str], start: date, end: date, new_policy: str,
                  observed_on: str) -> dict:
    """What orders inside the locked window show. The catalog is reported apart, with its date."""
    orders = query(con, f"""
        SELECT order_id, deal_id, sale_policy,
               (is_final_sale_misconfigured OR sale_policy = 'final_sale') AS final_sale
        FROM orders WHERE deal_id IN ({marks(target_ids)}) AND order_date BETWEEN ? AND ?
        ORDER BY order_id""", target_ids + [start, end])
    still = [r["order_id"] for r in orders if r["final_sale"]]
    other = [r["order_id"] for r in orders
             if not r["final_sale"] and r["sale_policy"] != new_policy]
    catalog = query(con, f"""
        SELECT deal_id, sale_policy,
               (is_final_sale_misconfigured OR sale_policy = 'final_sale') AS final_sale
        FROM deals WHERE deal_id IN ({marks(target_ids)}) ORDER BY deal_id""", target_ids)
    seen = {r["deal_id"] for r in orders}
    status = ("still_final_sale" if still else "unknown" if other else
              "corrected" if orders else "no_orders")
    return dict(
        status=status, expected_policy=new_policy, followup_orders=len(orders),
        final_sale_order_ids=still, other_policy_order_ids=other,
        catalog=dict(observed_on=observed_on,
                     final_sale_deal_ids=[r["deal_id"] for r in catalog if r["final_sale"]],
                     other_policy_deal_ids=[r["deal_id"] for r in catalog
                                            if not r["final_sale"] and r["sale_policy"] != new_policy]),
        deals_without_followup_orders=sorted(set(target_ids) - seen))


def maturity(con, spec: dict, stated: dict | None, as_of: date, cohort: list[str]) -> list[str]:
    """Why the follow-up cannot yet support a result. Empty when it can."""
    start = date.fromisoformat(spec["windows"]["followup_start"])
    end = date.fromisoformat(spec["windows"]["followup_end"])
    ready = end + timedelta(days=MATURITY_DAYS)
    if not stated:
        return ["The snapshot has no completeness declaration."]
    reasons, covers = [], stated["covers"]
    if as_of < ready:
        reasons.append(f"The as-of date {as_of} is before {ready}.")
    orders = covers["orders"]
    if date.fromisoformat(orders["from"]) > start or date.fromisoformat(orders["through"]) < end:
        reasons.append(f"Declared order coverage does not span {start} to {end}.")
    for name, label in (("cs_contacts", "contacts"), ("refunds", "refunds")):
        if date.fromisoformat(covers[name]["through"]) < ready:
            reasons.append(f"Declared {label} coverage ends before {ready}.")
    # Only orders inside the window show it was observed to its end. A later one does not.
    last = con.execute(f"SELECT max(order_date) FROM orders WHERE deal_id IN ({marks(cohort)}) "
                       "AND order_date BETWEEN ? AND ?", cohort + [start, end]).fetchone()[0]
    if last is None:
        reasons.append(f"No order activity from {start} to {end}.")
    elif last < end:
        reasons.append(f"Order activity stops at {last}, before the window end {end}.")
    return reasons


def _cell(con, deal_ids: list[str], start: str, end: str) -> dict:
    if not deal_ids:
        rows = []
    else:
        rows = query(con, f"""
            SELECT o.order_id, o.is_refunded AS refunded,
                   c.order_id IS NOT NULL AS contacted
            FROM orders o LEFT JOIN (SELECT DISTINCT order_id FROM cs_contacts) c USING (order_id)
            WHERE o.deal_id IN ({marks(deal_ids)}) AND o.order_date BETWEEN ? AND ?
            ORDER BY o.order_id""", deal_ids + [date.fromisoformat(start), date.fromisoformat(end)])
    n = len(rows)
    cell = dict(orders=n, order_ids=[r["order_id"] for r in rows])
    for key, _, _ in METRICS:
        hits = [r["order_id"] for r in rows if r[key]]
        cell[key] = dict(count=len(hits), rate=len(hits) / n if n else None, order_ids=hits)
    return cell


def _drift(follow, cell: dict) -> dict:
    """How many frozen baseline orders read differently in the follow-up. Never applied."""
    ids = cell["order_ids"]
    now = {}
    if ids:
        now = {r["order_id"]: r for r in query(follow, f"""
            SELECT o.order_id, o.is_refunded AS refunded, c.order_id IS NOT NULL AS contacted
            FROM orders o LEFT JOIN (SELECT DISTINCT order_id FROM cs_contacts) c USING (order_id)
            WHERE o.order_id IN ({marks(ids)})""", ids)}
    out = dict(orders=len(ids))
    for key, _, _ in METRICS:
        then = set(cell[key]["order_ids"])
        out[f"{key}_changed"] = [i for i in ids if bool(now[i][key]) != (i in then)]
    return out


def measure(base, follow, spec: dict, as_of: date, stated: dict | None) -> dict:
    """Evaluate a locked specification against one loaded follow-up snapshot.

    Precedence, after invalid input was refused at load: pending, not_observed,
    unknown, insufficient (which includes no orders in the window), then the
    statistical verdicts. Nothing about the configuration is reported while pending.
    """
    windows = spec["windows"]
    start, end = (date.fromisoformat(windows[k]) for k in ("followup_start", "followup_end"))
    result = dict(verdict="pending", ready_on=(end + timedelta(days=MATURITY_DAYS)).isoformat(),
                  pending_reasons=[], configuration=None, cells=None, metrics=None, drift=None,
                  dropped_comparison_deal_ids=[], limitations=LIMITATIONS)

    pool = spec["comparison_deal_ids"]
    changed = []
    if pool:  # only orders inside the locked window decide who stays comparable
        rows = query(follow, f"""
            SELECT DISTINCT deal_id FROM orders
            WHERE deal_id IN ({marks(pool)}) AND order_date BETWEEN ? AND ?
              AND (NOT is_final_sale_misconfigured OR sale_policy <> 'final_sale')
            ORDER BY 1""", pool + [start, end])
        changed = [r["deal_id"] for r in rows]
    result["dropped_comparison_deal_ids"] = changed
    groups = {"target": spec["target_deal_ids"],
              "comparison": [d for d in pool if d not in set(changed)]}
    result["pending_reasons"] = maturity(follow, spec, stated, as_of,
                                         groups["target"] + groups["comparison"])
    if result["pending_reasons"]:
        return result

    seen = configuration(follow, spec["target_deal_ids"], start, end,
                         spec["declaration"]["new_policy"], stated["observed_on"])
    result["configuration"] = seen
    if seen["status"] == "still_final_sale":
        result["verdict"] = "not_observed"
        return result
    if seen["status"] == "unknown":
        result["verdict"] = "unknown"  # another policy is neither the correction nor Final Sale
        return result

    cells = {g: {"before": _cell(base, ids, windows["baseline_start"], windows["baseline_end"]),
                 "after": _cell(follow, ids, windows["followup_start"], windows["followup_end"])}
             for g, ids in groups.items()}
    result["cells"] = cells
    result["drift"] = {g: _drift(follow, cells[g]["before"]) for g in cells}
    enough = all(c["orders"] >= spec["minimum_sample"] for g in cells.values() for c in g.values())

    metrics = []
    for key, label, role in METRICS:
        row = dict(key=key, label=label, role=role, target_change=None, comparison_change=None,
                   difference=None, reading="insufficient")
        if enough:
            pair = lambda g: change(*((cells[g][p][key]["count"], cells[g][p]["orders"])
                                      for p in ("before", "after")))
            row["target_change"], row["comparison_change"] = pair("target"), pair("comparison")
            row["difference"] = difference(row["target_change"], row["comparison_change"])
            row["reading"] = reading(row["difference"])
        metrics.append(row)
    result["metrics"] = metrics
    result["verdict"] = metrics[0]["reading"]  # the primary metric decides
    return result


def pending(spec: dict) -> dict:
    """The answer before any follow-up snapshot: unknown, never zero."""
    ready = date.fromisoformat(spec["windows"]["followup_end"]) + timedelta(days=MATURITY_DAYS)
    return dict(verdict="pending", ready_on=ready.isoformat(), pending_reasons=[],
                configuration=None, cells=None, metrics=None, drift=None,
                dropped_comparison_deal_ids=[], limitations=LIMITATIONS)


def headline(measurements: list[dict], peers: list[dict]) -> dict:
    """One verdict only when the snapshots' lineage says which observation is latest.

    `peers` are the other evaluations of the same intervention. A favourable verdict
    that any of them contradicts is not put forward.
    """
    if not measurements:
        return dict(state="none", verdict=None, measurement_id=None)
    latest = [m for m in measurements
              if all(o is m or o["snapshot_id"] in m["ancestors"] for o in measurements)]
    verdicts = {m["result"]["verdict"] for m in measurements}
    if len(latest) != 1:
        state = "conflicting" if len(verdicts) > 1 else "indeterminate"
        return dict(state=state, verdict=None, measurement_id=None)
    verdict = latest[0]["result"]["verdict"]
    if verdict == "improved" and any(p["result"]["verdict"] in UNFAVOURABLE for p in peers):
        return dict(state="conflicting", verdict=None, measurement_id=None)
    state = "single" if len(measurements) == 1 else "latest"
    return dict(state=state, verdict=verdict, measurement_id=latest[0]["id"])
