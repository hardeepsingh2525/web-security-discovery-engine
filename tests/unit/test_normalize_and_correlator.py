"""Path normalization (§6.7) and correlator scoring (§6.8) — pure logic."""

from __future__ import annotations

import uuid

from wde.correlation.correlator import (
    ATTRIBUTION_ACTION,
    ATTRIBUTION_BASELINE,
    CONFIDENCE_THRESHOLD,
    Correlator,
)
from wde.correlation.normalize import normalize_path, normalize_url
from wde.network.recorder import ExchangeRecord, NetworkRecorder


def test_numeric_segments_normalize() -> None:
    assert normalize_path("/api/v2/resource/123").template == "/api/v2/resource/{id}"
    assert normalize_path("/api/v2/resource/123/comments/456").template == \
        "/api/v2/resource/{id}/comments/{id}"


def test_uuid_segments_normalize() -> None:
    t = normalize_path("/api/orders/550e8400-e29b-41d4-a716-446655440000").template
    assert t == "/api/orders/{uuid}"


def test_hex_tokens_normalize() -> None:
    t = normalize_path("/files/deadbeefdeadbeefdeadbeefdeadbeef").template
    assert t == "/files/{hash}"


def test_word_segments_untouched() -> None:
    assert normalize_path("/api/v2/resource/search").template == "/api/v2/resource/search"
    assert normalize_path("/api/my-items").template == "/api/my-items"


def test_structural_paths_are_root() -> None:
    assert normalize_path("/").template == "/"


def test_query_strings_excluded() -> None:
    assert normalize_path("/api/x?page=2").template == "/api/x"


def test_url_entry_point() -> None:
    assert normalize_url("https://app.example/api/v2/resource/987").template == "/api/v2/resource/{id}"


# -- correlator scoring -------------------------------------------------------

def _recorder_with(exchanges, baseline_outside=None):
    recorder = NetworkRecorder(target_host="app.example")
    for ex in exchanges:
        recorder._exchanges[ex.id] = ex
    return recorder


def _exchange(segment_id, method, path, classification="first_party", status=200):
    import datetime as dt

    return ExchangeRecord(
        id=uuid.uuid4(),
        started_at=dt.datetime.now(dt.UTC),
        method=method,
        url=f"https://app.example{path}",
        host="app.example",
        path=path,
        query="",
        resource_type="fetch",
        frame_url="",
        is_navigation=False,
        classification=classification,
        response_status=status,
        recording_id=segment_id,
    )


def test_baseline_exchange_is_excluded() -> None:
    seg = uuid.uuid4()
    recorder = _recorder_with([_exchange(seg, "GET", "/api/poll")])
    correlator = Correlator(recorder)
    baseline = {("GET", "/api/poll")}
    results = correlator.correlate(seg, action_label="Refresh", baseline=baseline)
    assert results[0].attribution == ATTRIBUTION_BASELINE
    assert results[0].confidence < CONFIDENCE_THRESHOLD


def test_new_mutating_request_is_action() -> None:
    seg = uuid.uuid4()
    recorder = _recorder_with([_exchange(seg, "POST", "/api/v2/resource/123")])
    correlator = Correlator(recorder)
    results = correlator.correlate(seg, action_label="Create Resource 123", baseline=set())
    r = results[0]
    assert r.attribution == ATTRIBUTION_ACTION
    assert r.confidence >= CONFIDENCE_THRESHOLD
    assert r.confidence_inputs["token_overlap"] is True
    assert r.confidence_inputs["mutating_verb"] is True


def test_new_request_during_action_is_attributed_to_it() -> None:
    """§6.8: a request never seen in the baseline, fired inside the action
    window, belongs to the action — even when the label doesn't overlap."""
    seg = uuid.uuid4()
    recorder = _recorder_with([_exchange(seg, "GET", "/api/zzz")])
    correlator = Correlator(recorder)
    results = correlator.correlate(seg, action_label="Unrelated", baseline={("GET", "/api/poll")})
    r = results[0]
    assert r.attribution == ATTRIBUTION_ACTION
    assert r.confidence == 0.7  # 0.4 window + 0.3 new; no overlap, non-mutating
    assert r.confidence_inputs["new_request"] is True
    assert r.confidence_inputs["token_overlap"] is False


def test_static_noise_never_scored() -> None:
    seg = uuid.uuid4()
    recorder = _recorder_with([_exchange(seg, "GET", "/static/app.js", classification="static")])
    correlator = Correlator(recorder)
    assert correlator.correlate(seg, action_label="x", baseline=set()) == []
