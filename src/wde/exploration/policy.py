"""PolicyGate (plan.md §9, architecture §13.1).

Deterministic authorization for every state-mutating operation. The gate
consults, in order:

1. scope rules (URL patterns, navigation + network),
2. execution profile (``lower-env`` auto-executes all categories; ``prod``
   default-denies Category 2 and 3 unless explicitly allowed),
3. ``external_side_effects`` policy (emails/notifications/integrations denied
   regardless of profile unless explicitly allowed),
4. the explicit denied-URL-pattern list.

Risk classification (this module) is heuristic and only *suggests* a category;
the configuration alone authorizes (§9: AI classification may suggest, never
authorize — and this heuristic is deterministic code, subject to the same rule).
Default posture when a category cannot be determined: ``unknown`` → treated as
Category 3 in ``prod`` (unexecuted) and Category 2 in ``lower-env``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from fnmatch import fnmatch

RISK_READONLY = "1"
RISK_REVERSIBLE = "2"
RISK_DESTRUCTIVE = "3"
RISK_UNKNOWN = "unknown"

RISKY_TEXT = re.compile(
    r"\b(delete|remove|destroy|approve|reject|pay|payment|checkout|submit order|"
    r"deactivate|suspend|revoke|transfer|publish|send|invite|export all)\b",
    re.IGNORECASE,
)
SUBMIT_TEXT = re.compile(r"\b(save|create|add|submit|update|upload|apply|confirm)\b", re.IGNORECASE)
READONLY_TEXT = re.compile(r"\b(view|list|search|filter|sort|show|open|details|preview|export)\b", re.IGNORECASE)
EXTERNAL_TEXT = re.compile(
    r"\b(send (email|notification|invite)|notify|email|sms|share|webhook|invoice)\b", re.IGNORECASE
)

HOVER_ONLY_OPS = {"hover", "focus"}
# G3/D-014: the keyboard sweep touches no element and mutates nothing — it is
# page-level read-only exploration (Tab traversal + command-palette probe).
READONLY_OPS = HOVER_ONLY_OPS | {"key_sweep"}


def suggest_risk_category(op: str, observation: dict, url: str = "") -> str:
    """Heuristic risk suggestion for an operation on an element (§9)."""
    if op in READONLY_OPS:
        return RISK_READONLY
    label = " ".join(
        filter(None, [observation.get("ariaLabel", ""), observation.get("text", ""),
                      observation.get("value", "")])
    )
    if RISKY_TEXT.search(label):
        return RISK_DESTRUCTIVE
    if op == "click" and READONLY_TEXT.search(label):
        return RISK_READONLY
    if SUBMIT_TEXT.search(label):
        return RISK_REVERSIBLE
    if url and re.search(r"(/delete|/remove|/destroy|/approve|/reject)", url, re.IGNORECASE):
        return RISK_DESTRUCTIVE
    return RISK_UNKNOWN


def has_external_side_effects(observation: dict, url: str = "") -> bool:
    label = " ".join(filter(None, [observation.get("text", ""), observation.get("ariaLabel", "")]))
    return bool(EXTERNAL_TEXT.search(label)) or bool(
        url and re.search(r"(notify|email|sms|webhook|invite)", url, re.IGNORECASE)
    )


@dataclass
class PolicyDecision:
    allowed: bool
    reason: str
    risk_category: str


class PolicyGate:
    def __init__(self, *, execution_profile: str, external_side_effects: str,
                 allowed_operations: list[str], denied_url_patterns: list[str],
                 scope_include: list[str], scope_exclude: list[str]) -> None:
        self.profile = execution_profile
        self.external_side_effects = external_side_effects
        self.allowed_operations = [op.lower() for op in allowed_operations]
        self.denied_url_patterns = denied_url_patterns
        self.scope_include = scope_include
        self.scope_exclude = scope_exclude

    @classmethod
    def from_config(cls, config) -> PolicyGate:
        return cls(
            execution_profile=config.execution.profile,
            external_side_effects=config.execution.external_side_effects,
            allowed_operations=config.execution.allowed_operations,
            denied_url_patterns=config.execution.denied_url_patterns,
            scope_include=config.scope.include,
            scope_exclude=config.scope.exclude,
        )

    # -- scope ---------------------------------------------------------------

    def url_in_scope(self, url: str) -> bool:
        if any(fnmatch(url, pat) for pat in self.scope_exclude):
            return False
        if not self.scope_include:
            return True
        return any(fnmatch(url, pat) for pat in self.scope_include)

    def url_denied(self, url: str) -> bool:
        return any(fnmatch(url, pat) for pat in self.denied_url_patterns)

    # -- the gate --------------------------------------------------------------

    def authorize(self, op: str, observation: dict, target_url: str = "") -> PolicyDecision:
        """Authorize one operation. Deterministic; config is the only authority."""
        risk = suggest_risk_category(op, observation, target_url)

        if target_url and not self.url_in_scope(target_url):
            return PolicyDecision(False, f"out of scope: {target_url}", risk)
        if target_url and self.url_denied(target_url):
            return PolicyDecision(False, f"denied by pattern: {target_url}", risk)
        if self.external_side_effects == "deny" and has_external_side_effects(observation, target_url):
            return PolicyDecision(False, "external side effects denied by policy (§9)", risk)

        if risk == RISK_READONLY:
            return PolicyDecision(True, "read-only operation", risk)
        if self.profile == "lower-env":
            # lower-env executes all categories automatically (D-002)
            return PolicyDecision(True, f"lower-env profile executes category {risk}", risk)
        # prod: Category 2/3 (and unknown) require explicit allowance (D-002)
        op_name = _category_operation_name(risk)
        if op_name and op_name in self.allowed_operations:
            return PolicyDecision(True, f"{op_name} explicitly allowed in prod", risk)
        return PolicyDecision(False, f"prod profile default-denies category {risk}", risk)


def _category_operation_name(risk: str) -> str | None:
    return {RISK_REVERSIBLE: "edit", RISK_DESTRUCTIVE: "delete"}.get(risk)
