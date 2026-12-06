"""LLM adapter behaviour with mock HTTP transports (TD-005/006)."""

from __future__ import annotations

import httpx
import orjson
import pytest
from pydantic import BaseModel

from wde.ai.adapter import (
    AnthropicBackend,
    LLMAdapter,
    Message,
    OpenAICompatibleBackend,
    RoleModelConfig,
    backend_for,
)
from wde.errors import LLMError, SecretResolutionError


class Probe(BaseModel):
    name: str
    risk: int


def _anthropic_transport(responses: list[dict], seen: list[httpx.Request]):
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        body = responses[min(calls["n"], len(responses) - 1)]
        calls["n"] += 1
        if body.get("status", 200) != 200:
            return httpx.Response(body["status"], text="server error")
        return httpx.Response(
            200,
            json={
                "content": [{"type": "text", "text": body["text"]}],
                "usage": {"input_tokens": 11, "output_tokens": 7},
            },
        )

    return httpx.MockTransport(handler), calls


def _openai_transport(responses: list[dict], seen: list[httpx.Request]):
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        body = responses[min(calls["n"], len(responses) - 1)]
        calls["n"] += 1
        if body.get("status", 200) != 200:
            return httpx.Response(body["status"], text="server error")
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": body["text"]}}],
                "usage": {"prompt_tokens": 21, "completion_tokens": 9},
            },
        )

    return httpx.MockTransport(handler), calls


async def test_anthropic_backend_request_shape(monkeypatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    seen: list[httpx.Request] = []
    transport, _ = _anthropic_transport([{"text": "hello"}], seen)
    backend = AnthropicBackend(client_factory=lambda: httpx.AsyncClient(transport=transport))
    cfg = RoleModelConfig(provider="anthropic", model="test-model", max_tokens=64)
    text, in_tok, out_tok = await backend.complete(
        cfg, [Message(role="system", content="sys"), Message(role="user", content="hi")], force_json=False
    )
    assert text == "hello"
    assert (in_tok, out_tok) == (11, 7)
    sent = orjson.loads(seen[0].content)
    assert sent["model"] == "test-model"
    assert sent["system"] == "sys"
    assert sent["max_tokens"] == 64
    assert seen[0].headers["x-api-key"] == "test-key"


async def test_openai_backend_json_and_schema_parse(monkeypatch) -> None:
    monkeypatch.setenv("WDE_TEST_KEY", "k")
    seen: list[httpx.Request] = []
    payload = orjson.dumps({"name": "Create Resource", "risk": 1}).decode()
    transport, _ = _openai_transport([{"text": payload}], seen)
    backend = OpenAICompatibleBackend(
        base_url="http://mock/v1", env_key="WDE_TEST_KEY",
        client_factory=lambda: httpx.AsyncClient(transport=transport),
    )
    cfg = RoleModelConfig(provider="openai-compatible", model="m")
    text, in_tok, out_tok = await backend.complete(cfg, [Message(role="user", content="x")], force_json=True)
    assert orjson.loads(seen[0].content)["response_format"] == {"type": "json_object"}

    adapter = LLMAdapter({"classifier": cfg}, {"openai-compatible/m": {"input_per_1k": 1.0, "output_per_1k": 2.0}})
    adapter._backends["openai-compatible"] = backend
    result = await adapter.complete("classifier", [Message(role="user", content="x")], schema=Probe)
    assert result.parsed == {"name": "Create Resource", "risk": 1}
    assert result.input_tokens == 21 and result.output_tokens == 9
    assert result.estimated_cost == pytest.approx(21 * 1.0 / 1000 + 9 * 2.0 / 1000, abs=1e-6)


async def test_adapter_repairs_invalid_structured_output(monkeypatch) -> None:
    monkeypatch.setenv("WDE_TEST_KEY", "k")
    seen: list[httpx.Request] = []
    bad = "oops not json"
    good = orjson.dumps({"name": "Delete", "risk": 3}).decode()
    transport, calls = _openai_transport([{"text": bad}, {"text": good}], seen)
    backend = OpenAICompatibleBackend(
        base_url="http://mock/v1", env_key="WDE_TEST_KEY",
        client_factory=lambda: httpx.AsyncClient(transport=transport),
    )
    cfg = RoleModelConfig(provider="openai-compatible", model="m")
    adapter = LLMAdapter({"auditor": cfg}, {})
    adapter._backends["openai-compatible"] = backend
    result = await adapter.complete("auditor", [Message(role="user", content="x")], schema=Probe)
    assert result.parsed["risk"] == 3
    assert calls["n"] == 2  # one repair round-trip


async def test_adapter_fails_visibly_when_output_unusable(monkeypatch) -> None:
    monkeypatch.setenv("WDE_TEST_KEY", "k")
    seen: list[httpx.Request] = []
    transport, _ = _openai_transport([{"text": "still not json"}, {"text": "nope"}], seen)
    backend = OpenAICompatibleBackend(
        base_url="http://mock/v1", env_key="WDE_TEST_KEY",
        client_factory=lambda: httpx.AsyncClient(transport=transport),
    )
    cfg = RoleModelConfig(provider="openai-compatible", model="m")
    adapter = LLMAdapter({"auditor": cfg}, {})
    adapter._backends["openai-compatible"] = backend
    with pytest.raises(LLMError):
        await adapter.complete("auditor", [Message(role="user", content="x")], schema=Probe)


async def test_backend_retries_on_server_error(monkeypatch) -> None:
    monkeypatch.setenv("WDE_TEST_KEY", "k")
    seen: list[httpx.Request] = []
    transport, calls = _openai_transport([{"status": 500}, {"text": "ok"}], seen)
    backend = OpenAICompatibleBackend(
        base_url="http://mock/v1", env_key="WDE_TEST_KEY",
        client_factory=lambda: httpx.AsyncClient(transport=transport),
    )
    cfg = RoleModelConfig(provider="openai-compatible", model="m")
    text, _, _ = await backend.complete(cfg, [Message(role="user", content="x")], force_json=False)
    assert text == "ok"
    assert calls["n"] == 2


async def test_missing_api_key_raises_secret_error(monkeypatch) -> None:
    monkeypatch.delenv("WDE_TEST_KEY", raising=False)
    backend = OpenAICompatibleBackend(base_url="http://mock/v1", env_key="WDE_TEST_KEY")
    cfg = RoleModelConfig(provider="openai-compatible", model="m")
    with pytest.raises(SecretResolutionError):
        await backend.complete(cfg, [Message(role="user", content="x")], force_json=False)


def test_unknown_provider_rejected() -> None:
    with pytest.raises(LLMError):
        backend_for("made-up-provider")


def test_unconfigured_role_raises() -> None:
    adapter = LLMAdapter({}, {})
    with pytest.raises(LLMError, match="planner"):
        adapter.role_config("planner")


def test_estimate_cost_defaults_to_zero_without_price_entry() -> None:
    adapter = LLMAdapter({}, {})
    assert adapter.estimate_cost("anthropic", "unknown-model", 1000, 1000) == 0.0
