"""CostController (architecture §5.18, D-008).

Every LLM call passes through here: budget check before the call, usage ledger
after. Reaching the cap raises BudgetExceededError; the orchestrator converts
that into a pause, never a silent stop.
"""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from wde.ai.adapter import LLMAdapter, LLMRole, Message
from wde.errors import BudgetExceededError
from wde.logging_setup import get_logger
from wde.state.repository import LlmUsageRepository

log = get_logger(__name__)


class CostController:
    def __init__(
        self,
        session: AsyncSession,
        engagement_id: uuid.UUID,
        adapter: LLMAdapter,
        *,
        budget_cap_usd: float = 0.0,
    ) -> None:
        self._adapter = adapter
        self._usage = LlmUsageRepository(session)
        self._engagement_id = engagement_id
        self._cap = budget_cap_usd
        self._spent = 0.0

    async def complete(
        self,
        role: LLMRole,
        messages: list[Message],
        *,
        schema: type | None = None,
        purpose: str = "",
        task_id: uuid.UUID | None = None,
    ):
        if self._cap > 0 and self._spent >= self._cap:
            raise BudgetExceededError(
                f"LLM budget cap of ${self._cap:.2f} reached; pausing engagement",
                details={"spent": self._spent, "cap": self._cap},
            )
        result = await self._adapter.complete(role, messages, schema=schema)
        self._spent += result.estimated_cost
        await self._usage.record(
            engagement_id=self._engagement_id,
            role=role,
            provider=result.provider,
            model=result.model,
            purpose=purpose,
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            estimated_cost=result.estimated_cost,
            cache_hit=result.cache_hit,
            task_id=task_id,
        )
        log.info(
            "llm.usage",
            role=role,
            model=result.model,
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            estimated_cost=result.estimated_cost,
            spent_total=round(self._spent, 6),
        )
        return result

    @property
    def spent(self) -> float:
        return self._spent

    @property
    def cap(self) -> float:
        return self._cap
