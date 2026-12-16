"""CP8: snapshot integrity, the measurement method and its API. Synthetic follow-ups only."""
import csv
import shutil
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from eqt.api import artifacts, outcomes as api, plans
from eqt.api.main import app
from eqt.config import ROOT
from eqt.data import snapshots
from eqt.quality import action_store, outcome_store, outcomes
from scripts.make_followup_snapshot import AS_OF, TARGETS, build

CASE = "QC-CATALOG-01-M-928E726A"
HELD = ["D-807D37BA", "D-98DB8DA2", "D-FA100F23"]
STAMP = datetime(2026, 12, 14, tzinfo=timezone.utc)
ANCHOR = 1  # the proposal's Content task. The first is investigation work.
EFFECTIVE = "2026-04-01T12:00:00Z"
DECLARED = ("change", "new_policy", "changed_deal_ids", "change_description")


@pytest.fixture(scope="module")
def follow(tmp_path_factory):
    """One synthetic snapshot per scenario, shared and never edited."""
    root, made = tmp_path_factory.mktemp("snapshots"), {}

    def make(scenario):
        if scenario not in made:
            made[scenario] = root / scenario
            build(scenario, made[scenario])
        return made[scenario]

    return make


@pytest.fixture
def client(monkeypatch, tmp_path):
    for name in ("ACTION", "HEALTH", "WEB_STATE"):
        monkeypatch.setenv(f"EQT_{name}_DIR", str(tmp_path / name))
    monkeypatch.setattr(plans, "now", lambda: STAMP)
    with TestClient(app) as c:
        yield c


def command(client, plan, action, actor, reason=None, index=ANCHOR, **extra):
    res = client.post(f"/api/plans/{plan['id']}/commands", json=dict(
        action=action, actor=actor, request_id=uuid4().hex, version=plan["version"],
        task_id=plan["tasks"][index]["id"], reason=reason or f"{action} record", **extra))
    assert res.is_success, res.text
    plan.update(res.json())


def complete(client, plan, index=ANCHOR, effective=EFFECTIVE):
    """Take one task from draft, or reopened, to independently verified."""
    for action, actor in [("submit", "Anna"), ("approve", "Lead"), ("start", "Alex"),
                          ("report", "Alex"), ("evidence", "Alex"), ("review", "Rita"),
                          ("verify", "Rita")]:
        extra = {"effective_at": effective} if action == "report" and effective else {}
        command(client, plan, action, actor, f"{action} by {actor}", index, **extra)


def make_plan(client, verified=True, index=ANCHOR, effective=EFFECTIVE):
    data = client.get("/api/plans", params=dict(source="recorded", case_id=CASE)).json()
    plan = client.post("/api/plans", json=dict(
        **data["proposal"], source="recorded", case_id=CASE, revision=data["revision"],
        actor="Anna", request_id=uuid4().hex)).json()
    if verified:
        complete(client, plan, index, effective)
    return plan


def spec_body(plan, index=ANCHOR, without=(), **changes):
    body = dict(plan_id=plan["id"], task_id=plan["tasks"][index]["id"], attempt=1,
                case_revision=plan["revision"], target_deal_ids=list(TARGETS),
                effective_date="2026-04-01", effective_provenance="simulated",
                followup_days=90, change="final_sale_policy_correction", new_policy="refundable",
                change_description="Final Sale removed from the confirmed deals.",
                actor="Anna", request_id=uuid4().hex) | changes
    body.setdefault("changed_deal_ids", list(body["target_deal_ids"]))
    # Leave out declaration fields an earlier server does not know, so regressions run there too.
    return {k: v for k, v in body.items()
            if k not in without and (k in api.NewSpec.model_fields or k not in DECLARED)}


def make_spec(client, plan=None, **changes):
    res = client.post("/api/outcomes/specs", json=spec_body(plan or make_plan(client), **changes))
    assert res.is_success, res.text
    return res.json()


def register(directory, as_of, origin="synthetic"):
    row = snapshots.manifest(directory, as_of, origin, "Anna")
    with action_store.transaction(write=True) as con:
        return outcome_store.register(con, row)


def evaluate(client, spec, snapshot, status=200, **changes):
    body = dict(snapshot_id=snapshot, actor="Rita", request_id=uuid4().hex) | changes
    res = client.post(f"/api/outcomes/{spec['id']}/evaluate", json=body)
    assert res.status_code == status, res.text
    return res.json()


def copy_of(source, target):
    shutil.copytree(source, target)
    return target


def edit_csv(path, change):
    with path.open(newline="") as handle:
        reader = csv.DictReader(handle)
        fields, rows = reader.fieldnames, list(reader)
    change(rows)
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


# The method, without any API.

def test_intervals_have_known_values():
    assert outcomes.wilson(0, 10) == (0.0, pytest.approx(0.2775, abs=1e-4))
    assert outcomes.wilson(5, 10) == (pytest.approx(0.2366, abs=1e-4), pytest.approx(0.7634, abs=1e-4))
    # Newcombe (1998), method 10: 56/70 minus 48/80 has interval 0.0524 to 0.3339.
    step = outcomes.change((48, 80), (56, 70))
    assert (step["difference"], step["low"], step["high"]) == (
        pytest.approx(0.2), pytest.approx(0.0524, abs=1e-4), pytest.approx(0.3339, abs=1e-4))
    flat = dict(difference=0.0, low=0.0, high=0.0)
    assert outcomes.difference(step, flat) == {k: pytest.approx(v) for k, v in step.items()}
    both = outcomes.difference(step, step)
    assert both["difference"] == 0 and both["low"] == pytest.approx(-both["high"])


def test_reading_requires_the_interval_to_exclude_zero():
    read = lambda low, high: outcomes.reading(dict(low=low, high=high))
    assert read(-0.3, -0.1) == "improved" and read(0.1, 0.3) == "worsened"
    assert read(-0.1, 0.1) == read(0.0, 0.2) == read(-0.2, 0.0) == "inconclusive"


# The API journey.

def test_verified_task_accepts_confirmed_deals_and_held_deals_are_excluded(client):
    plan = make_plan(client)
    spec = make_spec(client, plan)
    assert spec["target_deal_ids"] == sorted(TARGETS)
    assert spec["comparison_deal_ids"] and spec["categories"] == ["Retail"]
    assert not set(HELD) & set(spec["comparison_deal_ids"] + spec["target_deal_ids"])
    assert not set(TARGETS) & set(spec["comparison_deal_ids"])
    assert spec["minimum_sample"] == 30 and spec["protocol_version"] == outcomes.PROTOCOL
    assert (spec["plan_id"], spec["task_id"], spec["attempt"]) == (
        plan["id"], plan["tasks"][ANCHOR]["id"], 1)
    assert spec["intervention_id"] and spec["repeats_intervention"] is False
    listed = client.get("/api/outcomes", params={"plan_id": plan["id"]}).json()
    assert [d["id"] for d in listed["deals"] if not d["selectable"]] == HELD
    assert listed["specs"][0]["synthetic"] is True
    for held in HELD:
        res = client.post("/api/outcomes/specs",
                          json=spec_body(plan, target_deal_ids=[TARGETS[0], held]))
        assert res.status_code == 409 and "held back" in res.json()["detail"]


def test_no_follow_up_is_pending_and_never_zero(client):
    plan = make_plan(client)
    make_spec(client, plan)
    item = client.get("/api/outcomes", params={"plan_id": plan["id"]}).json()["specs"][0]
    assert item["headline"]["verdict"] is None and item["measurements"] == []
    result = item["pending"]
    assert result["verdict"] == "pending" and result["ready_on"] == "2026-07-20"
    assert result["cells"] is result["metrics"] is result["configuration"] is None


def test_original_data_never_yields_an_outcome(client):
    spec = make_spec(client)
    baseline = spec["baseline_snapshot_id"]
    assert "baseline snapshot" in evaluate(client, spec, baseline, 409)["detail"]
    # Also when someone registers a byte-identical copy.
    listed = client.get("/api/snapshots").json()
    assert [(s["id"], s["origin"]) for s in listed] == [(baseline, "original")]
    assert all("path" not in s for s in listed)


@pytest.mark.parametrize("scenario,verdict", [
    ("improved", "improved"), ("unchanged", "inconclusive"), ("worsened", "worsened"),
    ("not_implemented", "not_observed"), ("immature", "pending"), ("insufficient", "insufficient")])
def test_synthetic_scenarios(client, follow, scenario, verdict):
    plan = make_plan(client)
    spec = make_spec(client, plan)
    snap = register(follow(scenario), AS_OF[scenario])
    saved = evaluate(client, spec, snap["id"])
    result = saved["result"]
    assert result["verdict"] == verdict
    assert saved["origin"] == "synthetic" and saved["snapshot_id"] == snap["id"]
    assert any("not real operational evidence" in line for line in result["limitations"])
    assert len(result["limitations"]) >= 4
    if verdict == "not_observed":
        assert result["configuration"]["final_sale_order_ids"] and result["cells"] is None
    elif verdict == "pending":
        assert result["cells"] is None and result["metrics"] is None
    else:
        primary, secondary = result["metrics"]
        assert (primary["role"], secondary["role"]) == ("primary", "secondary")
        assert result["configuration"]["status"] == "corrected"
        assert (primary["difference"] is None) == (verdict == "insufficient")
        for group in result["cells"].values():
            for cell in group.values():
                assert cell["orders"] == len(set(cell["order_ids"]))
                for key in ("refunded", "contacted"):
                    assert cell[key]["count"] == len(cell[key]["order_ids"])
                    assert set(cell[key]["order_ids"]) <= set(cell["order_ids"])


def test_numbers_match_the_snapshot_rows(client, follow):
    spec = make_spec(client)
    directory = follow("improved")
    result = evaluate(client, spec, register(directory, AS_OF["improved"])["id"])["result"]
    with (directory / "orders.csv").open(newline="") as handle:
        rows = [r for r in csv.DictReader(handle) if r["deal_id"] in TARGETS]
    before = [r for r in rows if r["order_date"] < "2026-04-01"]
    after = [r for r in rows if "2026-04-01" <= r["order_date"] <= "2026-06-29"]
    target = result["cells"]["target"]
    for name, expected in (("before", before), ("after", after)):
        assert sorted(r["order_id"] for r in expected) == target[name]["order_ids"]
        assert target[name]["refunded"]["count"] == sum(r["is_refunded"] == "True" for r in expected)
    assert target["before"]["orders"] == 62 and target["before"]["refunded"]["count"] == 6


def test_only_orders_in_the_locked_windows_are_counted(client, follow):
    spec = make_spec(client, followup_days=30)
    result = evaluate(client, spec, register(follow("improved"), AS_OF["improved"])["id"])["result"]
    assert spec["windows"]["followup_end"] == "2026-04-30"
    ids = result["cells"]["target"]["after"]["order_ids"]
    assert 30 <= len(ids) < 400


# Snapshot integrity.

def altered_amount(folder):
    edit_csv(folder / "orders.csv", lambda rows: rows[0].update(order_amount_usd="1.23"))


def altered_date(folder):
    edit_csv(folder / "orders.csv", lambda rows: rows[0].update(order_date="2025-10-02"
                                                                if rows[0]["order_date"] != "2025-10-02"
                                                                else "2025-10-03"))


def removed_order(folder):
    def drop(rows):
        used = {r["order_id"] for r in csv.DictReader((folder / "cs_contacts.csv").open(newline=""))}
        rows.remove(next(r for r in rows if r["order_id"] not in used))
    edit_csv(folder / "orders.csv", drop)


def backdated_order(folder):
    edit_csv(folder / "orders.csv",
             lambda rows: rows.append(dict(rows[0], order_id="O-BACKDATED")))


def removed_contact(folder):
    def drop(rows):
        used = {r["contact_id"] for r in csv.DictReader((folder / "escalations.csv").open(newline=""))}
        rows.remove(next(r for r in rows if r["contact_id"] not in used))
    edit_csv(folder / "cs_contacts.csv", drop)


def duplicate_id(folder):
    edit_csv(folder / "orders.csv", lambda rows: rows.append(dict(rows[-1])))


def orphan_reference(folder):
    edit_csv(folder / "cs_contacts.csv",
             lambda rows: rows.append(dict(rows[-1], contact_id="CT-ORPHAN", order_id="O-MISSING")))


def extra_column(folder):
    path = folder / "deals.csv"
    lines = path.read_text().splitlines()
    path.write_text("\n".join([lines[0] + ",extra"] + [line + ",1" for line in lines[1:]]) + "\n")


def missing_table(folder):
    (folder / "escalations.csv").unlink()


@pytest.mark.parametrize("damage,message", [
    (altered_amount, "order_amount_usd was rewritten"), (altered_date, "order_date was rewritten"),
    (removed_order, "dropped rows"), (backdated_order, "backdated"), (removed_contact, "dropped rows"),
    (duplicate_id, "duplicate order_id"), (orphan_reference, "missing orders row"),
    (extra_column, "columns or types"), (missing_table, "missing escalations.csv")])
def test_snapshot_rejection(follow, tmp_path, damage, message):
    folder = copy_of(follow("unchanged"), tmp_path / "bad")
    damage(folder)
    with pytest.raises(snapshots.SnapshotError, match=message):
        snapshots.manifest(folder, AS_OF["unchanged"], "synthetic", "Anna")


def test_registration_rules(client, follow, tmp_path):
    good = follow("unchanged")
    with pytest.raises(snapshots.SnapshotError, match="marked synthetic"):
        snapshots.manifest(good, AS_OF["unchanged"], "original", "Anna")
    with pytest.raises(snapshots.SnapshotError, match="after its as-of date"):
        snapshots.manifest(good, date(2026, 5, 1), "synthetic", "Anna")
    first = register(good, AS_OF["unchanged"])
    assert register(good, AS_OF["unchanged"])["registered_at"] == first["registered_at"]
    with pytest.raises(Exception, match="already registered"):
        register(good, date(2026, 8, 31))
    snapshots.main(["register", str(good), "--as-of", "2026-07-31", "--by", "Anna"])
    with pytest.raises(SystemExit, match="Not registered"):
        snapshots.main(["register", str(tmp_path / "nowhere"), "--as-of", "2026-07-31", "--by", "A"])
    with action_store.transaction(write=True) as con, pytest.raises(Exception, match="append-only"):
        con.execute("DELETE FROM snapshots")


def test_digest_mismatch_after_registration(client, follow, tmp_path):
    spec = make_spec(client)
    folder = copy_of(follow("improved"), tmp_path / "moved")
    snap = register(folder, AS_OF["improved"])
    with (folder / "orders.csv").open("a") as handle:
        handle.write("\n")
    detail = evaluate(client, spec, snap["id"], 409)["detail"]
    assert "digest" in detail and str(folder) not in detail
    shutil.rmtree(folder)
    detail = evaluate(client, spec, snap["id"], 409)["detail"]
    assert str(folder) not in detail


def test_unverified_task_and_out_of_scope_targets(client):
    plan = make_plan(client, verified=False)
    res = client.post("/api/outcomes/specs", json=spec_body(plan))
    assert res.status_code == 409 and "verified" in res.json()["detail"]
    for action, actor in [("submit", "Anna"), ("approve", "Lead")]:
        command(client, plan, action, actor)
    assert client.post("/api/outcomes/specs", json=spec_body(plan)).status_code == 409


def test_request_validation(client):
    plan = make_plan(client)
    post = lambda **kw: client.post("/api/outcomes/specs", json=spec_body(plan, **kw))
    assert post(target_deal_ids=["D-00000000"]).status_code == 409
    assert post(target_deal_ids=[TARGETS[0], TARGETS[0]]).status_code == 409
    assert post(target_deal_ids=[]).status_code == 422
    assert post(effective_date="2026-04-02").status_code == 409
    assert post(effective_provenance="recorded").status_code == 409
    assert post(followup_days=10).status_code == 422
    assert post(attempt=2).status_code == 409
    assert post(minimum_sample=1).status_code == 422
    assert post(path="/etc").status_code == 422
    assert post(plan_id="missing").status_code == 404
    assert client.get("/api/outcomes", params={"plan_id": "missing"}).status_code == 404


def test_health_plans_are_not_measured(client):
    assert client.post("/api/health/M-13A2D4C5/case").is_success
    case = "QC-HEALTH-01-M-13A2D4C5"
    data = client.get("/api/plans", params=dict(source="health", case_id=case)).json()
    plan = client.post("/api/plans", json=dict(
        **data["proposal"], source="health", case_id=case, revision=data["revision"],
        actor="Anna", request_id=uuid4().hex)).json()
    listed = client.get("/api/outcomes", params={"plan_id": plan["id"]}).json()
    assert listed["eligible"] is False and listed["specs"] == []
    assert client.post("/api/outcomes/specs", json=spec_body(plan)).status_code == 409


def test_stale_revision_and_reopened_task(client, follow, monkeypatch):
    plan = make_plan(client)
    assert client.post("/api/outcomes/specs",
                       json=spec_body(plan, case_revision="old")).status_code == 409
    spec = make_spec(client, plan)
    snap = register(follow("improved"), AS_OF["improved"])
    with monkeypatch.context() as patch:
        real = plans.resolve
        patch.setattr(api.plans, "resolve", lambda *a: (real(*a)[0], "changed"))
        assert "revision" in evaluate(client, spec, snap["id"], 409)["detail"]
    work = {k: plan["tasks"][ANCHOR][k] for k in ("title", "description", "owner", "criterion", "priority")}
    res = client.post(f"/api/plans/{plan['id']}/commands", json=dict(
        action="reopen", actor="Lead", request_id=uuid4().hex, version=plan["version"],
        task_id=plan["tasks"][ANCHOR]["id"], reason="Check again",
        task=work | {"due_at": (STAMP + timedelta(days=3)).isoformat()}))
    assert res.is_success, res.text
    assert "verified" in evaluate(client, spec, snap["id"], 409)["detail"]
    listed = client.get("/api/outcomes", params={"plan_id": plan["id"]}).json()
    assert listed["specs"][0]["status"] == "superseded_attempt"


def test_simulated_date_needs_synthetic_data(client, follow, tmp_path):
    folder = copy_of(follow("improved"), tmp_path / "unmarked")
    (folder / snapshots.MARKER).unlink()
    spec = make_spec(client)
    with pytest.raises(snapshots.SnapshotError, match="configured dataset directory"):
        register(folder, AS_OF["improved"], origin="original")
    assert evaluate(client, spec, "unknown", 404)


def test_retries_are_idempotent_and_specs_are_visibly_new(client, follow):
    plan = make_plan(client)
    body = spec_body(plan)
    first = client.post("/api/outcomes/specs", json=body).json()
    assert client.post("/api/outcomes/specs", json=body).json() == first
    assert first["after_results"] is False
    changed = client.post("/api/outcomes/specs", json=body | {"followup_days": 60})
    assert changed.status_code == 409
    snap = register(follow("improved"), AS_OF["improved"])
    once = evaluate(client, first, snap["id"], request_id="same")
    assert evaluate(client, first, snap["id"], request_id="same") == once
    evaluate(client, first, snap["id"], 409, request_id="same", actor="Else")
    assert "already evaluated" in evaluate(client, first, snap["id"], 409)["detail"]
    assert evaluate(client, first, snap["id"], 409, request_id=body["request_id"])
    assert make_spec(client, plan, followup_days=60)["after_results"] is True
    listed = client.get("/api/outcomes", params={"plan_id": plan["id"]}).json()
    assert [len(s["measurements"]) for s in listed["specs"]] == [1, 0]


def test_failed_writes_roll_back(client, follow, monkeypatch):
    plan = make_plan(client)
    real_spec, real_measurement = outcome_store.add_spec, outcome_store.add_measurement

    def explode(real):
        def wrapper(*args):
            real(*args)
            raise ValueError("after insert")
        return wrapper

    with monkeypatch.context() as patch:
        patch.setattr(api.store, "add_spec", explode(real_spec))
        assert client.post("/api/outcomes/specs", json=spec_body(plan)).status_code == 503
    with action_store.transaction() as con:
        assert outcome_store.specs(con, plan["id"]) == [] == outcome_store.snapshots(con)
    spec = make_spec(client, plan)
    snap = register(follow("improved"), AS_OF["improved"])
    with monkeypatch.context() as patch:
        patch.setattr(api.store, "add_measurement", explode(real_measurement))
        evaluate(client, spec, snap["id"], 503)
    with action_store.transaction() as con:
        assert outcome_store.measurements(con, spec["id"]) == []


def test_measurement_leaves_source_files_and_plans_unchanged(client, follow):
    def stamp():
        files = [*sorted((ROOT / "dataset").glob("*.csv")), *sorted(artifacts.run_dir().rglob("*"))]
        return {str(p): p.read_bytes() for p in files if p.is_file()}

    plan = make_plan(client)
    before, saved = stamp(), client.get(f"/api/plans/{plan['id']}").json()
    spec = make_spec(client, plan)
    evaluate(client, spec, register(follow("improved"), AS_OF["improved"])["id"])
    assert stamp() == before
    assert client.get(f"/api/plans/{plan['id']}").json() == saved


def test_identical_copy_of_the_original_cannot_become_a_follow_up(client, tmp_path):
    spec = make_spec(client)
    folder = copy_of(ROOT / "dataset", tmp_path / "copy")
    with pytest.raises(Exception, match="already registered"):
        register(folder, date(2026, 7, 31), origin="synthetic")
    listed = client.get("/api/outcomes", params={"plan_id": spec["plan_id"]}).json()
    assert listed["specs"][0]["pending"]["verdict"] == "pending"


def test_changed_comparison_deals_leave_both_windows(client, follow, tmp_path):
    spec = make_spec(client)
    moved = spec["comparison_deal_ids"][0]
    folder = copy_of(follow("unchanged"), tmp_path / "moved")
    edit_csv(folder / "orders.csv", lambda rows: [
        r.update(sale_policy="refundable", is_final_sale_misconfigured="False")
        for r in rows if r["deal_id"] == moved and r["order_id"].startswith("O-SYN")])
    result = evaluate(client, spec, register(folder, AS_OF["unchanged"])["id"])["result"]
    assert result["dropped_comparison_deal_ids"] == [moved]
    with (folder / "orders.csv").open(newline="") as handle:
        theirs = {r["order_id"] for r in csv.DictReader(handle) if r["deal_id"] == moved}
    assert not theirs & {i for c in result["cells"]["comparison"].values() for i in c["order_ids"]}


def test_original_location_is_not_part_of_its_identity(client, monkeypatch, tmp_path):
    first = make_spec(client)
    moved = copy_of(ROOT / "dataset", tmp_path / "relocated")
    monkeypatch.setenv("EQT_DATASET_DIR", str(moved))
    second = make_spec(client, followup_days=60, plan=client.get(
        f"/api/plans/{first['plan_id']}").json()["plan"])
    assert second["baseline_snapshot_id"] == first["baseline_snapshot_id"]
    with action_store.transaction() as con:
        assert [s["path"] for s in outcome_store.snapshots(con)] == ["dataset"]
