"""D-049: the AI's requested value overrides the planner's default, and only
for AI-sourced intents on fill operations."""

from __future__ import annotations

from wde.exploration.planner import DeterministicPlanner
from wde.orchestrator import _apply_ai_value_override


def _plan(op: str):
    return DeterministicPlanner().plan(
        {"tag": "input", "type": "text", "nameAttr": "coupon", "ariaLabel": "Coupon"},
        op=op)


def test_ai_intent_overrides_fill_value() -> None:
    plan = _plan("fill")
    assert plan.input_value.startswith("wt-")  # the planner default

    _apply_ai_value_override(plan, {"source": "ai", "input_value": "SAVE20"})
    assert plan.input_value == "SAVE20"


def test_non_ai_intent_is_ignored() -> None:
    plan = _plan("fill")
    before = plan.input_value
    _apply_ai_value_override(plan, {"source": "audit", "input_value": "X"})
    _apply_ai_value_override(plan, None)
    assert plan.input_value == before


def test_override_applies_to_select_too() -> None:
    plan = _plan("select")
    assert plan.input_value is None  # planner leaves select for enumeration
    _apply_ai_value_override(plan, {"source": "ai", "input_value": "vendor"})
    assert plan.input_value == "vendor"  # the executor exercises THAT option


def test_override_applies_only_to_value_taking_ops() -> None:
    plan = _plan("click")
    _apply_ai_value_override(plan, {"source": "ai", "input_value": "SAVE20"})
    assert plan.input_value is None  # a click plan carries no value to override
