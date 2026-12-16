"""Provider switch: routing, retries, ledger, no cross-provider fallback. No network."""
import json
from types import SimpleNamespace as NS

import pytest

from eqt.agents import orchestrator
from eqt.agents.llm import LLM, ProviderError
from eqt.agents.providers import OpenAICompatProvider
from eqt.agents.routing import route
from eqt.agents.schemas import OrchestratorDecision
from eqt.obs.ledger import Ledger
from eqt.sentinel import run_all

GOOD = {"calls": [{"specialist": "root_cause", "reason": "case file"}], "rationale": "r"}


def resp(content=None, parsed=None, prompt=100, completion=20, total=None, model="m-served"):
    msg = NS(content=content, parsed=parsed, refusal=None)
    usage = NS(prompt_tokens=prompt, completion_tokens=completion,
               total_tokens=total if total is not None else prompt + completion,
               prompt_tokens_details=None)
    return NS(choices=[NS(message=msg)], usage=usage, model=model)


class FakeClient:
    """Returns queued responses from both parse() and create()."""

    def __init__(self, queue):
        self.queue, self.calls = list(queue), []
        self.chat = NS(completions=NS(parse=self._next, create=self._next))

    def _next(self, **kw):
        self.calls.append(kw)
        return self.queue.pop(0)


@pytest.fixture(autouse=True)
def gemini_env(monkeypatch):
    monkeypatch.setenv("EQT_ORCHESTRATOR_PROVIDER", "gemini")
    monkeypatch.setenv("EQT_SPECIALIST_PROVIDER", "gemini")
    monkeypatch.setenv("EQT_RETRY_SLEEP", "0")
    for k in ("EQT_ORCHESTRATOR_MODEL", "EQT_SPECIALIST_MODEL", "EQT_FREE_TIER"):
        monkeypatch.delenv(k, raising=False)


def test_routes_are_independent_per_role(monkeypatch):
    monkeypatch.setenv("EQT_SPECIALIST_PROVIDER", "deepseek")
    assert (route("orchestrator").provider, route("orchestrator").model) == ("gemini", "gemini-3.8-flash")
    assert (route("specialist").provider, route("specialist").model) == ("deepseek", "deepseek-flash")
    monkeypatch.setenv("EQT_SPECIALIST_MODEL", "deepseek-v4-pro")
    assert route("specialist").model == "deepseek-v4-pro"


def test_anthropic_stays_default(monkeypatch):
    monkeypatch.delenv("EQT_ORCHESTRATOR_PROVIDER")
    assert route("orchestrator").model == "claude-opus-5-5"


def test_unknown_provider_fails_fast(monkeypatch):
    monkeypatch.setenv("EQT_ORCHESTRATOR_PROVIDER", "mistral")
    with pytest.raises(ValueError):
        route("orchestrator")


def test_schema_mode_records_provider_model_and_cost(tmp_path):
    fake = FakeClient([resp(parsed=OrchestratorDecision(**GOOD), prompt=1000, completion=50,
                            total=1400, model="gemini-3.8-flash")])
    llm = LLM(Ledger(), cache_dir=tmp_path,
              providers={"gemini": OpenAICompatProvider("gemini", None, "X", "schema", client=fake)})
    out = llm.structured("orchestrator", "orchestrator", "sys", "p", OrchestratorDecision)
    assert out.calls[0].specialist == "root_cause"
    e = llm.ledger.entries[0]
    assert (e.provider, e.model, e.source, e.attempts) == ("gemini", "gemini-3.8-flash", "api", 1)
    assert e.output_tokens == 400  # thinking tokens counted from total - prompt
    assert e.list_usd == pytest.approx((1000 * 0.75 + 400 * 3.75) / 1e6)
    assert fake.calls[0]["reasoning_effort"] == "medium"


def test_empty_and_invalid_json_are_retried_then_succeed(tmp_path):
    fake = FakeClient([resp(content="  "), resp(content='{"calls": "nope"}'),
                       resp(content=json.dumps(GOOD))])
    p = OpenAICompatProvider("deepseek", None, "X", "json_object", effort=False, client=fake)
    out, u = p.structured("deepseek-flash", "s", "p", OrchestratorDecision, "low")
    assert out.rationale == "r" and u.attempts == 3 and u.input_tokens == 300
    assert "reasoning_effort" not in fake.calls[0]


def test_exhausted_retries_raise_and_log_without_switching_provider(con, tmp_path):
    fake = FakeClient([resp(parsed=None)] * 6)  # orchestrator, then root_cause
    other = FakeClient([])
    llm = LLM(Ledger(), cache_dir=tmp_path, providers={
        "gemini": OpenAICompatProvider("gemini", None, "X", "schema", client=fake),
        "anthropic": other, "openai": other, "deepseek": other})
    sig = next(s for s in run_all(con) if s.type == "repeat_root_cause")
    f = orchestrator.handle(con, sig, llm)
    assert f.decided_by == "fallback_default" and "gemini" in f.decision.rationale
    assert llm.errors and llm.errors[0]["provider"] == "gemini"
    assert other.calls == []  # no other provider was touched
    assert [r.status for r in f.results] == ["error"]  # the specialist failure is kept, not hidden
    assert sum(e.source == "error" and e.attempts == 3 for e in llm.ledger.entries) == 2


def test_free_tier_costs_zero_but_keeps_list_price(monkeypatch):
    monkeypatch.setenv("EQT_FREE_TIER", "gemini")
    e = Ledger().record("a", "gemini", "gemini-3.5-flash-lite", input_tokens=1000, output_tokens=100)
    assert e.usd == 0 and e.list_usd > 0


def test_replay_needs_no_api_key(con, tmp_path, monkeypatch):
    for k in ("GEMINI_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    sig = next(s for s in run_all(con) if s.type == "repeat_root_cause")
    dry = LLM(Ledger(), dry_run=True, cache_dir=tmp_path)
    orchestrator.decide(sig, dry)
    d = dry.dry_runs[0]
    key = LLM.key(route("orchestrator"), d.system, d.prompt, OrchestratorDecision)
    (tmp_path / f"{key}.json").write_text(json.dumps({"output": GOOD}))
    rep = LLM(Ledger(), replay=True, cache_dir=tmp_path)
    decision, by = orchestrator.decide(sig, rep)
    assert by == "orchestrator" and rep.ledger.entries[0].source == "disk_cache"
