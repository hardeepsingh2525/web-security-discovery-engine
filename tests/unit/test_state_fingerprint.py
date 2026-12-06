"""State fingerprint design properties (D-032)."""

from __future__ import annotations

from wde.identity.state import route_of, state_fingerprint, state_fingerprint_for_url


def test_same_surface_same_fingerprint_regardless_of_order() -> None:
    a = state_fingerprint("/resources", ["h1", "h2", "h3"])
    b = state_fingerprint("/resources", ["h3", "h1", "h2"])
    assert a == b


def test_duplicate_hashes_collapse() -> None:
    assert state_fingerprint("/r", ["a", "a", "b"]) == state_fingerprint("/r", ["a", "b"])


def test_different_route_different_state() -> None:
    assert state_fingerprint("/resources", ["a"]) != state_fingerprint("/leave", ["a"])


def test_spa_fragment_is_part_of_the_route() -> None:
    assert state_fingerprint("#/list", ["a"]) != state_fingerprint("#/detail", ["a"])


def test_query_strings_excluded_as_volatile() -> None:
    assert route_of("/resources?page=3&sort=x") == "/resources"
    assert route_of("https://app.example/list#segment") == "/list#segment"


def test_modal_open_changes_state() -> None:
    base = ["btn-create", "row-1-edit"]
    with_modal = [*base, "modal-input-name", "modal-cancel"]
    assert state_fingerprint("/resources", base) != state_fingerprint("/resources", with_modal)


def test_data_change_does_not_change_state_when_identities_stable() -> None:
    # identity hashes are stable across record-data change (Phase 0 spike),
    # so the same hash set before/after a rename keeps one state
    before = ["row-1-edit", "row-1-delete"]
    after = ["row-1-edit", "row-1-delete"]
    assert state_fingerprint_for_url("http://x/resources", before) == state_fingerprint_for_url(
        "http://x/resources?page=1", after
    )
