"""Shared fixtures: database availability, sessions, fixture app server."""

from __future__ import annotations

import asyncio
import os
import sys
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

_RUN_DB_NAME = f"wde_test_{uuid.uuid4().hex[:10]}"
os.environ.setdefault("WDE_DB_SERVER_URL", "postgresql+asyncpg://wde:wde@localhost:5433/postgres")
os.environ["WDE_DATABASE_URL"] = os.environ.get(
    "WDE_DATABASE_URL", f"postgresql+asyncpg://wde:wde@localhost:5433/{_RUN_DB_NAME}")
os.environ.setdefault("WDE_EVIDENCE_ROOT", str(PROJECT_ROOT / ".test-evidence"))

import asyncpg  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

from wde.identity.spike import FixtureServer  # noqa: E402

FIXTURE_APP_DIR = PROJECT_ROOT / "tests" / "fixtures" / "spike_app"
SYNC_DB_SERVER_URL = "postgresql://wde:wde@localhost:5433/postgres"


@pytest.fixture(scope="session", autouse=True)
def per_run_database():
    """KI-009 fix: an ephemeral database per pytest session — tests never
    share state with the dev database and parallel/manual runs cannot collide.
    Migrations run once against the ephemeral DB, dropped at session end."""
    import asyncio

    import asyncpg


    async def _pg_admin(statement: str, database: str) -> bool:
        try:
            conn = await asyncpg.connect(SYNC_DB_SERVER_URL, timeout=10)
        except Exception:  # noqa: BLE001
            return False
        try:
            await conn.execute(statement.replace(":db", database))
            return True
        except Exception:  # noqa: BLE001
            return False
        finally:
            await conn.close()

    server_ok = asyncio.run(_pg_admin("SELECT 1", "postgres"))
    if not server_ok:
        pytest.skip("PostgreSQL server not reachable (docker compose up -d postgres)")

    created = asyncio.run(_pg_admin("CREATE DATABASE :db", _RUN_DB_NAME))
    if not created:
        asyncio.run(_pg_admin("DROP DATABASE IF EXISTS :db", _RUN_DB_NAME))
        created = asyncio.run(_pg_admin("CREATE DATABASE :db", _RUN_DB_NAME))

    from alembic import command
    from alembic.config import Config

    alembic_cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
    os.environ["WDE_DATABASE_URL"] = f"postgresql+asyncpg://wde:wde@localhost:5433/{_RUN_DB_NAME}"
    command.upgrade(alembic_cfg, "head")

    yield _RUN_DB_NAME

async def _db_reachable() -> bool:
    try:
        conn = await asyncpg.connect(
            SYNC_DB_SERVER_URL.replace("/postgres", "/wde"), timeout=3)
        await conn.close()
        return True
    except Exception:  # noqa: BLE001
        return False


DB_AVAILABLE = asyncio.get_event_loop_policy().new_event_loop().run_until_complete(_db_reachable())
PLAYWRIGHT_AVAILABLE = Path(
    Path.home() / "Library/Caches/ms-playwright"
).exists() or Path.home().joinpath(".cache", "ms-playwright").exists()

requires_db = pytest.mark.skipif(not DB_AVAILABLE, reason="PostgreSQL not reachable (docker compose up -d postgres)")


@pytest.fixture(scope="session")
def fixture_server():
    with FixtureServer(FIXTURE_APP_DIR) as server:
        yield server.url


@pytest.fixture(scope="session")
def app_server():
    """Authenticated application fixture (Phase 1+ acceptance target)."""
    from tests.fixtures.app.server import AppFixtureServer

    with AppFixtureServer() as server:
        yield server


@pytest.fixture
def evidence_root(tmp_path) -> Path:
    return tmp_path / "evidence"


@pytest.fixture
async def db_session() -> AsyncIterator[AsyncSession]:
    """A committed session against the development PostgreSQL (skips if unreachable)."""
    from wde.state.db import create_engine, create_session_factory

    if not DB_AVAILABLE:
        pytest.skip("PostgreSQL not reachable (docker compose up -d postgres)")
    engine = create_engine()
    factory = create_session_factory(engine)
    async with factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
    await engine.dispose()


@pytest.fixture
async def make_engagement(db_session: AsyncSession):
    from pathlib import Path as _Path

    from wde.engagement.config import load_spec_file
    from wde.engagement.manager import EngagementManager

    spec_file = str(_Path(__file__).resolve().parent / "fixtures" / "configs" / "engagement_valid.yaml")

    async def _create(name: str | None = None, spec_file_path: str | None = None,
                      target_url: str | None = None):
        spec = load_spec_file(spec_file_path or spec_file)
        spec.engagement.name = name or f"it-{uuid.uuid4().hex[:10]}"
        if target_url:
            spec.engagement.target_url = target_url
            spec.scope.include = [f"{target_url}/*"]
            for role in spec.roles:
                role.login_url = f"{target_url}/login"
                role.success_indicator = "text=Resource Workspace"
        return await EngagementManager(db_session).create_from_spec(spec)

    return _create


@pytest.fixture
async def session_factory():
    """Independent short-transaction sessions (evidence store pattern)."""
    from wde.state.db import create_engine
    from wde.state.db import create_session_factory as _csf

    if not DB_AVAILABLE:
        pytest.skip("PostgreSQL not reachable (docker compose up -d postgres)")
    engine = create_engine()
    yield _csf(engine)
    await engine.dispose()
