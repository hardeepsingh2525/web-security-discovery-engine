"""Integration-test specific fixtures (db_session/make_engagement live in tests/conftest.py)."""

from __future__ import annotations

import uuid

import pytest

from tests.conftest import requires_db

pytestmark = [requires_db]

__all__ = ["unique_name"]


@pytest.fixture
def unique_name() -> str:
    return f"it-{uuid.uuid4().hex[:10]}"
