"""ElementExecutor + path replay against the fixture app (Module F, D-015)."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from tests.conftest import PLAYWRIGHT_AVAILABLE
from wde.authentication.authenticator import Authenticator
from wde.browser.driver import ChromiumDriver
from wde.browser.rate_limit import RateLimiter
from wde.discovery.engine import DiscoveryEngine
from wde.exploration.executor import ElementExecutor
from wde.exploration.planner import DeterministicPlanner
from wde.exploration.policy import PolicyGate
from wde.exploration.workflow_stack import WorkflowStack
from wde.identity.state import state_fingerprint
from wde.state.path_replay import PathReplay, RestoreStatus, target_descriptor

pytestmark = [
    pytest.mark.skipif(not PLAYWRIGHT_AVAILABLE, reason="Playwright browsers not installed"),
    pytest.mark.usefixtures("db_session"),
]

ROLE_CONFIG = {
    "credentials_ref": "WDE_FIXTURE_USER",
    "login_url": "SET_BY_TEST",
    "selectors": {
        "username": "input[name='username']",
        "password": "input[name='password']",
        "submit": "button[type='submit']",
    },
    "success_indicator": "text=Resource Workspace",
}


@pytest.fixture
async def env(db_session, session_factory, make_engagement, app_server, monkeypatch):
    monkeypatch.setenv("WDE_FIXTURE_USER_USERNAME", "testuser")
    monkeypatch.setenv("WDE_FIXTURE_USER_PASSWORD", "testpass")
    record = await make_engagement(target_url=app_server.base_url)
    await db_session.commit()

    from wde.state.models import Role

    role_row = (await db_session.execute(select(Role).where(Role.engagement_id == record.id))).scalar_one()
    driver = ChromiumDriver(rate_limiter=RateLimiter(enabled=False))
    await driver.start({"headless": True})
    handle = await driver.context_for(role="user")
    auth = await Authenticator().login(handle, "user", dict(ROLE_CONFIG, login_url=app_server.login_url))
    assert auth.success
    await driver.navigate(handle, app_server.base_url + "/")
    await handle.page.wait_for_selector("#workflow-section")

    recorder = None
    from wde.network.recorder import NetworkRecorder

    recorder = NetworkRecorder(target_host=f"127.0.0.1:{app_server.port}")
    recorder.attach(handle.context)
    discovery = DiscoveryEngine(enable_visual=False, enable_a11y=False)
    policy = PolicyGate(execution_profile="lower-env", external_side_effects="deny",
                        allowed_operations=[], denied_url_patterns=[],
                        scope_include=[], scope_exclude=[])
    replay = PathReplay(db_session, record.id, role_row.id)
    workflows = WorkflowStack(db_session, record.id, role_row.id)
    executor = ElementExecutor(policy=policy, recorder=recorder, discovery=discovery,
                               path_replay=replay, workflow_stack=workflows)

    yield type("Env", (), {
        "driver": driver, "handle": handle, "page": handle.page, "recorder": recorder,
        "discovery": discovery, "policy": policy, "replay": replay, "workflows": workflows,
        "executor": executor, "role_id": role_row.id, "record": record,
    })
    await driver.shutdown()


async def _fingerprint(discovery, page):
    scan = await discovery.scan(page, dom_only=True)
    return state_fingerprint(scan.route, [e.identity_hash for e in scan.elements if not e.collision])


async def test_click_with_network_classification(env) -> None:
    plan = DeterministicPlanner().plan({"tag": "button", "type": "button", "text": "Create Resource (JSON)",
                                        "ariaLabel": "", "nameAttr": ""})
    assert plan.expected_network_evidence == "required"
    path_id = await env.replay.begin()
    result = await env.executor.execute(
        env.handle, observation={"tag": "button", "type": "button", "text": "Create Resource (JSON)",
                                 "ariaLabel": "", "nameAttr": "", "ancestorContext": []},
        plan=plan, path_id=path_id,
        fingerprint_of=lambda p: _fingerprint(env.discovery, p),
        role_config=ROLE_CONFIG, role_id=env.role_id,
    )
    outcome = result.outcome
    assert outcome.success and outcome.network_captured
    assert outcome.classification == "create"
    assert any(x["method"] == "POST" and "/api/resources" in x["path"] for x in outcome.exchanges)
    assert result.post_discovery is not None


async def test_delete_click_classified_delete(env) -> None:
    plan = DeterministicPlanner().plan({"tag": "button", "type": "button", "text": "Delete record",
                                        "ariaLabel": "", "nameAttr": ""})
    path_id = await env.replay.begin()
    result = await env.executor.execute(
        env.handle, observation={"tag": "button", "type": "button", "text": "Delete record",
                                 "ariaLabel": "", "nameAttr": "", "ancestorContext": []},
        plan=plan, path_id=path_id,
        role_config=ROLE_CONFIG, role_id=env.role_id,
    )
    assert result.outcome.success
    assert result.outcome.classification == "delete"


async def test_policy_refusal_blocks_execution(env, monkeypatch) -> None:
    monkeypatch.setattr(env.policy, "profile", "prod")  # prod default-denies risky ops
    plan = DeterministicPlanner().plan({"tag": "button", "type": "button", "text": "Delete record",
                                        "ariaLabel": "", "nameAttr": ""})
    result = await env.executor.execute(
        env.handle, observation={"tag": "button", "type": "button", "text": "Delete record",
                                 "ariaLabel": "", "nameAttr": "", "ancestorContext": []},
        plan=plan, path_id=await env.replay.begin(),
    )
    assert not result.outcome.success
    assert result.outcome.policy_refusal


async def test_fill_and_select_dropdown_exploration(env) -> None:
    planner = DeterministicPlanner()
    # the form lives inside the modal: open it first (the executor would close
    # it after any click, so these interactions are driven directly)
    await env.page.click("#btn-open-workflow")
    await env.page.wait_for_selector("#request-modal")
    fill_plan = planner.plan({"tag": "input", "type": "text", "nameAttr": "request_name",
                              "text": "", "ariaLabel": ""})
    path_id = await env.replay.begin()
    result = await env.executor.execute(
        env.handle, observation={"tag": "input", "type": "text", "nameAttr": "request_name",
                                 "text": "", "ariaLabel": "", "ancestorContext": []},
        plan=fill_plan, path_id=path_id,
    )
    assert result.outcome.success
    value = await env.page.locator("input[name='request_name']").input_value()
    assert value.startswith("wt-")
    select_plan = planner.plan({"tag": "select", "nameAttr": "priority", "text": "", "ariaLabel": ""})
    result = await env.executor.execute(
        env.handle, observation={"tag": "select", "nameAttr": "priority", "text": "",
                                 "ariaLabel": "", "ancestorContext": []},
        plan=select_plan, path_id=path_id,
    )
    assert result.outcome.success
    assert result.outcome.dropdown_options == 3  # low/normal/high exercised, original restored
    await env.page.click("#btn-cancel-request")  # restore the base surface


async def test_modal_open_and_close_with_workflow_frames(env) -> None:
    plan = DeterministicPlanner().plan({"tag": "button", "type": "button", "text": "Open Workflow",
                                        "ariaLabel": "", "nameAttr": ""})
    path_id = await env.replay.begin()
    result = await env.executor.execute(
        env.handle, observation={"tag": "button", "type": "button", "text": "Open Workflow",
                                 "ariaLabel": "", "nameAttr": "", "ancestorContext": []},
        plan=plan, path_id=path_id,
    )
    assert result.outcome.success
    assert result.modal_opened
    assert result.outcome.new_elements > 0  # modal controls surfaced by the post-action scan
    assert env.workflows.depth == 0  # modal was closed again: frames balanced
    assert not await env.page.locator("#request-modal").is_visible()


async def test_hover_reveals_menu(env) -> None:
    # hover the admin nav link (menu reveals via CSS :hover on the wrapper)
    await env.page.locator(".admin-wrap").hover()
    await env.page.wait_for_timeout(250)
    assert await env.page.locator("#admin-menu").is_visible()
    # discovery during hover state sees the revealed links
    scan = await env.discovery.scan(env.page, dom_only=True)
    texts = {e.observation.get("text") for e in scan.elements}
    assert "Admin settings" in texts
    # neutralize pointer
    await env.page.mouse.move(0, 300)


async def test_tab_activation_discover_panel(env) -> None:
    plan = DeterministicPlanner().plan({"tag": "button", "role": "tab", "text": "Details",
                                        "ariaLabel": "Details tab", "nameAttr": ""})
    plan.is_tab = True
    path_id = await env.replay.begin()
    result = await env.executor.execute(
        env.handle, observation={"tag": "button", "role": "tab", "text": "Details",
                                 "ariaLabel": "Details tab", "nameAttr": "", "ancestorContext": []},
        plan=plan, path_id=path_id,
    )
    assert result.outcome.success
    assert await env.page.locator("#btn-details-action").is_visible()
    assert not await env.page.locator("#btn-overview-action").is_visible()


async def test_path_replay_restores_state(env) -> None:
    """Record a modal-open step (manually: the executor auto-closes modals),
    drift away, and verify restore re-drives to the recorded state."""
    from wde.state.path_replay import PathStep

    fingerprint_of = lambda p: _fingerprint(env.discovery, p)  # noqa: E731
    path_id = await env.replay.begin()

    open_target = target_descriptor({"tag": "button", "type": "button", "text": "Open Workflow",
                                     "ariaLabel": "", "nameAttr": ""})
    await env.page.click("#btn-open-workflow")
    await env.page.wait_for_selector("#request-modal")
    expected_fingerprint = await fingerprint_of(env.page)
    await env.replay.record(path_id, PathStep(index=0, op="click", target=open_target,
                                              url_before=env.record.target_url,
                                              url_after=env.page.url,
                                              state_fingerprint=expected_fingerprint))

    # drift away: reload the page (modal gone)
    await env.driver.navigate(env.handle, env.record.target_url)
    await env.page.wait_for_selector("#workflow-section")

    result = await env.replay.restore(env.handle, path_id, upto=0, fingerprint_of=fingerprint_of)
    assert result.status is RestoreStatus.RESTORED, result.reason
    assert result.steps_replayed == 1
    assert await env.page.locator("#request-modal").is_visible()
    assert result.fingerprint_now == expected_fingerprint


async def test_path_replay_reports_unrecoverable(env) -> None:
    path_id = await env.replay.begin()
    missing_obs = {"tag": "button", "type": "button", "text": "Nonexistent button XYZ",
                   "ariaLabel": "", "nameAttr": "", "ancestorContext": []}
    target = target_descriptor(missing_obs)
    # record a step manually referencing a target that will not exist after navigation
    from wde.state.path_replay import PathStep

    await env.replay.record(path_id, PathStep(index=0, op="click", target=target,
                                              url_before=env.record.target_url,
                                              url_after=env.record.target_url))
    result = await env.replay.restore(env.handle, path_id, upto=0,
                                      fingerprint_of=lambda p: _fingerprint(env.discovery, p))
    assert result.status is RestoreStatus.UNRECOVERABLE
    assert result.failed_step == 0


async def test_ai_requested_select_exercises_the_requested_option(env) -> None:
    """D-049: an AI-requested select task with input_value exercises THAT
    option (and records an honest error when the value is not an option)."""
    from wde.exploration.planner import DeterministicPlanner
    from wde.exploration.policy import PolicyGate

    policy = PolicyGate(execution_profile="lower-env", external_side_effects="deny",
                        allowed_operations=[], denied_url_patterns=[],
                        scope_include=[], scope_exclude=[])
    planner = DeterministicPlanner()
    observation = {"tag": "select", "nameAttr": "wiz_type", "ariaLabel": "",
                   "text": "", "ancestorContext": [], "role": ""}
    plan = planner.plan(observation, op="select")
    plan.input_value = "vendor"  # as the AI's request would set it

    path_id = await env.replay.begin()
    result = await env.executor.execute(
        env.handle, observation=observation, plan=plan, path_id=path_id)
    assert result.outcome.success, result.outcome.error
    assert result.outcome.dropdown_options == 1
    # the conditional branch actually fired: vendor_rate is revealed
    assert await env.page.locator("#cond-vendor input[name='vendor_rate']").is_visible()
    # an AI value that is not among the options fails honestly
    plan_bad = planner.plan(observation, op="select")
    plan_bad.input_value = "not-a-real-option"
    result_bad = await env.executor.execute(
        env.handle, observation=observation, plan=plan_bad, path_id=path_id)
    assert not result_bad.outcome.success
    assert "not among the select's" in (result_bad.outcome.error or "")
