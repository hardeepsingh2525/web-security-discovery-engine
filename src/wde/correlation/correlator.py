"""UI-action → API correlation (plan.md §6.8, architecture §5.14).

Deterministic, confidence-scored attribution of recorded exchanges to the
action that opened their recording segment:

1. **segment window** — only exchanges stamped with the action's recording_id
   are candidates (the executor brackets each action with begin/end).
2. **noise filter** — static and third-party classifications are dropped.
3. **baseline subtraction** — exchanges whose (method, normalized path) appear
   in the recorded background baseline are ``baseline_excluded``: they were
   happening before the action too (polling, heartbeats).
4. **confidence scoring** — documented, deterministic weights:
   - 0.4 base for being inside the action window,
   - +0.3 when the (method, template) is NOT in the baseline (a genuinely new
     request),
   - +0.2 when the path shares a token with the action label (e.g. "Create
     Resource" → ``/api/v2/resource``),
   - +0.1 for mutating verbs (POST/PUT/PATCH/DELETE are action-attributable).
5. **attribution** — ``action`` when confidence ≥ 0.5; ``baseline_excluded``
   when the exchange matches the baseline; ``unattributed`` otherwise.

Unattributed exchanges stay unattributed — never force-matched (§6.8).
``initiator`` confirmation is a Chromium/CDP capability not exposed by
Playwright (KI-001): the scorer records its absence in the confidence inputs
rather than pretending to verify.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from wde.correlation.normalize import normalize_path
from wde.logging_setup import get_logger
from wde.network.recorder import NetworkRecorder

log = get_logger(__name__)

ATTRIBUTION_ACTION = "action"
ATTRIBUTION_BASELINE = "baseline_excluded"
ATTRIBUTION_UNATTRIBUTED = "unattributed"

CONFIDENCE_THRESHOLD = 0.5
MUTATING_VERBS = {"POST", "PUT", "PATCH", "DELETE"}


@dataclass
class CorrelationResult:
    exchange_id: uuid.UUID
    method: str
    url: str
    path: str
    path_template: str
    response_status: int | None
    content_type: str
    confidence: float
    attribution: str
    confidence_inputs: dict = field(default_factory=dict)
    request_body_preview: str | None = None
    request_body_truncated: bool = False
    task_id: uuid.UUID | None = None
    role_id: uuid.UUID | None = None


class Correlator:
    """Scores and attributes recorded exchanges for one action segment."""

    def __init__(self, recorder: NetworkRecorder) -> None:
        self._recorder = recorder

    def baseline_paths(self) -> set[tuple[str, str]]:
        """Background (method, normalized path) pairs seen OUTSIDE any action
        segment — the baseline that subtraction removes (§6.8 step 5)."""
        out: set[tuple[str, str]] = set()
        for exchange in self._recorder.exchanges:
            if exchange.recording_id is not None:
                continue
            out.add((exchange.method, str(normalize_path(exchange.path))))
        return out

    def correlate(
        self,
        segment_id: uuid.UUID,
        *,
        action_label: str = "",
        baseline: set[tuple[str, str]] | None = None,
        task_id: uuid.UUID | None = None,
        role_id: uuid.UUID | None = None,
    ) -> list[CorrelationResult]:
        baseline = baseline if baseline is not None else self.baseline_paths()
        label_tokens = _tokens(action_label)

        results: list[CorrelationResult] = []
        for exchange in self._recorder.segment_exchanges(segment_id):
            if exchange.classification in {"static", "third_party"}:
                continue
            template = str(normalize_path(exchange.path))
            in_baseline = (exchange.method, template) in baseline
            new_request = not in_baseline
            token_overlap = bool(label_tokens & _path_tokens(template))

            confidence = 0.4
            if new_request:
                confidence += 0.3
            if token_overlap:
                confidence += 0.2
            if exchange.method in MUTATING_VERBS:
                confidence += 0.1
            confidence = round(min(confidence, 1.0), 2)

            if in_baseline and exchange.method not in MUTATING_VERBS:
                attribution = ATTRIBUTION_BASELINE
            elif confidence >= CONFIDENCE_THRESHOLD:
                attribution = ATTRIBUTION_ACTION
            else:
                attribution = ATTRIBUTION_UNATTRIBUTED

            results.append(CorrelationResult(
                exchange_id=exchange.id,
                method=exchange.method,
                url=exchange.url,
                path=exchange.path,
                path_template=template,
                response_status=exchange.response_status,
                content_type=exchange.content_type,
                confidence=confidence,
                attribution=attribution,
                confidence_inputs={
                    "in_segment": True,
                    "new_request": new_request,
                    "token_overlap": token_overlap,
                    "mutating_verb": exchange.method in MUTATING_VERBS,
                    "initiator_confirmed": False,  # KI-001: not exposed by Playwright
                },
                request_body_preview=(
                    str(exchange.request_body)[:300] if exchange.request_body else None
                ),
                request_body_truncated=exchange.request_body_truncated,
                task_id=task_id,
                role_id=role_id,
            ))
        results.sort(key=lambda r: r.confidence, reverse=True)
        log.info("correlation.scored", segment=str(segment_id), candidates=len(results),
                 action_attributed=sum(1 for r in results if r.attribution == ATTRIBUTION_ACTION))
        return results


def _tokens(label: str) -> set[str]:
    import re

    return {t for t in re.split(r"[^a-zA-Z0-9]+", (label or "").lower()) if len(t) >= 3}


def _path_tokens(template: str) -> set[str]:
    return {seg for seg in template.split("/") if seg and not seg.startswith("{")}
