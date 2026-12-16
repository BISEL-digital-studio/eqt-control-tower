"""Cost ledger: provider, model, tokens and dollars per agent call, written every run."""
from __future__ import annotations

import os

from pydantic import BaseModel, Field

# USD per million tokens: (input, output, cached input). List prices from each
# provider's pricing page on 2026-12-14. DeepSeek uses peak rates (off-peak is
# half). Gemini 3.8 Flash doubles on 2027-01-01.
PRICES = {
    "claude-opus-5-5": (4.00, 20.00, 0.20),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
    "gemini-3.8-flash": (0.75, 3.75, 0.075),
    "gemini-3.6-flash": (0.75, 3.75, 0.075),
    "gemini-3.5-flash-lite": (0.30, 2.50, 0.03),
    "deepseek-v4-pro": (1.32, 3.96, 0.044),
    "deepseek-flash": (0.30, 1.20, 0.006),
    "gpt-5.4-mini": (0.75, 4.50, 0.075),
    "gpt-6-luna": (0.10, 0.50, 0.01),
}


def free_tier_providers() -> set[str]:
    """Providers whose calls cost nothing for this account (EQT_FREE_TIER=gemini,...)."""
    return {p.strip().lower() for p in os.environ.get("EQT_FREE_TIER", "").split(",") if p.strip()}


class LedgerEntry(BaseModel):
    agent: str
    provider: str
    model: str
    served_model: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    attempts: int = 0
    list_usd: float = 0.0  # what the tokens cost at list price
    usd: float = 0.0  # what this account pays (0 on a free tier)
    price_known: bool = True
    source: str = "api"  # api | disk_cache | dry_run | deterministic | error
    signal: str = ""


class Ledger(BaseModel):
    entries: list[LedgerEntry] = Field(default_factory=list)

    def record(self, agent: str, provider: str, model: str, signal: str = "",
               source: str = "api", input_tokens: int = 0, output_tokens: int = 0,
               cache_read_tokens: int = 0, attempts: int = 0,
               served_model: str = "") -> LedgerEntry:
        price = PRICES.get(served_model or model) or PRICES.get(model)
        list_usd = 0.0
        if source in ("api", "error") and price:
            p_in, p_out, p_cached = price
            uncached = max(input_tokens - cache_read_tokens, 0)
            list_usd = (uncached * p_in + cache_read_tokens * p_cached
                        + output_tokens * p_out) / 1_000_000
        usd = 0.0 if provider in free_tier_providers() else list_usd
        e = LedgerEntry(agent=agent, provider=provider, model=model,
                        served_model=served_model or model, signal=signal, source=source,
                        input_tokens=input_tokens, output_tokens=output_tokens,
                        cache_read_tokens=cache_read_tokens, attempts=attempts,
                        list_usd=round(list_usd, 6), usd=round(usd, 6),
                        price_known=price is not None or source not in ("api", "error"))
        self.entries.append(e)
        return e

    def totals(self) -> dict:
        by_agent: dict[str, dict] = {}
        by_source: dict[str, int] = {}
        for e in self.entries:
            by_source[e.source] = by_source.get(e.source, 0) + 1
            a = by_agent.setdefault(e.agent, {"calls": 0, "input_tokens": 0, "output_tokens": 0,
                                              "usd": 0.0, "list_usd": 0.0, "models": set()})
            a["calls"] += 1
            a["input_tokens"] += e.input_tokens
            a["output_tokens"] += e.output_tokens
            a["usd"] += e.usd
            a["list_usd"] += e.list_usd
            a["models"].add(f"{e.provider}/{e.served_model}")
        for a in by_agent.values():
            a["models"] = sorted(a["models"])
            a["usd"], a["list_usd"] = round(a["usd"], 6), round(a["list_usd"], 6)
        return {"usd": round(sum(e.usd for e in self.entries), 6),
                "list_usd": round(sum(e.list_usd for e in self.entries), 6),
                "input_tokens": sum(e.input_tokens for e in self.entries),
                "output_tokens": sum(e.output_tokens for e in self.entries),
                "calls": len(self.entries), "by_source": by_source, "by_agent": by_agent}
