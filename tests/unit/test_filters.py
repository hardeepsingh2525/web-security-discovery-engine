"""Traffic classification (D-013)."""

from __future__ import annotations

from wde.network.filters import (
    CLASSIFICATION_FIRST_PARTY,
    CLASSIFICATION_STATIC,
    CLASSIFICATION_THIRD_PARTY,
    classify,
    in_inventory,
)


def test_static_by_extension() -> None:
    assert classify("https://app.example/static/app.abc123.js", target_host="app.example") == CLASSIFICATION_STATIC
    assert classify("https://app.example/logo.svg", target_host="app.example") == CLASSIFICATION_STATIC
    assert classify("https://app.example/fonts/x.woff2", target_host="app.example") == CLASSIFICATION_STATIC


def test_static_by_resource_type() -> None:
    assert classify("https://app.example/bundle?v=2", resource_type="script", target_host="app.example") == CLASSIFICATION_STATIC
    assert classify("https://app.example/img", resource_type="image", target_host="app.example") == CLASSIFICATION_STATIC


def test_first_party_api() -> None:
    assert classify("https://app.example/api/v2/resource/create", resource_type="fetch",
                    target_host="app.example") == CLASSIFICATION_FIRST_PARTY


def test_third_party_by_host() -> None:
    assert classify("https://www.google-analytics.com/collect", resource_type="xhr",
                    target_host="app.example") == CLASSIFICATION_THIRD_PARTY
    assert classify("https://cdn.other.example/collect", resource_type="fetch",
                    target_host="app.example") == CLASSIFICATION_THIRD_PARTY


def test_third_party_patterns_do_not_override_static() -> None:
    # static wins even when the host matches a third-party pattern
    assert classify("https://cdn.other.example/lib.js", resource_type="script",
                    target_host="app.example",
                    third_party_hosts=["*.other.example"]) == CLASSIFICATION_STATIC


def test_port_and_case_insensitive_host_match() -> None:
    assert classify("https://APP.example:8443/api/x", target_host="app.example") == CLASSIFICATION_FIRST_PARTY


def test_inventory_exclusion_semantics() -> None:
    assert in_inventory(CLASSIFICATION_FIRST_PARTY, ["static", "third_party"])
    assert not in_inventory(CLASSIFICATION_STATIC, ["static", "third_party"])
    assert not in_inventory(CLASSIFICATION_THIRD_PARTY, ["static", "third_party"])
    assert in_inventory(CLASSIFICATION_THIRD_PARTY, [])  # excludes nothing → everything in inventory
