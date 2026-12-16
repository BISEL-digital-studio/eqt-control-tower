"""One door to the models: routing, structured output, disk cache, dry run, ledger.

Agents ask for a role ("orchestrator" or "specialist"); routing.py maps the role
to a provider and model from the environment. The cache lives in runs/cache/
(committed) so a clean clone can `--replay` with no API key. The cache key is
provider + model + system + prompt + output schema, so providers never mix.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel

from eqt.agents.providers import ModelRefusal, ProviderError
from eqt.agents.routing import Route, make_provider, route
from eqt.config import ROOT, budget_usd
from eqt.obs.ledger import Ledger

CACHE_DIR = ROOT / "runs" / "cache"
T = TypeVar("T", bound=BaseModel)
SPENT = {"list_usd": 0.0}  # live spend in this process, across every LLM instance

__all__ = ["LLM", "DryRun", "ReplayMiss", "BudgetExceeded", "ProviderError", "ModelRefusal"]


class DryRun(BaseModel):
    agent: str
    provider: str
    model: str
    system: str
    prompt: str
    output_schema: dict


class ReplayMiss(RuntimeError):
    """--replay was asked for a call that is not in the cache."""


class BudgetExceeded(RuntimeError):
    """EQT_BUDGET_USD is used up; no further live call is made."""


class LLM:
    def __init__(self, ledger: Ledger, dry_run: bool = False, replay: bool = False,
                 cache_dir: Path = CACHE_DIR, providers: dict | None = None):
        self.ledger, self.dry_run, self.replay = ledger, dry_run, replay
        self.cache_dir = cache_dir
        self.dry_runs: list[DryRun] = []
        self.errors: list[dict] = []
        self._providers = providers or {}

    def _provider(self, name: str):
        if name not in self._providers:
            self._providers[name] = make_provider(name)
        return self._providers[name]

    @staticmethod
    def key(r: Route, system: str, prompt: str, schema: type[BaseModel]) -> str:
        blob = json.dumps([r.provider, r.model, system, prompt, schema.model_json_schema()],
                          sort_keys=True)
        return hashlib.sha256(blob.encode()).hexdigest()[:32]

    def structured(self, agent: str, role: str, system: str, prompt: str,
                   schema: type[T], signal: str = "") -> T | None:
        """Return a validated `schema` instance, or None on a dry run."""
        r = route(role)
        common = dict(agent=agent, provider=r.provider, model=r.model, signal=signal)
        path = self.cache_dir / f"{self.key(r, system, prompt, schema)}.json"
        if path.exists():
            hit = json.loads(path.read_text())
            self.ledger.record(**common, source="disk_cache",
                               served_model=hit.get("served_model", r.model))
            return schema.model_validate(hit["output"])
        if self.dry_run:
            self.dry_runs.append(DryRun(agent=agent, provider=r.provider, model=r.model,
                                        system=system, prompt=prompt,
                                        output_schema=schema.model_json_schema()))
            self.ledger.record(**common, source="dry_run")
            return None
        if self.replay:
            raise ReplayMiss(f"{agent}: no cached {r.provider}/{r.model} output for {path.name}. "
                             "Leftover memory changes prompts: use a new EQT_STATE_DIR.")
        limit = budget_usd()
        if limit is not None and SPENT["list_usd"] >= limit:
            raise BudgetExceeded(f"spent ${SPENT['list_usd']:.4f} of ${limit:.2f}; {agent} not called")
        try:
            out, u = self._provider(r.provider).structured(r.model, system, prompt, schema,
                                                           r.effort)
        except ProviderError as e:
            failed = self.ledger.record(**common, source="error", input_tokens=e.usage.input_tokens,
                               output_tokens=e.usage.output_tokens, attempts=e.usage.attempts)
            SPENT["list_usd"] += failed.list_usd
            self.errors.append({"agent": agent, "signal": signal, "provider": r.provider,
                                "model": r.model, "error": str(e)})
            raise
        entry = self.ledger.record(**common, source="api", input_tokens=u.input_tokens,
                           output_tokens=u.output_tokens, cache_read_tokens=u.cache_read_tokens,
                           attempts=u.attempts, served_model=u.served_model or r.model)
        SPENT["list_usd"] += entry.list_usd
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"agent": agent, "provider": r.provider, "model": r.model,
                                    "served_model": u.served_model or r.model,
                                    "output": out.model_dump(mode="json")}, indent=1))
        return out
