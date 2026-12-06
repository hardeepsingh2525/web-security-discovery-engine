"""PageSummary bounded construction (DOM_SUMMARIZATION_SCHEMA)."""

from __future__ import annotations

from wde.discovery.summary import build_page_summary


def _element(heading: str, n: int) -> dict:
    return {"tag": "button", "text": f"el-{n}", "nearestHeading": heading}


def test_summary_is_bounded_and_reports_omission() -> None:
    elements = [_element("Resources", i) for i in range(250)]
    summary = build_page_summary(route="/resources", page_title="Resources", state_fingerprint="fp",
                                 elements=elements, max_elements=200)
    assert summary["element_count"] == 250
    assert summary["omitted_count"] == 50
    assert len(summary["elements"]) == 200


def test_sections_derived_from_headings() -> None:
    elements = [_element("Resources", 1), _element("Resources", 2), _element("Leave Management", 3)]
    summary = build_page_summary(route="/", page_title="", state_fingerprint="fp", elements=elements)
    assert [s["heading"] for s in summary["sections"]] == ["Resources", "Leave Management"]


def test_empty_page_summary_is_valid() -> None:
    summary = build_page_summary(route="/", page_title="", state_fingerprint="fp", elements=[])
    assert summary["omitted_count"] == 0 and summary["elements"] == []
