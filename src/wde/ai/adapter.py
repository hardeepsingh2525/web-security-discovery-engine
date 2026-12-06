"""LLM adapter (architecture §8, TD-005/006, D-018).

Provider independence over plain HTTP: two backends cover Anthropic and every
OpenAI-compatible endpoint (OpenAI, Azure, vLLM, Ollama, gateways). Model
selection per role is entirely operator configuration — no defaults.

Structured output: JSON instruction + Pydantic validation + one repair
round-trip carrying the validation error. Unusable output raises LLMError so
tasks fail visibly rather than silently degrading (Rule 8).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Literal, Protocol

import httpx
import orjson
from pydantic import BaseModel, ValidationError
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from wde.errors import LLMError, SecretResolutionError

LLMRole = Literal["planner", "classifier", "vision", "auditor"]


def _retry_policy(func):
    """Retry on transport/HTTP errors with exponential backoff (4 attempts)."""
    return retry(
        retry=retry_if_exception_type((httpx.TransportError, httpx.HTTPStatusError)),
        wait=wait_exponential(multiplier=1, min=1, max=20),
        stop=stop_after_attempt(4),
        reraise=True,
    )(func)


@dataclass(frozen=True)
class Message:
    role: Literal["system", "user", "assistant"]
    content: str


@dataclass(frozen=True)
class RoleModelConfig:
    provider: str
    model: str
    max_tokens: int = 2048
    temperature: float = 0.0


@dataclass(frozen=True)
class LLMResult:
    role: str
    provider: str
    model: str
    text: str
    parsed: dict | None
    input_tokens: int
    output_tokens: int
    estimated_cost: float
    cache_hit: bool = False


class LLMBackend(Protocol):
    async def complete(
        self, cfg: RoleModelConfig, messages: list[Message], *, force_json: bool
    ) -> tuple[str, int, int]: ...


class AnthropicBackend:
    name = "anthropic"

    def __init__(self, client_factory=None) -> None:
        self._client_factory = client_factory

    def _client(self) -> httpx.AsyncClient:
        if self._client_factory is not None:
            return self._client_factory()
        return httpx.AsyncClient(timeout=120)

    @_retry_policy
    async def complete(
        self, cfg: RoleModelConfig, messages: list[Message], *, force_json: bool
    ) -> tuple[str, int, int]:
        api_key = os.environ.get("ANTHROPIC_API_KEY")
        if not api_key:
            raise SecretResolutionError("ANTHROPIC_API_KEY is not set in the environment")
        system = "\n\n".join(m.content for m in messages if m.role == "system")
        payload: dict[str, Any] = {
            "model": cfg.model,
            "max_tokens": cfg.max_tokens,
            "temperature": cfg.temperature,
            "messages": [
                {"role": m.role, "content": m.content} for m in messages if m.role != "system"
            ],
        }
        if system:
            payload["system"] = system
        async with self._client() as client:
            response = await client.post(
                "https://api.anthropic.com/v1/messages",
                headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"},
                json=payload,
            )
            response.raise_for_status()
            body = response.json()
        usage = body.get("usage", {})
        text = "".join(block.get("text", "") for block in body.get("content", []))
        return text, int(usage.get("input_tokens", 0)), int(usage.get("output_tokens", 0))


class OpenAICompatibleBackend:
    name = "openai-compatible"

    def __init__(
        self,
        base_url: str = "https://api.openai.com/v1",
        env_key: str = "OPENAI_API_KEY",
        client_factory=None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._env_key = env_key
        self._client_factory = client_factory

    def _client(self) -> httpx.AsyncClient:
        if self._client_factory is not None:
            return self._client_factory()
        return httpx.AsyncClient(timeout=120)

    @_retry_policy
    async def complete(
        self, cfg: RoleModelConfig, messages: list[Message], *, force_json: bool
    ) -> tuple[str, int, int]:
        api_key = os.environ.get(self._env_key)
        if not api_key:
            raise SecretResolutionError(f"{self._env_key} is not set in the environment")
        payload: dict[str, Any] = {
            "model": cfg.model,
            "max_tokens": cfg.max_tokens,
            "temperature": cfg.temperature,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
        }
        if force_json:
            payload["response_format"] = {"type": "json_object"}
        headers = {"Authorization": f"Bearer {api_key}"}
        async with self._client() as client:
            response = await client.post(
                f"{self._base_url}/chat/completions", headers=headers, json=payload
            )
            response.raise_for_status()
            body = response.json()
        usage = body.get("usage", {})
        text = body["choices"][0]["message"]["content"]
        return text, int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0))


def backend_for(provider: str) -> LLMBackend:
    if provider == "anthropic":
        return AnthropicBackend()
    if provider == "openai-compatible":
        base_url = os.environ.get("WDE_OPENAI_BASE_URL", "https://api.openai.com/v1")
        env_key = "WDE_OPENAI_API_KEY" if base_url != "https://api.openai.com/v1" else "OPENAI_API_KEY"
        return OpenAICompatibleBackend(base_url=base_url, env_key=env_key)
    raise LLMError(f"Unknown LLM provider: {provider}")


class LLMAdapter:
    """Entry point for all model calls; resolves per-role operator configuration."""

    def __init__(self, role_configs: dict[str, RoleModelConfig], price_table: dict[str, Any]) -> None:
        self._role_configs = role_configs
        self._price_table = price_table
        self._backends: dict[str, LLMBackend] = {}

    def _backend(self, provider: str) -> LLMBackend:
        if provider not in self._backends:
            self._backends[provider] = backend_for(provider)
        return self._backends[provider]

    def estimate_cost(self, provider: str, model: str, input_tokens: int, output_tokens: int) -> float:
        entry = self._price_table.get(f"{provider}/{model}", {})
        return round(
            input_tokens * entry.get("input_per_1k", 0.0) / 1000.0
            + output_tokens * entry.get("output_per_1k", 0.0) / 1000.0,
            6,
        )

    def role_config(self, role: LLMRole) -> RoleModelConfig:
        cfg = self._role_configs.get(role)
        if cfg is None:
            raise LLMError(
                f"No model configured for LLM role '{role}'; "
                "model selection is operator configuration (D-018)"
            )
        return cfg

    async def complete(
        self,
        role: LLMRole,
        messages: list[Message],
        *,
        schema: type[BaseModel] | None = None,
    ) -> LLMResult:
        cfg = self.role_config(role)
        backend = self._backend(cfg.provider)
        prompt_with_schema = messages
        if schema is not None:
            instruction = (
                "Respond with a single JSON object matching this JSON Schema exactly, "
                "with no additional commentary:\n"
                + orjson.dumps(schema.model_json_schema(), option=orjson.OPT_INDENT_2).decode()
            )
            prompt_with_schema = [*messages, Message(role="user", content=instruction)]

        text, in_tokens, out_tokens = await backend.complete(
            cfg, prompt_with_schema, force_json=schema is not None
        )
        parsed: dict | None = None
        repair_in = repair_out = 0
        if schema is not None:
            parsed, repair_in, repair_out = await self._parse_with_repair(
                backend, cfg, prompt_with_schema, text, schema
            )

        total_in, total_out = in_tokens + repair_in, out_tokens + repair_out
        return LLMResult(
            role=role,
            provider=cfg.provider,
            model=cfg.model,
            text=text,
            parsed=parsed,
            input_tokens=total_in,
            output_tokens=total_out,
            estimated_cost=self.estimate_cost(cfg.provider, cfg.model, total_in, total_out),
        )

    async def _parse_with_repair(
        self,
        backend: LLMBackend,
        cfg: RoleModelConfig,
        messages: list[Message],
        text: str,
        schema: type[BaseModel],
    ) -> tuple[dict, int, int]:
        candidate = _extract_json(text)
        first_error: str
        if candidate is not None:
            try:
                return schema.model_validate(candidate).model_dump(), 0, 0
            except ValidationError as exc:
                first_error = str(exc.errors()[0])
        else:
            first_error = "output was not parseable as JSON"

        repair_messages = [
            *messages,
            Message(role="assistant", content=text[:4000]),
            Message(
                role="user",
                content=f"That output failed requirements: {first_error}. "
                "Return the corrected JSON object only.",
            ),
        ]
        text2, in2, out2 = await backend.complete(cfg, repair_messages, force_json=True)
        candidate2 = _extract_json(text2)
        if candidate2 is not None:
            try:
                return schema.model_validate(candidate2).model_dump(), in2, out2
            except ValidationError:
                pass
        raise LLMError(
            "LLM structured output failed schema validation after one repair attempt",
            details={"error": first_error},
        )


def _extract_json(text: str) -> Any | None:
    """Best-effort JSON extraction from model text (top-level object, fenced or bare)."""
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = stripped.strip("`")
        if stripped.startswith("json"):
            stripped = stripped[4:]
    start = stripped.find("{")
    end = stripped.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        return orjson.loads(stripped[start : end + 1])
    except orjson.JSONDecodeError:
        return None
