"""CP9: one case from detection to a measured result, over HTTP, on synthetic data."""
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

from eqt.api import journey

from scripts.demo_workspace import FOLDERS, prepare
from scripts.make_followup_snapshot import TARGETS
from tests.test_outcomes import CASE, EFFECTIVE, HELD, STAMP, client, command, make_spec  # noqa: F401


def file(client):
    return client.get(f"/api/cases/{CASE}/file").json()


def next_step(client):
    return file(client)["journey"]["next"]["key"]


def row(client):
    return next(r for r in client.get("/api/overview").json()["queue"] if r["case_id"] == CASE)


def to_reply(client):
    assert client.post("/api/walkthrough", json={"simulated": True}).is_success
    assert next_step(client) == "decide"
    assert client.post(f"/api/cases/{CASE}/decision",
                       json={"approve": True, "by": "Dana"}).is_success
    assert next_step(client) == "reply"
    assert client.post(f"/api/cases/{CASE}/reply", json={"simulated": True}).is_success


def correct(client):
    """The three steps of the case page, through the ordinary plan commands."""
    story = file(client)["journey"]
    template = story["correction"]
    assert template["deals"] == list(TARGETS)
    revision = client.get("/api/plans", params=dict(source="walkthrough", case_id=CASE)).json()["revision"]
    due = (STAMP + timedelta(hours=template["hours"])).isoformat()
    plan = client.post("/api/plans", json=dict(
        source="walkthrough", case_id=CASE, revision=revision, plan=template["plan"],
        tasks=[template["task"] | {"due_at": due}], actor="Lena", request_id=uuid4().hex)).json()
    for action, actor in [("submit", "Lena"), ("approve", "Lena")]:
        command(client, plan, action, actor, index=0)
    assert next_step(client) == "record"
    for action, actor in [("start", "Alex"), ("report", "Alex"), ("evidence", "Alex")]:
        extra = {"effective_at": EFFECTIVE} if action == "report" else {}
        command(client, plan, action, actor, f"{action} by Alex", 0, **extra)
    assert next_step(client) == "verify"
    own = client.post(f"/api/plans/{plan['id']}/commands", json=dict(
        action="review", actor="alex", reason="Checked.", task_id=plan["tasks"][0]["id"],
        version=plan["version"], request_id=uuid4().hex))
    assert own.status_code == 409
    for action in ("review", "verify"):
        command(client, plan, action, "Rita", f"{action} by Rita", 0)
    assert next_step(client) == "specify"
    return plan


def follow(client, spec, scenario="improved", status=200):
    res = client.post(f"/api/outcomes/{spec['id']}/followup",
                      json=dict(scenario=scenario, actor="Rita", request_id=uuid4().hex))
    assert res.status_code == status, res.text
    return res.json()


def test_walkthrough_reaches_a_measured_result(client):
    to_reply(client)
    plan = correct(client)
    spec = make_spec(client, plan, index=0)
    assert next_step(client) == "followup"
    assert row(client)["measured"] is None
    before = file(client)["case"]

    assert follow(client, spec)["result"]["verdict"] == "improved"

    data = file(client)
    measured = data["journey"]["measured"]
    assert (measured["verdict"], measured["synthetic"], measured["deals"], measured["open"]) == \
        ("improved", True, 5, 3)
    assert next_step(client) == "done" and all(s["done"] for s in data["journey"]["stages"])
    assert row(client)["measured"]["verdict"] == "improved"
    checks = client.get("/api/overview").json()["verification"]
    assert (checks["measured"], checks["outcome_pending"]) == (1, 8)
    # Reported beside the case, which stays as it was: three deals open, plan still current.
    assert data["case"] == before and data["case"]["status"] == "partially_remediated"
    assert data["remaining"] == HELD
    listed = client.get("/api/plans", params=dict(source="walkthrough", case_id=CASE)).json()
    assert [p["current"] for p in listed["plans"]] == [True]


def test_leaving_or_restarting_the_walkthrough_drops_the_result_from_view(client):
    to_reply(client)
    plan = correct(client)
    follow(client, make_spec(client, plan, index=0))

    assert client.post("/api/walkthrough", json={"simulated": True}).is_success
    assert file(client)["journey"]["measured"] is None and row(client)["measured"] is None
    kept = client.get("/api/outcomes", params={"plan_id": plan["id"]}).json()
    assert [s["status"] for s in kept["specs"]] == ["source_changed"]
    assert client.delete("/api/walkthrough").is_success
    assert row(client)["measured"] is None and next_step(client) == "start"


def test_recorded_results_still_need_a_snapshot_from_the_command_line(client):
    spec = make_spec(client)
    follow(client, spec, status=409)
    assert client.get("/api/snapshots").json()[0]["origin"] == "original"


def test_each_step_has_an_owner_and_reads_back_what_was_done(client):
    def turn():
        story = file(client)["journey"]
        return (story["next"]["role"],
                [(c["role"], c["did"]) for c in story["completed"]])

    assert turn()[0] is None  # recorded view: nothing is assigned
    client.post("/api/walkthrough", json={"simulated": True})
    assert turn() == ("manager", [])
    client.post(f"/api/cases/{CASE}/decision", json={"approve": True, "by": "Dana"})
    assert turn() == ("analyst", [("manager", "You approved the correction")])
    client.post(f"/api/cases/{CASE}/reply", json={"simulated": True})
    assert turn()[0] == "analyst"  # the analyst submits; someone else approves
    plan = correct(client)
    assert turn()[0] == "analyst"
    assert [c[0] for c in turn()[1]] == ["manager", "analyst", "manager", "analyst", "reviewer"]
    follow(client, make_spec(client, plan, index=0))
    owner, done = turn()
    assert owner is None and done[-1] == ("analyst", "You ran the synthetic follow-up")


def test_followup_accepts_only_a_named_scenario(client):
    to_reply(client)
    plan = correct(client)
    spec = make_spec(client, plan, index=0)
    follow(client, spec, scenario="/etc", status=422)
    assert client.post(f"/api/outcomes/{spec['id']}/followup", json=dict(
        scenario="improved", path="/etc", actor="a", request_id="x")).status_code == 422


def test_operations_shows_the_exchange_held_on_the_case(client):
    to_reply(client)
    [thread] = client.get("/api/operations").json()
    assert (thread["source"], thread["case_id"]) == ("walkthrough", CASE)
    assert [m["direction"] for m in thread["case_messages"]] == ["outbound", "inbound", "outbound"]
    # Read from the case's own files: nothing was copied into the conversation.
    assert thread["messages"] == [] and thread["version"] == 0


def test_each_demo_workspace_is_new_and_nothing_is_removed(tmp_path, monkeypatch):
    for variable in FOLDERS:
        monkeypatch.setenv(variable, "unset")
    first = prepare(base=tmp_path)
    (first / "web" / "kept").write_text("earlier demo")
    second = prepare(base=tmp_path)
    assert first != second and (first / "web" / "kept").read_text() == "earlier demo"
    assert prepare(reopen=first) == first


def owners(client):
    return [(i["role"], i["title"]) for i in client.get("/api/team").json()["items"]
            if i["case_id"] == CASE]


def timeline(client):
    return file(client)["journey"]["timeline"]


def test_each_person_sees_only_work_the_records_give_them(client):
    assert owners(client) == []  # saved run: nothing is assigned on the demo case
    saved = client.get("/api/team").json()["items"]
    assert saved and all(i["role"] == "manager" and not i["here"] for i in saved)
    client.post("/api/walkthrough", json={"simulated": True})
    assert owners(client) == [("manager", "Decide on the recommended action")]
    client.post(f"/api/cases/{CASE}/decision", json={"approve": True, "by": "Dana (Operations Manager)"})
    assert owners(client) == [("analyst", "Read the merchant's reply")]
    client.post(f"/api/cases/{CASE}/reply", json={"simulated": True, "by": "Alex (Quality Analyst)"})
    assert owners(client) == [("analyst", "Submit the correction task")]
    plan = correct(client)
    assert owners(client) == [("analyst", "Set up the measurement")]  # nothing left over, nothing twice
    follow(client, make_spec(client, plan, index=0))
    assert owners(client) == []
    assert [s["state"] for s in file(client)["journey"]["steps"]] == ["done"] * 8


def test_activity_shows_only_what_was_saved(client):
    assert [e["at"] for e in timeline(client)] == [""] * len(timeline(client))  # no invented times
    client.post("/api/walkthrough", json={"simulated": True})
    assert [e["did"] for e in timeline(client)] == ["Detected the issue"]
    client.post(f"/api/cases/{CASE}/decision", json={"approve": True, "by": "Dana (Operations Manager)"})
    client.post(f"/api/cases/{CASE}/reply", json={"simulated": True, "by": "Alex (Quality Analyst)"})
    correct(client)
    entries = timeline(client)[1:]
    assert [(e["role"], e["did"]) for e in entries[:2]] == [
        ("manager", "Approved the correction"), ("analyst", "Processed the merchant's reply")]
    assert all(e["at"] for e in entries)
    assert [e["did"] for e in entries[2:]] == ["Approved the correction task", "Recorded the correction",
                                               "Added evidence", "Verified the correction"]


def note(client, text, request_id, case_id=CASE):
    return client.post(f"/api/cases/{case_id}/notes", json=dict(
        by="Alex (Quality Analyst)", text=text, request_id=request_id))


def test_internal_notes_stay_internal_and_leave_with_the_walkthrough(client):
    assert note(client, "hello", "n0").status_code == 409  # the saved run is read only
    client.post("/api/walkthrough", json={"simulated": True})
    before = file(client)
    assert note(client, "@Rita please look at the ticket, cc @nobody", "n1").is_success
    assert note(client, "@Rita please look at the ticket, cc @nobody", "n1").is_success  # retry
    after = file(client)
    [saved] = [e for e in after["journey"]["timeline"] if e["kind"] == "note"]
    assert (saved["who"], saved["mentions"]) == ("Alex", ["reviewer"])
    assert after["case"] == before["case"] and after["emails"] == before["emails"]
    assert note(client, "   ", "n2").status_code == 422
    assert note(client, "x", "n3", "QC-NOPE").status_code == 404
    client.post("/api/walkthrough", json={"simulated": True})
    assert [e for e in timeline(client) if e["kind"] == "note"] == []


def test_a_returned_correction_goes_back_to_the_analyst(client):
    to_reply(client)
    story = file(client)["journey"]
    template = story["correction"]
    revision = client.get("/api/plans", params=dict(source="walkthrough", case_id=CASE)).json()["revision"]
    due = (STAMP + timedelta(hours=template["hours"])).isoformat()
    plan = client.post("/api/plans", json=dict(
        source="walkthrough", case_id=CASE, revision=revision, plan=template["plan"],
        tasks=[template["task"] | {"due_at": due}], actor="Dana", request_id=uuid4().hex)).json()
    for action, actor in [("submit", "Dana"), ("approve", "Dana"), ("start", "Alex"), ("report", "Alex"),
                          ("evidence", "Alex"), ("fail", "Rita")]:
        extra = {"effective_at": EFFECTIVE} if action == "report" else {}
        command(client, plan, action, actor, f"{action} by {actor}", 0, **extra)
    assert owners(client) == [("analyst", "Redo the returned correction")]
    assert file(client)["journey"]["timeline"][-1]["did"] == "Returned the correction"


def stages(client):
    return {s["key"]: (s["state"], s["role"]) for s in file(client)["journey"]["stages"]}


def states(client):
    return [state for state, _ in stages(client).values()]


def test_five_stages_follow_the_saved_records(client):
    # The saved run: the decision exists, no cause is established and nothing is verified.
    assert states(client) == ["done", "inconclusive", "done", "not_started", "not_started"]
    client.post("/api/walkthrough", json={"simulated": True})
    assert states(client) == ["done", "inconclusive", "active", "not_started", "not_started"]
    assert stages(client)["decide"] == ("active", "manager")
    client.post(f"/api/cases/{CASE}/decision", json={"approve": True, "by": "Dana"})
    assert stages(client)["correct"] == ("active", "analyst")
    client.post(f"/api/cases/{CASE}/reply", json={"simulated": True})
    assert stages(client)["correct"] == ("active", "analyst")
    plan = correct(client)
    assert states(client) == ["done", "inconclusive", "done", "done", "active"]
    follow(client, make_spec(client, plan, index=0))
    data = file(client)
    assert stages(client)["measure"][0] == "done"
    # Every displayed step can be finished and the case still is not resolved.
    assert data["case"]["status"] == "partially_remediated" and data["remaining"] == HELD


def test_a_rejected_decision_blocks_what_depends_on_it(client):
    client.post("/api/walkthrough", json={"simulated": True})
    client.post(f"/api/cases/{CASE}/decision", json={"approve": False, "by": "Dana"})
    assert states(client) == ["done", "inconclusive", "done", "blocked", "blocked"]


def test_an_unchanged_follow_up_is_inconclusive_not_completed(client):
    to_reply(client)
    plan = correct(client)
    follow(client, make_spec(client, plan, index=0), scenario="unchanged")
    assert stages(client)["measure"][0] == "inconclusive"


def test_a_returned_correction_blocks_then_needs_fresh_approval(client):
    to_reply(client)
    template = file(client)["journey"]["correction"]
    revision = client.get("/api/plans", params=dict(source="walkthrough", case_id=CASE)).json()["revision"]
    due = (STAMP + timedelta(hours=template["hours"])).isoformat()
    work = template["task"] | {"due_at": due}
    plan = client.post("/api/plans", json=dict(
        source="walkthrough", case_id=CASE, revision=revision, plan=template["plan"],
        tasks=[work], actor="Dana", request_id=uuid4().hex)).json()

    def run(*steps):
        for action, actor in steps:
            extra = {"effective_at": EFFECTIVE} if action == "report" else {}
            command(client, plan, action, actor, f"{action} {uuid4().hex[:6]} by {actor}", 0, **extra)

    run(("submit", "Dana"), ("approve", "Dana"), ("start", "Alex"), ("report", "Alex"),
        ("evidence", "Alex"), ("fail", "Rita"))
    assert stages(client)["correct"] == ("blocked", "analyst")
    assert file(client)["journey"]["next"]["key"] == "redo"
    # The card's one-field reopen: the ordinary command with the task as it was.
    command(client, plan, "reopen", "Alex", "Attach both listing views", 0, task=work)
    assert stages(client)["correct"] == ("active", "analyst")  # to be submitted again
    assert file(client)["journey"]["completed"][-1]["did"] == "You reopened the correction"
    record = file(client)["journey"]["record"]
    assert (record["task"]["attempt"], record["task"]["evidence"]) == (2, "")
    assert [r["by"] for r in record["returned"]] == ["Rita"]
    run(("submit", "Dana"), ("approve", "Dana"), ("start", "Alex"), ("report", "Alex"),
        ("evidence", "Alex"), ("review", "Rita"), ("verify", "Rita"))
    assert stages(client)["correct"][0] == "done"


def test_each_verdict_maps_to_an_honest_stage_state():
    case = dict(approval=dict(decision="approved"), hypotheses=[dict(verdict="inconclusive")])
    task = SimpleNamespace(status="verified", effective_at=STAMP)

    def measure(verdict):
        return journey._stages("walkthrough", case, task, dict(verdict=verdict), dict(role=None))[4]["state"]

    assert {v: measure(v) for v in ("improved", "worsened", "pending")} == {
        "improved": "done", "worsened": "done", "pending": "active"}
    assert {measure(v) for v in ("inconclusive", "insufficient", "unknown", "not_observed",
                                 "conflicting", "indeterminate")} == {"inconclusive"}


# --- the three acceptance defects

def test_a_rejected_task_is_never_shown_as_approved(client):
    to_reply(client)
    template = file(client)["journey"]["correction"]
    revision = client.get("/api/plans", params=dict(source="walkthrough", case_id=CASE)).json()["revision"]
    plan = client.post("/api/plans", json=dict(
        source="walkthrough", case_id=CASE, revision=revision, plan=template["plan"], actor="Alex",
        tasks=[template["task"] | {"due_at": (STAMP + timedelta(hours=72)).isoformat()}],
        request_id=uuid4().hex)).json()
    for action, actor in [("submit", "Alex"), ("reject", "Dana")]:
        command(client, plan, action, actor, f"{action} by {actor}", 0)
    story = file(client)["journey"]
    assert (story["record"]["task"]["approved_by"], story["record"]["task"]["rejected_by"]) == ("", "Dana")
    assert story["record"]["rejected"]["reason"] == "reject by Dana"
    assert (story["next"]["key"], story["next"]["role"]) == ("redo", "analyst")
    assert stages(client)["correct"] == ("blocked", "analyst")
    states = {s["key"]: s["state"] for s in story["steps"]}
    assert states["approve_task"] == "later" and states["submit_task"] == "now"
    said = [c["did"] for c in story["completed"]]
    assert "You rejected the correction task" in said and "You approved the correction task" not in said


def test_open_deals_come_from_the_case_not_from_what_was_measured():
    case = dict(breach=dict(breaching_ids=list("abcdefgh")), verification=dict(remaining_breaches=3))
    assert journey.still_open(case) == 3  # even if only two of the five corrected deals were measured
    assert journey.still_open(dict(case, verification=dict(remaining_breaches=None))) == 8
    assert journey.still_open(dict(case, verification=dict(remaining_breaches=0))) == 0


def test_a_pending_measurement_is_not_completed_work():
    case = dict(status="partially_remediated", history=["reply read: x"], approval=dict(decision="approved", deal_ids=["a"]),
                hypotheses=[], breach=dict(breaching_ids=["a"]), verification=dict(remaining_breaches=0))
    task = SimpleNamespace(status="verified", effective_at=STAMP)
    pending = dict(verdict="pending", deals=1, open=0, label="Pending", synthetic=True)
    step = journey._next("walkthrough", case, task, pending, True)
    assert step["key"] == "followup" and "pending" in step["detail"]
    measure = journey._stages("walkthrough", case, task, pending, step)[4]
    assert (measure["state"], measure["done"]) == ("active", False)
    assert journey._steps(case, task, True, pending, step["key"])[-1]["state"] == "now"
    assert all("follow-up" not in c["did"] for c in journey._completed(case, [], None, "plan", pending))
    assert journey._next("walkthrough", case, task, dict(pending, verdict="improved"), True)["key"] == "done"
