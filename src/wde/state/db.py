"""Database engine and session management (TD-001: PostgreSQL is the integration bus)."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from wde.errors import DatabaseError

DEFAULT_DATABASE_URL = "postgresql+asyncpg://wde:wde@localhost:5433/wde"


def database_url_from_env() -> str:
    url = os.environ.get("WDE_DATABASE_URL", DEFAULT_DATABASE_URL)
    if url.startswith("postgres://"):
        url = url.replace("postgres://", "postgresql+asyncpg://", 1)
    if not url.startswith("postgresql+asyncpg://"):
        raise DatabaseError(
            f"Unsupported database URL scheme (D-010: PostgreSQL only, asyncpg driver): {url.split('@')[-1]}"
        )
    return url


def create_engine(url: str | None = None) -> AsyncEngine:
    return create_async_engine(
        url or database_url_from_env(),
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


@asynccontextmanager
async def session_scope(factory: async_sessionmaker[AsyncSession]) -> AsyncIterator[AsyncSession]:
    """Async context manager yielding a session with commit/rollback discipline."""
    async with factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
