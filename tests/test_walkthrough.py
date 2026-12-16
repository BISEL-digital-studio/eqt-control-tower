"""The journey the interface offers, over HTTP, on cached model outputs only."""
import hashlib

import pytest
from fastapi.testclient import TestClient

from eqt import demo
from eqt.agents import providers
from eqt.api import artifacts, workspace
from eqt.api.main import app

client = TestClient(app)
CASE = f"/api/cases/{demo.CASE_ID}"
OPEN = ["D-807D37BA", "D-98DB8DA2", "D-FA100F23"]
SIM = {"simulated": True}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("EQT_WEB_STATE_DIR", str(tmp_path / "web"))
    for key in ("GEMINI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(key, raising=False)

    def forbidden(*a, **k):
        raise AssertionError("a live model call was attempted")
    monkeypatch.setattr(providers.OpenAICompatProvider, "structured", forbidden)
    monkeypatch.setattr(providers.AnthropicProvider, "structured", forbidden)


def committed() -> str:
    h = hashlib.sha256()
    for p in sorted(artifacts.run_dir().rglob("*")):
        if p.is_file():
            h.update(p.read_bytes())
    return h.hexdigest()


def file():
    return client.get(f"{CASE}/file").json()


def start():
    assert client.post("/api/walkthrough", json=SIM).status_code == 200


def approve(ok=True):
    return client.post(f"{CASE}/decision", json={"approve": ok, "by": "tester"})


def test_recorded_run_is_read_only():
    d = file()
    assert d["mode"] == "recorded" and d["can"] == {"decide": False, "reply": False}
    assert (len(d["confirmed"]), d["remaining"]) == (5, OPEN)
    assert d["reply"]["reading"]["intent"] == "confirms_partial"
    assert approve().status_code == 409


def test_approval_reply_memory_second_email_and_verification():
    before = committed()
    start()
    d = file()
    assert d["case"]["status"] == "awaiting_approval" and d["emails"] == [] and d["memory"] == []
    assert client.get("/api/overview").json()["headline"]["awaiting"] == 5
    assert client.post(f"{CASE}/reply", json=SIM).status_code == 409  # nothing sent yet

    d = approve().json()
    assert d["case"]["status"] == "awaiting_reply" and len(d["emails"]) == 1
    assert d["case"]["approval"]["by"] == "tester" and d["reply"] == {"loaded": False}
    assert approve().status_code == 409

    d = client.post(f"{CASE}/reply", json=SIM).json()
    assert d["case"]["status"] == "partially_remediated" and len(d["emails"]) == 2
    assert d["reply"]["counted"] == d["confirmed"] and len(d["confirmed"]) == 5
    assert d["remaining"] == OPEN
    assert d["case"]["verification"]["configuration"] == "failed"
    assert d["case"]["verification"]["customer_outcome"] == "pending"
    assert all(x in d["emails"][1]["body"] for x in OPEN)
    recorded = (artifacts.run_dir() / "outbox" / f"{demo.CASE_ID}-02.txt").read_text()
    assert recorded.strip().endswith(d["emails"][1]["body"])  # same second email as the live run
    assert any(s["section"] == "What failed" and s["entries"] for s in d["memory"])
    assert sum(x["orders"] for x in d["deals"]) == 96

    assert client.post(f"{CASE}/reply", json=SIM).status_code == 409
    assert file() == d  # a refresh shows the same state
    row = client.get("/api/overview").json()["queue"][1]
    assert (row["status"], row["remaining"]["value"]) == ("partially_remediated", 3)
    assert committed() == before


def test_walkthrough_cases_match_the_recorded_ones_before_any_decision():
    start()
    fresh = {c["case_id"]: c for c in workspace.cases()}
    for old in artifacts.cases():
        new = fresh[old["case_id"]]
        for key in ("priority", "exposure", "hypotheses", "action", "draft", "breach"):
            assert new[key] == old[key], (old["case_id"], key)


def test_rejection_sends_nothing_and_starting_again_clears_it():
    start()
    d = approve(False).json()
    assert d["case"]["status"] == "rejected" and d["emails"] == []
    assert d["case"]["approval"]["decision"] == "rejected"
    assert client.post(f"{CASE}/reply", json=SIM).status_code == 409
    start()
    assert file()["case"]["status"] == "awaiting_approval"
    assert client.delete("/api/walkthrough").status_code == 200
    assert file()["mode"] == "recorded"


def test_bad_requests():
    start()
    assert client.post(f"{CASE}/decision", json={"approve": True, "by": "  "}).status_code == 422
    assert client.post("/api/walkthrough").status_code == 422
    other = "/api/cases/QC-CATALOG-01-platform"
    assert client.post(f"{other}/decision", json={"approve": True, "by": "t"}).status_code == 409
    assert client.get("/api/cases/nope/file").status_code == 404


def test_every_case_opens():
    for row in client.get("/api/cases").json():
        assert client.get(f"/api/cases/{row['case_id']}/file").status_code == 200, row["case_id"]
