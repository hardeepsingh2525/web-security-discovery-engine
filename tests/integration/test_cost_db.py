"""CostController: ledger recording and budget cap enforcement (D-008)."""

from __future__ import annotations

import httpx
import pytest

from wde.ai.adapter import LLMAdapter, Message, OpenAICompatibleBackend, RoleModelConfig
from wde.ai.cost import CostController
from wde.errors import BudgetExceededError

pytestmark = [pytest.mark.usefixtures("db_session")]


def _mock_adapter() -> tuple[LLMAdapter, dict]:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '{"answer": "ok"}'}}],
                "usage": {"prompt_tokens": 1000, "completion_tokens": 1000},
            },
        )

    transport = httpx.MockTransport(handler)
    backend = OpenAICompatibleBackend(
        base_url="http://mock/v1", env_key="WDE_TEST_KEY",
        client_factory=lambda: httpx.AsyncClient(transport=transport),
    )
    cfg = RoleModelConfig(provider="openai-compatible", model="m")
    adapter = LLMAdapter({"classifier": cfg}, {"openai-compatible/m": {"input_per_1k": 1.0, "output_per_1k": 1.0}})
    adapter._backends["openai-compatible"] = backend
    return adapter, cfg


class _Schema:
    from pydantic import BaseModel as _BM

    class Answer(_BM):
        answer: str


async def test_cost_ledger_and_cap_pause(db_session, make_engagement, monkeypatch) -> None:
    monkeypatch.setenv("WDE_TEST_KEY", "k")
    record = await make_engagement()
    adapter, _ = _mock_adapter()
    controller = CostController(db_session, record.id, adapter, budget_cap_usd=5.0)

    result = await controller.complete(
        "classifier", [Message(role="user", content="x")], schema=_Schema.Answer, purpose="probe"
    )
    assert result.parsed == {"answer": "ok"}
    # 1000 in + 1000 out at $1/1k each = $2.0 per call
    assert result.estimated_cost == pytest.approx(2.0, abs=1e-6)
    assert controller.spent == pytest.approx(2.0, abs=1e-6)

    await controller.complete("classifier", [Message(role="user", content="x")], purpose="probe")
    await controller.complete("classifier", [Message(role="user", content="x")], purpose="probe")
    assert controller.spent == pytest.approx(6.0, abs=1e-6)

    with pytest.raises(BudgetExceededError, match="budget cap"):
        await controller.complete("classifier", [Message(role="user", content="x")], purpose="probe")

    from wde.state.repository import LlmUsageRepository

    usage = LlmUsageRepository(db_session)
    assert await usage.total_cost(record.id) == pytest.approx(6.0, abs=1e-6)


async def test_no_cap_disables_pause(db_session, make_engagement, monkeypatch) -> None:
    monkeypatch.setenv("WDE_TEST_KEY", "k")
    record = await make_engagement()
    adapter, _ = _mock_adapter()
    controller = CostController(db_session, record.id, adapter, budget_cap_usd=0.0)
    for _ in range(6):
        await controller.complete("classifier", [Message(role="user", content="x")], purpose="probe")
    assert controller.spent > 10.0  # $2 per call, cap 0 = unlimited
