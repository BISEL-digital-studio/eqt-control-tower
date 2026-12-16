"""Which provider and model each role uses, from environment variables.

EQT_ORCHESTRATOR_PROVIDER / EQT_ORCHESTRATOR_MODEL
EQT_SPECIALIST_PROVIDER   / EQT_SPECIALIST_MODEL
Provider defaults to anthropic. Model defaults to that provider's default for
the role. Model ids verified against each provider's docs on 2026-12-14.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

from eqt.agents.providers import AnthropicProvider, OpenAICompatProvider

ROLES = ("orchestrator", "specialist")

DEFAULT_MODELS = {
    "anthropic": {"orchestrator": "claude-opus-5-5", "specialist": "claude-haiku-5-5"},
    "gemini": {"orchestrator": "gemini-3.8-flash", "specialist": "gemini-3.5-flash-lite"},
    "deepseek": {"orchestrator": "deepseek-v4-pro", "specialist": "deepseek-flash"},
    "openai": {"orchestrator": "gpt-5.4-mini", "specialist": "gpt-6-luna"},
}
EFFORT = {"orchestrator": "medium", "specialist": "low"}


def make_provider(name: str):
    if name == "anthropic":
        return AnthropicProvider()
    if name == "gemini":
        return OpenAICompatProvider("gemini", "https://generativelanguage.googleapis.com/v1beta/openai/",
                                    "GEMINI_API_KEY", mode="schema")
    if name == "deepseek":
        return OpenAICompatProvider("deepseek", "https://api.deepseek.com", "DEEPSEEK_API_KEY",
                                    mode="json_object", effort=False)
    if name == "openai":
        return OpenAICompatProvider("openai", None, "OPENAI_API_KEY", mode="schema")
    raise ValueError(f"unknown provider {name!r}; expected one of {sorted(DEFAULT_MODELS)}")


@dataclass(frozen=True)
class Route:
    role: str
    provider: str
    model: str
    effort: str


def route(role: str) -> Route:
    if role not in ROLES:
        raise ValueError(f"unknown role {role!r}")
    prefix = f"EQT_{role.upper()}"
    provider = os.environ.get(f"{prefix}_PROVIDER", "anthropic").strip().lower() or "anthropic"
    if provider not in DEFAULT_MODELS:
        raise ValueError(f"{prefix}_PROVIDER={provider!r} is not one of {sorted(DEFAULT_MODELS)}")
    model = os.environ.get(f"{prefix}_MODEL", "").strip() or DEFAULT_MODELS[provider][role]
    return Route(role, provider, model, EFFORT[role])


def routes() -> dict[str, Route]:
    return {r: route(r) for r in ROLES}
