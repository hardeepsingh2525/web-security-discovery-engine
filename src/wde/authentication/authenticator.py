"""Authenticator: credentials-form login with explicit selectors (TD-008, D-011).

Selectors come from the engagement config; credentials resolve via the ref
prefix convention ``{REF}_USERNAME`` / ``{REF}_PASSWORD`` (D-028) and are never
logged. The success indicator is a Playwright selector wait — if it never
appears, login failed visibly.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from wde.engagement.config import resolve_role_credentials
from wde.errors import AuthorizationError, ConfigError
from wde.logging_setup import get_logger

log = get_logger(__name__)

LOGIN_TIMEOUT_MS = 20_000


@dataclass
class AuthResult:
    role: str
    success: bool
    final_url: str
    error: str | None = None
    at: datetime = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.at is None:
            self.at = datetime.now(UTC)


class Authenticator:
    def __init__(self, *, login_form_autodiscovery: bool = False) -> None:
        self._autodiscovery = login_form_autodiscovery  # experimental, default off (TD-008)

    async def login(self, handle, role_name: str, role_config: dict) -> AuthResult:
        """Drive the configured login form inside the handle's page."""
        selectors = role_config.get("selectors", {})
        required = ("username", "password", "submit")
        missing = [key for key in required if not selectors.get(key)]
        if missing:
            raise ConfigError(
                f"Role '{role_name}' login selectors missing: {missing} (TD-008: explicit selectors in v1)"
            )
        username, password = resolve_role_credentials(role_config.get("credentials_ref", ""))

        page = handle.page
        await page.goto(role_config["login_url"], wait_until="domcontentloaded", timeout=LOGIN_TIMEOUT_MS)
        await page.fill(selectors["username"], username, timeout=LOGIN_TIMEOUT_MS)
        await page.fill(selectors["password"], password, timeout=LOGIN_TIMEOUT_MS)
        await page.click(selectors["submit"], timeout=LOGIN_TIMEOUT_MS)

        success_indicator = role_config.get("success_indicator", "")
        try:
            if success_indicator:
                await page.wait_for_selector(success_indicator, state="visible", timeout=LOGIN_TIMEOUT_MS)
            result = AuthResult(role=role_name, success=True, final_url=page.url)
        except Exception as exc:
            result = AuthResult(
                role=role_name, success=False, final_url=page.url,
                error=f"success indicator '{success_indicator}' not reached: {exc}",
            )
        # credentials never enter logs: only role name and outcome
        log.info("auth.login", role=role_name, success=result.success, final_url=result.final_url)
        return result

    async def restore(self, handle) -> bool:
        """Best-effort check that a restored session is still authenticated.

        The caller decides what 'authenticated' means via the success
        indicator; here we only verify the page loads and is not a bare login
        redirect, based on the URL. Full validation belongs to the guardian.
        """
        return "login" not in (handle.page.url or "").lower()

    def ensure_authorized(self, engagement_record) -> None:
        ack = engagement_record.authorization_ack or {}
        if not ack.get("acknowledged_by"):
            raise AuthorizationError("Engagement lacks an authorization acknowledgment; refusing to authenticate")
