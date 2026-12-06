"""FormExplorer against the fixture app (F4/F5/F6/F9, §16 Phase 5)."""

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
from wde.forms.explorer import FormExplorer
from wde.identity.state import state_fingerprint
from wde.network.recorder import NetworkRecorder
from wde.state.models import Role
from wde.state.path_replay import PathReplay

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
async def env(db_session, make_engagement, app_server, monkeypatch):
    monkeypatch.setenv("WDE_FIXTURE_USER_USERNAME", "testuser")
    monkeypatch.setenv("WDE_FIXTURE_USER_PASSWORD", "testpass")
    record = await make_engagement(target_url=app_server.base_url)
    await db_session.commit()

    role_row = (await db_session.execute(
        select(Role).where(Role.engagement_id == record.id)
    )).scalars().one()

    driver = ChromiumDriver(rate_limiter=RateLimiter(enabled=False))
    await driver.start({"headless": True})
    handle = await driver.context_for(role="user")
    auth = await Authenticator().login(handle, "user", dict(ROLE_CONFIG, login_url=app_server.login_url))
    assert auth.success
    await driver.navigate(handle, app_server.base_url + "/")
    await handle.page.wait_for_selector("#forms-section")

    discovery = DiscoveryEngine(enable_visual=False, enable_a11y=False)
    policy = PolicyGate(execution_profile="lower-env", external_side_effects="deny",
                        allowed_operations=[], denied_url_patterns=[],
                        scope_include=[], scope_exclude=[])
    recorder = NetworkRecorder(target_host=f"127.0.0.1:{app_server.port}")
    recorder.attach(handle.context)
    workflows = WorkflowStack(db_session, record.id, role_row.id)
    replay = PathReplay(db_session, record.id, role_row.id)
    executor = ElementExecutor(
        policy=policy, recorder=recorder, discovery=discovery,
        path_replay=replay, workflow_stack=workflows, guardian=None,
    )
    executor.set_test_data_prefix("wt-")
    explorer = FormExplorer(
        db_session, policy=policy, recorder=recorder, workflows=workflows,
        test_data_prefix="wt-",
    )

    class Env:
        pass

    env = Env()
    env.driver, env.handle, env.page = driver, handle, handle.page
    env.discovery, env.recorder, env.workflows = discovery, recorder, workflows
    env.explorer, env.executor, env.replay = explorer, executor, replay
    env.role_id, env.record_id = role_row.id, record.id
    env.session = db_session
    yield env
    await driver.shutdown()


async def _fingerprint(discovery, page):
    scan = await discovery.scan(page, dom_only=True)
    return state_fingerprint(scan.route, [e.identity_hash for e in scan.elements if not e.collision])


async def _explore(env):
    path_id = await env.replay.begin()
    return await env.explorer.explore_forms(
        env.handle, path_id=path_id, fingerprint_of=lambda p: _fingerprint(env.discovery, p),
        role_config=ROLE_CONFIG, role_id=env.role_id,
    )


async def test_wizard_stages_and_fields_captured(env) -> None:
    records = await _explore(env)
    wizard = next((r for r in records if any(f["name"] == "wiz_name" for f in r.fields)), None)
    assert wizard is not None, "wizard form not explored"

    # AC1: all reachable steps captured (stage 1 + stage 2)
    assert len(wizard.stages) == 2
    stage1_names = {f["name"] for f in wizard.stages[0]["fields"]}
    stage2_names = {f["name"] for f in wizard.stages[1]["fields"]}
    assert "wiz_name" in stage1_names and "wiz_email" in stage2_names

    # form state preservation: the stage-1 test value survived the Next click
    name_value = await env.page.locator("[name='wiz_name']").input_value()
    assert name_value.startswith("wt-")


async def test_fields_and_validations_recorded(env) -> None:
    records = await _explore(env)
    wizard = next(r for r in records if any(f["name"] == "wiz_name" for f in r.fields))
    by_name = {f["name"]: f for f in wizard.fields}

    # F4: field extraction with required/type/min/max
    assert by_name["wiz_name"]["required"] is True
    assert by_name["wiz_email"]["type"] == "email"
    assert by_name["wiz_qty"]["min"] == "1" and by_name["wiz_qty"]["max"] == "10"
    # validation discovery: browser validationMessage for the empty required field
    assert by_name["wiz_name"]["validation_message"]


async def test_conditional_branch_identified(env) -> None:
    records = await _explore(env)
    wizard = next(r for r in records if any(f["name"] == "wiz_name" for f in r.fields))
    deps = [d for d in wizard.conditional_dependencies
            if d["controlling_field"] == "wiz_type" and d["revealing_value"] == "vendor"]
    assert deps, "conditional branch (vendor → vendor_rate) not identified"
    assert "vendor_rate" in deps[0]["revealed_fields"]


async def test_form_submit_request_captured(env) -> None:
    records = await _explore(env)
    wizard = next(r for r in records if any(f["name"] == "wiz_name" for f in r.fields))
    assert wizard.submitted
    assert any(x["method"] == "POST" and "/api/workflow" in x["path"] for x in wizard.exchanges)


async def test_autocomplete_options_captured(env) -> None:
    records = await _explore(env)
    all_options = [o for r in records for o in r.autocomplete_options]
    assert all_options, "autocomplete options not captured"
    options = all_options[0]["options"]
    assert any("wt-query" in o for o in options)  # typeahead echoed the query


async def test_file_only_form_not_submitted(env) -> None:
    records = await _explore(env)
    upload_form = next((r for r in records if any(f["type"] == "file" for f in r.fields)), None)
    assert upload_form is not None
    assert not upload_form.submitted
    assert any("file-only" in n for n in upload_form.notes)


async def test_dropzone_upload_executes_multipart_post(env) -> None:
    """F9/§6.2: drop dispatch triggers a real multipart upload via the page handler."""
    dropzone_obs = {"tag": "div", "dropzone": "true", "text": "Drop file here",
                    "ariaLabel": "", "nameAttr": "", "ancestorContext": []}
    plan = DeterministicPlanner().plan(dropzone_obs)
    assert plan.op == "dropzone" and plan.expected_network_evidence == "required"

    path_id = await env.replay.begin()
    result = await env.executor.execute(
        env.handle, observation=dropzone_obs, plan=plan, path_id=path_id,
    )
    assert result.outcome.success, result.outcome.error
    assert result.outcome.network_captured
    assert result.outcome.upload_metadata["file"] == "wt-upload.txt"
    assert any(x["method"] == "POST" and "/api/upload" in x["path"] for x in result.outcome.exchanges)


async def test_upload_op_sets_test_file(env) -> None:
    # the file input lives in the upload form; drive it directly through the executor
    file_obs = {"tag": "input", "type": "file", "nameAttr": "attachment", "text": "",
                "ariaLabel": "", "ancestorContext": []}
    plan = DeterministicPlanner().plan(file_obs)
    assert plan.op == "upload" and plan.expected_network_evidence == "required"

    path_id = await env.replay.begin()
    result = await env.executor.execute(
        env.handle, observation=file_obs, plan=plan, path_id=path_id,
    )
    assert result.outcome.success, result.outcome.error
    assert result.outcome.upload_metadata["field"] == "attachment"


async def test_drag_reorder_sortable_list(env) -> None:
    sortable_obs = {"tag": "li", "in_sortable": "true", "text": "Sortable C",
                    "ariaLabel": "", "nameAttr": "", "ancestorContext": []}
    plan = DeterministicPlanner().plan(sortable_obs)
    assert plan.op == "drag" and plan.expected_network_evidence == "none"

    path_id = await env.replay.begin()
    result = await env.executor.execute(
        env.handle, observation=sortable_obs, plan=plan, path_id=path_id,
    )
    assert result.outcome.success, result.outcome.error
    # reorder happened: C dragged onto its preceding sibling (B) yields A,C,B
    order = await env.page.evaluate(
        "() => Array.from(document.querySelectorAll('#sortable li'))"
        ".map(li => li.textContent.trim()).join(',')"
    )
    assert order == "Sortable A,Sortable C,Sortable B"
