"""Offline regression and fault injection for the local prototype."""
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from eqt import demo, evaluate
from eqt.agents.llm import ReplayMiss
from eqt.agents.reply_reader import ReplyReading, guard
from eqt.api import workspace
from eqt.api.main import app
from eqt.xray import catalog

CASE = f"/api/cases/{demo.CASE_ID}"
SIM = {"simulated": True}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("EQT_WEB_STATE_DIR", str(tmp_path / "web"))
    with TestClient(app) as session:
        yield session


def test_recorded_evaluation():
    report = evaluate.evaluate()
    assert len(report["cases"]) == 9
    for metric, (passed, total) in report["metrics"].items():
        if metric != "routing":
            assert passed == total > 0, metric
    assert {k for k, c in report["cases"].items() if not c["checks"]["routing"]} == {
        "QC-VALUE-01-platform"}
    assert "causing" in report["review"]["QC-CATALOG-01-platform/root_cause"]["review_terms"]
    mail = report["correspondence"]
    assert mail["true_positive"] == mail["predicted"] == mail["expected"] == 5
    assert all(mail["checks"].values()), mail


def test_unsupported_claims_and_contradictory_model_output():
    flags = evaluate.claims("This will save $888 and cut refunds.", {"orders": 3})
    assert flags["review_terms"] and flags["unmatched_numbers"]
    ids = ["D-12345678", "D-00000000", "D-FFFFFFFF"]
    reading = ReplyReading(intent="confirms_partial", confirmed_deal_ids=ids,
                           declined_deal_ids=ids[:1], declined_reason="later",
                           commitment_summary="", tone_note="")
    assert guard(reading, ids, "D-12345678 D-00000000 D-FFFFFFFFF") == ids[1:2]
    assert not guard(reading.model_copy(update={"intent": "refuses"}), ids, " ".join(ids))


def test_catalog_isolation_and_persistence(client):
    for method in ("POST", "PUT", "DELETE", "PATCH"):
        assert client.request(method, "/api/catalog").status_code == 405
    before = client.get("/api/catalog").json()
    assert before["matches"]
    assert client.post("/api/walkthrough", json=SIM).is_success
    assert client.get(CASE).json()["status"] == "awaiting_approval"
    assert client.post(CASE + "/decision", json={"approve": True, "by": "QA"}).is_success
    with TestClient(app) as reopened:
        assert reopened.get(CASE).json()["status"] == "awaiting_reply"
        assert reopened.post(CASE + "/reply", json=SIM).is_success
        assert reopened.get(CASE).json()["verification"]["remaining_breaches"] == 3
    catalog.cache_clear()
    assert client.get("/api/catalog").json() == before
    assert client.delete("/api/walkthrough").is_success
    assert client.get(CASE + "/file").json()["mode"] == "recorded"


def test_failed_writes_and_reset_preserve_state(client, monkeypatch, tmp_path):
    sibling = tmp_path / "web.bak"
    sibling.mkdir()
    assert client.post("/api/walkthrough", json=SIM).is_success
    before = client.get(CASE).json()
    monkeypatch.setattr(workspace.store, "save", Mock(side_effect=OSError("private path")))
    response = client.post(CASE + "/decision", json={"approve": True, "by": "QA"})
    assert response.status_code == 503 and "private path" not in response.text
    assert not (workspace.root() / "outbox").exists()
    monkeypatch.setattr(workspace, "handle", Mock(side_effect=ReplayMiss("private path")))
    response = client.post("/api/walkthrough", json=SIM)
    assert response.status_code == 503 and "private path" not in response.text
    assert client.get(CASE).json() == before and sibling.exists()


def test_invalid_state_and_payloads(client, tmp_path):
    for value in (1, False, "true"):
        assert client.post("/api/walkthrough", json={"simulated": value}).status_code == 422
    for body in ({"approve": "yes", "by": "QA"}, {"approve": True, "by": "A\nB"}):
        assert client.post(CASE + "/decision", json=body).status_code == 422
    state = workspace.root() / "state"
    state.mkdir(parents=True)
    for invalid in ("[]", "broken json"):
        (state / "cases.json").write_text(invalid)
        assert client.get("/api/overview").status_code == 503
    file = state / "keep.txt"
    file.write_text("untouched")
    assert client.delete("/api/walkthrough").status_code == 409
    assert file.read_text() == "untouched"


def test_invalid_recording_and_retry(client, tmp_path, monkeypatch):
    with monkeypatch.context() as mp:
        mp.setenv("EQT_RUN_DIR", str(tmp_path))
        for bad in (None, "[]", "{}", "[null]", "invalid json"):
            if bad is not None:
                (tmp_path / "cases.json").write_text(bad)
            response = client.get(CASE)
            assert response.status_code == 503 and str(tmp_path) not in response.text
    assert client.get(CASE).is_success
    assert client.get("/api/cases/missing").status_code == 404
