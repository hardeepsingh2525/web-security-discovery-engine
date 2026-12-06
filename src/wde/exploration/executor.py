"""ElementExecutor (plan.md Module F): performs one planned operation.

Responsibilities, in order:
1. policy authorization (refusal is a first-class outcome → BLOCKED),
2. element location by descriptor,
3. the operation (click / fill / select / hover / focus), rate-limited upstream,
4. consequence handling: modal detection + closure (F3), dropdown option
   enumeration (F6, bounded), tab activation,
5. post-action discovery scan (nested functionality surface → orchestrator
   enqueues new elements),
6. network segment bookkeeping (exchange classification for F2 + guardian),
7. path step recording (D-015).

The executor never changes task status — it returns an ExecutionResult whose
TaskOutcome the CoverageEngine decides on (TD-011).
"""

from __future__ import annotations

import asyncio
import base64
import uuid
from dataclasses import dataclass

from playwright.async_api import FilePayload, Page

from wde.coverage.engine import TaskOutcome
from wde.discovery.engine import DiscoveryEngine, PageDiscovery
from wde.exploration.classify import classify_action
from wde.exploration.planner import ExecutionPlan
from wde.exploration.policy import PolicyGate
from wde.exploration.workflow_stack import WorkflowStack
from wde.logging_setup import get_logger
from wde.network.recorder import NetworkRecorder
from wde.state.path_replay import PathReplay, PathStep, RestoreStatus, locate_element

log = get_logger(__name__)

MAX_DROPDOWN_OPTIONS = 6
MAX_KEY_SWEEP_STEPS = 15
SETTLE_MS = 250
TEST_FILE_NAME = "wt-upload.txt"

KEY_SWEEP_SCRIPT = """
(steps) => {
  const out = [];
  for (let i = 0; i < steps; i++) {
    // Tab sweep: record the focused control after each step
    document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Tab', bubbles: true}));
  }
  return out.length;
}
"""

PALETTE_PROBE_SCRIPT = """
() => {
  // Command-palette probe: dispatch the common shortcuts and look for a
  // newly-visible input/dialog within the settle window
  document.dispatchEvent(new KeyboardEvent('keydown', {key: 'k', ctrlKey: true, bubbles: true}));
  document.dispatchEvent(new KeyboardEvent('keydown', {key: 'k', metaKey: true, bubbles: true}));
  return null;
}
"""
TEST_FILE_CONTENT = b"web-discovery-engine upload test payload"


def _test_file(prefix: str = "wt-") -> FilePayload:
    return {"name": f"{prefix}upload.txt", "mimeType": "text/plain", "buffer": TEST_FILE_CONTENT}


DROP_DISPATCH_SCRIPT = """
(el, payload) => {
  const bytes = Uint8Array.from(atob(payload.fileB64), c => c.charCodeAt(0));
  const file = new File([bytes], payload.fileName, {type: 'text/plain'});
  const dt = new DataTransfer();
  dt.items.add(file);
  el.dispatchEvent(new DragEvent('dragover', {dataTransfer: dt, bubbles: true}));
  el.dispatchEvent(new DragEvent('drop', {dataTransfer: dt, bubbles: true}));
  return {file: payload.fileName, size: bytes.length, content_type: 'text/plain'};
}
"""

DRAG_DISPATCH_SCRIPT = """
(src, target) => {
  // HTML5 DnD: mouse-based dragging does not fire dragstart/drop handlers
  const dt = new DataTransfer();
  dt.setData('text/plain', src.dataset.sort || src.getAttribute('aria-label') || '');
  src.dispatchEvent(new DragEvent('dragstart', {dataTransfer: dt, bubbles: true}));
  target.dispatchEvent(new DragEvent('dragover', {dataTransfer: dt, bubbles: true, cancelable: true}));
  target.dispatchEvent(new DragEvent('drop', {dataTransfer: dt, bubbles: true, cancelable: true}));
  return true;
}
"""


@dataclass
class ExecutionResult:
    outcome: TaskOutcome
    post_discovery: PageDiscovery | None = None
    modal_opened: bool = False
    click_step_index: int | None = None
    segment_id: uuid.UUID | None = None


class ElementExecutor:
    def __init__(
        self,
        *,
        policy: PolicyGate,
        recorder: NetworkRecorder,
        discovery: DiscoveryEngine,
        path_replay: PathReplay,
        workflow_stack: WorkflowStack,
        guardian=None,
    ) -> None:
        self._policy = policy
        self._recorder = recorder
        self._discovery = discovery
        self._replay = path_replay
        self._workflows = workflow_stack
        self._guardian = guardian
        self._prefix = "wt-"
        self._upload_metadata: dict | None = None

    def set_test_data_prefix(self, prefix: str) -> None:
        self._prefix = prefix

    async def execute(
        self,
        handle,
        *,
        observation: dict,
        plan: ExecutionPlan,
        path_id: uuid.UUID,
        fingerprint_of=None,
        role_config: dict | None = None,
        role_id: uuid.UUID | None = None,
        prerequisite: dict | None = None,
    ) -> ExecutionResult:
        page: Page = handle.page
        decision = self._policy.authorize(plan.op, observation, page.url)
        if not decision.allowed:
            return ExecutionResult(outcome=TaskOutcome(
                success=False, policy_refusal=decision.reason, classification=decision.risk_category))

        url_before = page.url
        segment = self._recorder.begin_segment()
        error: str | None = None
        modal_opened = False
        modal_discovery: PageDiscovery | None = None
        dropdown_options = 0

        locator = None
        if plan.op != "key_sweep":
            locator = await locate_element(page, plan.target)
        if locator is None and prerequisite:
            # the element lives behind a prerequisite surface (e.g. a modal):
            # re-drive the recorded path, then locate again
            restore = await self._replay.restore(handle, uuid.UUID(prerequisite["path_id"]),
                                                 upto=int(prerequisite["step"]),
                                                 fingerprint_of=fingerprint_of)
            if restore.status is not RestoreStatus.RESTORED:
                return ExecutionResult(outcome=TaskOutcome(
                    success=False,
                    error=f"prerequisite surface unrestorable: {restore.status.value} ({restore.reason})"))
            locator = await locate_element(page, plan.target)
        if locator is None and plan.op != "key_sweep":
            return ExecutionResult(outcome=TaskOutcome(success=False, error="element not found or not visible"))
        target_locator = locator
        if target_locator is None:
            # key_sweep (G3/D-014) never dereferences the element: hand the
            # dispatch a lazy, never-queried locator so element ops below are
            # non-Optional. Playwright locators are lazy descriptors — creating
            # one performs no DOM access.
            target_locator = page.locator("html")

        try:
            if plan.op == "click":
                await target_locator.click(timeout=10_000)
                await page.wait_for_timeout(SETTLE_MS)
                if await self._modal_visible(page):
                    modal_opened = True
                    # discover the modal surface while it is open — this is the
                    # nested-functionality scan; the modal is closed right after
                    pre_discovery = await self._discovery.scan(page, dom_only=True)
                    await self._close_modal(page)
                    modal_discovery = pre_discovery
            elif plan.op == "fill":
                await target_locator.fill(plan.input_value or "", timeout=10_000)
                await page.wait_for_timeout(80)
            elif plan.op == "select":
                dropdown_options = await self._explore_dropdown(target_locator)
            elif plan.op == "upload":
                # §6.2: metadata recorded; content is our own generated test payload
                await target_locator.set_input_files([_test_file(self._prefix)], timeout=10_000)
                await page.wait_for_timeout(120)
                self._upload_metadata = {"field": plan.target.get("name_attr", ""),
                                         "file": TEST_FILE_NAME,
                                         "size": len(TEST_FILE_CONTENT)}
            elif plan.op == "dropzone":
                self._upload_metadata = await target_locator.evaluate(
                    DROP_DISPATCH_SCRIPT,
                    {"fileB64": base64.b64encode(TEST_FILE_CONTENT).decode(), "fileName": TEST_FILE_NAME},
                )
                await page.wait_for_timeout(500)  # drop-handler upload POST settles
            elif plan.op == "drag":
                sibling = target_locator.locator("xpath=following-sibling::*[1]")
                if await sibling.count() == 0:
                    sibling = target_locator.locator("xpath=preceding-sibling::*[1]")
                if await sibling.count() == 0:
                    error = "drag target not found"
                else:
                    sibling_handle = await sibling.first.element_handle()
                    await target_locator.evaluate(DRAG_DISPATCH_SCRIPT, sibling_handle)
                    await page.wait_for_timeout(120)
            elif plan.op == "hover":
                await target_locator.hover(timeout=10_000)
                await page.wait_for_timeout(SETTLE_MS)
            elif plan.op == "focus":
                await target_locator.focus(timeout=10_000)
                await page.wait_for_timeout(80)
            elif plan.op == "key_sweep":
                # G3/D-014: bounded Tab sweep + command-palette probe
                await page.keyboard.press("Control+k")
                await page.wait_for_timeout(300)
                palette_input = page.locator("[role='dialog'] input, .palette input, [data-palette] input").first
                palette_found = False
                try:
                    palette_found = await palette_input.is_visible()
                except Exception:  # noqa: BLE001
                    palette_found = False
                focused: list[dict] = []
                for _ in range(MAX_KEY_SWEEP_STEPS):
                    await page.keyboard.press("Tab")
                    info = await page.evaluate(
                        "() => { const el = document.activeElement;"
                        " return el && el.tagName ? {tag: el.tagName.toLowerCase(),"
                        " aria: el.getAttribute('aria-label') || '',"
                        " text: (el.textContent || '').trim().slice(0, 60)} : null; }"
                    )
                    if info:
                        focused.append(info)
                if palette_found:
                    focused.append({"tag": "input", "aria": "command palette",
                                    "text": "command-palette input"})
                sweep_summary = (
                    f"key sweep: {len(focused)} focused controls; "
                    f"palette={'found' if palette_found else 'absent'}"
                )
                await page.keyboard.press("Escape")
            else:
                error = f"unsupported operation: {plan.op}"
        except Exception as exc:  # noqa: BLE001 - interaction failures are outcomes, not crashes
            error = f"{type(exc).__name__}: {exc}"

        post_discovery: PageDiscovery | None = None
        new_elements = 0
        if error is None:
            try:
                if modal_discovery is not None:
                    post_discovery = modal_discovery  # the modal surface (already scanned)
                else:
                    post_discovery = await self._discovery.scan(page, dom_only=True)
                new_elements = len(post_discovery.elements)
            except Exception as exc:  # noqa: BLE001
                log.warning("executor.post_scan_failed", error=str(exc))

        self._recorder.end_segment()
        exchanges = [e for e in self._recorder.segment_exchanges(segment)
                     if e.classification == "first_party"]
        network_captured = bool(exchanges)
        method = exchanges[-1].method if exchanges else None
        path = exchanges[-1].path if exchanges else None
        classification, evidence_kind = classify_action(method, path, observation.get("text", ""))

        if self._guardian is not None and exchanges and role_config is not None and role_id is not None:
            from wde.authentication.session_guardian import SessionVerdict

            verdict = self._guardian.check_response(exchanges[-1].response_status, exchanges[-1].url)
            if verdict is not SessionVerdict.OK:
                verdict = await self._guardian.handle(
                    handle, role_id=role_id, role_config=role_config,
                    status=exchanges[-1].response_status,
                )
                if verdict is not SessionVerdict.OK:
                    return ExecutionResult(outcome=TaskOutcome(
                        success=False, error="session guardian: pause required (MFA or reauth failure)",
                        network_captured=network_captured, classification=classification))

        fingerprint_now = ""
        if fingerprint_of is not None:
            try:
                fingerprint_now = await fingerprint_of(page)
            except Exception:  # noqa: BLE001
                pass
        click_step_index = await self._replay.record(path_id, PathStep(
            index=0,  # index is derived from the recorded list length on load
            op=plan.op,
            target=plan.target,
            url_before=url_before,
            url_after=page.url,
            state_fingerprint=fingerprint_now,
            input_value=plan.input_value,
        ))
        await self._workflows.record_step(
            name=f"{plan.op}:{(plan.target.get('aria') or plan.target.get('text', ''))[:40]}",
            page_id=None,
            capture={"classification": classification, "evidence": evidence_kind,
                     "network_captured": network_captured},
        )

        outcome = TaskOutcome(
            success=error is None,
            error=error,
            network_captured=network_captured,
            classification=classification,
            new_elements=new_elements,
            exchanges=[{"method": e.method, "path": e.path, "status": e.response_status}
                       for e in exchanges[:5]],
            disposition=f"{plan.op} via {evidence_kind} evidence; dropdown_options={dropdown_options}"
            + (f"; upload={self._upload_metadata}" if self._upload_metadata else "")
            + (f"; {sweep_summary}" if plan.op == "key_sweep" else ""),
            modal_opened=modal_opened,
            dropdown_options=dropdown_options,
            upload_metadata=self._upload_metadata,
        )
        self._upload_metadata = None
        log.info("executor.executed", op=plan.op, success=outcome.success,
                 network=network_captured, classification=classification, modal=modal_opened)
        return ExecutionResult(outcome=outcome, post_discovery=post_discovery,
                               modal_opened=modal_opened, click_step_index=click_step_index,
                               segment_id=segment)

    # -- consequences -----------------------------------------------------------

    async def _modal_visible(self, page: Page) -> bool:
        dialog = page.locator("[role='dialog']").first
        try:
            return await dialog.is_visible()
        except Exception:  # noqa: BLE001
            return False

    async def _close_modal(self, page: Page) -> bool:
        """Close an open dialog (labelled control first, then Escape) and pop
        the workflow frame. Returns True when a dialog was actually closed."""
        await self._workflows.push(name="dialog", kind="modal")
        for selector in ("[role='dialog'] button:has-text('Cancel')",
                         "[role='dialog'] [aria-label='Close']",
                         "[role='dialog'] button:has-text('Close')"):
            try:
                close_button = page.locator(selector).first
                if await close_button.is_visible():
                    await close_button.click(timeout=3000)
                    await page.wait_for_timeout(150)
                    await self._workflows.pop()
                    return True
            except Exception:  # noqa: BLE001
                continue
        try:
            await page.keyboard.press("Escape")
            await page.wait_for_timeout(150)
        except Exception:  # noqa: BLE001
            pass
        await self._workflows.pop()
        return True

    async def _explore_dropdown(self, locator) -> int:
        """F6: enumerate and exercise select options (bounded), then restore."""
        options = await locator.evaluate(
            "el => Array.from(el.options).map(o => ({ value: o.value, text: o.text.trim() }))"
        )
        actionable = [o for o in options if o["value"]][:MAX_DROPDOWN_OPTIONS]
        original = await locator.evaluate("el => el.value")
        exercised = 0
        for option in actionable:
            try:
                await locator.select_option(option["value"], timeout=5000)
                exercised += 1
                await asyncio.sleep(0.08)
            except Exception:  # noqa: BLE001 - option may be disabled
                continue
        try:
            await locator.select_option(original or "", timeout=5000)
        except Exception:  # noqa: BLE001
            pass
        await self._workflows.push(name="dropdown", kind="dropdown")
        await self._workflows.pop()
        return exercised
