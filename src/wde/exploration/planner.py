"""Deterministic planner (plan.md Module E, TD-021).

Deterministic rules decide what each discovered element's exploration looks
like: the operation, the risk suggestion, and the ``expected_network_evidence``
disposition (D-007). The LLM planner role exists for ambiguity resolution and
is *not* wired here yet — every Phase 4 operation is deterministic, which keeps
"explore all discovered safe controls" auditable. Wiring the LLM planner for
genuinely ambiguous cases is Phase 6+ work and must never gain queue-reordering
authority (D-021).
"""

from __future__ import annotations

from dataclasses import dataclass

from wde.exploration.policy import (
    HOVER_ONLY_OPS,
    RISK_UNKNOWN,
    SUBMIT_TEXT,
    suggest_risk_category,
)

SELECT_TEST_VALUES = ["low", "normal", "high", "first", "alpha"]
DEFAULT_TEST_PREFIX = "wt-"

# elements that get hover exploration: navigation/header surfaces (F8, bounded)
_HOVER_ANCESTORS = {"nav", "header"}
_HOVER_TAGS = {"a", "button", "div", "span"}
MAX_HOVER_TASKS_PER_PAGE = 12


@dataclass
class ExecutionPlan:
    op: str
    target: dict  # relocation descriptor (path_replay.target_descriptor shape)
    risk_category: str
    expected_network_evidence: str  # none | unknown | required (D-007)
    input_value: str | None
    reason: str
    explore_dropdown: bool = False
    is_tab: bool = False


def assign_op(observation: dict) -> str:
    """Which exploration operation applies to this element."""
    tag = observation.get("tag", "")
    role = observation.get("role", "")
    input_type = observation.get("type", "")
    if observation.get("dropzone"):
        return "dropzone"  # F9: file drop zone (Phase 5)
    if observation.get("in_sortable"):
        return "drag"  # F9: sortable list item (Phase 5)
    if tag == "select" or role == "combobox":
        return "select"
    if tag == "input" and input_type == "file":
        return "upload"  # §6.2 multipart metadata (Phase 5)
    if tag in {"input", "textarea"} and input_type not in {"hidden", "submit", "button"}:
        return "fill"
    if tag in {"button", "a", "summary"} or role in {"button", "link", "tab", "menuitem"} \
            or observation.get("onclick") or role or tag == "div" or tag == "span":
        return "click"
    return "click"


def is_hover_candidate(observation: dict) -> bool:
    """F8: hover exploration targets navigation/header surfaces (bounded)."""
    if assign_op(observation) not in {"click"}:
        return False
    if observation.get("tag") not in _HOVER_TAGS:
        return False
    for node in observation.get("ancestorContext", []):
        if node.get("tag") in _HOVER_ANCESTORS or node.get("role") in {"navigation", "menu"}:
            return True
    return False


def expected_evidence_for(op: str, observation: dict) -> str:
    """D-007 disposition: none (UI-only), required (submit-class), unknown."""
    if op in HOVER_ONLY_OPS or op in {"drag", "key_sweep"}:
        return "none"
    if op in {"upload", "dropzone"}:
        return "required"  # multipart POST expected (§6.2)
    label = " ".join(filter(None, [observation.get("text", ""), observation.get("ariaLabel", "")]))
    if op == "click" and SUBMIT_TEXT.search(label):
        return "required"
    if op == "fill":
        return "unknown"
    return "unknown"


class DeterministicPlanner:
    def __init__(self, *, test_data_prefix: str = DEFAULT_TEST_PREFIX) -> None:
        self._prefix = test_data_prefix

    def plan(self, observation: dict, *, op: str | None = None) -> ExecutionPlan:
        op = op or assign_op(observation)
        target = _target_descriptor(observation)
        risk = suggest_risk_category(op, observation)
        evidence = expected_evidence_for(op, observation)
        input_value = None
        explore_dropdown = False
        is_tab = observation.get("role") == "tab"

        if op == "fill":
            input_value = f"{self._prefix}value-{_slug(observation.get('nameAttr') or observation.get('ariaLabel') or 'field')}"
        if op == "select":
            explore_dropdown = True
            input_value = None  # option enumeration happens at execution time

        return ExecutionPlan(
            op=op,
            target=target,
            risk_category=risk,
            expected_network_evidence=evidence,
            input_value=input_value,
            reason=f"deterministic plan for {op} on {target.get('tag')}",
            explore_dropdown=explore_dropdown,
            is_tab=is_tab,
        )

    def plan_hover(self, observation: dict) -> ExecutionPlan:
        risk = suggest_risk_category("hover", observation)
        return ExecutionPlan(
            op="hover",
            target=_target_descriptor(observation),
            risk_category=risk,
            expected_network_evidence="none",
            input_value=None,
            reason="F8 hover exploration on navigation surface",
        )


def _target_descriptor(observation: dict) -> dict:
    from wde.state.path_replay import target_descriptor

    return target_descriptor(observation)


def _slug(value: str) -> str:
    import re as _re

    return _re.sub(r"[^a-zA-Z0-9]+", "-", (value or "field").lower()).strip("-")[:30] or "field"


def risk_or_unknown(plan: ExecutionPlan) -> str:
    return plan.risk_category or RISK_UNKNOWN
