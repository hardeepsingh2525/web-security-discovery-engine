"""Phase 0 acceptance criteria (plan.md §16 Phase 0).

1. Application can be initialized.
2. An engagement can be created.
3. Browser can launch.
4. Database persists state.
5. Configuration is isolated between engagements.
6. A fingerprint scheme is selected, with recorded results for the re-render,
   navigation and modal reopen cases.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RESULTS_FILE = PROJECT_ROOT / "docs" / "spike" / "identity_spike_results.json"
REPORT_FILE = PROJECT_ROOT / "docs" / "spike" / "identity_spike_report.md"
DECISIONS_FILE = PROJECT_ROOT / "docs" / "DECISIONS_LOG.md"


# --- 1. Application can be initialized -------------------------------------


def test_application_initialized_version_and_cli() -> None:
    from wde import __version__

    assert __version__
    result = subprocess.run(
        [sys.executable, "-m", "wde.cli.app", "--help"], capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0
    for command in ("engagement", "db", "spike", "selftest"):
        assert command in result.stdout


def test_sample_engagement_file_is_valid() -> None:
    from wde.engagement.config import load_spec_file

    spec = load_spec_file(str(PROJECT_ROOT / "tests" / "fixtures" / "configs" / "engagement_valid.yaml"))
    assert spec.engagement.authorization.acknowledged_by


# --- 2 & 4 & 5. Engagement creation, DB persistence, config isolation ------


@pytest.mark.usefixtures("db_session")
async def test_engagement_created_and_persists_across_sessions(db_session, make_engagement) -> None:
    from wde.engagement.manager import EngagementManager
    from wde.state.db import create_engine, create_session_factory

    record = await make_engagement()
    await db_session.commit()  # make the row visible to other transactions

    # 4. state survives a brand-new session/engine (i.e., real persistence)
    engine = create_engine()
    factory = create_session_factory(engine)
    async with factory() as fresh_session:
        fetched = await EngagementManager(fresh_session).get(record.id)
        await engine.dispose()

    assert fetched.id == record.id
    assert fetched.name == record.name
    assert fetched.configuration["engagement"]["name"] == record.name


@pytest.mark.usefixtures("db_session")
async def test_configuration_isolated_between_engagements(db_session, make_engagement, tmp_path) -> None:
    from pathlib import Path

    from wde.engagement.config import load_spec_file
    from wde.engagement.manager import EngagementManager

    spec_file = Path(PROJECT_ROOT / "tests" / "fixtures" / "configs" / "engagement_valid.yaml")
    import uuid

    spec_a = load_spec_file(str(spec_file))
    spec_a.engagement.name = f"iso-a-{uuid.uuid4().hex[:10]}"

    modified = tmp_path / "engagement_iso.yaml"
    modified.write_text(spec_file.read_text().replace("external_side_effects: deny", "external_side_effects: allow"))
    spec_b = load_spec_file(str(modified))
    spec_b.engagement.name = f"iso-b-{uuid.uuid4().hex[:10]}"

    manager = EngagementManager(db_session)
    a = await manager.create_from_spec(spec_a)
    b = await manager.create_from_spec(spec_b)
    assert a.configuration["execution"]["external_side_effects"] == "deny"
    assert b.configuration["execution"]["external_side_effects"] == "allow"


def test_cli_creates_engagement_end_to_end() -> None:
    """Acceptance 2 via the actual CLI, end to end against PostgreSQL."""
    import uuid

    import yaml
    from typer.testing import CliRunner

    from wde.cli.app import app

    spec_file = PROJECT_ROOT / "tests" / "fixtures" / "configs" / "engagement_valid.yaml"
    data = yaml.safe_load(spec_file.read_text())
    data["engagement"]["name"] = f"cli-{uuid.uuid4().hex[:10]}"
    tmp = PROJECT_ROOT / ".test-evidence" / f"{data['engagement']['name']}.yaml"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_text(yaml.safe_dump(data))

    result = CliRunner().invoke(app, ["engagement", "create", "--file", str(tmp)])
    assert result.exit_code == 0, result.output
    assert "Engagement created" in result.output


# --- 3. Browser can launch --------------------------------------------------


@pytest.mark.usefixtures("db_session")
async def test_browser_can_launch_and_navigate(fixture_server) -> None:
    from tests.conftest import PLAYWRIGHT_AVAILABLE
    from wde.browser.driver import ChromiumDriver
    from wde.browser.rate_limit import RateLimiter

    if not PLAYWRIGHT_AVAILABLE:
        pytest.skip("Playwright browsers not installed")
    driver = ChromiumDriver(rate_limiter=RateLimiter(enabled=False))
    await driver.start({"headless": True})
    try:
        handle = await driver.context_for(role="acceptance")
        await driver.navigate(handle, fixture_server)
        title = await handle.page.title()
        assert "Identity Spike Fixture" in title
    finally:
        await driver.shutdown()


# --- 6. Fingerprint scheme selected with recorded results -------------------


def test_spike_report_exists_and_scheme_selected() -> None:
    if not RESULTS_FILE.exists():
        pytest.skip("Spike not yet run; run `wde spike identity`")
    results = json.loads(RESULTS_FILE.read_text())
    assert results["selected"] in {"attr-sig", "struct-ctx", "text-ctx"}

    selected = results["schemes"][results["selected"]]
    mandated = ["re_render", "navigation", "modal_reopen"]
    for scenario in mandated:
        rate = selected["stability"][scenario]["rate"]
        assert rate is not None and rate >= 0.95, f"{results['selected']} unstable on {scenario}: {rate}"
    assert selected["total_merged_ids"] == min(
        results["schemes"][s]["total_merged_ids"]
        for s in ("attr-sig", "struct-ctx", "text-ctx")
        if results["schemes"][s]["eligible"]
    )
    assert REPORT_FILE.exists()
    assert f"`{results['selected']}`" in REPORT_FILE.read_text()


def test_spike_decision_recorded_in_decisions_log() -> None:
    text = DECISIONS_FILE.read_text()
    assert "element identity" in text.lower()
    assert "struct-ctx" in text  # the selected scheme is recorded with its results
