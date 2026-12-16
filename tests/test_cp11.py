"""CP11: sign-in and permissions, over HTTP, with the real gate."""
from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from eqt import auth
from eqt.api import plans
from eqt.api.main import app

from tests.test_outcomes import CASE, STAMP

PEOPLE = dict(alex=("Alex", "analyst"), dana=("Dana", "manager"), rita=("Rita", "reviewer"),
              mo=("Mo", "manager"), ana=("Ana", "analyst"))
PASSWORD = "correct-horse-battery"


@pytest.fixture
def people(monkeypatch, tmp_path):
    for name in ("ACTION", "HEALTH", "WEB_STATE"):
        monkeypatch.setenv(f"EQT_{name}_DIR", str(tmp_path / name))
    monkeypatch.setattr(plans, "now", lambda: STAMP)
    for username, (name, role) in PEOPLE.items():
        auth.add_user(username, name, role, PASSWORD)
    clients = {}
    with TestClient(app):
        for username in PEOPLE:
            clients[username] = TestClient(app)
            assert clients[username].post("/api/auth/login",
                                          json=dict(username=username, password=PASSWORD)).is_success
        yield clients


def command(person, plan, action, **extra):
    """Sends the other person's name on purpose: the server must not use it."""
    plan.update(person.get(f"/api/plans/{plan['id']}").json()["plan"])
    response = person.post(f"/api/plans/{plan['id']}/commands", json=dict(
        action=action, actor="Somebody Else", reason=f"{action} {uuid4().hex}", task_id=plan["tasks"][0]["id"],
        version=plan["version"], request_id=uuid4().hex, **extra))
    if response.is_success:
        plan.update(response.json())
    return response


def submitted(people):
    assert people["alex"].post("/api/walkthrough", json={"simulated": True}).is_success
    assert people["dana"].post(f"/api/cases/{CASE}/decision", json={"approve": True, "by": "x"}).is_success
    assert people["alex"].post(f"/api/cases/{CASE}/reply", json={"simulated": True}).is_success
    alex = people["alex"]
    story = alex.get(f"/api/cases/{CASE}/file").json()["journey"]
    assert story["next"]["key"] == "submit_task" and story["next"]["role"] == "analyst"
    template = story["correction"]
    revision = alex.get("/api/plans", params=dict(source="walkthrough", case_id=CASE)).json()["revision"]
    plan = alex.post("/api/plans", json=dict(
        source="walkthrough", case_id=CASE, revision=revision, plan=template["plan"], actor="Somebody Else",
        tasks=[template["task"] | {"due_at": (STAMP + timedelta(hours=72)).isoformat()}],
        request_id=uuid4().hex)).json()
    assert command(alex, plan, "submit").is_success
    return plan


def test_nothing_is_reachable_without_signing_in(people):
    outside = TestClient(app, follow_redirects=False)
    assert outside.post("/api/walkthrough", json={"simulated": True}).status_code == 401
    assert outside.get("/api/overview").status_code == 401
    assert outside.get("/").status_code == 303 and outside.get("/catalog/").status_code == 303
    assert outside.get("/login.html").status_code == 200
    wrong = outside.post("/api/auth/login", json=dict(username="alex", password="nope"))
    assert wrong.status_code == 401 and "set-cookie" not in wrong.headers


def test_session_cookie_logout_and_origin(people):
    alex = people["alex"]
    fresh = TestClient(app)
    header = fresh.post("/api/auth/login", json=dict(username="alex", password=PASSWORD)).headers["set-cookie"]
    assert "HttpOnly" in header and "SameSite=strict" in header
    assert alex.post("/api/walkthrough", json={"simulated": True},
                     headers={"Origin": "http://evil.example"}).status_code == 403
    token = dict(alex.cookies)
    assert alex.post("/api/auth/logout").is_success
    alex.cookies.update(token)  # a copied cookie is dead after logout
    assert alex.get("/api/overview").status_code == 401


def test_idle_session_expires_and_guessing_locks_the_account(people, monkeypatch):
    later = auth.time.time() + auth.IDLE + 1
    with monkeypatch.context() as patch:
        patch.setattr(auth.time, "time", lambda: later)
        assert people["rita"].get("/api/overview").status_code == 401
    for _ in range(auth.ATTEMPTS):
        assert auth.login("rita", "wrong") is None
    assert auth.login("rita", PASSWORD) is None  # locked, even with the right password


def test_roles_are_enforced_by_the_server(people):
    plan = submitted(people)
    for person, action in [("alex", "approve"), ("rita", "approve"), ("dana", "start")]:
        assert command(people[person], plan, action).status_code == 403
    assert people["alex"].post(f"/api/cases/{CASE}/decision",
                               json={"approve": True, "by": "Dana"}).status_code == 403
    assert people["rita"].post("/api/plans", json={}).status_code == 403


def test_the_mandatory_flow_with_forged_names_ignored(people):
    plan = submitted(people)
    assert command(people["dana"], plan, "approve").is_success  # a manager approves another's task
    for action in ("start", "report", "evidence"):
        extra = {"effective_at": "2026-04-01T12:00:00Z"} if action == "report" else {}
        assert command(people["alex"], plan, action, **extra).is_success
    assert command(people["rita"], plan, "review").is_success
    assert command(people["rita"], plan, "verify").is_success
    task = plan["tasks"][0]
    assert (task["executor"], task["decision"]["by"], task["verifier"]) == (
        "Alex (Quality Analyst)", "Dana (Operations Manager)", "Rita (Independent Reviewer)")
    assert "Somebody Else" not in str(plan)
    events = people["rita"].get(f"/api/plans/{plan['id']}").json()["events"]
    assert all(isinstance(e["actor_id"], int) for e in events)


def change_role(username, role):
    with auth.database() as con:
        con.execute("UPDATE users SET role=?, name=name||' II' WHERE username=?", (role, username))


def test_nobody_approves_their_own_submission(people):
    plan = submitted(people)
    change_role("alex", "manager")  # new name and role, same account
    refused = command(people["alex"], plan, "approve")
    assert refused.status_code == 409 and "own submission" in refused.json()["detail"]
    assert command(people["mo"], plan, "approve").is_success


def test_nobody_verifies_their_own_work(people):
    plan = submitted(people)
    assert command(people["dana"], plan, "approve").is_success
    for action in ("start", "report", "evidence"):
        assert command(people["ana"], plan, action).is_success
    change_role("ana", "reviewer")
    for action in ("review", "fail"):
        refused = command(people["ana"], plan, action)
        assert refused.status_code == 409 and "own work" in refused.json()["detail"]
    assert command(people["rita"], plan, "review").is_success
