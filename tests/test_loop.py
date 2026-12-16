"""The reply loop on the real catalog and the seeded reply, with a fake model."""
import pytest

from eqt import case as cli
from eqt import demo
from eqt.agents import llm as llm_module
from eqt.agents.llm import LLM, BudgetExceeded
from eqt.agents.reply_reader import ReplyReading, guard
from eqt.agents.schemas import DealAuditNarrative, MerchantEmailDraft
from eqt.data import connect, query
from eqt.memory import store as memory
from eqt.obs.ledger import Ledger
from eqt.quality import overlay
from eqt.quality.builder import case_id
from eqt.quality.case import CorrectiveAction, QualityCase
from eqt.quality.priority import exposure
from eqt.quality.standards import check
from eqt.quality.store import StateConflict
from eqt.sentinel import policy_misconfig

CONFIRMED = ["D-06CD6682", "D-12666A7D", "D-6A62D8B4", "D-761C3062", "D-7F9CFFF9"]
OPEN = ["D-807D37BA", "D-98DB8DA2", "D-FA100F23"]


class FakeLLM:
    def __init__(self):
        self.ledger, self.prompts = Ledger(), {}

    def structured(self, agent, role, system, prompt, schema, signal=""):
        self.prompts[agent] = prompt
        if schema is ReplyReading:  # over-claims on purpose; the guard must cut it
            return ReplyReading(intent="confirms_partial", confirmed_deal_ids=CONFIRMED + ["D-FFFFFFFF"],
                                declined_deal_ids=OPEN, declined_reason="finance review",
                                commitment_summary="Finance to review.", tone_note="Give context.")
        if schema is DealAuditNarrative:
            return DealAuditNarrative(corrected_policy="refundable", rationale="r",
                                      content_team_note="n")
        return MerchantEmailDraft(subject="Follow-up", body="Thank you.", tone="collaborative",
                                  asks=["decide"])


@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("EQT_STATE_DIR", str(tmp_path))
    return tmp_path


@pytest.fixture
def full():
    return connect()


def open_case(con) -> QualityCase:
    s = next(x for x in policy_misconfig.detect(con) if x.scope == demo.MERCHANT)
    breach = check(con, s.standard_id, s.scope)
    c = QualityCase(case_id=case_id(s), standard_id=s.standard_id, signal_type=s.type,
                    scope=s.scope, title=s.title, severity=s.severity.value, breach=breach,
                    evidence=s.evidence, exposure=exposure(con, s),
                    action=CorrectiveAction(description="d", owner="Content",
                                            deal_ids=breach.breaching_ids, new_policy="refundable"),
                    draft={"subject": "First", "body": "Please fix.", "tone": "firm", "asks": []})
    c.approval = cli.approval.required(c)
    c.status = "awaiting_approval"
    return c


def test_nothing_is_sent_without_approval(state, full):
    with pytest.raises(cli.approval.ApprovalError):
        cli.loop.send(open_case(full), {"subject": "s", "body": "b", "tone": "firm"}, OPEN)
    assert not (state / "outbox").exists()


def test_partial_reply_corrects_only_confirmed_deals_and_follows_up(state, full):
    case, llm = open_case(full), FakeLLM()
    assert case.case_id == demo.CASE_ID
    orders_before = query(full, "SELECT count(*) AS n FROM orders WHERE is_final_sale_misconfigured")
    first = cli.approve(case, "tester", "ops_lead")
    second = cli.reply(full, llm, case, demo.REPLY.read_text())

    assert overlay.load()[0]["deal_ids"] == CONFIRMED
    assert case.status == "partially_remediated"
    assert case.verification.configuration == "failed"
    assert case.verification.remaining_breaches == 3
    assert case.verification.customer_outcome == "pending"
    assert query(full, "SELECT count(*) AS n FROM orders WHERE is_final_sale_misconfigured") \
        == orders_before
    one, two = (state / "outbox" / first).read_text(), (state / "outbox" / second).read_text()
    assert one != two and all(d in two for d in OPEN) and not any(d in two for d in CONFIRMED)
    assert "First" in llm.prompts["merchant_comms"]  # the follow-up read the memory file
    assert "finance review" in memory.read(demo.MERCHANT)
    sent = llm.prompts["merchant_comms"].split("MEMORY FILE")[0]
    assert not any(k in sent for k in ("refund_rate", "outcomes", "contacts", "refunds_usd"))
    for d in OPEN:  # figures under the email match the source rows for that deal
        r = query(full, "SELECT count(*) AS n, sum(refund_amount_usd) AS usd FROM orders "
                        "WHERE deal_id = ?", [d])[0]
        assert f"{d}: {r['n']} orders, ${r['usd']:,.2f} refunded" in two
    assert "D-06CD6682" not in llm.prompts["deal_auditor"]  # audit ran on the corrected catalog


def test_full_confirmation_verifies_configuration_only(state, full):
    case = open_case(full)
    cli.approve(case, "tester", "ops_lead")
    overlay.add(case.case_id, OPEN, "refundable", "merchant_reply")
    assert cli.reply(full, FakeLLM(), case, demo.REPLY.read_text()) is None
    assert case.status == "config_verified" and case.verification.customer_outcome == "pending"


def test_guard_needs_the_id_in_the_reply():
    r = ReplyReading(intent="confirms_all", confirmed_deal_ids=OPEN, declined_deal_ids=[],
                     declined_reason="", commitment_summary="", tone_note="")
    assert guard(r, OPEN, "All done, thanks.") == []


def test_reset_refuses_history_and_removes_nothing(state, full):
    (state / "keep.txt").write_text("x")
    cli.approve(open_case(full), "tester", "ops_lead")
    before = sorted(p.name for p in state.rglob("*"))
    with pytest.raises(StateConflict):
        cli.reset()
    assert sorted(p.name for p in state.rglob("*")) == before


def test_budget_stops_before_a_live_call(tmp_path, monkeypatch):
    monkeypatch.setenv("EQT_BUDGET_USD", "0.20")
    monkeypatch.setitem(llm_module.SPENT, "list_usd", 0.20)
    with pytest.raises(BudgetExceeded):
        LLM(Ledger(), cache_dir=tmp_path).structured("a", "specialist", "s", "p", ReplyReading)


def test_follow_up_with_a_foreign_number_is_held(state, full):
    class Inventive(FakeLLM):
        def structured(self, agent, role, system, prompt, schema, signal=""):
            out = super().structured(agent, role, system, prompt, schema, signal)
            if schema is MerchantEmailDraft:
                out.body = "You had 80 contacts."
            return out

    case = open_case(full)
    cli.approve(case, "tester", "ops_lead")
    assert cli.reply(full, Inventive(), case, demo.REPLY.read_text()) is None
    assert len(list((state / "outbox").glob("*.txt"))) == 1
    assert case.history[-1].startswith("follow-up held")
