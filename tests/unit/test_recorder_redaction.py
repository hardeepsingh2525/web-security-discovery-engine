"""Recorder body redaction (§6.6: secrets never appear in ordinary records)."""

from __future__ import annotations

from wde.network.recorder import (
    ExchangeRecord,
    NetworkRecorder,
    _redact_body,
    _sensitive_key,
)


def test_json_body_sensitive_keys_masked() -> None:
    redacted = _redact_body(b'{"username": "testuser", "password": "hunter2", "name": "x"}')
    assert redacted["username"] == "testuser"
    assert redacted["password"] == "***REDACTED***"
    assert redacted["name"] == "x"


def test_urlencoded_body_sensitive_keys_masked() -> None:
    redacted = _redact_body(b"username=testuser&password=testpass&remember=yes")
    assert redacted["username"] == "testuser"
    assert redacted["password"] == "***REDACTED***"
    assert redacted["remember"] == "yes"


def test_non_structured_body_truncated_not_dropped() -> None:
    text = _redact_body(b"plain text payload " * 200)
    assert isinstance(text, str) and len(text) <= 2000


def test_sensitive_key_patterns() -> None:
    for key in ("password", "Password", "user_token", "api_secret", "Authorization", "credentials"):
        assert _sensitive_key(key)
    assert not _sensitive_key("field_one")


def test_header_redaction_in_record() -> None:
    from wde.logging_setup import _redact_mapping as redact_mapping

    headers = redact_mapping(
        {"Authorization": "Bearer abc123", "Cookie": "wde_sid=secret", "Content-Type": "application/json"}
    )
    assert headers["Authorization"] == "***REDACTED***"
    assert headers["Cookie"] == "***REDACTED***"
    assert headers["Content-Type"] == "application/json"


def test_jsonl_export_contains_redacted_records_only() -> None:
    recorder = NetworkRecorder(target_host="app.example")
    record = ExchangeRecord(
        id=__import__("uuid").uuid4(),
        started_at=__import__("datetime").datetime.now(__import__("datetime").UTC),
        method="POST",
        url="https://app.example/login",
        host="app.example",
        path="/login",
        query="",
        resource_type="document",
        frame_url="https://app.example/login",
        is_navigation=True,
        classification="first_party",
        request_headers={"Content-Type": "application/x-www-form-urlencoded"},
        request_body={"username": "testuser", "password": "testpass"},
    )
    recorder._exchanges[record.id] = record
    jsonl = recorder.to_jsonl()
    assert "testuser" in jsonl
    assert "testpass" not in jsonl
    assert "***REDACTED***" in jsonl
