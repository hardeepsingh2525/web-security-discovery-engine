"""structlog configuration with secret redaction (plan.md §6.6, architecture §13.2).

Redaction is a log processor, not a convention: any dict key matching a
sensitive pattern is masked before serialization, so call sites cannot forget.
"""

from __future__ import annotations

import logging
import sys
import threading
from typing import Any

import structlog

REDACTED_KEY_PATTERNS: tuple[str, ...] = (
    "authorization",
    "cookie",
    "set-cookie",
    "password",
    "passwd",
    "secret",
    "token",
    "api_key",
    "api-key",
    "apikey",
    "credentials",
    "session_id",
    "phpsessid",
    "jsessionid",
    "csrf",
)

MASK = "***REDACTED***"


def _is_sensitive(key: str) -> bool:
    k = key.lower()
    return any(pattern in k for pattern in REDACTED_KEY_PATTERNS)


def redact_processor(
    logger: Any, method_name: str, event_dict: structlog.types.EventDict
) -> structlog.types.EventDict:
    """Mask sensitive values anywhere in the event dict, recursively."""
    for key in list(event_dict.keys()):
        if _is_sensitive(key):
            event_dict[key] = MASK
        elif isinstance(event_dict[key], dict):
            event_dict[key] = _redact_mapping(event_dict[key])
    return event_dict


def _redact_mapping(mapping: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in mapping.items():
        if _is_sensitive(str(key)):
            out[str(key)] = MASK
        elif isinstance(value, dict):
            out[str(key)] = _redact_mapping(value)
        elif isinstance(value, list):
            out[str(key)] = _redact_list(value)
        else:
            out[str(key)] = value
    return out


def _redact_list(items: list[Any]) -> list[Any]:
    out: list[Any] = []
    for value in items:
        if isinstance(value, dict):
            out.append(_redact_mapping(value))
        elif isinstance(value, list):
            out.append(_redact_list(value))
        else:
            out.append(value)
    return out


class _SafeStdoutLogger:
    """Write log lines to the *current* sys.stdout, never raising.

    structlog's PrintLogger binds the stream object at construction; if stdout
    is later substituted and closed (test harnesses, captured output), every
    subsequent log call would crash the engine. Logging must never be the
    component that takes the engine down.
    """

    _METHODS = ("debug", "info", "warning", "warn", "error", "critical", "exception", "fatal", "msg", "trace")

    def __init__(self, *args: Any) -> None:
        self._lock = threading.Lock()

    def _write(self, message: str) -> None:
        with self._lock:
            try:
                print(message, file=sys.stdout, flush=True)
            except (ValueError, OSError):
                pass  # stream replaced/closed; drop the line, never crash

    def __getattr__(self, name: str):
        if name in self._METHODS:
            return self._write
        raise AttributeError(f"_SafeStdoutLogger has no attribute {name!r}")


def configure_logging(*, json_mode: bool = True, level: int = logging.INFO) -> None:
    """Configure structlog for the engine and standard logging passthrough."""
    renderer: structlog.types.Processor
    if json_mode:
        renderer = structlog.processors.JSONRenderer()
    else:
        renderer = structlog.dev.ConsoleRenderer()

    shared_processors: list[structlog.types.Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        redact_processor,
    ]

    structlog.configure(
        processors=[*shared_processors, renderer],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        logger_factory=_SafeStdoutLogger,
        cache_logger_on_first_use=True,
    )


def get_logger(name: str) -> Any:
    """Return the structlog bound logger.

    Typed as ``Any`` deliberately: structlog's bound logger accepts
    arbitrary structured kwargs (its whole point), which stdlib ``Logger``
    signatures do not model — annotating it strictly would force a cast at
    every one of the dozens of call sites for zero safety gain.
    """
    return structlog.get_logger(name)
