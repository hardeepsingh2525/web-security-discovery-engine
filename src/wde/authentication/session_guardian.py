"""SessionGuardian: detect session loss and react (plan.md §13, D-012).

Detection signals (both configurable via ``GuardianConfig``):
- response status in ``unauthorized_statuses`` (default 401/403),
- a navigation landing on a login-path pattern.

Reactions:
- ``OK``             — nothing to do,
- ``REAUTH_REQUIRED``— re-authenticate within authorized scope and record a
  session event; affected tasks are re-driven via path replay later (Phase 4),
- ``PAUSE_REQUIRED`` — MFA/CAPTCHA intervenes or re-auth fails; pause for a
  human, never bypass (D-011).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from enum import Enum
from typing import Literal
from urllib.parse import urlsplit

from sqlalchemy.ext.asyncio import AsyncSession

from wde.authentication.authenticator import Authenticator
from wde.logging_setup import get_logger
from wde.state.models import SessionEvent

log = get_logger(__name__)


class SessionVerdict(Enum):
    OK = "ok"
    REAUTH_REQUIRED = "reauth_required"
    PAUSE_REQUIRED = "pause_required"


@dataclass
class GuardianConfig:
    unauthorized_statuses: tuple[int, ...] = (401, 403)
    login_path_patterns: tuple[str, ...] = ("/login", "/signin", "/auth", "/session/new")
    auto_reauth: bool = True


class SessionGuardian:
    def __init__(
        self,
        session: AsyncSession | None,
        engagement_id: uuid.UUID | None,
        authenticator: Authenticator,
        config: GuardianConfig | None = None,
    ) -> None:
        self._session = session
        self._engagement_id = engagement_id
        self._auth = authenticator
        self._config = config or GuardianConfig()
        self._reauth_in_progress = False

    def check_response(self, status: int | None, url: str) -> SessionVerdict:
        """Verdict for a captured response. Pure, no side effects."""
        if status is not None and status in self._config.unauthorized_statuses:
            return SessionVerdict.REAUTH_REQUIRED
        path = urlsplit(url).path.lower()
        if any(pattern in path for pattern in self._config.login_path_patterns):
            return SessionVerdict.REAUTH_REQUIRED
        return SessionVerdict.OK

    async def handle(
        self, handle, *, role_id: uuid.UUID, role_config: dict, status: int | None = None
    ) -> SessionVerdict:
        """Inspect a suspected session loss (response status and/or page URL) and react."""
        verdict = self.check_response(status, handle.page.url)
        if verdict is SessionVerdict.OK:
            return verdict
        if not self._config.auto_reauth:
            await self._record(role_id, "mfa_pause")
            return SessionVerdict.PAUSE_REQUIRED
        if self._reauth_in_progress:
            return SessionVerdict.REAUTH_REQUIRED
        self._reauth_in_progress = True
        try:
            await self._record(role_id, "expired")
            result = await self._auth.login(handle, str(role_id), role_config)
            await self._record(role_id, "reauth" if result.success else "restored_failed")
            if not result.success:
                return SessionVerdict.PAUSE_REQUIRED
            return SessionVerdict.OK
        finally:
            self._reauth_in_progress = False

    async def _record(
        self,
        role_id: uuid.UUID,
        event_type: Literal["expired", "reauth", "mfa_pause", "restored_failed"],
        evidence_ref: uuid.UUID | None = None,
    ) -> None:
        if self._session is None or self._engagement_id is None:
            log.info("session.event", role=str(role_id), event_type=event_type, persisted=False)
            return
        self._session.add(
            SessionEvent(
                engagement_id=self._engagement_id,
                role_id=role_id,
                event_type=event_type,
                evidence_ref=evidence_ref,
            )
        )
        await self._session.flush()
        log.info("session.event", role=str(role_id), event_type=event_type, persisted=True)
