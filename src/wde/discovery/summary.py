"""PageSummary builder (docs/DOM_SUMMARIZATION_SCHEMA.md §3).

The only page representation handed to LLM roles: bounded element records with
a visible ``omitted_count`` so truncation is never silent.
"""

from __future__ import annotations

MAX_ELEMENTS = 200


def build_page_summary(
    *,
    route: str,
    page_title: str,
    state_fingerprint: str,
    elements: list[dict],
    max_elements: int = MAX_ELEMENTS,
) -> dict:
    """Build the bounded page summary from reconciled element observations.

    Element records are the extractor observations — exactly the schema in
    DOM_SUMMARIZATION_SCHEMA.md. Prioritisation: unexplored-first is a Phase 4
    concern (interaction_status is not known here); ordering is DOM order.
    """
    omitted = max(0, len(elements) - max_elements)
    kept = elements[:max_elements]
    sections: list[dict] = []
    for element in kept:
        heading = element.get("nearestHeading", "")
        if heading and (not sections or sections[-1]["heading"] != heading):
            sections.append({"heading": heading, "element_index": len(sections)})
    return {
        "route": route,
        "page_title": page_title,
        "state_fingerprint": state_fingerprint,
        "element_count": len(elements),
        "omitted_count": omitted,
        "sections": sections,
        "elements": kept,
    }
