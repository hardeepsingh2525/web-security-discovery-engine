"""Engagement persistence: creation, roles, control state, config isolation."""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from wde.engagement.config import load_spec_file
from wde.state.models import Role

pytestmark = [pytest.mark.usefixtures("db_session")]


async def test_engagement_created_with_roles(db_session, make_engagement) -> None:
    record = await make_engagement()
    assert record.status == "created"
    assert record.control_state == "STOPPED"
    assert record.authorization_ack["acknowledged_by"] == "Test Operator"
    roles = (
        await db_session.execute(select(Role).where(Role.engagement_id == record.id))
    ).scalars().all()
    assert len(roles) == 1
    assert roles[0].role_name == "admin"
    assert roles[0].credentials_ref == "WDE_TEST_ADMIN"  # reference only, never a value


async def test_engagement_config_snapshot_is_isolated(db_session, make_engagement, tmp_path) -> None:
    """Two engagements from different files keep separate as-run snapshots (acceptance 5)."""
    spec_file = Path(__file__).resolve().parents[1] / "fixtures" / "configs" / "engagement_valid.yaml"
    spec = load_spec_file(str(spec_file))
    spec.engagement.name = f"it-a-{uuid.uuid4().hex[:8]}"

    modified = tmp_path / "engagement_b.yaml"
    text = spec_file.read_text().replace("profile: lower-env", "profile: prod")
    modified.write_text(text)
    spec_b = load_spec_file(str(modified))
    spec_b.engagement.name = f"it-b-{uuid.uuid4().hex[:8]}"

    from wde.engagement.manager import EngagementManager

    manager = EngagementManager(db_session)
    a = await manager.create_from_spec(spec)
    b = await manager.create_from_spec(spec_b)

    assert a.configuration["execution"]["profile"] == "lower-env"
    assert b.configuration["execution"]["profile"] == "prod"
    assert a.id != b.id


async def test_duplicate_engagement_name_rejected(db_session, make_engagement) -> None:
    record = await make_engagement()
    import yaml

    from wde.engagement.config import parse_spec_dict

    spec_file = Path(__file__).resolve().parents[1] / "fixtures" / "configs" / "engagement_valid.yaml"
    data = yaml.safe_load(spec_file.read_text())
    data["engagement"]["name"] = record.name  # collide with the existing row
    spec = parse_spec_dict(data)
    from wde.engagement.manager import EngagementManager

    with pytest.raises(IntegrityError):
        await EngagementManager(db_session).create_from_spec(spec)
    await db_session.rollback()  # poison the intentional failure, not the fixture


async def test_control_state_persists(db_session, make_engagement) -> None:
    from wde.engagement.manager import EngagementManager

    record = await make_engagement()
    manager = EngagementManager(db_session)
    await manager.set_control_state(record.id, "PAUSE_REQUESTED")
    fetched = await manager.get(record.id)
    assert fetched.control_state == "PAUSE_REQUESTED"


async def test_engagement_without_authorization_refused(db_session) -> None:
    from wde.errors import AuthorizationError

    spec = load_spec_file(
        str(Path(__file__).resolve().parents[1] / "fixtures" / "configs" / "engagement_valid.yaml")
    )
    spec.engagement.name = f"it-noack-{uuid.uuid4().hex[:8]}"
    spec.engagement.authorization.acknowledged_by = ""
    from wde.engagement.manager import EngagementManager

    with pytest.raises(AuthorizationError):
        await EngagementManager(db_session).create_from_spec(spec)
