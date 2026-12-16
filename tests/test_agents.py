"""Agent wiring without spending tokens: dry runs, the disk cache, replay, guards."""
import json

import pytest

from eqt.agents import orchestrator
from eqt.agents.common import unverified_numbers
from eqt.agents.llm import LLM, ReplayMiss
from eqt.agents.routing import route
from eqt.agents.schemas import OrchestratorDecision
from eqt.obs.ledger import Ledger
from eqt.sentinel import run_all


@pytest.fixture
def llm(tmp_path):
    return LLM(Ledger(), dry_run=True, cache_dir=tmp_path)


def test_dry_run_handles_every_signal_without_model_calls(con, llm):
    for s in run_all(con):
        f = orchestrator.handle(con, s, llm)
        assert f.decided_by == "dry_run_default"
        for r in f.results:
            assert r.status in {"ok", "not_applicable", "dry_run"}
            assert r.narrative is None  # nothing invented without a model
    assert all(e.usd == 0 for e in llm.ledger.entries)
    assert {d.agent for d in llm.dry_runs} >= {"orchestrator"}


def test_cached_output_is_reused_and_free(con, tmp_path):
    sig = next(s for s in run_all(con) if s.type == "repeat_root_cause")
    llm = LLM(Ledger(), dry_run=True, cache_dir=tmp_path)
    orchestrator.decide(sig, llm)
    d = llm.dry_runs[0]
    key = llm.key(route("orchestrator"), d.system, d.prompt, OrchestratorDecision)
    canned = {"calls": [{"specialist": "root_cause", "reason": "case file"}], "rationale": "x"}
    (tmp_path / f"{key}.json").write_text(json.dumps({"output": canned}))
    replay = LLM(Ledger(), replay=True, cache_dir=tmp_path)
    decision, by = orchestrator.decide(sig, replay)
    assert by == "orchestrator" and decision.calls[0].specialist == "root_cause"
    assert replay.ledger.entries[0].source == "disk_cache" and replay.ledger.entries[0].usd == 0


def test_replay_miss_fails_loudly(con, tmp_path):
    sig = run_all(con)[0]
    with pytest.raises(ReplayMiss):
        orchestrator.decide(sig, LLM(Ledger(), replay=True, cache_dir=tmp_path))


def test_number_guard_flags_invented_figures():
    facts = {"orders": 120, "refund_rate": 0.272, "refunds_usd": 1534.5}
    assert unverified_numbers("You had 120 orders, 27.2% refunded, $1,534.50 back.", facts) == []
    assert unverified_numbers("Refunds hit $9,999 last month.", facts) == ["9,999"]
