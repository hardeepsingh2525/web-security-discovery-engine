"""Browser driver abstraction (architecture §9, plan.md Module B).

``BrowserDriver`` is the protocol so Firefox/WebKit can be added later without
engine redesign; ``ChromiumDriver`` is the Phase 1 implementation: lifecycle,
per-role contexts with storageState, HAR recording, observability (pages,
popups, frames, dialogs, downloads, navigation) and crash recovery.

The rate limiter wraps navigation — one enforcement point (D-006).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from playwright.async_api import Browser, BrowserContext, Page, async_playwright

from wde.browser.rate_limit import RateLimiter
from wde.errors import BrowserError
from wde.logging_setup import get_logger

log = get_logger(__name__)

RECOVERABLE_ERRORS = ("Target page, context or browser has been closed", "Target closed", "Browser has been closed")


@dataclass
class ContextHandle:
    context: BrowserContext
    page: Page
    role: str | None
    har_path: str | None = None
    observer: Any | None = None  # PageObserver when observability enabled


class BrowserDriver(Protocol):
    async def start(self, config: dict[str, Any]) -> None: ...
    async def context_for(
        self, role: str | None = None, storage_state: Any = None, har_path: Path | None = None
    ) -> ContextHandle: ...
    async def navigate(self, handle: ContextHandle, url: str) -> None: ...
    async def screenshot(self, handle: ContextHandle) -> bytes: ...
    async def save_session(self, handle: ContextHandle) -> dict: ...
    async def shutdown(self) -> None: ...


class ChromiumDriver:
    """Chromium implementation (CDP available via handle.page.context.new_cdp_session)."""

    def __init__(self, rate_limiter: RateLimiter | None = None) -> None:
        self._playwright: Any = None
        self._locale = "en-US"
        self._browser: Browser | None = None
        self._rate_limiter = rate_limiter
        self._launch_config: dict[str, Any] = {}
        self._contexts: list[ContextHandle] = []
        self._download_dir: Path | None = None

    async def start(self, config: dict[str, Any]) -> None:
        if self._browser is not None:
            raise BrowserError("Browser already started")
        self._launch_config = dict(config)
        self._locale = str(config.get("locale", "en-US"))
        download_dir = config.get("download_dir")
        self._download_dir = Path(download_dir) if download_dir else None
        launch_kwargs: dict[str, Any] = {"headless": bool(config.get("headless", True))}
        proxy = config.get("proxy")
        if proxy:
            launch_kwargs["proxy"] = {"server": proxy["server"]}
            if proxy.get("bypass"):
                launch_kwargs["proxy"]["bypass"] = proxy["bypass"]
        try:
            self._playwright = await async_playwright().start()
            self._browser = await self._playwright.chromium.launch(**launch_kwargs)
            log.info("browser.started", engine="chromium", headless=launch_kwargs["headless"],
                     proxy=bool(proxy))
        except Exception as exc:
            raise BrowserError(f"Browser launch failed: {exc}", details={"error": str(exc)}) from exc

    async def context_for(
        self,
        role: str | None = None,
        storage_state: Any = None,
        har_path: Path | None = None,
    ) -> ContextHandle:
        if self._browser is None:
            raise BrowserError("Browser not started; call start() first")
        context_kwargs: dict[str, Any] = {"storage_state": storage_state, "locale": self._locale}
        if har_path is not None:
            har_path.parent.mkdir(parents=True, exist_ok=True)
            context_kwargs["record_har_path"] = str(har_path)
        if self._download_dir is not None:
            context_kwargs["accept_downloads"] = True
        context = await self._browser.new_context(**context_kwargs)
        page = await context.new_page()
        handle = ContextHandle(context=context, page=page, role=role, har_path=str(har_path) if har_path else None)
        self._contexts.append(handle)
        return handle

    def enable_observability(
        self, handle: ContextHandle, *, dialog_policy: str = "accept"
    ) -> ContextHandle:
        """Attach a PageObserver to the handle's context (Module B tracking)."""
        from wde.browser.observability import PageObserver

        observer = PageObserver(handle.context, dialog_policy=dialog_policy, download_dir=self._download_dir)
        handle.observer = observer
        observer.attach(handle.page, role=handle.role)
        return handle

    async def navigate(self, handle: ContextHandle, url: str) -> None:
        try:
            await self._navigate(handle, url)
        except BrowserError as exc:
            marker_text = f"{exc} {exc.details.get('error', '')}"
            if any(marker in marker_text for marker in RECOVERABLE_ERRORS):
                log.warning("browser.recovering", url=url, error=marker_text)
                await self.recover()
                await self._navigate(handle, url)  # single retry after recovery
            else:
                raise

    async def _navigate(self, handle: ContextHandle, url: str) -> None:
        if self._rate_limiter is not None:
            await self._rate_limiter.acquire()
        try:
            await handle.page.goto(url, wait_until="domcontentloaded", timeout=30_000)
        except Exception as exc:
            raise BrowserError(f"Navigation failed: {url}", details={"url": url, "error": str(exc)}) from exc

    @property
    def is_running(self) -> bool:
        return self._browser is not None and self._browser.is_connected()

    async def recover(self) -> None:
        """Restart the browser after a crash and recreate every context.

        Handles are rebound **in place** so callers holding a ContextHandle
        keep working after recovery. Saved sessions are reused where
        storageState is still valid (plan.md Module B: browser state
        preservation).
        """
        survivors: list[tuple[ContextHandle, dict | None]] = []
        for handle in self._contexts:
            state: Any = None
            if handle.role is not None:
                try:
                    state = await handle.context.storage_state()
                except Exception:  # noqa: BLE001 - context may already be dead
                    pass
            survivors.append((handle, state))

        await self._teardown(dead=True)
        await self.start(self._launch_config)
        self._contexts = []
        for handle, state in survivors:
            fresh = await self.context_for(role=handle.role, storage_state=state)
            handle.context = fresh.context
            handle.page = fresh.page
            handle.har_path = None  # HAR of the dead context is unrecoverable
            if handle.observer is not None:
                self.enable_observability(handle)
            self._contexts.append(handle)  # register the rebound original
        log.info("browser.recovered", contexts=len(self._contexts))

    async def screenshot(self, handle: ContextHandle) -> bytes:
        return await handle.page.screenshot()

    async def save_session(self, handle: ContextHandle) -> Any:
        return await handle.context.storage_state()

    async def close_context(self, handle: ContextHandle) -> None:
        """Close one context; HAR files finalize on close."""
        try:
            await handle.context.close()
        except Exception:  # noqa: BLE001
            pass
        if handle in self._contexts:
            self._contexts.remove(handle)

    async def shutdown(self) -> None:
        await self._teardown(dead=False)

    async def _teardown(self, *, dead: bool) -> None:
        for handle in self._contexts:
            try:
                if not dead:
                    await handle.context.close()
            except Exception:  # noqa: BLE001 - shutdown is best-effort
                pass
        self._contexts.clear()
        if self._browser is not None:
            try:
                await self._browser.close()
            except Exception:  # noqa: BLE001
                pass
            self._browser = None
        if self._playwright is not None:
            try:
                await self._playwright.stop()
            except Exception:  # noqa: BLE001
                pass
            self._playwright = None
        log.info("browser.stopped", run_id=str(uuid.uuid4())[:8])
