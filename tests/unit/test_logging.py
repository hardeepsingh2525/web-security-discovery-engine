"""Secret redaction in logging (plan.md §6.6)."""

from __future__ import annotations

from wde.logging_setup import MASK, _redact_mapping, redact_processor


def test_sensitive_keys_masked() -> None:
    out = _redact_mapping(
        {
            "Authorization": "Bearer abc",
            "cookie": "sid=xyz",
            "X-Api-Key": "k",
            "user_password": "p",
        }
    )
    assert out["Authorization"] == MASK
    assert out["cookie"] == MASK
    assert out["X-Api-Key"] == MASK
    assert out["user_password"] == MASK


def test_nested_mappings_masked() -> None:
    out = _redact_mapping({"request": {"headers": {"set-cookie": "a=b"}, "url": "http://x"}})
    assert out["request"]["headers"]["set-cookie"] == MASK
    assert out["request"]["url"] == "http://x"


def test_processor_masks_event_dict() -> None:
    event: dict = {"event": "llm.usage", "token": "t-123", "model": "m", "nested": {"password": "p"}}
    out = redact_processor(None, "info", event)
    assert out["token"] == MASK
    assert out["nested"]["password"] == MASK
    assert out["model"] == "m"
    assert out["event"] == "llm.usage"
