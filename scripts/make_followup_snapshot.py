"""Write a SYNTHETIC follow-up snapshot: the original tables plus invented later orders.

The outcome is chosen by the scenario, so a result only shows that the method
works. It is not operational evidence. Deterministic for a given scenario.

    python scripts/make_followup_snapshot.py --scenario improved --out data/snapshots/improved
"""
from __future__ import annotations

import argparse
import csv
import json
import shutil
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from eqt.config import dataset_dir  # noqa: E402
from eqt.data import connect, query  # noqa: E402
from eqt.data.db import TABLES  # noqa: E402
from eqt.data.snapshots import DECLARATION, MARKER, resolve_path  # noqa: E402
from eqt.quality.outcomes import SIMULATED_EFFECTIVE, marks  # noqa: E402

MERCHANT = "M-928E726A"
# The five deals the seeded reply confirmed. The other three stay Final Sale.
TARGETS = ("D-06CD6682", "D-12666A7D", "D-6A62D8B4", "D-761C3062", "D-7F9CFFF9")
COMPARISON_ORDERS = 1500
ORDER_SPAN = 90  # days of new orders from the simulated effective date
# Target follow-up orders and rates. None keeps the deals' own baseline rate.
SCENARIOS = {
    "improved": dict(orders=400, refunds=0.005, contacts=0.05),
    "unchanged": dict(orders=400, refunds=None, contacts=None),
    "worsened": dict(orders=400, refunds=0.35, contacts=0.75),
    "not_implemented": dict(orders=400, refunds=None, contacts=None),
    "immature": dict(orders=400, refunds=0.005, contacts=0.05),
    "insufficient": dict(orders=12, refunds=0.0, contacts=0.0),
}
AS_OF = {name: date(2026, 7, 31) for name in SCENARIOS} | {"immature": date(2026, 5, 31)}


def baseline_rates(con, deals) -> tuple[float, float]:
    row = query(con, f"""
        SELECT avg(o.is_refunded::INT) AS refunds, avg((c.order_id IS NOT NULL)::INT) AS contacts
        FROM orders o LEFT JOIN (SELECT DISTINCT order_id FROM cs_contacts) c USING (order_id)
        WHERE o.deal_id IN ({marks(deals)})""", list(deals))[0]
    return row["refunds"], row["contacts"]


def every(rate: float, index: int) -> bool:
    """Spread round(rate * n) events evenly across any number of orders."""
    return int((index + 1) * rate + 0.5) > int(index * rate + 0.5)


def rewrite(path: Path, change) -> None:
    with path.open(newline="") as handle:
        reader = csv.DictReader(handle)
        fields, rows = reader.fieldnames, list(reader)
    rows = change(rows)
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def build(scenario: str, out: Path) -> date:
    plan, as_of = SCENARIOS[scenario], AS_OF[scenario]
    source, out = resolve_path(dataset_dir()), resolve_path(out)
    if out == source or source in out.parents:
        raise SystemExit("Choose a directory outside the original dataset.")
    if out.exists() and any(out.iterdir()):
        raise SystemExit("Choose a new or empty directory. Nothing is overwritten.")

    con = connect(source)
    implemented = scenario != "not_implemented"
    pool = [r["deal_id"] for r in query(
        con, "SELECT deal_id FROM deals WHERE is_final_sale_misconfigured AND merchant_id <> ? "
             f"AND category IN (SELECT category FROM deals WHERE deal_id IN ({marks(TARGETS)})) "
             "ORDER BY 1", [MERCHANT, *TARGETS])]
    deals = {r["deal_id"]: r for r in query(con, "SELECT * FROM deals")}
    target_refunds, target_contacts = baseline_rates(con, TARGETS)
    other_refunds, other_contacts = baseline_rates(con, pool)

    out.mkdir(parents=True, exist_ok=True)
    for table in TABLES:
        shutil.copyfile(source / f"{table}.csv", out / f"{table}.csv")
    (out / MARKER).write_text(f"Synthetic follow-up data. Scenario: {scenario}. "
                              "Not real operational evidence.\n")

    orders, contacts = [], []
    # A contact on a March order can land in April, so new contacts start after the original ones.
    first_contact = query(con, "SELECT max(contact_date) AS d FROM cs_contacts")[0]["d"] + timedelta(days=1)

    def add(deal_id, n, refunds, contact_rate, corrected):
        number = len(orders)
        deal = deals[deal_id]
        day = SIMULATED_EFFECTIVE + timedelta(days=n % ORDER_SPAN)
        if day > as_of:
            return
        refunded = every(refunds, n)
        order = dict(order_id=f"O-SYN{number:07d}", deal_id=deal_id,
                     merchant_id=deal["merchant_id"], category=deal["category"],
                     country=deal["country"], customer_id=f"C-SYN{number:07d}",
                     order_date=day.isoformat(), order_amount_usd=deal["price_usd"],
                     is_refunded=refunded, refund_type="full_cash" if refunded else "",
                     refund_amount_usd=deal["price_usd"] if refunded else 0.0,
                     is_redeemed=False, redemption_date="",
                     sale_policy="refundable" if corrected else "final_sale",
                     is_final_sale_misconfigured=not corrected)
        orders.append(order)
        if every(contact_rate, n):
            contacts.append(dict(
                contact_id=f"CT-SYN{number:07d}", order_id=order["order_id"],
                customer_id=order["customer_id"], merchant_id=order["merchant_id"],
                deal_id=deal_id, category=order["category"], country=order["country"],
                contact_date=min(max(day + timedelta(days=5), first_contact), as_of).isoformat(), channel="chat",
                contact_type="deal_quality", contact_reason="synthetic follow-up",
                resolution_outcome="resolved_first_contact", handling_time_minutes=5.0,
                internal_transfers=0, was_reopened=False, csat_score=4, agent_id="SYNTHETIC"))

    refunds =target_refunds if plan["refunds"] is None else plan["refunds"]
    contact_rate = target_contacts if plan["contacts"] is None else plan["contacts"]
    for n in range(plan["orders"]):
        add(TARGETS[n % len(TARGETS)], n, refunds, contact_rate, implemented)
    for n in range(COMPARISON_ORDERS):
        add(pool[n % len(pool)], n, other_refunds, other_contacts, False)

    rewrite(out / "orders.csv", lambda rows: rows + orders)
    rewrite(out / "cs_contacts.csv", lambda rows: rows + contacts)
    if implemented:
        def correct(rows):
            for row in rows:
                if row["deal_id"] in TARGETS:
                    row["sale_policy"], row["is_final_sale_misconfigured"] = "refundable", "False"
            return rows
        rewrite(out / "deals.csv", correct)
    declare(out, scenario, as_of, con)
    return as_of


def declare(out: Path, scenario: str, as_of: date, con) -> None:
    """The author's attestation of what this invented snapshot covers. Its own series."""
    first = {t: con.execute(f"SELECT min({c}) FROM {t}").fetchone()[0].isoformat()
             for t, c in (("orders", "order_date"), ("cs_contacts", "contact_date"))}
    (out / DECLARATION).write_text(json.dumps(dict(
        schema=1, data="synthetic", series=f"synthetic-{scenario}", follows=None,
        observed_on=as_of.isoformat(),
        covers={**{t: {"from": d, "through": as_of.isoformat()} for t, d in first.items()},
                "refunds": {"through": as_of.isoformat()}}), indent=1) + "\n")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="make_followup_snapshot")
    ap.add_argument("--scenario", choices=sorted(SCENARIOS), required=True)
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args(argv)
    as_of = build(a.scenario, a.out)
    print(f"SYNTHETIC snapshot written to {a.out}. Register it with:\n"
          f"  python -m eqt.data.snapshots register {a.out} --as-of {as_of} --by \"Your name\"")


if __name__ == "__main__":
    main()
