"""QualityCase: hypotheses, exposure, priority, approval, overlay and the reply loop."""
import pytest

from eqt.agents.schemas import Finding, OrchestratorDecision, SpecialistResult
from eqt.gate import approval
from eqt.quality import hypotheses
from eqt.quality.builder import build
from eqt.sentinel import run_all

AUDIT = {"corrected_policy": "refundable", "rationale": "r", "content_team_note": "Fix the flag."}


def finding(s):
    results = []
    if s.type == "policy_misconfig":
        results = [SpecialistResult(specialist="deal_auditor", signal_type=s.type, scope=s.scope,
                                    status="ok", narrative=AUDIT)]
    return Finding(signal_type=s.type, scope=s.scope, title=s.title, exposure_usd=s.exposure_usd,
                   decided_by="orchestrator",
                   decision=OrchestratorDecision(calls=[], rationale=""), results=results)


@pytest.fixture
def cases(con):
    signals = run_all(con)
    return build(con, signals, [finding(s) for s in signals])


@pytest.fixture
def merchant_case(cases):
    return next(c for c in cases if c.signal_type == "policy_misconfig" and c.scope != "platform")


def test_product_default_is_never_claimed_as_proven(con):
    h = {x.name: x for x in hypotheses.test_all(con)}
    assert h["product_default_at_creation"].verdict == "inconclusive"
    assert all(x.sql and x.rule for x in h.values())


def test_impact_is_not_a_causal_hypothesis(con):
    names = {x.query_name for x in hypotheses.test_all(con)}
    assert hypotheses.impact(con).query_name not in names


def test_two_exposure_figures_stay_separate(cases):
    c = next(x for x in cases if x.signal_type == "policy_misconfig" and x.scope == "platform")
    e = c.exposure
    assert e.open_order_usd is not None and e.open_order_usd <= e.historical_usd
    assert "not guaranteed savings" in e.note
    assert not any("total" in f for f in type(e).model_fields)


def test_priority_ranks_measured_cost_before_customer_value(cases):
    bases = [c.exposure.basis for c in sorted(cases, key=lambda c: c.priority)]
    assert bases == sorted(bases, key=["avoidable_cost", "observed_cost", "customer_value"].index)


def test_catalog_correction_waits_for_an_ops_lead(merchant_case):
    c = merchant_case
    assert c.status == "awaiting_approval" and not approval.covers(c, c.action.deal_ids)
    with pytest.raises(approval.ApprovalError):
        approval.decide(c, True, "sam", "cs_agent")
    approval.decide(c, True, "sam", "ops_lead")
    assert approval.covers(c, c.action.deal_ids) and not approval.covers(c, ["D-OTHER"])


def test_unproven_cause_is_flagged_on_the_action(merchant_case):
    assert "inconclusive" in merchant_case.action.caveat
