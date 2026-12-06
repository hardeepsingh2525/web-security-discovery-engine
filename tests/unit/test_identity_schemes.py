"""Fingerprint scheme behaviour on synthetic observations (mirrors spike scenarios)."""

from __future__ import annotations

from wde.identity.schemes import (
    SCHEME_A,
    SCHEME_B,
    SCHEME_C,
    collisions,
    fingerprint,
    stability,
)


def _row_button(row_id: str, row_text: str, *, section: str = "Resources", name: str = "Alpha") -> dict:
    return {
        "spikeId": f"row-{row_id}-edit",
        "tag": "button",
        "type": "button",
        "role": "",
        "ariaLabel": "",
        "nameAttr": "",
        "placeholder": "",
        "title": "",
        "text": "Edit",
        "value": "",
        "ancestorContext": [
            {"tag": "td", "role": "", "ariaLabel": "", "rowId": ""},
            {"tag": "tr", "role": "", "ariaLabel": "", "rowId": row_id},
            {"tag": "tbody", "role": "", "ariaLabel": "", "rowId": ""},
            {"tag": "table", "role": "", "ariaLabel": "", "rowId": ""},
            {"tag": "section", "role": "region", "ariaLabel": section, "rowId": ""},
        ],
        "nearestHeading": section,
        "dialogContext": "",
        "rowText": f"{row_text} Vendor One Edit Delete",
    }


def test_scheme_a_collides_on_identical_row_actions() -> None:
    snapshot = [_row_button("1", "Alpha"), _row_button("2", "Bravo"), _row_button("3", "Charlie")]
    result = collisions(snapshot, SCHEME_A)
    assert result["merged_hash_groups"] >= 1
    assert len(result["merged_element_ids"]) == 3  # all three merged into one identity


def test_scheme_b_resolves_row_actions_via_row_identifier() -> None:
    snapshot = [_row_button("1", "Alpha"), _row_button("2", "Bravo"), _row_button("3", "Charlie")]
    result = collisions(snapshot, SCHEME_B)
    assert result["merged_hash_groups"] == 0
    hashes = {fingerprint(o, SCHEME_B) for o in snapshot}
    assert len(hashes) == 3


def test_scheme_c_resolves_rows_via_row_text() -> None:
    snapshot = [_row_button("1", "Alpha"), _row_button("2", "Bravo"), _row_button("3", "Charlie")]
    assert collisions(snapshot, SCHEME_C)["merged_hash_groups"] == 0


def test_scheme_c_unstable_when_record_data_changes() -> None:
    before = [_row_button("1", "Alpha")]
    after = [_row_button("1", "Renamed-Alpha")]
    assert stability(before, after, SCHEME_A)["rate"] == 1.0  # attrs unchanged
    assert stability(before, after, SCHEME_B)["rate"] == 1.0  # structural anchor unchanged
    assert stability(before, after, SCHEME_C)["rate"] == 0.0  # row text mutated


def test_all_schemes_stable_when_only_irrelevant_dom_details_change() -> None:
    # re-render simulation: identical observation (extractor never emits classes/ids)
    before = [_row_button("1", "Alpha")]
    after = [dict(_row_button("1", "Alpha"), rect={"x": 8, "y": 120, "w": 40, "h": 24})]
    for scheme in (SCHEME_A, SCHEME_B, SCHEME_C):
        assert stability(before, after, scheme)["rate"] == 1.0


def test_identical_control_in_different_sections_collides_under_a_not_b() -> None:
    a = _row_button("1", "Alpha", section="Resources")
    b = _row_button("9", "Alpha", section="Leave Management")
    assert fingerprint(a, SCHEME_A) == fingerprint(b, SCHEME_A)
    assert fingerprint(a, SCHEME_B) != fingerprint(b, SCHEME_B)


def test_unknown_scheme_raises() -> None:
    import pytest

    with pytest.raises(KeyError):
        fingerprint({}, "nope")
