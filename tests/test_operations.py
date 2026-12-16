"""Offline examples using the synthetic health case and isolated stores."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from eqt.agents.reply_reader import operations_reading
from eqt.api import plans, workspace
from eqt.api.main import app
from eqt.quality import action_store

URL = "/api/operations"
MID = "M-13A2D4C5"
REF = dict(source="health", case_id="QC-HEALTH-01-" + MID)
NOW = datetime(2026, 12, 14, tzinfo=timezone.utc)


@pytest.fixture
def client(tmp_path, monkeypatch):
    for name in ("ACTION", "HEALTH", "WEB_STATE"):
        monkeypatch.setenv(f"EQT_{name}_DIR", str(tmp_path / name))
    monkeypatch.setattr(plans, "now", lambda: NOW)
    with TestClient(app) as c:
        assert c.post("/api/health/" + MID + "/case").is_success
        yield c


def get(c):
    return c.get(URL, params=REF).json()[0]


def run(c, action, target=None, status=200, **extra):
    d = get(c)
    body = dict(**REF, actor="Pat", reason=action + " record", request_id=uuid4().hex,
                version=d["version"], revision=d["revision"], target=target, action=action)
    body.update(extra)
    response = c.post(URL, json=body)
    assert response.status_code == status, response.text
    return response.json()


def receive(c, body, parent=None):
    msg = run(c, "receive", parent, subject="Re: review", body=body)["messages"][-1]
    assert msg["body"] == body
    return run(c, "process", msg["id"])


def test_full_health_journey(client):
    c = client
    before = c.get("/api/catalog").json()
    proposal = c.get("/api/plans", params=REF).json()
    p = c.post("/api/plans", json=dict(**REF, actor="Pat", request_id="first",
               revision=proposal["revision"], **proposal["proposal"])).json()
    task = p["tasks"][0]["id"]
    msg = run(c, "draft", kind="initial", plan_id=p["id"])["messages"][0]
    assert p["objective"] in msg["body"] and MID in msg["body"]
    for action in ("submit", "approve", "dispatch"):
        d = run(c, action, msg["id"])
    assert d["outbox"][0]["simulated"] and d["outbox"][0]["body"] == msg["body"]
    body = "  We will send the affected order records by 2026-12-16.\n"
    d = receive(c, body, msg["id"])
    key = d["commitments"][0]["id"]
    assert d["commitments"][0]["status"] == "pending"
    run(c, "deliver", key, status=409)
    run(c, "confirm", key)
    run(c, "link", key, task_id="other", plan_id=p["id"], status=409)
    run(c, "link", key, task_id=task, plan_id=p["id"])
    assert "Due soon" in get(c)["flags"][key]
    assert "Task date differs" in get(c)["flags"][key]
    run(c, "verify", key, status=409)
    run(c, "deliver", key, reason="Synthetic order list A")
    run(c, "verify", key, actor="Sam", status=409)
    assert get(c)["plans"][0]["tasks"][0]["status"] == "draft"
    for action in ("submit", "approve", "start", "report", "evidence", "review", "verify"):
        res = c.post("/api/plans/" + p["id"] + "/commands", json=dict(
            actor="Sam" if action in ("review", "verify") else "Pat", action=action,
            version=p["version"], request_id=uuid4().hex, task_id=task, reason=action + " checked"))
        assert res.is_success, res.text
        p = res.json()
    run(c, "verify", key, actor=" pat ", status=409)
    verified = run(c, "verify", key, actor="Sam", reason="Reconciled order IDs")
    assert verified["commitments"][0]["status"] == "verified"
    reopened = run(c, "reopen", key)
    assert reopened["commitments"][0]["evidence"] is None
    assert c.get(URL + "/" + verified["id"], params={"version": verified["version"]}).json() == verified
    assert len(reopened["events"]) == reopened["version"]
    assert c.get("/api/catalog").json() == before


def test_ambiguous_and_internal_reminder(client, monkeypatch):
    c = client
    d = receive(c, "We will look into it.")
    assert not d["commitments"]
    m = d["messages"][0]
    assert "uncertain" in m["reading"][0]["tags"] and m["reading"][0]["due"] is None
    kw = dict(reminder="2026-12-14", owner="Lee", reason="Clarify scope")
    r = run(c, "schedule", m["id"], **kw)["reminders"][0]
    run(c, "schedule", m["id"], status=409, **kw)
    assert "Due today" in get(c)["flags"][r["id"]]
    monkeypatch.setattr(plans, "now", lambda: NOW + timedelta(days=1))
    assert "Overdue follow-up" in get(c)["flags"][r["id"]]
    run(c, "escalate", r["id"])
    run(c, "complete", r["id"])
    assert r["id"] not in get(c)["flags"]


@pytest.mark.parametrize("body", [
    "We will not fix this.", "We refuse.", "We will fix this if possible.",
    "We will update it by 2026-12-15 or 2026-12-17.", "Can we change it?",
    "We will correct this by 2026-02-31.", "We disagree because it is incorrect.",
])
def test_review_only(body):
    assert not any(row["candidate"] for row in operations_reading(body))


def test_deadlines_review_and_withdrawal(client, monkeypatch):
    c = client
    d = receive(c, "We will investigate. We will fix A by 2026-12-14. We will fix B by 2026-12-14.")
    a, b, z = [p["id"] for p in d["commitments"]]
    assert d["commitments"][0]["due"] is None
    for key in (a, b, z):
        run(c, "confirm", key)
    assert "Missed date" not in get(c)["flags"][b]
    monkeypatch.setattr(plans, "now", lambda: NOW + timedelta(days=1))
    assert "Repeated misses" in get(c)["flags"][b]
    assert get(c)["flags"][a] == ["Missing evidence"]
    e = run(c, "escalate", b)["escalations"][0]
    run(c, "escalate", b, status=409)
    run(c, "review", e["id"])
    run(c, "dispute", a)
    assert "Disputed" in get(c)["flags"][a]
    run(c, "withdraw", a)
    assert get(c)["commitments"][0]["status"] == "withdrawn"
    other = receive(c, "We will fix B by 2026-12-14.")["commitments"][-1]
    run(c, "confirm", other["id"], status=409)
    run(c, "dismiss", other["id"])


def test_gate_and_concurrency(client, monkeypatch):
    c = client
    assert c.get(URL).json() == [] and not action_store.path().exists()
    msg = run(c, "draft", kind="initial", request_id="one")
    assert run(c, "draft", version=0, kind="initial", request_id="one") == msg
    run(c, "draft", version=0, kind="initial", status=409)
    key = msg["messages"][0]["id"]
    run(c, "dispatch", key, status=409)
    run(c, "submit", key)
    with monkeypatch.context() as mp:
        mp.setattr(workspace, "ROLE", "viewer")
        run(c, "approve", key, status=409)
    run(c, "approve", key)
    edit = run(c, "edit", key, subject="New", body="New text")
    assert not edit["messages"][0]["approval"]
    run(c, "dispatch", key, status=409)
    run(c, "submit", key)
    run(c, "reject", key)
    run(c, "dispatch", key, status=409)
    assert not get(c)["outbox"]
    run(c, "draft", kind="missed", status=409)
    run(c, "draft", kind="initial", revision="obsolete", status=409)


def test_recorded_and_walkthrough_are_separate(client):
    c = client
    case = "QC-CATALOG-01-M-928E726A"
    for source in ("recorded", "walkthrough"):
        if source == "walkthrough":
            assert c.post("/api/walkthrough", json={"simulated": True}).is_success
        ref = dict(source=source, case_id=case)
        d = c.get(URL, params=ref).json()[0]
        req = dict(**ref, revision=d["revision"], version=0, action="draft", kind="initial",
                   actor="Lee", reason="Review", request_id=source)
        assert c.post(URL, json=req).json()["id"] == d["id"]
    assert c.post("/api/walkthrough", json={"simulated": True}).is_success
    assert c.post(URL, json=req).status_code == 409
    assert [t["current"] for t in c.get(URL).json()] == [False, True]


def test_reply_review_and_unlinked_verification(client):
    c = client
    d = receive(c, "We will investigate. Can you clarify?")
    key = d["messages"][0]["id"]
    run(c, "acknowledge", key, reason="Ask for scope and timing")
    run(c, "acknowledge", key, status=409)
    promise = d["commitments"][0]["id"]
    run(c, "confirm", promise)
    run(c, "deliver", promise, reason=d["messages"][0]["body"], status=409)
    run(c, "deliver", promise, reason="Investigation report A")
    checked = run(c, "verify", promise, actor="Sam", reason="Read report and compared records")
    assert checked["commitments"][0]["status"] == "verified"
    assert not checked["outbox"]


def test_duplicate_reopen_preserves_history_and_miss_count(client):
    quote = "We will send the order records by 2026-12-10."
    data = receive(client, f"{quote} {quote}")
    a, b = [p["id"] for p in data["commitments"]]
    original = run(client, "confirm", a)
    run(client, "confirm", b, status=409)
    disputed = run(client, "dispute", a)
    run(client, "confirm", b)
    before = get(client)
    assert before["commitments"][0]["status"] == "disputed"
    for request_id in ("retry", "retry", "fresh"):
        error = run(client, "reopen", a, status=409, request_id=request_id)
        assert "Already confirmed" in error["detail"]
    assert get(client) == before
    for snapshot in (original, disputed):
        assert client.get(f"{URL}/{data['id']}", params={"version": snapshot["version"]}).json() == snapshot
    assert not before["escalations"]
    assert before["flags"][a] == ["Disputed"]
    assert before["flags"][b] == ["Missing evidence", "Missed date"]
    run(client, "withdraw", b)
    assert run(client, "reopen", a)["commitments"][0]["status"] == "confirmed"


def test_duplicate_reopen_races_confirmation(client):
    from concurrent.futures import ThreadPoolExecutor

    data = receive(client, "We will fix A. We will fix A. We will fix B.")
    a, b, distinct = [p["id"] for p in data["commitments"]]
    run(client, "confirm", a)
    run(client, "confirm", distinct)
    state = run(client, "dispute", a)

    def post(action, key):
        return client.post(URL, json=dict(**REF, actor="Pat", reason="Review promise",
                           request_id=action, version=state["version"], revision=state["revision"],
                           action=action, target=key)).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(post, ["reopen", "confirm"], [a, b]))
    assert sorted(results) == [200, 409]
    current = get(client)
    assert current["version"] == state["version"] + 1
    first, second, other = current["commitments"]
    assert sum(p["status"] == "confirmed" for p in (first, second)) == 1
    assert other["status"] == "confirmed"


def test_missed_promise_reopened_after_historical_escalation(client):
    quote = "We will send the order records by 2026-12-10."
    data = receive(client, f"{quote} {quote}")
    a, b = [p["id"] for p in data["commitments"]]
    run(client, "confirm", a)
    run(client, "confirm", b, status=409)
    run(client, "dispute", a)
    before = run(client, "confirm", b)
    run(client, "reopen", a, status=409)
    assert not get(client)["escalations"]
    history = run(client, "escalate", b)
    run(client, "withdraw", b)
    run(client, "reopen", a)
    flags = get(client)["flags"]
    final = run(client, "escalate", a, request_id="raise-a")
    assert [e["target"] for e in final["escalations"]] == [b, a]
    assert final["escalations"][:1] == history["escalations"]
    assert final["events"][:history["version"]] == history["events"]
    assert final["version"] == len(final["events"]) == before["version"] + 4
    assert client.get(f"{URL}/{data['id']}", params={"version": history["version"]}).json() == history
    assert flags[b] == []
    assert flags[a] == final["escalations"][-1]["triggers"] == ["Missing evidence", "Missed date"]
    assert run(client, "escalate", a, request_id="raise-a", version=final["version"] - 1) == final
    run(client, "escalate", a, status=409)
    assert get(client)["events"] == final["events"]
    assert get(client)["escalations"] == final["escalations"]


@pytest.mark.parametrize("second", [
    "We will fix B by 2026-12-10.",
    "We will fix A by 2026-12-11.",
])
def test_distinct_missed_promises_in_one_reply(client, second):
    data = receive(client, "We will fix A by 2026-12-10. " + second)
    a, b = [p["id"] for p in data["commitments"]]
    run(client, "confirm", a)
    run(client, "escalate", a)
    run(client, "withdraw", a)
    run(client, "confirm", b)
    assert "Repeated misses" in get(client)["flags"][b]
    assert "Repeated misses" in run(client, "escalate", b)["escalations"][-1]["triggers"]


def test_missed_promise_repeated_in_another_reply(client):
    quote = "We will fix A by 2026-12-10."
    a = receive(client, quote)["commitments"][0]["id"]
    run(client, "confirm", a)
    run(client, "escalate", a)
    run(client, "withdraw", a)
    b = receive(client, quote.upper())["commitments"][-1]["id"]
    run(client, "confirm", b)
    assert "Repeated misses" not in get(client)["flags"][b]


def test_missed_promise_same_quote_different_explicit_dates():
    from eqt.quality.operations import flags, require_unique_promise

    first = dict(id="a", quote="We will fix A.", due="2026-12-10", status="confirmed")
    second = dict(first, id="b", due="2026-12-11")
    data = dict(commitments=[first, second], escalations=[], reminders=[])
    require_unique_promise(data, second)
    labels = flags(data, NOW.date(), [])
    assert all("Repeated misses" in labels[key] for key in ("a", "b"))


FILE_REPLY = "We will send the requested file by 2026-12-10."


def document_plan(client, document):
    proposal = client.get("/api/plans", params=REF).json()
    task = dict(proposal["proposal"]["tasks"][0], title="Review " + document,
                description="Collect " + document)
    response = client.post("/api/plans", json=dict(
        **REF, revision=proposal["revision"], actor="Pat", request_id=uuid4().hex,
        plan=dict(objective=document, rationale="Check supporting records"), tasks=[task]))
    assert response.is_success
    return response.json()


def document_reply(client, document, plan=None, reply=FILE_REPLY, body=None):
    draft = run(client, "draft", kind="initial", plan_id=plan["id"] if plan else None)
    message = draft["messages"][-1]["id"]
    run(client, "edit", message, subject=document, body=body or "Please send only the " + document)
    for action in ("submit", "approve", "dispatch"):
        run(client, action, message)
    return receive(client, reply, message)["commitments"][-1]


def test_two_document_plans_same_reply_and_date(client):
    documents = ["Refund register", "Booking cancellation log"]
    plans_by_document = [document_plan(client, name) for name in documents]
    for name, plan in zip(documents, plans_by_document):
        p = document_reply(client, name, plan)
        assert p["plan_id"] == plan["id"] and p["due"] == "2026-12-10"
        run(client, "confirm", p["id"])
        run(client, "link", p["id"], plan_id=plan["id"], task_id=plan["tasks"][0]["id"])
    data = get(client)
    assert [p["task_id"] for p in data["commitments"]] == [p["tasks"][0]["id"] for p in plans_by_document]
    assert all("Repeated misses" in labels for labels in data["flags"].values())


def test_scoped_restatement_reopen_and_history(client):
    plan = document_plan(client, "Refund register")
    a = document_reply(client, "Refund register", plan)["id"]
    run(client, "confirm", a)
    run(client, "link", a, plan_id=plan["id"], task_id=plan["tasks"][0]["id"])
    b = document_reply(client, "Follow-up", plan, FILE_REPLY.upper())["id"]
    before = get(client)
    run(client, "confirm", b, status=409)
    assert get(client) == before
    run(client, "dispute", a)
    run(client, "confirm", b)
    history = run(client, "escalate", b)
    before = get(client)
    run(client, "reopen", a, status=409)
    assert get(client) == before
    run(client, "withdraw", b)
    run(client, "reopen", a)
    final = run(client, "escalate", a)
    assert final["escalations"][0] == history["escalations"][0]
    assert "Repeated misses" not in final["escalations"][-1]["triggers"]
    assert client.get(f"{URL}/{final['id']}", params={"version": history["version"]}).json() == history


@pytest.mark.parametrize("with_plan", [False, True])
def test_explicit_document_scope(client, with_plan):
    plan = document_plan(client, "Records") if with_plan else None
    for name in ("Refund register", "Booking cancellation log"):
        p = document_reply(client, "Records", plan, body="Requested document: " + name)
        run(client, "confirm", p["id"])
    assert all("Repeated misses" in labels for labels in get(client)["flags"].values())
    repeat = document_reply(client, "Reminder", plan, body="Requested deliverable: REFUND   register")
    run(client, "confirm", repeat["id"], status=409)


def test_unknown_scope_does_not_split_or_inflate(client):
    plan = document_plan(client, "Refund register")
    a = document_reply(client, "Refund register", plan)["id"]
    run(client, "confirm", a)
    run(client, "escalate", a)
    b = receive(client, FILE_REPLY)["commitments"][-1]["id"]
    run(client, "confirm", b, status=409)
    run(client, "withdraw", a)
    run(client, "confirm", b)
    assert "Repeated misses" not in get(client)["flags"][b]
    other = document_reply(client, "Other subject", body="Please send it.")
    run(client, "confirm", other["id"], status=409)


def test_task_link_cannot_change_requested_plan(client):
    first = document_plan(client, "Refund register")
    second = document_plan(client, "Booking cancellation log")
    a = document_reply(client, "Refund register", first)["id"]
    run(client, "confirm", a)
    before = get(client)
    run(client, "link", a, plan_id=second["id"], task_id=second["tasks"][0]["id"], status=409)
    assert get(client) == before


def test_same_words_independent_merchants_and_revisions(client, monkeypatch):
    from copy import deepcopy
    from eqt.api import health

    def confirm_for(mid):
        assert client.post("/api/health/" + mid + "/case").is_success
        ref = dict(source="health", case_id="QC-HEALTH-01-" + mid)
        state = client.get(URL, params=ref).json()[0]
        for action in ("receive", "process", "confirm"):
            if action == "receive":
                fields = dict(subject="Update", body=FILE_REPLY)
            elif action == "process":
                fields = dict(target=state["messages"][0]["id"])
            else:
                fields = dict(target=state["commitments"][0]["id"])
            state = run(client, action, **ref, version=state["version"], revision=state["revision"], **fields)
        return state["id"]

    original = confirm_for(MID)
    other = confirm_for(next(mid for mid, m in health.source()["merchants"].items()
                             if mid != MID and m["eligible"]))
    changed = deepcopy(health.source())
    changed["merchants"][MID]["avg_response_days"] += 1
    monkeypatch.setattr(health, "source", lambda: changed)
    revised = confirm_for(MID)
    assert len({original, other, revised}) == 3
    assert {t["id"]: t["current"] for t in client.get(URL).json()} == {
        original: False, other: True, revised: True}


REGISTER = "Requested document: Refund register"
COMPLETE = REGISTER + "\nRequested deliverable: Complete register"


def test_same_obligation_across_plans_survives_reopen_and_history(client):
    first = document_plan(client, "Collect records")
    second = document_plan(client, "Check records")
    a = document_reply(client, "Refund register", first, body=COMPLETE)["id"]
    run(client, "confirm", a)
    b = document_reply(client, "Refund register", second, body=COMPLETE)["id"]
    before = get(client)
    assert [p["plan_id"] for p in before["commitments"]] == [first["id"], second["id"]]
    run(client, "confirm", b, status=409)
    assert get(client) == before
    assert "Repeated misses" not in before["flags"][a]
    run(client, "dispute", a)
    run(client, "confirm", b)
    history = run(client, "escalate", b)
    before = get(client)
    run(client, "reopen", a, status=409)
    assert get(client) == before
    run(client, "withdraw", b)
    run(client, "reopen", a)
    final = run(client, "escalate", a)
    assert final["escalations"][:1] == history["escalations"]
    assert all(e["triggers"] == ["Missing evidence", "Missed date"] for e in final["escalations"])
    assert client.get(f"{URL}/{final['id']}", params={"version": history["version"]}).json() == history


@pytest.mark.parametrize("first,second", [
    (REGISTER + "\nRequested deliverable: Summary", REGISTER + "\nRequested deliverable: Itemised export"),
    (COMPLETE, "Requested document: Booking cancellation log\nRequested deliverable: Complete register"),
    ("Requested deliverable: Summary", "Requested deliverable: Itemised export"),
    (REGISTER + "\nRequested document: Other\nRequested deliverable: Summary",
     REGISTER + "\nRequested deliverable: Itemised export"),
])
def test_distinct_request_attributes(client, first, second):
    plan = document_plan(client, "Records")
    for body in (first, second):
        p = document_reply(client, "Records", plan, body=body)
        run(client, "confirm", p["id"])
    state = get(client)
    assert [p["status"] for p in state["commitments"]] == ["confirmed", "confirmed"]
    assert all("Repeated misses" in labels for labels in state["flags"].values())
    assert "Repeated misses" in run(client, "escalate", p["id"])["escalations"][-1]["triggers"]


@pytest.mark.parametrize("first,second", [
    (COMPLETE, COMPLETE),
    (COMPLETE, REGISTER),
    (REGISTER, COMPLETE),
    ("Requested deliverable: Complete register", COMPLETE),
    (COMPLETE, "Requested deliverable: Complete register"),
    (REGISTER, "Requested deliverable: Summary"),
    (COMPLETE, "Requested document: A\nRequested document: B"),
    (COMPLETE, REGISTER + "\nRequested deliverable: Summary\nRequested deliverable: Export"),
    (COMPLETE, "Requested document:   REFUND  register\nRequested deliverable: COMPLETE REGISTER"),
    ("Please send it.", "Please send the file."),
])
def test_compatible_scope_restatements(client, first, second):
    a = document_reply(client, "Original", body=first)["id"]
    run(client, "confirm", a)
    run(client, "escalate", a)
    b = document_reply(client, "Reminder", body=second, reply=FILE_REPLY.upper())["id"]
    before = get(client)
    run(client, "confirm", b, status=409)
    assert get(client) == before
    run(client, "withdraw", a)
    run(client, "confirm", b)
    assert get(client)["flags"][b] == ["Missing evidence", "Missed date"]


def test_cross_plan_confirmation_races_reopen(client):
    from concurrent.futures import ThreadPoolExecutor

    a, b = [document_reply(client, name, document_plan(client, name), body=COMPLETE)["id"]
            for name in ("Collect", "Reconcile")]
    run(client, "confirm", a)
    state = run(client, "dispute", a)

    def send(action, target):
        return client.post(URL, json=dict(**REF, actor="Pat", reason="Review", request_id=action,
                           version=state["version"], revision=state["revision"],
                           action=action, target=target)).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(send, ("reopen", "confirm"), (a, b)))
    assert sorted(results) == [200, 409]
    before = get(client)
    loser = results.index(409)
    run(client, ("reopen", "confirm")[loser], (a, b)[loser], status=409)
    assert get(client) == before
    assert len(before["events"]) == state["version"] + 1
    assert sum(p["status"] == "confirmed" for p in before["commitments"]) == 1
    assert all("Repeated misses" not in labels for labels in before["flags"].values())
