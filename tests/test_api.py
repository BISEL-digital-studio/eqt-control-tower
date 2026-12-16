"""The read-only API against the committed run."""
import pytest
from fastapi.testclient import TestClient

from eqt.api import artifacts, overview
from eqt.api.main import app
from eqt.api.reproduce import shown

client = TestClient(app)


@pytest.fixture(scope="module", autouse=True)
def no_walkthrough(tmp_path_factory):
    """These tests read the recorded run, whatever is in the developer's data/web."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("EQT_WEB_STATE_DIR", str(tmp_path_factory.mktemp("web") / "empty"))
        yield


@pytest.fixture(scope="module")
def data():
    res = client.get("/api/overview")
    assert res.status_code == 200
    return res.json()


def test_every_figure_reproduces(data):
    kpis = [data["exposure"][k] for k in ("historical", "open", "open_orders")]
    kpis += [data["coverage"]["signals"], data["coverage"]["cases"], data["cost"]["list_usd"]]
    kpis += data["standards"] + [data["run"]["handled"], data["run"]["chosen_by_model"]]
    kpis += [row[k] for row in data["queue"] for k in ("historical", "breach", "open", "remaining")
             if row[k] is not None]
    assert [k["withheld"] for k in kpis] == [""] * len(kpis)


def test_headline_matches_the_artifacts(data):
    cases = artifacts.load("cases.json")
    assert data["headline"]["awaiting"] == sum(c["approval"]["decision"] == "pending" for c in cases)
    assert data["coverage"]["signals"]["value"] == len(artifacts.load("signals.json")) == 91
    assert data["coverage"]["cases"]["value"] == len(cases) == 9
    assert data["exposure"]["historical"]["value"] == 267102.17
    assert data["exposure"]["open"]["value"] == 44598.76
    assert data["verification"] == {"not_run": 8, "failed": 1, "passed": 0, "outcome_pending": 9}


def test_demo_merchant_is_labelled_by_id_and_name(data):
    row = next(r for r in data["queue"] if r["case_id"].endswith("M-928E726A"))
    assert row["scope_label"] == "M-928E726A · Merchant_0529"
    assert (row["configuration"], row["outcome"]) == ("failed", "pending")
    assert (row["remaining"]["value"], row["breach"]["value"]) == (3, 8)


def test_no_exposure_is_called_avoidable_or_totalled(data):
    assert not any("avoid" in r["basis"].lower() or "saving" in r["basis"].lower()
                   for r in data["queue"])
    assert set(data["exposure"]) == {"case_id", "historical", "affected_orders", "open",
                                     "open_orders"}


def test_a_figure_that_does_not_reproduce_is_withheld():
    k = shown(100.0, 90.0, "s", "f")
    assert k["value"] is None and "not reproduced" in k["withheld"]


def test_only_walkthrough_health_and_plan_routes_can_write():
    writes = {(path, method.upper()) for path, methods in app.openapi()["paths"].items()
              for method in methods if method in {"post", "put", "patch", "delete"}}
    assert writes == {("/api/outcomes/specs", "POST"), ("/api/outcomes/{spec}/evaluate", "POST"),
                      ("/api/outcomes/{spec}/followup", "POST"),
                      ("/api/operations", "POST"),("/api/plans", "POST"), ("/api/plans/{pid}/commands", "POST"),
                      ("/api/health/{mid}/case", "POST"),
                      ("/api/walkthrough", "POST"), ("/api/walkthrough", "DELETE"),
                      ("/api/cases/{case_id}/decision", "POST"),
                      ("/api/cases/{case_id}/reply", "POST"),
                      ("/api/cases/{case_id}/notes", "POST"),
                      ("/api/integrations/zendesk/test", "POST"),
                      ("/api/integrations/zendesk/sync", "POST"),
                      ("/api/integrations/zendesk/followup", "POST"),
                      ("/api/auth/login", "POST"), ("/api/auth/logout", "POST")}
    assert client.post("/api/overview").status_code == 405


def test_case_lookup():
    assert client.get("/api/cases/QC-CATALOG-01-M-928E726A").json()["scope"] == "M-928E726A"
    assert client.get("/api/cases/nope").status_code == 404
    assert len(client.get("/api/cases").json()) == 9


def test_serving_does_not_change_the_run(data):
    before = {p.name: p.stat().st_mtime_ns for p in artifacts.run_dir().iterdir()}
    overview.build()
    assert before == {p.name: p.stat().st_mtime_ns for p in artifacts.run_dir().iterdir()}
