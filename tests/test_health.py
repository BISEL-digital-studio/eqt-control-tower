from copy import deepcopy

import pytest
from fastapi.testclient import TestClient

from eqt.api import health
from eqt.api.main import app
from eqt.quality.case import QualityCase
from eqt.quality.health import compare, score, snapshot


def sample(refunds=0, contacts=0, escalations=0, orders=100):
    return score(dict(orders=orders, refunds=refunds, contacts=contacts, escalations=escalations))


def test_thresholds_and_caps():
    assert sample(orders=9)["score"] is None
    assert sample(orders=10)["score"] == 100
    assert sample(100, 100, 100)["score"] == 0
    for refunds, escalations, value, band in [(25, 10, 70, "Healthy"),
                                              (25, 25, 55, "Watchlist"),
                                              (50, 20, 40, "At Risk"),
                                              (50, 21, 39, "Critical")]:
        result = sample(refunds, 0, escalations)
        assert (result["score"], result["band"]) == (value, band)


def test_changes_use_comparable_cohorts():
    assert compare(sample(), sample(orders=9))["delta"] is None
    assert compare(sample(20), sample())["change"] == "Deterioration"
    assert compare(sample(), sample(20))["change"] == "Improvement"
    assert compare(sample(10), sample())["change"] == "Below threshold"
    assert compare(sample(9, 9, 9), sample())["change"] == "Below threshold"


def test_order_grain(con):
    data = snapshot(con)
    for period in ("current", "previous"):
        for merchant in data["merchants"].values():
            cohort = merchant[period]
            assert all(m["count"] <= cohort["orders"] for m in cohort["metrics"].values())


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("EQT_HEALTH_DIR", str(tmp_path / "reviews"))
    monkeypatch.setenv("EQT_WEB_STATE_DIR", str(tmp_path / "web"))
    with TestClient(app) as c:
        yield c


def test_population_and_separate_review_store(client, monkeypatch):
    rows = client.get("/api/health").json()["rows"]
    assert len(rows) == len({r["id"] for r in rows}) == 2000
    assert sum(r["score"] is not None for r in rows) == 1160
    assert sum(r["delta"] is not None for r in rows) == 997
    assert sum(r["eligible"] for r in rows) == 104
    assert client.get("/api/health/unknown").status_code == 404
    assert not health.directory().exists()
    for row in [next(r for r in rows if r["score"] is None),
                next(r for r in rows if r["status"] != "active" and r["score"] < 55),
                next(r for r in rows if r["band"] == "Healthy")]:
        assert client.post(f"/api/health/{row['id']}/case").status_code == 409
    mid = rows[0]["id"]
    path = "/api/health/" + mid
    before = client.get("/api/cases").json()
    opened = client.post(path + "/case").json()
    case = QualityCase.model_validate(opened["cases"][0])
    assert case.status == "open" and case.action is None and case.draft is None
    assert case.breach.value > case.breach.limit
    assert case.evidence.value == rows[0]["score"]
    assert case.exposure.open_order_usd is None
    assert client.post(path + "/case").json() == opened == client.get(path).json()
    updated = deepcopy(health.source())
    updated["merchants"][mid]["avg_response_days"] = 8.53
    monkeypatch.setattr(health, "source", lambda: updated)
    result = client.post(path + "/case").json()
    assert len(result["cases"]) == 2 and result["cases"][0] == opened["cases"][0]
    assert len(result["cases"][1]["history"]) == 2
    assert client.get("/api/cases").json() == before


def test_real_cohorts_and_distinct_order_evidence(client):
    mid = "M-13A2D4C5"
    m = client.get("/api/health/" + mid).json()["merchant"]
    assert (m["previous"]["score"], m["current"]["score"]) == (84.6, 49.0)
    assert m["delta"] == -35.6 and m["change"] == "Deterioration"
    assert m["eligible"] and set(m["drivers"]) == {"refunds", "contacts", "escalations"}
    with health.connect() as con:
        expected = con.execute("""
            SELECT order_id FROM orders WHERE merchant_id = ? AND order_date >= '2026-01-01'
            AND (is_refunded OR order_id IN (SELECT order_id FROM cs_contacts)
                 OR order_id IN (SELECT order_id FROM escalations)) ORDER BY 1
        """, [mid]).fetchall()
    case = client.post(f"/api/health/{mid}/case").json()["cases"][0]
    assert case["evidence"]["order_ids"] == [r[0] for r in expected]
    assert case["exposure"]["historical_usd"] == 243.41
