"""Thin LLM wrapper with schema-enforced output.

Structured output is done via Anthropic tool-use: we hand the model the Pydantic
JSON schema as a tool definition and force that tool. This is far more reliable
than asking for JSON in prose and parsing whatever comes back.

Four implementations:
- `AnthropicClient` — real calls, needs PITCHFORGE_ANTHROPIC_API_KEY
- `OpenAIClient` — real calls, needs PITCHFORGE_OPENAI_API_KEY. Same idea, but
  structured output is forced through Chat Completions function-calling
  instead of Anthropic's tool-use.
- `HeuristicClient` — no network, regex/keyword extraction. Not as good, but it
  keeps the demo and every test runnable offline.
- `ScriptedClient` — returns pre-baked objects, for deterministic tests.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Protocol, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from .config import get_settings

log = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_VERSION = "2023-06-01"
OPENAI_URL = "https://api.openai.com/v1/chat/completions"


class LLMError(RuntimeError):
    pass


class LLMClient(Protocol):
    name: str

    async def complete_model(
        self, schema: type[T], *, system: str, prompt: str, tool_name: str = "extract"
    ) -> T:
        ...


def _inline_defs(schema: dict[str, Any]) -> dict[str, Any]:
    """Anthropic's tool schema validator dislikes some $ref/$defs shapes.

    Pydantic emits $defs for nested models; resolving them inline keeps the tool
    definition simple and portable to other providers later.
    """
    defs = schema.pop("$defs", {})

    def resolve(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node and node["$ref"].startswith("#/$defs/"):
                target = defs.get(node["$ref"].split("/")[-1], {})
                merged = {k: v for k, v in node.items() if k != "$ref"}
                return resolve({**target, **merged})
            return {k: resolve(v) for k, v in node.items()}
        if isinstance(node, list):
            return [resolve(item) for item in node]
        return node

    return resolve(schema)


class AnthropicClient:
    name = "anthropic"

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self.settings = get_settings()
        if not self.settings.anthropic_api_key:
            raise LLMError(
                "PITCHFORGE_ANTHROPIC_API_KEY is not set; "
                "use HeuristicClient for offline runs"
            )
        self._client = client

    async def complete_model(
        self, schema: type[T], *, system: str, prompt: str, tool_name: str = "extract"
    ) -> T:
        settings = self.settings
        tool = {
            "name": tool_name,
            "description": schema.__doc__ or f"Return a {schema.__name__}.",
            "input_schema": _inline_defs(schema.model_json_schema()),
        }
        payload = {
            "model": settings.llm_model,
            "max_tokens": settings.llm_max_tokens,
            "system": system,
            "tools": [tool],
            "tool_choice": {"type": "tool", "name": tool_name},
            "messages": [{"role": "user", "content": prompt}],
        }
        headers = {
            "x-api-key": settings.anthropic_api_key,
            "anthropic-version": ANTHROPIC_VERSION,
            "content-type": "application/json",
        }

        client = self._client
        owns = client is None
        if client is None:
            client = httpx.AsyncClient(timeout=settings.llm_timeout_s)
        try:
            resp = await client.post(ANTHROPIC_URL, headers=headers, json=payload)
            if resp.status_code >= 400:
                raise LLMError(f"anthropic {resp.status_code}: {resp.text[:400]}")
            data = resp.json()
        except httpx.HTTPError as exc:
            raise LLMError(f"anthropic request failed: {exc}") from exc
        finally:
            if owns:
                await client.aclose()

        for block in data.get("content", []):
            if block.get("type") == "tool_use" and block.get("name") == tool_name:
                try:
                    return schema.model_validate(block.get("input") or {})
                except ValidationError as exc:
                    raise LLMError(
                        f"model output failed {schema.__name__} validation: {exc}"
                    ) from exc
        raise LLMError(f"no tool_use block in response: {json.dumps(data)[:400]}")


class OpenAIClient:
    name = "openai"

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self.settings = get_settings()
        if not self.settings.openai_api_key:
            raise LLMError(
                "PITCHFORGE_OPENAI_API_KEY is not set; "
                "use HeuristicClient for offline runs"
            )
        self._client = client

    async def complete_model(
        self, schema: type[T], *, system: str, prompt: str, tool_name: str = "extract"
    ) -> T:
        settings = self.settings
        tool = {
            "type": "function",
            "function": {
                "name": tool_name,
                "description": schema.__doc__ or f"Return a {schema.__name__}.",
                "parameters": _inline_defs(schema.model_json_schema()),
            },
        }
        payload = {
            "model": settings.openai_model,
            # OpenAI renamed this field; newer models (the GPT-5.x line included)
            # reject the old "max_tokens" name outright with a 400.
            "max_completion_tokens": settings.llm_max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            "tools": [tool],
            # Force the one function, same as Anthropic's tool_choice above —
            # otherwise the model is free to reply in prose instead.
            "tool_choice": {"type": "function", "function": {"name": tool_name}},
        }
        if settings.openai_reasoning_effort:
            # Omitted when blank — older non-reasoning models reject this parameter outright.
            payload["reasoning_effort"] = settings.openai_reasoning_effort
        headers = {
            "Authorization": f"Bearer {settings.openai_api_key}",
            "content-type": "application/json",
        }

        client = self._client
        owns = client is None
        if client is None:
            client = httpx.AsyncClient(timeout=settings.llm_timeout_s)
        try:
            resp = await client.post(OPENAI_URL, headers=headers, json=payload)
            if resp.status_code >= 400:
                raise LLMError(f"openai {resp.status_code}: {resp.text[:400]}")
            data = resp.json()
        except httpx.HTTPError as exc:
            raise LLMError(f"openai request failed: {exc}") from exc
        finally:
            if owns:
                await client.aclose()

        choices = data.get("choices") or []
        if not choices:
            raise LLMError(f"no choices in response: {json.dumps(data)[:400]}")

        tool_calls = (choices[0].get("message") or {}).get("tool_calls") or []
        for call in tool_calls:
            fn = call.get("function", {})
            if fn.get("name") != tool_name:
                continue
            try:
                arguments = json.loads(fn.get("arguments") or "{}")
            except json.JSONDecodeError as exc:
                raise LLMError(f"model returned invalid JSON arguments: {exc}") from exc
            try:
                return schema.model_validate(arguments)
            except ValidationError as exc:
                raise LLMError(
                    f"model output failed {schema.__name__} validation: {exc}"
                ) from exc
        raise LLMError(f"no tool call in response: {json.dumps(data)[:400]}")


class ScriptedClient:
    """Returns queued objects in order. For deterministic tests."""

    name = "scripted"

    def __init__(self, responses: list[BaseModel]) -> None:
        self._responses = list(responses)
        self.prompts: list[str] = []

    async def complete_model(
        self, schema: type[T], *, system: str, prompt: str, tool_name: str = "extract"
    ) -> T:
        self.prompts.append(prompt)
        if not self._responses:
            raise LLMError("ScriptedClient ran out of responses")
        value = self._responses.pop(0)
        if not isinstance(value, schema):
            raise LLMError(f"scripted response is {type(value).__name__}, want {schema.__name__}")
        return value


def default_client() -> LLMClient:
    """PITCHFORGE_LLM_PROVIDER wins if set; otherwise pick by whichever key is
    present (anthropic first, then openai); heuristic fallback otherwise.
    """
    from .stages.heuristic import HeuristicClient  # local import avoids a cycle

    settings = get_settings()
    provider = settings.llm_provider.strip().lower()

    if provider == "anthropic":
        return AnthropicClient()
    if provider == "openai":
        return OpenAIClient()
    if provider == "heuristic":
        return HeuristicClient()
    if provider:
        raise LLMError(
            f"unknown PITCHFORGE_LLM_PROVIDER={provider!r}; "
            "use anthropic, openai or heuristic"
        )

    if settings.anthropic_api_key:
        return AnthropicClient()
    if settings.openai_api_key:
        return OpenAIClient()
    log.warning("no LLM API key set — falling back to offline heuristic extractor")
    return HeuristicClient()
