from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from eqt import demo
from eqt.api import plans, workspace
from eqt.api.main import app
from eqt.quality import action_store

URL = "/api/plans"
MID = "M-13A2D4C5"
HEALTH = "/api/health/" + MID
CASE = "QC-HEALTH-01-" + MID
STAMP = datetime(2026, 12, 14, tzinfo=timezone.utc)


@pytest.fixture
def client(monkeypatch, tmp_path):
    for name in ("ACTION", "HEALTH", "WEB_STATE"):
        monkeypatch.setenv(f"EQT_{name}_DIR", str(tmp_path / name))
    monkeypatch.setattr(plans, "now", lambda: STAMP)
    with TestClient(app) as c:
        assert c.post(HEALTH + "/case").is_success
        yield c


def proposal(client, source="health", case_id=CASE):
    data = client.get(URL, params=dict(source=source, case_id=case_id)).json()
    return dict(**data["proposal"], source=source, case_id=case_id, revision=data["revision"],
                actor="Anna", request_id=uuid4().hex)


def create(client, body=None):
    res = client.post(URL, json=body or proposal(client))
    assert res.is_success, res.text
    return res.json()


def call(client, current, action, actor="Alice", status=200, **kw):
    command = dict(action=action, actor=actor, request_id=uuid4().hex, version=current["version"],
                   task_id=current["tasks"][0]["id"], reason=f"{action} local record")
    command.update(kw)
    response = client.post(f"{URL}/{current['id']}/commands", json=command)
    assert response.status_code == status, response.text
    if status == 200:
        current.update(response.json())
    return response.json()


def inspect(client, plan, suffix=""):
    return client.get(f"{URL}/{plan['id']}" + suffix).json()


def work(task):
    return {k: task[k] for k in ("title", "description", "owner", "criterion", "due_at", "priority")}


def test_gate_partial_progress_and_history(client, monkeypatch):
    plan = create(client)
    call(client, plan, "start", status=409)
    call(client, plan, "submit")
    with monkeypatch.context() as mp:
        mp.setattr(workspace, "ROLE", "viewer")
        call(client, plan, "approve", status=409)
    call(client, plan, "approve", actor="Lead")
    call(client, plan, "start")
    call(client, plan, "report", effective_at=STAMP.isoformat())
    call(client, plan, "verify", actor="Other", status=409)
    call(client, plan, "evidence", reason="Local inspection checklist reference 123")
    call(client, plan, "review", actor=" alice ", status=409)
    call(client, plan, "review", actor="Reviewer")
    call(client, plan, "verify", actor="Alice", status=409)
    call(client, plan, "verify", actor="Reviewer", reason="Independent check against records")
    data = inspect(client, plan)
    assert data["summary"]["status"] == "partial" and data["summary"]["verified"] == 1
    assert data["baseline"]["case_id"] == CASE
    assert data["events"][2]["actor"] == "Lead"
    assert data["events"][2]["reason"] and data["events"][2]["at"]
    assert plan["tasks"][0]["decision"]["decision"] == "approved"
    version = plan["version"]
    call(client, plan, "reopen", task=work(plan["tasks"][0]))
    assert plan["tasks"][0]["attempt"] == 2 and not plan["tasks"][0]["decision"]
    call(client, plan, "start", status=409)
    prior = inspect(client, plan, f"?version={version}")
    assert prior["plan"]["tasks"][0]["verification_result"] == "passed"
    assert prior["plan"]["tasks"][0]["evidence"].endswith("123")
    assert len(prior["events"]) == version and not prior["current"]


def test_rejection_failed_verification_block_and_overdue(client, monkeypatch):
    p = create(client)
    call(client, p, "submit")
    call(client, p, "reject")
    call(client, p, "start", status=409)
    call(client, p, "reopen", task=work(p["tasks"][0]))
    for op in ("submit", "approve", "start", "block", "escalate", "resume", "report", "evidence"):
        call(client, p, op)
    call(client, p, "fail", actor="Reviewer")
    assert p["tasks"][0]["status"] == "failed"
    monkeypatch.setattr(plans, "now", lambda: STAMP + timedelta(days=10))
    assert inspect(client, p)["summary"]["overdue"] == 2
    call(client, p, "escalate", task_id=p["tasks"][1]["id"])
    call(client, p, "reopen", task=work(p["tasks"][0]), status=409)


def test_multiple_plans_edits_duplicates_and_concurrency(client):
    body = proposal(client)
    p = create(client, body)
    assert create(client, body) == p
    body["request_id"] = uuid4().hex
    assert client.post(URL, json=body).status_code == 409
    body["tasks"] = [dict(body["tasks"][0], title="Another workstream")]
    p2 = create(client, body)
    assert p2["id"] != p["id"]
    call(client, p2, "edit_plan", task_id=None, plan=dict(objective="New goal", rationale="Recheck"))
    call(client, p2, "edit", task=dict(body["tasks"][0], owner="Product"))
    call(client, p2, "add", task_id=None, task=dict(body["tasks"][0], title="Test changes"))
    identifier = uuid4().hex
    version = p2["version"]
    call(client, p2, "submit", request_id=identifier)
    call(client, p2, "submit", request_id=identifier, version=version)
    call(client, p2, "cancel", request_id=identifier, status=409)
    call(client, p2, "cancel", version=version, status=409)
    call(client, p2, "edit_plan", task_id=None, plan=body["plan"], status=409)
    with TestClient(app) as other:
        assert inspect(other, p2)["plan"] == p2
    assert action_store.path().is_file()


def test_server_scope_and_validation(client):
    body = proposal(client)
    for extra in ({"actor": " "}, {"approval": True}, {"tasks": []}):
        assert client.post(URL, json={**body, **extra}).status_code == 422
    body["revision"] = "stale"
    assert client.post(URL, json=body).status_code == 409
    assert client.get(URL + "/missing").status_code == 404
    body = proposal(client, "recorded", "QC-CATALOG-01-platform")
    body["tasks"][0]["owner"] = "Merchant"
    assert client.post(URL, json=body).status_code == 409


def test_walkthrough_identity_and_recording_isolation(client):
    before = client.get("/api/cases").json()
    original = client.get("/api/catalog").json()
    p = create(client, proposal(client, "recorded", demo.CASE_ID))
    for _ in range(2):
        assert client.post("/api/walkthrough", json={"simulated": True}).is_success
        if _ == 0:
            rehearsal = create(client, proposal(client, "walkthrough", demo.CASE_ID))
    call(client, rehearsal, "submit", status=409)
    assert not inspect(client, rehearsal)["current"]
    assert inspect(client, p)["current"]
    assert client.delete("/api/walkthrough").is_success
    assert client.get("/api/cases").json() == before
    assert client.get("/api/catalog").json() == original


def test_complete_plan_and_impact_boundary(client):
    body = proposal(client, "recorded", demo.CASE_ID)
    assert all("D-807D37BA" in task["description"] for task in body["tasks"])
    p = create(client, body)
    for task in p["tasks"]:
        for action in ("submit", "approve", "start", "report", "evidence", "review", "verify"):
            call(client, p, action, actor="Sam" if action in ("review", "verify") else "Pat",
                 task_id=task["id"])
    data = inspect(client, p)
    assert data["summary"]["status"] == "verified"
    assert len(data["interventions"]) == 2
    for row in data["interventions"]:
        assert row["mode"] == "local_simulation" and row["effective_at"] is None
        assert row["observed_savings_usd"] is None and row["outcomes"] is None
    call(client, p, "reopen", task=work(p["tasks"][0]))
    assert inspect(client, p)["summary"]["status"] == "partial"


def test_revised_health_source_is_read_only(client, monkeypatch):
    from copy import deepcopy
    from eqt.api import health
    first = proposal(client)
    assert not action_store.path().exists()
    p = create(client, first)
    changed = deepcopy(health.source())
    changed["merchants"][MID]["avg_response_days"] += 1
    monkeypatch.setattr(health, "source", lambda: changed)
    assert client.post(HEALTH + "/case").is_success
    assert not inspect(client, p)["current"]
    call(client, p, "submit", status=409)
    assert client.post(URL, json=first).status_code == 409
    assert create(client)["revision"] != p["revision"]


def test_rejected_commands_leave_history_intact(client):
    p = create(client)
    call(client, p, "cancel", task_id="other", status=409)
    call(client, p, "submit", task=work(p["tasks"][0]), status=409)
    call(client, p, "edit", task=dict(work(p["tasks"][0]), due_at="2026-01-01"), status=409)
    call(client, p, "edit", task=dict(work(p["tasks"][0]), owner="Unknown"), status=422)
    call(client, p, "report", effective_at=(STAMP + timedelta(days=1)).isoformat(), status=409)
    assert len(inspect(client, p)["events"]) == 1
    call(client, p, "cancel")
    call(client, p, "start", status=409)
