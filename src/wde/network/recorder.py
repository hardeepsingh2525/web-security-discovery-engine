"""NetworkRecorder (architecture §5.13, plan.md §6.1–6.2).

Primary capture via Playwright request/response events; a raw CDP session hook
exists for later phases (KI-001: initiator data needs CDP — added in Phase 7).

Capture produces ``ExchangeRecord`` objects:
- redacted copies of request/response headers and bodies are kept in memory and
  in the JSONL log (ordinary records — §6.6 redaction applies here),
- raw bodies above the static threshold-worthy content types are written to the
  evidence store (content-addressed), referenced from the record,
- classification (first_party/static/third_party) is computed per request,
- recording segments (``begin_segment``/``end_segment``) stamp exchanges with a
  segment id for later UI-action correlation (Phase 7).

Nothing is filtered out of raw capture: classification only tags.
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

from playwright.async_api import BrowserContext, Request, Response

from wde.evidence.store import EvidenceStore
from wde.logging_setup import _redact_mapping as redact_mapping
from wde.logging_setup import get_logger
from wde.network.filters import (
    classify,
)

log = get_logger(__name__)

# resource types whose bodies are persisted to the evidence store
BODY_PERSIST_TYPES = {"xhr", "fetch", "document"}
REDACTED = "***REDACTED***"
BODY_CAPTURE_TIMEOUT_S = 15.0


@dataclass
class ExchangeRecord:
    id: uuid.UUID
    started_at: datetime
    method: str
    url: str
    host: str
    path: str
    query: str
    resource_type: str
    frame_url: str
    is_navigation: bool
    classification: str
    request_headers: dict = field(default_factory=dict)
    request_body: Any = None
    request_body_sha256: str | None = None
    request_body_truncated: bool = False
    request_body_ref: uuid.UUID | None = None
    response_status: int | None = None
    response_headers: dict = field(default_factory=dict)
    content_type: str = ""
    response_body_ref: uuid.UUID | None = None
    response_body_size: int | None = None
    response_body_truncated: bool = False
    response_body_preview: str | None = None
    failed: bool = False
    error: str | None = None
    recording_id: uuid.UUID | None = None
    completed_at: datetime | None = None


class NetworkRecorder:
    def __init__(
        self,
        *,
        target_host: str,
        max_body_bytes: int = 2_000_000,
        third_party_hosts: list[str] | None = None,
        inventory_excludes: list[str] | None = None,
        evidence_store: EvidenceStore | None = None,
    ) -> None:
        self._target_host = target_host.lower()
        self._max_body_bytes = max_body_bytes
        self._third_party_hosts = third_party_hosts or []
        self._inventory_excludes = inventory_excludes or ["static", "third_party"]
        self._store = evidence_store
        self._exchanges: dict[uuid.UUID, ExchangeRecord] = {}
        self._by_request: dict[int, ExchangeRecord] = {}
        self._tasks: set[asyncio.Task] = set()
        self._segment: uuid.UUID | None = None
        self._attached_contexts: list[BrowserContext] = []

    # -- lifecycle ------------------------------------------------------------

    def attach(self, context: BrowserContext) -> None:
        """Wire capture for every existing and future page in the context."""
        self._attached_contexts.append(context)
        for page in context.pages:
            self._wire_page(page)
        context.on("page", lambda page: self._wire_page(page))

    def detach(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        self._tasks.clear()
        self._attached_contexts.clear()

    def begin_segment(self) -> uuid.UUID:
        self._segment = uuid.uuid4()
        return self._segment

    def end_segment(self) -> uuid.UUID | None:
        seg = self._segment
        self._segment = None
        return seg

    @property
    def exchanges(self) -> list[ExchangeRecord]:
        return list(self._exchanges.values())

    def exchanges_for(self, path_prefix: str) -> list[ExchangeRecord]:
        return [e for e in self._exchanges.values() if e.path.startswith(path_prefix)]

    def segment_exchanges(self, segment_id: uuid.UUID) -> list[ExchangeRecord]:
        return [e for e in self._exchanges.values() if e.recording_id == segment_id]

    # -- wiring ---------------------------------------------------------------

    def _wire_page(self, page) -> None:
        page.on("requestfinished", lambda r: self._on_request_finished(r))
        page.on("requestfailed", lambda r: self._on_request_failed(r))
        page.on("response", lambda r: self._on_response(r))

    def _record_for_request(self, request: Request) -> ExchangeRecord | None:
        key = id(request)
        record = self._by_request.get(key)
        if record is not None:
            return record
        parts = urlsplit(request.url)
        record = ExchangeRecord(
            id=uuid.uuid4(),
            started_at=datetime.now(UTC),
            method=request.method,
            url=request.url,
            host=parts.netloc.lower(),
            path=parts.path or "/",
            query=parts.query,
            resource_type=request.resource_type,
            frame_url=request.frame.url if request.frame else "",
            is_navigation=request.is_navigation_request(),
            classification=classify(
                request.url,
                resource_type=request.resource_type,
                target_host=self._target_host,
                third_party_hosts=self._third_party_hosts,
            ),
            request_headers=redact_mapping(dict(request.headers)),
        )
        self._exchanges[record.id] = record
        self._by_request[key] = record
        return record

    def _on_request_finished(self, request: Request) -> None:
        record = self._record_for_request(request)
        if record is None:
            return
        if self._segment is not None:
            record.recording_id = self._segment
        post_data = None
        try:
            post_data = request.post_data_buffer
        except Exception:  # noqa: BLE001 - bodies can fail to buffer (redirects etc.)
            record.failed = True
            record.error = "post_data unavailable"
        if post_data:
            self._capture_request_body(record, post_data)

    def _on_request_failed(self, request: Request) -> None:
        record = self._record_for_request(request)
        if record is None:
            return
        record.failed = True
        failure = request.failure
        record.error = failure if isinstance(failure, str) else str(failure)

    def _on_response(self, response: Response) -> None:
        request = response.request
        record = self._record_for_request(request)
        if record is None:
            return
        if self._segment is not None:
            record.recording_id = self._segment
        try:
            record.response_status = response.status
            record.content_type = response.headers.get("content-type", "").split(";")[0].strip()
            record.response_headers = redact_mapping(dict(response.headers))
        except Exception as exc:  # noqa: BLE001
            record.error = f"response metadata unavailable: {exc}"
            return
        if record.resource_type in BODY_PERSIST_TYPES:
            task = asyncio.create_task(self._capture_response_body(record, response))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    # -- bodies ----------------------------------------------------------------

    def _capture_request_body(self, record: ExchangeRecord, raw: bytes) -> None:
        import hashlib

        record.request_body_sha256 = hashlib.sha256(raw).hexdigest()
        if len(raw) > self._max_body_bytes:
            record.request_body_truncated = True
            record.request_body = _redact_body(raw[: self._max_body_bytes])
        else:
            record.request_body = _redact_body(raw)
        if self._store is not None and record.resource_type in BODY_PERSIST_TYPES:
            task = asyncio.create_task(self._persist_request_body(record, raw))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    async def _persist_request_body(self, record: ExchangeRecord, raw: bytes) -> None:
        if self._store is None:
            return
        try:
            ref = await self._store.put(
                raw,
                evidence_type="request_body",
                metadata={"url": record.url, "method": record.method},
            )
            record.request_body_ref = ref.id
        except Exception as exc:  # noqa: BLE001
            log.warning("network.body_persist_failed", url=record.url, error=str(exc))

    async def _capture_response_body(self, record: ExchangeRecord, response: Response) -> None:
        try:
            body = await asyncio.wait_for(response.body(), timeout=BODY_CAPTURE_TIMEOUT_S)
        except Exception as exc:  # noqa: BLE001 - streamed/redirected bodies may be gone
            record.response_body_size = None
            record.response_body_preview = f"<unavailable: {type(exc).__name__}>"
            return
        record.completed_at = datetime.now(UTC)
        record.response_body_size = len(body)
        if len(body) > self._max_body_bytes:
            record.response_body_truncated = True
            record.response_body_preview = _body_preview(body[:512])
        else:
            record.response_body_preview = _body_preview(body)
        if self._store is not None:
            try:
                ref = await self._store.put(
                    body,
                    evidence_type="response_body",
                    metadata={"url": record.url, "status": record.response_status},
                )
                record.response_body_ref = ref.id
            except Exception as exc:  # noqa: BLE001
                log.warning("network.body_persist_failed", url=record.url, error=str(exc))

    # -- export -----------------------------------------------------------------

    def to_jsonl(self) -> str:
        """Redacted ordinary record stream (§6.6): one JSON object per exchange."""
        import orjson

        lines = []
        for e in sorted(self._exchanges.values(), key=lambda x: x.started_at):
            lines.append(
                orjson.dumps(
                    {
                        "id": str(e.id),
                        "started_at": e.started_at.isoformat(),
                        "method": e.method,
                        "url": e.url,
                        "resource_type": e.resource_type,
                        "classification": e.classification,
                        "request_headers": e.request_headers,
                        "request_body": redact_mapping(e.request_body)
                        if isinstance(e.request_body, dict)
                        else e.request_body,
                        "request_body_truncated": e.request_body_truncated,
                        "response_status": e.response_status,
                        "response_headers": e.response_headers,
                        "content_type": e.content_type,
                        "response_body_size": e.response_body_size,
                        "response_body_preview": e.response_body_preview,
                        "failed": e.failed,
                        "error": e.error,
                        "recording_id": str(e.recording_id) if e.recording_id else None,
                    }
                ).decode()
            )
        return "\n".join(lines)


def _redact_body(raw: bytes) -> Any:
    """Redact sensitive values in parsed bodies (JSON / urlencoded); else truncate text."""
    text = raw.decode("utf-8", errors="replace")
    content_guess = text.lstrip()
    if content_guess.startswith("{") or content_guess.startswith("["):
        import orjson

        try:
            parsed = orjson.loads(content_guess)
            return redact_mapping(parsed) if isinstance(parsed, dict) else parsed
        except orjson.JSONDecodeError:
            pass
    if "=" in content_guess and "&" in content_guess:
        from urllib.parse import parse_qsl

        pairs = [(k, REDACTED if _sensitive_key(k) else v) for k, v in parse_qsl(content_guess, keep_blank_values=True)]
        return dict(pairs)
    return text[:2000]


def _sensitive_key(key: str) -> bool:
    k = key.lower()
    return any(p in k for p in ("password", "passwd", "secret", "token", "authorization", "credential"))


def _body_preview(body: bytes) -> str:
    return body.decode("utf-8", errors="replace")[:512]
