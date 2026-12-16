"""CP8.1 regressions, one group per requirement. Synthetic follow-ups only.

Helpers read either response shape, so these also run against the CP8 code they guard.
"""
import json
import shutil
import sqlite3
from datetime import date
from pathlib import Path
from uuid import uuid4

import pytest

from eqt.api import artifacts
from eqt.data import snapshots
from eqt.quality import action_store, outcome_store, outcomes
from scripts.make_followup_snapshot import AS_OF, TARGETS
from tests.test_outcomes import (  # noqa: F401
    ANCHOR, CASE, STAMP, client, command, complete, copy_of, edit_csv, follow, make_plan, make_spec,
    register, spec_body)

DECLARATION = "completeness.json"
LATE = date(2026, 7, 31)


def declare(folder, **changes):
    """Write the declaration an author would, then apply the test's changes."""
    covers = {"orders": {"from": "2025-10-01", "through": "2026-07-31"},
              "cs_contacts": {"from": "2025-10-01", "through": "2026-07-31"},
              "refunds": {"through": "2026-07-31"}}
    body = dict(schema=1, data="synthetic", series="test-series", follows=None,
                observed_on="2026-07-31", covers=covers)
    path = folder / DECLARATION
    if path.exists():
        body = json.loads(path.read_text())
    (folder / DECLARATION).write_text(json.dumps(body | changes))


@pytest.fixture
def copy(follow, tmp_path):
    return lambda scenario="improved", name=None: copy_of(
        follow(scenario), tmp_path / (name or f"{scenario}-{uuid4().hex[:6]}"))


def run(client, folder, as_of=LATE, spec=None, origin="synthetic"):
    """Register and evaluate. Returns the verdict and the saved measurement."""
    spec = spec or make_spec(client)
    snap = register(folder, as_of, origin)
    res = client.post(f"/api/outcomes/{spec['id']}/evaluate",
                      json=dict(snapshot_id=snap["id"], actor="Rita", request_id=uuid4().hex))
    assert res.is_success, res.text
    return res.json()["result"]["verdict"], res.json()


def items(client, plan_id):
    res = client.get("/api/outcomes", params={"plan_id": plan_id})
    assert res.is_success, res.text
    return res.json()["specs"]


def headline(item):
    return item["headline"]["verdict"] if "headline" in item else item["result"]["verdict"]


def order_rows(folder, change):
    edit_csv(folder / "orders.csv", change)


def keep_orders(folder, wanted):
    """Keep the orders that match, and only the contacts that still have one."""
    kept = set()

    def orders(rows):
        rows[:] = [r for r in rows if wanted(r)]
        kept.update(r["order_id"] for r in rows)

    order_rows(folder, orders)
    edit_csv(folder / "cs_contacts.csv",
             lambda rows: rows.__setitem__(slice(None), [r for r in rows if r["order_id"] in kept]))


def target_orders(rows):
    return [r for r in rows if r["order_id"].startswith("O-SYN") and r["deal_id"] in TARGETS]


# R1. Maturity comes from the snapshot, not from a typed date.

def test_r1_immature_data_stays_pending_whatever_date_is_typed(client, copy):
    assert run(client, copy("immature"), LATE)[0] == "pending"


def test_r1_missing_declaration_is_pending(client, copy):
    folder = copy()
    (folder / DECLARATION).unlink(missing_ok=True)
    verdict, saved = run(client, folder)
    assert verdict == "pending"
    assert "completeness declaration" in saved["result"]["pending_reasons"][0]


def test_r1_orders_must_reach_the_window_end(client, copy):
    folder = copy()
    keep_orders(folder, lambda r: r["order_date"] <= "2026-04-12")
    assert run(client, folder)[0] == "pending"


def test_r1_future_as_of_date_is_refused(client, copy):
    with pytest.raises(snapshots.SnapshotError, match="future"):
        register(copy(), date(2099, 1, 1))


@pytest.mark.parametrize("change,message", [
    (dict(covers={"orders": {"from": "2025-10-01", "through": "2026-05-01"},
                  "cs_contacts": {"from": "2025-10-01", "through": "2026-07-31"},
                  "refunds": {"through": "2026-07-31"}}), "outside the declared coverage"),
    (dict(observed_on="2026-08-31"), "after the as-of date"),
    (dict(covers={}), "invalid")])
def test_r1_inconsistent_declaration_is_refused(client, copy, change, message):
    folder = copy()
    declare(folder, **change)
    with pytest.raises(snapshots.SnapshotError, match=message):
        register(folder, LATE)


def test_r1_declaration_is_part_of_the_hashed_content(client, copy):
    folder = copy()
    before = snapshots.digest(folder)
    declare(folder, series="another")
    assert snapshots.digest(folder) != before


# R2. Missing or unknown values never count.

def blank(column):
    return lambda rows: target_orders(rows)[0].update({column: ""})


@pytest.mark.parametrize("damage", [
    blank("is_refunded"), blank("sale_policy"), blank("is_final_sale_misconfigured"),
    lambda rows: target_orders(rows)[0].update(sale_policy="refund-ish"),
    lambda rows: target_orders(rows)[0].update(order_date="2026-13-45"),
    lambda rows: [r.update(is_refunded="", sale_policy="") for r in target_orders(rows)[::2]],
], ids=["refund", "policy", "flag", "unknown-policy", "bad-date", "mixed"])
def test_r2_blank_or_unrecognised_values_are_refused(client, copy, damage):
    folder = copy()
    order_rows(folder, damage)
    with pytest.raises(snapshots.SnapshotError):
        register(folder, LATE)


def test_r2_other_policies_are_unknown_not_corrected(client, copy):
    folder = copy()
    order_rows(folder, lambda rows: [r.update(sale_policy="partial_refund")
                                     for r in target_orders(rows)[::2]])
    verdict, saved = run(client, folder)
    assert verdict == "unknown"
    assert saved["result"]["configuration"]["status"] == "unknown"
    assert saved["result"]["cells"] is None


def test_r2_original_data_passes_the_stricter_checks(client):
    make_spec(client)


# R3. Earlier results cannot be hidden, and real later interventions are not blocked.

def evaluated(client, copy, plan=None, **changes):
    plan = plan or make_plan(client)
    spec = make_spec(client, plan, **changes)
    run(client, copy(), spec=spec)
    return plan, spec


def second_plan(client, suffix=" again"):
    data = client.get("/api/plans", params=dict(source="recorded", case_id=CASE)).json()
    body = dict(**data["proposal"], source="recorded", case_id=CASE, revision=data["revision"],
                actor="Anna", request_id=uuid4().hex)
    for task in body["tasks"]:
        task["title"] += suffix
    plan = client.post("/api/plans", json=body).json()
    complete(client, plan)
    return plan


def reopen(client, plan, effective):
    work = {k: plan["tasks"][ANCHOR][k]
            for k in ("title", "description", "owner", "criterion", "priority")}
    command(client, plan, "reopen", "Lead", "Check again",
            task=work | {"due_at": "2026-12-20T00:00:00Z"})
    complete(client, plan, effective=effective)


def test_r3_renamed_second_plan_is_the_same_intervention(client, copy):
    _, first = evaluated(client, copy)
    other = second_plan(client)
    again = make_spec(client, other)
    assert again["intervention_id"] == first["intervention_id"]
    assert again["after_results"] is True and again["repeats_intervention"] is True
    [item] = items(client, other["id"])
    assert [(r["relation"], [v["verdict"] for v in r["verdicts"]]) for r in item["related"]] == [
        ("same_intervention", ["improved"])]


def test_r3_reopened_task_with_the_same_date_is_not_a_new_intervention(client, copy):
    plan, first = evaluated(client, copy)
    reopen(client, plan, "2026-04-01T12:00:00Z")
    again = make_spec(client, plan, attempt=2)
    assert again["intervention_id"] == first["intervention_id"] and again["after_results"] is True
    assert [len(i["measurements"]) for i in items(client, plan["id"])] == [1, 0]


def test_r3_a_later_distinct_intervention_is_allowed_and_linked(client, copy):
    plan, first = evaluated(client, copy)
    reopen(client, plan, "2026-05-01T12:00:00Z")
    later = make_spec(client, plan, attempt=2, effective_date="2026-05-01")
    assert later["intervention_id"] != first["intervention_id"]
    assert later["repeats_intervention"] is False and later["after_results"] is True
    old, new = items(client, plan["id"])
    assert [r["relation"] for r in new["related"]] == ["overlapping_deals"]
    assert len(old["measurements"]) == 1


def test_r3_partial_overlap_is_still_the_same_intervention(client, copy):
    _, first = evaluated(client, copy)
    part = make_spec(client, second_plan(client), target_deal_ids=list(TARGETS[:2]))
    assert part["intervention_id"] == first["intervention_id"] and part["after_results"] is True


# R4. A correction, with a recorded effective time and a declaration.

def refused(client, plan, status=409, **changes):
    res = client.post("/api/outcomes/specs", json=spec_body(plan, **changes))
    assert res.status_code == status, res.text
    return res.json()["detail"]


def test_r4_investigation_work_cannot_anchor(client):
    plan = make_plan(client, index=0)
    assert "Content" in refused(client, plan, index=0)


def test_r4_work_report_needs_an_effective_time(client):
    refused(client, make_plan(client, effective=None))


def test_r4_date_must_match_the_work_report(client):
    plan = make_plan(client, effective="2026-04-02T12:00:00Z")
    assert "2026-04-02" in refused(client, plan)
    assert make_spec(client, plan, effective_date="2026-04-02")["effective_date"] == "2026-04-02"


@pytest.mark.parametrize("field", ["change", "new_policy", "changed_deal_ids", "change_description"])
def test_r4_declaration_is_required(client, field):
    refused(client, make_plan(client), 422, without=(field,))


def test_r4_declared_scope_and_policy_must_match(client):
    plan = make_plan(client)
    refused(client, plan, changed_deal_ids=list(TARGETS[:2]))
    assert "refundable" in refused(client, plan, new_policy="bucks_only")


def test_r4_valid_correction_is_labelled_attested(client):
    spec = make_spec(client)
    assert spec["declaration"]["label"] == (
        "Operator-attested intervention — not independently verified.")
    assert spec["declaration"]["changed_deal_ids"] == sorted(TARGETS)


# R5. Provenance follows the action.

def test_r5_recorded_is_refused(client):
    plan = make_plan(client, effective=STAMP.isoformat())
    assert "simulated" in refused(client, plan, effective_provenance="recorded",
                                  effective_date="2026-12-14")


def test_r5_provenance_is_derived_and_stored(client, copy):
    plan = make_plan(client)
    spec = make_spec(client, plan, without=("effective_provenance",))
    assert (spec["effective_provenance"], spec["execution_mode"]) == ("simulated", "local_simulation")
    run(client, copy(), spec=spec)
    [item] = items(client, plan["id"])  # read back from storage
    [saved] = item["measurements"]
    assert saved["provenance"] == {"data": "synthetic", "intervention": "simulated"}
    assert saved["label"] == "Synthetic demonstration — not a real-world outcome."


def test_r5_unmarked_copy_cannot_pose_as_original(client, copy):
    folder = copy()
    (folder / snapshots.MARKER).unlink()
    with pytest.raises(snapshots.SnapshotError):
        register(folder, LATE, origin="original")


def test_r5_modified_marker_is_detected(client, copy):
    spec = make_spec(client)
    folder = copy()
    snap = register(folder, LATE)
    (folder / snapshots.MARKER).write_text("edited")
    res = client.post(f"/api/outcomes/{spec['id']}/evaluate",
                      json=dict(snapshot_id=snap["id"], actor="Rita", request_id=uuid4().hex))
    assert res.status_code == 409 and "digest" in res.json()["detail"]


def test_r5_declaration_and_origin_must_agree(client, copy):
    folder = copy()
    declare(folder, data="source")
    with pytest.raises(snapshots.SnapshotError, match="provenance"):
        register(folder, LATE)


# R6. The headline follows the observations, not the order of evaluation.

def successor(copy, predecessor):
    folder = copy("improved", "successor")
    declare(folder, follows=snapshots.digest(predecessor), series="synthetic-improved")
    return folder


@pytest.mark.parametrize("newest_first", [True, False])
def test_r6_lineage_decides_the_headline(client, copy, newest_first):
    older = copy("improved", "older")
    newer = successor(copy, older)
    order_rows(newer, lambda rows: [r.update(is_refunded="True") for r in target_orders(rows)[:150]])
    register(older, LATE)
    plan = make_plan(client)
    spec = make_spec(client, plan)
    for folder in ([newer, older] if newest_first else [older, newer]):
        run(client, folder, spec=spec)
    [item] = items(client, plan["id"])
    assert headline(item) == "worsened"  # the newer observation, in either order
    assert sorted(m["result"]["verdict"] for m in item["measurements"]) == ["improved", "worsened"]


def test_r6_different_scenarios_are_not_one_history(client, copy):
    plan = make_plan(client)
    spec = make_spec(client, plan)
    run(client, copy("worsened"), spec=spec)
    run(client, copy("improved"), spec=spec)
    [item] = items(client, plan["id"])
    assert headline(item) is None and item["headline"]["state"] == "conflicting"


def test_r6_unrelated_snapshots_with_one_verdict_are_indeterminate(client, copy):
    plan = make_plan(client)
    spec = make_spec(client, plan)
    other = copy("improved", "other")
    declare(other, series="unrelated")
    (other / snapshots.MARKER).write_text("Synthetic. An unrelated series.\n")
    run(client, copy(), spec=spec)
    run(client, other, spec=spec)
    [item] = items(client, plan["id"])
    assert headline(item) is None and item["headline"]["state"] == "indeterminate"


def test_r6_contradicted_favourable_result_is_not_put_forward(client, copy):
    plan = make_plan(client)
    run(client, copy("worsened"), spec=make_spec(client, plan))
    later = make_spec(client, plan, followup_days=60)
    run(client, copy("improved"), spec=later)
    first, second = items(client, plan["id"])
    assert headline(first) == "worsened"
    assert headline(second) is None and second["headline"]["state"] == "conflicting"


def test_r6_a_series_cannot_be_borrowed(client, copy):
    older = copy("worsened", "older")
    register(older, LATE)
    folder = copy("improved", "newer")
    declare(folder, follows=snapshots.digest(older))
    with pytest.raises(snapshots.SnapshotError, match="same series"):
        register(folder, LATE)


# R7. The baseline is the baseline snapshot, ids and outcomes.

def test_r7_later_changes_to_baseline_orders_are_drift_not_results(client, copy):
    spec = make_spec(client)
    first_verdict, first = run(client, copy("unchanged"), spec=spec)
    before = first["result"]["cells"]["target"]["before"]
    ids = set(before["order_ids"])
    tampered = copy("unchanged", "tampered")
    refunded = []

    def refund(rows):
        for r in [r for r in rows if r["order_id"] in ids and r["is_refunded"] == "False"][:30]:
            r.update(is_refunded="True", refund_type="full_cash")
            refunded.append(r["order_id"])

    order_rows(tampered, refund)
    contacted = sorted(ids - set(before["contacted"]["order_ids"]))[0]
    order = {}
    order_rows(tampered, lambda rows: order.update(next(r for r in rows if r["order_id"] == contacted)))
    edit_csv(tampered / "cs_contacts.csv", lambda rows: rows.append(
        dict(rows[-1], contact_id="CT-LATE", contact_date="2026-05-10",
             **{k: order[k] for k in ("order_id", "customer_id", "merchant_id", "deal_id")})))
    verdict, saved = run(client, tampered, spec=spec)
    assert verdict == first_verdict == "inconclusive"
    assert saved["result"]["cells"]["target"]["before"] == before
    drift = saved["result"]["drift"]["target"]
    assert sorted(drift["refunded_changed"]) == sorted(refunded)
    assert drift["contacted_changed"] == [contacted]


def test_r7_new_orders_never_join_the_baseline(client, copy):
    plan = make_plan(client, effective="2026-05-01T12:00:00Z")
    spec = make_spec(client, plan, effective_date="2026-05-01")
    assert spec["windows"]["baseline_end"] == "2026-03-31"
    spec30 = make_spec(client, plan, effective_date="2026-05-01", followup_days=30)
    _, saved = run(client, copy("unchanged"), spec=spec30)
    for group in saved["result"]["cells"].values():
        assert not [i for i in group["before"]["order_ids"] if i.startswith("O-SYN")]


# R8. Only the locked window decides.

def stray(folder, day):
    def add(rows):
        row = dict(target_orders(rows)[0], order_id=f"O-STRAY-{day}", order_date=day,
                   sale_policy="final_sale")
        rows.append(row)
    order_rows(folder, add)


def test_r8_final_sale_after_the_window_does_not_decide(client, copy):
    folder = copy()
    stray(folder, "2026-07-30")
    verdict, saved = run(client, folder)
    assert verdict == "improved"
    assert saved["result"]["configuration"]["catalog"]["observed_on"] == "2026-07-31"


def test_r8_final_sale_inside_the_window_does(client, copy):
    folder = copy()
    stray(folder, "2026-05-02")
    stray(folder, "2026-07-30")
    verdict, saved = run(client, folder)
    assert verdict == "not_observed"
    assert saved["result"]["configuration"]["final_sale_order_ids"] == ["O-STRAY-2026-05-02"]


def test_r8_no_orders_on_targets_in_the_window_is_not_favourable(client, copy):
    folder = copy()
    keep_orders(folder, lambda r: not (r["order_id"].startswith("O-SYN") and r["deal_id"] in TARGETS))
    verdict, saved = run(client, folder)
    assert verdict == "insufficient"
    assert saved["result"]["configuration"]["status"] == "no_orders"


# M4. Stored results stay readable, and version 1 keeps its meaning.

def altered_run(tmp_path, monkeypatch, change):
    folder = tmp_path / "run"
    shutil.copytree(artifacts.run_dir(), folder)
    cases = json.loads((folder / "cases.json").read_text())
    (folder / "cases.json").write_text(json.dumps(change(cases)))
    monkeypatch.setenv("EQT_RUN_DIR", str(folder))


@pytest.mark.parametrize("change", [
    lambda cases: [c | {"priority": c["priority"] + 1} if c["case_id"] == CASE else c for c in cases],
    lambda cases: [c for c in cases if c["case_id"] != CASE]], ids=["revision", "case-gone"])
def test_m4_results_stay_readable_when_the_source_changes(client, copy, tmp_path, monkeypatch, change):
    plan, _ = evaluated(client, copy)
    altered_run(tmp_path, monkeypatch, change)
    [item] = items(client, plan["id"])
    assert item["status"] == "source_changed"
    assert headline(item) == "improved" and len(item["measurements"]) == 1


def load_v1(plan):
    """Rows written by the CP8 code, attached to a plan of this test."""
    saved = json.loads((Path(__file__).parent / "data" / "cp8_v1_records.json").read_text())
    text = json.dumps(saved).replace(saved["plan_id"], plan["id"]).replace(
        saved["task_id"], plan["tasks"][0]["id"])
    saved = json.loads(text)
    with action_store.transaction(write=True) as con:
        for statement in saved["ddl"]:
            con.execute(statement)
        for table in ("snapshots", "measurement_specs", "measurements"):
            for row in saved[table]:
                marks = ",".join("?" * len(row))
                con.execute(f"INSERT INTO {table} VALUES ({marks})", list(row.values()))


def v1_rows():
    with action_store.transaction() as con:
        return [tuple(r) for t in ("measurement_specs", "measurements")
                for r in con.execute(f"SELECT * FROM {t} ORDER BY rowid")]


def test_m4_version_one_records_load_unchanged_beside_version_two(client, copy):
    plan = make_plan(client)
    load_v1(plan)
    original = v1_rows()
    [item] = items(client, plan["id"])
    assert item["legacy"] is True and item["spec"]["protocol_version"].endswith("v1")
    assert headline(item) == "improved"
    res = client.post(f"/api/outcomes/{item['spec']['id']}/evaluate",
                      json=dict(snapshot_id="x", actor="R", request_id=uuid4().hex))
    assert res.status_code == 409 and "earlier method" in res.json()["detail"]
    spec = make_spec(client, plan)
    assert spec["after_results"] is True and spec["protocol_version"] == outcomes.PROTOCOL
    run(client, copy(), spec=spec)
    old, new = items(client, plan["id"])
    assert (old["legacy"], new["legacy"]) == (True, False)
    assert v1_rows() == original


def test_r3_version_one_result_is_part_of_the_same_intervention(client, copy):
    plan = make_plan(client)
    load_v1(plan)
    original = v1_rows()
    other = second_plan(client)
    spec = make_spec(client, other)
    [old] = items(client, plan["id"])
    assert spec["repeats_intervention"] is True
    assert spec["intervention_id"] == old["spec"]["intervention_id"]
    run(client, copy("worsened"), spec=spec)
    [old] = items(client, plan["id"])
    assert headline(old) is None and old["headline"]["state"] == "conflicting"
    assert [m["result"]["verdict"] for m in old["measurements"]] == ["improved"]
    assert v1_rows() == original


# Review R06. Only orders inside the locked window decide comparison eligibility.

def test_r7_later_comparison_orders_do_not_change_the_result(client, copy):
    spec = make_spec(client, followup_days=30)
    assert spec["windows"]["followup_end"] == "2026-04-30"
    april = run(client, copy(name="april"), spec=spec)[1]["result"]
    assert april["verdict"] == "improved"
    later = copy(name="later")
    pool = set(spec["comparison_deal_ids"])

    def add_may_orders(rows):
        first = {r["deal_id"]: r for r in rows if r["deal_id"] in pool}
        rows += [row | dict(order_id=f"O-LATE{n:06d}", order_date="2026-05-15",
                            sale_policy="refundable", is_final_sale_misconfigured="False",
                            is_refunded="False", refund_type="", refund_amount_usd="0.0",
                            is_redeemed="False", redemption_date="")
                 for n, row in enumerate(first.values())]

    def correct_catalog(rows):
        for row in rows:
            if row["deal_id"] in pool:
                row.update(sale_policy="refundable", is_final_sale_misconfigured="False")

    order_rows(later, add_may_orders)
    edit_csv(later / "deals.csv", correct_catalog)
    after = run(client, later, spec=spec)[1]["result"]
    for key in ("verdict", "dropped_comparison_deal_ids", "cells", "metrics"):
        assert after[key] == april[key], key


# Review R05. Which date means what, and the 305 redemptions after the cut-off.

def test_r5_redemptions_after_the_baseline_cut_off_are_disclosed_not_absorbed(client):
    spec = make_spec(client)
    assert spec["temporal"]["baseline_cutoff"] == "2026-04-20"
    assert spec["temporal"]["redemption_dates_after_cutoff"] == 305
    assert spec["temporal"]["cohort_date"] == "order_date"
    [row] = [s for s in client.get("/api/snapshots").json() if s["origin"] == "original"]
    assert row["as_of"] == "2026-04-20"  # the historical cut-off is not moved


def test_r5_new_data_cannot_hold_redemptions_after_its_cut_off(client, copy):
    folder = copy()
    order_rows(folder, lambda rows: target_orders(rows)[0].update(
        is_redeemed="True", redemption_date="2026-08-15"))
    with pytest.raises(snapshots.SnapshotError, match="redemption"):
        register(folder, LATE)


# Review R04. Rows that contradict each other are refused.

def synthetic_contact(rows, order_date_from=""):
    return next(r for r in rows if r["contact_id"].startswith("CT-SYN")
                and r["contact_date"] >= order_date_from)


def contact_change(**values):
    def damage(folder):
        edit_csv(folder / "cs_contacts.csv",
                 lambda rows: synthetic_contact(rows).update(values))
    return damage


def contact_before_purchase(folder):
    edit_csv(folder / "cs_contacts.csv",
             lambda rows: synthetic_contact(rows, "2026-06-01").update(contact_date="2026-04-20"))


def escalation(**changes):
    def damage(folder):
        found = {}
        edit_csv(folder / "cs_contacts.csv",
                 lambda rows: found.update(synthetic_contact(rows, "2026-05-01")))
        edit_csv(folder / "escalations.csv", lambda rows: rows.append(rows[0] | dict(
            escalation_id="ESC-SYN1", contact_id=found["contact_id"], order_id=found["order_id"],
            customer_id=found["customer_id"], merchant_id=found["merchant_id"],
            escalation_date=found["contact_date"]) | changes))
    return damage


def redemption(**values):
    def damage(folder):
        order_rows(folder, lambda rows: target_orders(rows)[0].update(values))
    return damage


@pytest.mark.parametrize("damage,message", [
    (contact_change(merchant_id="M-13A2D4C5"), "merchant"),
    (contact_change(customer_id="C-OTHER"), "customer"),
    (contact_change(deal_id="D-807D37BA"), "deal"),
    (contact_before_purchase, "before its order"),
    (escalation(order_id="O-0A34B4B172"), "different order"),
    (escalation(escalation_date="2026-04-25"), "before its contact"),
    (redemption(is_redeemed="True", redemption_date=""), "redemption"),
    (redemption(is_redeemed="True", redemption_date="2026-03-01"), "redemption"),
    (redemption(is_redeemed="True", redemption_date="soon"), "redemption|columns or types differ")],
    ids=["merchant", "customer", "deal", "contact-before-purchase", "escalation-order",
         "escalation-before-contact", "redeemed-without-date", "redeemed-before-purchase",
         "redemption-not-a-date"])
def test_r2_relationally_inconsistent_rows_are_refused(client, copy, damage, message):
    folder = copy()
    damage(folder)
    with pytest.raises(snapshots.SnapshotError, match=message):
        register(folder, LATE)


def test_r2_a_consistent_new_escalation_is_accepted(client, copy):
    folder = copy()
    escalation()(folder)
    register(folder, LATE)


# Review R1. Nothing about the configuration is concluded before the data is mature.

def undeclared(folder):
    (folder / DECLARATION).unlink()
    return LATE


def two_months(folder):
    keep_orders(folder, lambda r: r["order_date"] <= "2026-05-31")
    edit_csv(folder / "cs_contacts.csv", lambda rows: rows.__setitem__(
        slice(None), [r for r in rows if r["contact_date"] <= "2026-05-31"]))
    declare(folder, observed_on="2026-05-31", covers={
        "orders": {"from": "2025-10-01", "through": "2026-05-31"},
        "cs_contacts": {"from": "2025-10-01", "through": "2026-05-31"},
        "refunds": {"through": "2026-05-31"}})
    return date(2026, 5, 31)


def other_policy(rows):
    [r.update(sale_policy="partial_refund") for r in target_orders(rows)[::2]]


@pytest.mark.parametrize("make_immature", [undeclared, two_months])
@pytest.mark.parametrize("scenario,damage", [("not_implemented", None), ("improved", other_policy)],
                         ids=["not_observed", "unknown"])
def test_r1_immature_data_concludes_nothing(client, copy, scenario, damage, make_immature):
    folder = copy(scenario)
    if damage:
        order_rows(folder, damage)
    verdict, saved = run(client, folder, make_immature(folder))
    assert verdict == "pending"
    assert saved["result"]["configuration"] is None and saved["result"]["cells"] is None
    assert saved["result"]["pending_reasons"]


# Review B10. The declared references are enforced.

def test_a_measurement_cannot_reference_a_missing_specification(client):
    make_spec(client)
    with pytest.raises(sqlite3.IntegrityError):
        with action_store.transaction(write=True) as con:
            outcome_store.create(con)
            con.execute("INSERT INTO measurements_v2 VALUES ('m','nope','nope','r','s','{}')")


# Final review B4/B12. Only observations inside the window can show it was observed to its end.

def april(folder, last_day, later=()):
    """Cut the new orders off after `last_day`, then add single orders dated `later`."""
    keep_orders(folder, lambda r: not r["order_id"].startswith("O-SYN") or r["order_date"] <= last_day)

    def add(rows):
        seeds = [next(r for r in rows if r["order_id"].startswith("O-SYN") and r["deal_id"] in TARGETS),
                 next(r for r in rows if r["order_id"].startswith("O-SYN") and r["deal_id"] not in TARGETS)]
        rows += [seed | dict(order_id=f"O-LATER{n}-{day}", order_date=day)
                 for day in later for n, seed in enumerate(seeds)]

    order_rows(folder, add)
    return folder


def measured(client, spec, folder):
    return run(client, folder, spec=spec)[1]["result"]


@pytest.mark.parametrize("scenario,damage", [
    ("improved", None), ("unchanged", None), ("worsened", None), ("not_implemented", None),
    ("improved", other_policy)],
    ids=["improved", "unchanged", "worsened", "not_implemented", "unknown"])
def test_r1_a_later_order_never_completes_a_window(client, copy, scenario, damage):
    spec = make_spec(client, followup_days=30)
    results = []
    for later in ((), ("2026-05-15",)):
        folder = copy(scenario)
        if damage:
            order_rows(folder, damage)
        results.append(measured(client, spec, april(folder, "2026-04-20", later)))
    for result in results:
        assert result["verdict"] == "pending"
        assert result["configuration"] is None and result["cells"] is None and result["metrics"] is None
        assert "2026-04-30" in result["pending_reasons"][0]
    assert results[0]["pending_reasons"] == results[1]["pending_reasons"]


@pytest.mark.parametrize("scenario,verdict", [("improved", "improved"),
                                              ("not_implemented", "not_observed")])
def test_r1_the_window_end_itself_is_the_boundary(client, copy, scenario, verdict):
    spec = make_spec(client, followup_days=30)
    short = measured(client, spec, april(copy(scenario), "2026-04-29", ("2026-05-01",)))
    assert short["verdict"] == "pending"
    assert measured(client, spec, april(copy(scenario), "2026-04-30"))["verdict"] == verdict
    assert measured(client, spec, copy(scenario))["verdict"] == verdict


def test_r7_later_orders_leave_cells_and_verdict_alone(client, copy):
    spec = make_spec(client, followup_days=30)
    before = measured(client, spec, april(copy(), "2026-04-30"))
    after = measured(client, spec, april(copy(), "2026-04-30", ("2026-05-01", "2026-05-15")))
    for key in ("verdict", "dropped_comparison_deal_ids", "cells", "metrics"):
        assert after[key] == before[key], key
