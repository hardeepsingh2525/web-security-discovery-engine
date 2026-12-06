"""Typed error hierarchy for the discovery engine.

Every failure that the engine records against a task or engagement maps to one
of these types (plan.md §13). Errors carry structured context so the coverage
engine can persist them as blockers without string parsing.
"""

from __future__ import annotations

from typing import Any


class WdeError(Exception):
    """Base class for all engine errors."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details: dict[str, Any] = details or {}

    def __str__(self) -> str:  # keep logs structured, not concatenated
        return self.message


class ConfigError(WdeError):
    """Engagement configuration is missing, invalid or cannot be resolved."""


class SecretResolutionError(ConfigError):
    """A credentials_ref could not be resolved from the environment."""


class AuthorizationError(ConfigError):
    """Engagement lacks a valid authorization acknowledgment (refuses to run)."""


class DatabaseError(WdeError):
    """Database unavailable, constraint violated or migration state invalid."""


class BrowserError(WdeError):
    """Browser launch, navigation or interaction failure."""


class SessionExpiredError(BrowserError):
    """The application session expired mid-task; the session guardian reacts."""


class LLMError(WdeError):
    """LLM provider call failed after retries or returned unusable output."""


class BudgetExceededError(WdeError):
    """Engagement LLM spend reached the configured cap; the engine must pause."""


class PolicyViolationError(WdeError):
    """An operation was refused by the PolicyGate (scope, profile, side effects)."""


class EvidenceError(WdeError):
    """Evidence store read/write or integrity failure."""


class IdentityError(WdeError):
    """Element or page state identity could not be established."""
