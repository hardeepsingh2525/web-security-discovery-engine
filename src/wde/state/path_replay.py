"""PathReplay (plan.md F3/I5, D-015): recording and state restoration.

Every executed action appends a step to the active navigation path. Steps carry
enough to *re-reach* a state: target descriptor (tag/aria/text/role), the
operation, input values, URL before/after, and the page-state fingerprint
observed at that step.

``restore()`` re-drives a path: in-session navigation to the origin URL, then
each step in order (element located by descriptor with visibility checks).
Arrival is verified by comparing the resulting state fingerprint to the
recorded one; a mismatch is DRIFTED, an unrestorable step is UNRECOVERABLE.
Both are first-class outcomes — the caller (coverage engine) turns them into
UNCERTAIN/BLOCKED tasks, never silent skips (plan.md §11).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from wde.errors import BrowserError
from wde.logging_setup import get_logger
from wde.state.models import NavigationPath

log = get_logger(__name__)


class RestoreStatus(Enum):
    RESTORED = "restored"
    DRIFTED = "drifted"
    UNRECOVERABLE = "unrecoverable"


@dataclass
class PathStep:
    index: int
    op: str  # navigate | click | fill | select | hover | focus
    target: dict  # descriptor: tag, aria, text, role, name_attr
    url_before: str
    url_after: str
    state_fingerprint: str = ""
    input_value: str | None = None

    def to_dict(self) -> dict:
        return {
            "index": self.index,
            "op": self.op,
            "target": self.target,
            "url_before": self.url_before,
            "url_after": self.url_after,
            "state_fingerprint": self.state_fingerprint,
            "input_value": self.input_value,
        }

    @classmethod
    def from_dict(cls, d: dict) -> PathStep:
        return cls(
            index=d.get("index", 0),
            op=d.get("op", ""),
            target=d.get("target", {}),
            url_before=d.get("url_before", ""),
            url_after=d.get("url_after", ""),
            state_fingerprint=d.get("state_fingerprint", ""),
            input_value=d.get("input_value"),
        )


@dataclass
class RestoreResult:
    status: RestoreStatus
    steps_replayed: int
    fingerprint_now: str
    fingerprint_expected: str
    failed_step: int | None = None
    reason: str = ""


class PathReplay:
    def __init__(self, session: AsyncSession, engagement_id: uuid.UUID, role_id: uuid.UUID) -> None:
        self._session = session
        self._engagement_id = engagement_id
        self._role_id = role_id

    async def begin(self, *, workflow_id: uuid.UUID | None = None, origin_task_id: uuid.UUID | None = None) -> uuid.UUID:
        row = NavigationPath(
            engagement_id=self._engagement_id,
            role_id=self._role_id,
            workflow_id=workflow_id,
            origin_task_id=origin_task_id,
            steps=[],
            status="active",
        )
        self._session.add(row)
        await self._session.flush()
        return row.id

    async def record(self, path_id: uuid.UUID, step: PathStep) -> int:
        """Append a step; returns its authoritative index (prerequisite anchor)."""
        row = await self._session.get(NavigationPath, path_id)
        if row is None:
            raise BrowserError(f"Navigation path not found: {path_id}")
        steps = list(row.steps or [])
        payload = step.to_dict()
        payload["index"] = len(steps)  # authoritative index assigned here
        steps.append(payload)
        row.steps = steps
        row.updated_at = datetime.now(UTC)
        await self._session.flush()
        return payload["index"]

    async def complete(self, path_id: uuid.UUID) -> None:
        row = await self._session.get(NavigationPath, path_id)
        if row is not None:
            row.status = "completed"
            await self._session.flush()

    async def load(self, path_id: uuid.UUID) -> list[PathStep]:
        row = await self._session.get(NavigationPath, path_id)
        if row is None:
            return []
        return [PathStep.from_dict(d) for d in (row.steps or [])]

    # -- restoration ------------------------------------------------------------

    async def restore(self, handle, path_id: uuid.UUID, *, upto: int,
                      fingerprint_of: Any) -> RestoreResult:
        """Re-drive ``path_id`` up to (and including) step ``upto`` (0-based).

        ``fingerprint_of`` is an async callable page -> state fingerprint used
        for arrival verification.
        """
        steps = await self.load(path_id)
        if not steps or upto < 0 or upto >= len(steps):
            return RestoreResult(RestoreStatus.UNRECOVERABLE, 0, "", "",
                                 reason="path empty or step out of range")
        page = handle.page
        origin = steps[0].url_before
        try:
            await page.goto(origin, wait_until="domcontentloaded", timeout=30_000)
        except Exception as exc:  # noqa: BLE001
            return RestoreResult(RestoreStatus.UNRECOVERABLE, 0, "", "", failed_step=0,
                                 reason=f"origin navigation failed: {exc}")

        replayed = 0
        for step in steps[: upto + 1]:
            if step.op == "navigate":
                try:
                    await page.goto(step.url_after, wait_until="domcontentloaded", timeout=30_000)
                except Exception as exc:  # noqa: BLE001
                    return RestoreResult(RestoreStatus.UNRECOVERABLE, replayed, "", "",
                                         failed_step=step.index, reason=f"navigation failed: {exc}")
                replayed += 1
                continue
            locator = await locate_element(page, step.target)
            if locator is None:
                return RestoreResult(RestoreStatus.UNRECOVERABLE, replayed, "", "",
                                     failed_step=step.index,
                                     reason=f"target not found: {step.target}")
            try:
                await _perform(page, locator, step)
            except Exception as exc:  # noqa: BLE001
                return RestoreResult(RestoreStatus.UNRECOVERABLE, replayed, "", "",
                                     failed_step=step.index, reason=f"step failed: {exc}")
            replayed += 1
            await page.wait_for_timeout(150)

        fingerprint_now = await fingerprint_of(page)
        expected = steps[upto].state_fingerprint
        if expected and fingerprint_now != expected:
            log.warning("pathreplay.drift", path=str(path_id), step=upto,
                        expected=expected, now=fingerprint_now)
            return RestoreResult(RestoreStatus.DRIFTED, replayed, fingerprint_now, expected,
                                 failed_step=upto, reason="state fingerprint mismatch after replay")
        log.info("pathreplay.restored", path=str(path_id), steps=replayed)
        return RestoreResult(RestoreStatus.RESTORED, replayed, fingerprint_now, expected)


def target_descriptor(observation: dict) -> dict:
    """Build the re-location descriptor for an element observation."""
    return {
        "tag": observation.get("tag", ""),
        "aria": observation.get("ariaLabel", ""),
        "text": observation.get("text", "")[:80],
        "role": observation.get("role", ""),
        "name_attr": observation.get("nameAttr", ""),
    }


async def locate_element(page, target: dict):
    """Locate an element by its descriptor; returns a Playwright Locator or None.

    Resolution order: aria-label + tag, name attribute + tag, text within tag,
    exact text. The first visible candidate wins.
    """
    tag = target.get("tag", "")
    aria = target.get("aria", "")
    text = target.get("text", "")
    name_attr = target.get("name_attr", "")

    candidates = []
    if aria and tag:
        candidates.append(page.locator(f"{tag}[aria-label='{aria}']"))
    if name_attr and tag:
        candidates.append(page.locator(f"{tag}[name='{name_attr}']"))
    if text and tag:
        candidates.append(page.locator(tag).filter(has_text=text))
    if text:
        candidates.append(page.get_by_text(text, exact=True))

    for locator in candidates:
        try:
            count = await locator.count()
            if count > 0 and await locator.first.is_visible():
                return locator.first
        except Exception:  # noqa: BLE001 - strict-mode violations etc.
            continue
    return None


async def _perform(page, locator, step: PathStep) -> None:
    op = step.op
    if op == "click":
        await locator.click(timeout=10_000)
    elif op == "fill":
        await locator.fill(step.input_value or "", timeout=10_000)
    elif op == "select":
        await locator.select_option(step.input_value or "", timeout=10_000)
    elif op == "hover":
        await locator.hover(timeout=10_000)
    elif op == "focus":
        await locator.focus(timeout=10_000)
    else:
        raise BrowserError(f"Path replay cannot perform op: {op}")
