"""Browser observability: page/popup/frame tracking, dialog and download
handling, navigation monitoring (plan.md Module B).

Nothing here decides what to do with the application — it only observes,
records and keeps the browser flowing (dialogs must be answered or the page
blocks; downloads must be saved somewhere known).
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from playwright.async_api import BrowserContext, Dialog, Download, Page

from wde.logging_setup import get_logger

log = get_logger(__name__)


@dataclass
class PageTracker:
    page: Page
    role: str | None
    is_popup: bool
    opened_at: datetime
    frames: set[str] = field(default_factory=set)
    navigations: list[dict] = field(default_factory=list)
    dialogs: list[dict] = field(default_factory=list)
    downloads: list[dict] = field(default_factory=list)


class PageObserver:
    """Tracks all pages (including popups), frames, dialogs, downloads and
    navigations for one browser context."""

    def __init__(
        self,
        context: BrowserContext,
        *,
        dialog_policy: str = "accept",
        download_dir: Path | None = None,
    ) -> None:
        self._context = context
        self._dialog_policy = dialog_policy
        self._download_dir = download_dir
        self._trackers: dict[int, PageTracker] = {}
        self._tasks: set = set()

    def attach(self, initial_page: Page, *, role: str | None = None) -> PageTracker:
        """Register the initial page and wire future pages (popups)."""
        tracker = self._register(initial_page, role=role, is_popup=False)

        def on_new_page(page: Page) -> None:
            self._register(page, role=None, is_popup=True)

        self._context.on("page", on_new_page)
        return tracker

    def _on_close(self, page: Page) -> None:
        log.info("browser.page_closed", url=page.url)

    def _make_close_handler(self, page: Page):
        return lambda: self._on_close(page)

    def _register(self, page: Page, *, role: str | None, is_popup: bool) -> PageTracker:
        tracker = PageTracker(
            page=page, role=role, is_popup=is_popup, opened_at=datetime.now(UTC)
        )
        self._trackers[id(page)] = tracker
        self._wire(tracker)
        log.info("browser.page_registered", role=role, is_popup=is_popup, url=page.url)
        return tracker

    def _wire(self, tracker: PageTracker) -> None:
        page = tracker.page

        def on_frame_navigated(frame) -> None:
            tracker.frames.add(frame.url)
            if frame is page.main_frame:
                tracker.navigations.append({"url": frame.url, "at": datetime.now(UTC).isoformat()})

        def on_dialog(dialog: Dialog) -> None:
            self._handle_dialog(tracker, dialog)

        def on_download(download: Download) -> None:
            self._handle_download(tracker, download)

        page.on("framenavigated", on_frame_navigated)
        page.on("dialog", on_dialog)
        page.on("download", on_download)

        page.on("close", self._make_close_handler(page))

    def _handle_dialog(self, tracker: PageTracker, dialog: Dialog) -> None:
        async def _answer() -> None:
            try:
                if self._dialog_policy == "accept":
                    await dialog.accept()
                else:
                    await dialog.dismiss()
            except Exception as exc:  # noqa: BLE001 - dialog may already be gone
                log.warning("browser.dialog_answer_failed", error=str(exc))

        tracker.dialogs.append(
            {
                "type": dialog.type,
                "message": dialog.message,
                "action": self._dialog_policy,
                "at": datetime.now(UTC).isoformat(),
            }
        )
        task = asyncio.create_task(_answer())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _handle_download(self, tracker: PageTracker, download: Download) -> None:
        entry = {
            "suggested_filename": download.suggested_filename,
            "url": download.url,
            "saved_to": None,
            "at": datetime.now(UTC).isoformat(),
        }

        async def _save() -> None:
            if self._download_dir is None:
                return
            try:
                self._download_dir.mkdir(parents=True, exist_ok=True)
                target = self._download_dir / f"{uuid.uuid4().hex[:8]}-{download.suggested_filename}"
                await download.save_as(str(target))
                entry["saved_to"] = str(target)
            except Exception as exc:  # noqa: BLE001
                log.warning("browser.download_save_failed", error=str(exc))

        tracker.downloads.append(entry)
        task = asyncio.create_task(_save())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # -- accessors ---------------------------------------------------------------

    @property
    def trackers(self) -> list[PageTracker]:
        return list(self._trackers.values())

    def tracker_for(self, page: Page) -> PageTracker | None:
        return self._trackers.get(id(page))

    @property
    def popups(self) -> list[PageTracker]:
        return [t for t in self._trackers.values() if t.is_popup]

    @property
    def frames(self) -> set[str]:
        return {f for t in self._trackers.values() for f in t.frames}

    @property
    def dialogs(self) -> list[dict]:
        return [d for t in self._trackers.values() for d in t.dialogs]

    @property
    def downloads(self) -> list[dict]:
        return [d for t in self._trackers.values() for d in t.downloads]

    @property
    def navigations(self) -> list[dict]:
        return [n for t in self._trackers.values() for n in t.navigations]
