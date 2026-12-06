# DOM Summarization Schema

**Status:** IMPLEMENTED (Phase 0) — extraction lives in `src/wde/identity/extractor.py`; schemes in `src/wde/identity/schemes.py`.
**Purpose:** The bounded, structured representation of a page's interactive surface that is given to LLMs (planner, classifier, auditor) — never raw HTML (plan.md Module E: "structured information rather than unrestricted page dumps").

## 1. Element record

| Field | Type | Source | Used by schemes | Notes |
|---|---|---|---|---|
| `tag` | str | DOM tag, lowercased | A/B/C | |
| `type` | str | `type` attribute | A/B/C | button/checkbox/text… |
| `role` | str | `role` attribute | A/B/C | explicit ARIA role |
| `ariaLabel` | str | `aria-label` | A/B/C | |
| `nameAttr` | str | `name` attribute | A/B/C | form control name |
| `placeholder` | str | `placeholder` | A/B/C | |
| `title` | str | `title` attribute | A/B/C | |
| `text` | str | trimmed textContent, 120 chars | A/B/C | visible label |
| `value` | str | control value, 80 chars | A/B/C | |
| `ancestorContext` | list | nearest 14 ancestors: tag, role, aria-label, `data-resource-id` | B | structural anchor chain |
| `nearestHeading` | str | heading of enclosing `[data-section]` | C | section context |
| `dialogContext` | str | title of enclosing `[role=dialog]` | C | modal context |
| `rowText` | str | enclosing `tr` text, 200 chars | C | row context |
| `rect` | obj | bounding box | none | used for visual mapping (C3/D-024), excluded from identity |
| `spikeId` | str | `data-spike-id` (fixture only) | **never** | ground truth for spike scoring |

**Identity exclusions (deliberate):** element `id`, `class`, and any build-generated attributes are not extracted — they are randomized per build/re-render and destroyed identity in early prototypes. Coordinates are excluded from identity (layout-dependent) but kept for visual discovery.

## 2. Selected identity scheme (D-026)

`struct-ctx` = `attr-sig` inputs (tag, type, role, aria-label, name, placeholder, title, text, value) **plus** the nearest structural anchor from `ancestorContext` (first ancestor with a `data-resource-id`, role, aria-label, or anchor tag: form/dialog/table/nav/main/header/aside/section). Canonical JSON (sorted keys), SHA-256, 32 hex chars.

Spike evidence: 100% stability on re-render / navigation / modal-reopen / data-change; zero merged identities. Schemes A (attributes only) and C (text context) are retained for comparison and regression re-runs.

## 3. Page-level payload for LLM context

A page summary is assembled as:

```
PageSummary:
  route, page_title, state_fingerprint
  elements: list[ElementRecord]        # capped: max 200 per summary (config: exploration.branch_budget)
  omitted_count: int                   # surfaced to the LLM so truncation is visible, never silent
  sections: list[{heading, element_range}]
```

Truncation rules: interactive elements are capped and prioritized by (unexplored first, in-viewport second); the `omitted_count` is always included so the model knows the page was truncated. Large tables are represented by row-action exemplars (one exemplar row + row count), not by every row's controls.

## 4. Extension points (Phase 2+)

- Accessibility-derived fields (accessible role/name from CDP full AX tree) merge into `role`/`ariaLabel`.
- Discovery sources (`dom | a11y | visual | event | mutation`) recorded per element in `interactive_elements.discovery_sources`.
- Framework-specific metadata (e.g., React props sniffing) is out of scope by design (P01: no bundle.js reliance).
