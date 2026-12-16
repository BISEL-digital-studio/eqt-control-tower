"""Model providers behind one call: structured(model, system, prompt, schema, effort).

Anthropic keeps its native SDK. Gemini, DeepSeek and OpenAI share one
OpenAI-compatible adapter. A provider never hands a call to another provider:
on failure it raises ProviderError and the caller logs it.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from typing import TypeVar

from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)


class ProviderError(RuntimeError):
    def __init__(self, provider: str, model: str, message: str, usage: "Usage | None" = None):
        super().__init__(f"[{provider}/{model}] {message}")
        self.provider, self.model, self.usage = provider, model, usage or Usage()


class ModelRefusal(ProviderError):
    pass


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    attempts: int = 0
    served_model: str = ""

    def add(self, other: "Usage") -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.cache_read_tokens += other.cache_read_tokens


def max_attempts() -> int:
    return max(1, int(os.environ.get("EQT_MAX_ATTEMPTS", "3")))


class AnthropicProvider:
    name = "anthropic"
    FALLBACK_BETA = "server-side-fallback-2026-07-01"

    def __init__(self, client=None):
        self._client = client

    def structured(self, model: str, system: str, prompt: str, schema: type[T],
                   effort: str) -> tuple[T, Usage]:
        import anthropic

        if self._client is None:
            self._client = anthropic.Anthropic()
        kwargs = dict(model=model, max_tokens=8000, system=system,
                      messages=[{"role": "user", "content": prompt}],
                      output_format=schema, output_config={"effort": effort})
        try:
            if model.startswith("claude-opus"):
                # Anthropic-side refusal fallback stays within Claude; the served
                # model is recorded in the ledger, so it is never silent.
                resp = self._client.beta.messages.parse(betas=[self.FALLBACK_BETA],
                                                        fallbacks="default", **kwargs)
            else:
                resp = self._client.messages.parse(**kwargs)
        except anthropic.APIError as e:
            raise ProviderError(self.name, model, f"{type(e).__name__}: {e}") from e
        u = Usage(resp.usage.input_tokens, resp.usage.output_tokens,
                  resp.usage.cache_read_input_tokens or 0, 1, resp.model)
        if resp.stop_reason == "refusal":
            raise ModelRefusal(self.name, model, f"declined: {resp.stop_details}", u)
        if resp.parsed_output is None:
            raise ProviderError(self.name, model, f"no parseable output ({resp.stop_reason})", u)
        return resp.parsed_output, u


class OpenAICompatProvider:
    """Chat Completions over OpenAI, Gemini or DeepSeek.

    mode "schema": server-enforced JSON schema via chat.completions.parse.
    mode "json_object": valid-JSON mode only (DeepSeek); the schema goes in the
    prompt and Pydantic validates. Empty or invalid output is retried up to
    EQT_MAX_ATTEMPTS times; tokens of failed attempts still count.
    """

    def __init__(self, name: str, base_url: str | None, key_env: str, mode: str,
                 effort: bool = True, client=None):
        self.name, self.base_url, self.key_env = name, base_url, key_env
        self.mode, self.send_effort, self._client = mode, effort, client

    def _get_client(self):
        if self._client is None:
            import openai

            key = os.environ.get(self.key_env)
            if not key:
                raise ProviderError(self.name, "-", f"{self.key_env} is not set")
            self._client = openai.OpenAI(api_key=key, base_url=self.base_url)
        return self._client

    @staticmethod
    def _usage(resp) -> Usage:
        u = getattr(resp, "usage", None)
        if u is None:
            return Usage(served_model=getattr(resp, "model", "") or "")
        prompt = u.prompt_tokens or 0
        # Bill output as total minus prompt so thinking tokens are counted even
        # when a provider leaves them out of completion_tokens.
        out = max(u.completion_tokens or 0, (u.total_tokens or 0) - prompt)
        details = getattr(u, "prompt_tokens_details", None)
        cached = (getattr(details, "cached_tokens", 0) or 0) if details else 0
        return Usage(prompt, out, cached, 0, getattr(resp, "model", "") or "")

    def _once(self, client, model: str, system: str, prompt: str, schema: type[T],
              effort: str) -> tuple[T | None, Usage, str]:
        import openai

        extra = {"reasoning_effort": effort} if self.send_effort else {}
        if self.mode == "schema":
            msgs = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
            try:
                resp = client.chat.completions.parse(model=model, messages=msgs,
                                                     response_format=schema, **extra)
            except (openai.LengthFinishReasonError, openai.ContentFilterFinishReasonError,
                    ValidationError, json.JSONDecodeError) as e:
                return None, Usage(), f"{type(e).__name__}"
            msg = resp.choices[0].message
            if getattr(msg, "refusal", None):
                return None, self._usage(resp), f"refusal: {msg.refusal}"
            return msg.parsed, self._usage(resp), "" if msg.parsed is not None else "empty"
        sys_json = (f"{system}\n\nReply with one JSON object only, matching this JSON schema:\n"
                    f"{json.dumps(schema.model_json_schema())}")
        resp = client.chat.completions.create(
            model=model, response_format={"type": "json_object"},
            messages=[{"role": "system", "content": sys_json},
                      {"role": "user", "content": prompt}], **extra)
        u = self._usage(resp)
        text = (resp.choices[0].message.content or "").strip()
        if not text:
            return None, u, "empty"
        try:
            return schema.model_validate_json(text), u, ""
        except ValidationError as e:
            return None, u, f"schema validation failed: {e.error_count()} errors"

    def structured(self, model: str, system: str, prompt: str, schema: type[T],
                   effort: str) -> tuple[T, Usage]:
        import openai

        client = self._get_client()
        total, reasons = Usage(), []
        for attempt in range(1, max_attempts() + 1):
            total.attempts = attempt
            try:
                out, u, why = self._once(client, model, system, prompt, schema, effort)
            except openai.APIError as e:  # SDK already retried 429/5xx with backoff
                raise ProviderError(self.name, model, f"{type(e).__name__}: {e}", total) from e
            total.add(u)
            total.served_model = u.served_model or total.served_model or model
            if out is not None:
                return out, total
            reasons.append(why)
            time.sleep(min(2 ** attempt, 8) * float(os.environ.get("EQT_RETRY_SLEEP", "0.5")))
        raise ProviderError(self.name, model, f"no valid output after {total.attempts} "
                                              f"attempts: {reasons}", total)
