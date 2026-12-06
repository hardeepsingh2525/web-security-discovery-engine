"""Engagement configuration models and loaders (architecture §10).

YAML and JSON both load into the same Pydantic model. `${VAR}` sequences in
string values are interpolated from the environment; credential references
(`credentials_ref`) name environment variables and are resolved only at
authentication time — they are never logged and never placed in prompts.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from wde.errors import ConfigError

_ENV_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def interpolate_env(value: Any) -> Any:
    """Recursively interpolate ${VAR} from the environment in strings."""
    if isinstance(value, str):
        def _sub(match: re.Match[str]) -> str:
            var = match.group(1)
            if var not in os.environ:
                raise ConfigError(
                    f"Environment variable '{var}' referenced in configuration is not set",
                    details={"variable": var},
                )
            return os.environ[var]

        return _ENV_PATTERN.sub(_sub, value)
    if isinstance(value, dict):
        return {k: interpolate_env(v) for k, v in value.items()}
    if isinstance(value, list):
        return [interpolate_env(v) for v in value]
    return value


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class AuthorizationAck(_StrictModel):
    acknowledged_by: str
    authorized_on: str  # ISO date string; validated as non-empty, format checked loosely
    reference: str = ""

    @field_validator("authorized_on")
    @classmethod
    def _date_present(cls, v: str) -> str:
        if not v:
            raise ValueError("authorization authorized_on must not be empty")
        return v


class EngagementMeta(_StrictModel):
    name: str
    target_url: str
    environment: str = "unspecified"
    authorization: AuthorizationAck


class ExecutionConfig(_StrictModel):
    profile: Literal["lower-env", "prod"] = "prod"
    external_side_effects: Literal["allow", "deny"] = "deny"
    allowed_operations: list[str] = Field(default_factory=list)
    denied_url_patterns: list[str] = Field(default_factory=list)
    max_depth: int = Field(default=6, ge=1)
    max_runtime_minutes: int = Field(default=480, ge=1)


class TestDataMarkers(_StrictModel):
    prefix: str = "wt-"
    email_domain: str = "wt.invalid"


class TestDataConfig(_StrictModel):
    enabled: bool = False
    markers: TestDataMarkers = Field(default_factory=TestDataMarkers)
    cleanup: Literal["none", "best_effort", "verify"] = "best_effort"
    # KI-020/D-047: bounded invalid-value probes against declared constraints.
    # Dual-gated: this flag AND PolicyGate (probe submits are Category 2; prod
    # default-denies) must both allow.
    negative_probing: bool = False


class ScopeConfig(_StrictModel):
    include: list[str] = Field(default_factory=list)
    exclude: list[str] = Field(default_factory=list)


class RateLimitConfig(_StrictModel):
    enabled: bool = True
    max_requests_per_second: float = Field(default=5.0, gt=0)
    action_delay_ms: int = Field(default=750, ge=0)
    max_concurrent_actions: int = Field(default=1, ge=1)


class SessionConfig(_StrictModel):
    """Session guardian behaviour (D-012, plan.md §13)."""

    unauthorized_statuses: list[int] = Field(default_factory=lambda: [401, 403])
    login_path_patterns: list[str] = Field(default_factory=lambda: ["/login", "/signin", "/auth", "/session/new"])
    auto_reauth: bool = True


class RoleSelectors(_StrictModel):
    username: str
    password: str
    submit: str


class RoleConfig(_StrictModel):
    name: str
    login_url: str
    credentials_ref: str
    selectors: RoleSelectors
    success_indicator: str


class Viewport(_StrictModel):
    width: int = Field(default=1440, ge=200)
    height: int = Field(default=900, ge=200)


class ProxyConfig(_StrictModel):
    server: str  # e.g. http://127.0.0.1:8080 or an upstream Burp instance
    bypass: str = ""
    username_ref: str = ""
    password_ref: str = ""


class BrowserConfig(_StrictModel):
    headless: bool = True
    viewport: Viewport = Field(default_factory=Viewport)
    locale: str = "en-US"
    proxy: ProxyConfig | None = None
    dialog_policy: Literal["accept", "dismiss"] = "accept"


def _default_inventory_excludes() -> list[Literal["static", "third_party"]]:
    return ["static", "third_party"]


class NetworkCaptureConfig(_StrictModel):
    max_body_bytes: int = Field(default=2_000_000, ge=1024)
    inventory_excludes: list[Literal["static", "third_party"]] = Field(
        default_factory=_default_inventory_excludes
    )
    third_party_hosts: list[str] = Field(default_factory=list)


class EvidenceConfig(_StrictModel):
    retention: Literal["keep_until_export", "keep_all"] = "keep_until_export"
    prune_after_export: list[str] = Field(default_factory=lambda: ["screenshots", "bodies"])


class RoleModelConfig(_StrictModel):
    provider: Literal["anthropic", "openai-compatible"]
    model: str
    max_tokens: int = Field(default=2048, ge=1)
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)


class PriceEntry(_StrictModel):
    input_per_1k: float = Field(default=0.0, ge=0.0)
    output_per_1k: float = Field(default=0.0, ge=0.0)


AI_ROLE_NAMES = ("planner", "classifier", "vision", "auditor")


class AIConfig(_StrictModel):
    """Model selection is an operator decision; no defaults are prescribed (D-018)."""

    budget_cap_usd: float = Field(default=0.0, ge=0.0)  # 0 disables the cap
    roles: dict[str, RoleModelConfig] = Field(default_factory=dict)
    price_table: dict[str, PriceEntry] = Field(default_factory=dict)

    @field_validator("roles")
    @classmethod
    def _known_roles(cls, v: dict[str, RoleModelConfig]) -> dict[str, RoleModelConfig]:
        unknown = set(v) - set(AI_ROLE_NAMES)
        if unknown:
            raise ValueError(f"unknown LLM roles: {sorted(unknown)}; known: {list(AI_ROLE_NAMES)}")
        return v


class RescanConfig(_StrictModel):
    debounce_ms: int = Field(default=800, ge=0)
    max_per_page: int = Field(default=12, ge=1)


class BranchBudgetConfig(_StrictModel):
    max_states_per_workflow: int = Field(default=25, ge=1)


class AuditConfig(_StrictModel):
    """Independent discovery auditor tuning (plan.md Module H, Phase 6)."""

    max_rounds: int = Field(default=2, ge=1)
    settle_ms: int = Field(default=900, ge=0)


class ExplorationConfig(_StrictModel):
    rescan: RescanConfig = Field(default_factory=RescanConfig)
    branch_budget: BranchBudgetConfig = Field(default_factory=BranchBudgetConfig)
    audit: AuditConfig = Field(default_factory=AuditConfig)
    keyboard_exploration: bool = False  # opt-in (G3/D-014): Tab sweep + command palette probe
    login_form_autodiscovery: bool = False  # experimental, default off (TD-008)


class EngagementSpec(_StrictModel):
    """The complete engagement configuration file schema."""

    engagement: EngagementMeta
    execution: ExecutionConfig = Field(default_factory=ExecutionConfig)
    test_data: TestDataConfig = Field(default_factory=TestDataConfig)
    scope: ScopeConfig = Field(default_factory=ScopeConfig)
    rate_limit: RateLimitConfig = Field(default_factory=RateLimitConfig)
    roles: list[RoleConfig] = Field(default_factory=list)
    session: SessionConfig = Field(default_factory=SessionConfig)
    browser: BrowserConfig = Field(default_factory=BrowserConfig)
    network_capture: NetworkCaptureConfig = Field(default_factory=NetworkCaptureConfig)
    evidence: EvidenceConfig = Field(default_factory=EvidenceConfig)
    ai: AIConfig = Field(default_factory=AIConfig)
    exploration: ExplorationConfig = Field(default_factory=ExplorationConfig)

    @field_validator("roles")
    @classmethod
    def _unique_role_names(cls, v: list[RoleConfig]) -> list[RoleConfig]:
        names = [r.name for r in v]
        if len(names) != len(set(names)):
            raise ValueError(f"duplicate role names: {names}")
        return v


def load_spec_file(path: str | Path) -> EngagementSpec:
    """Load a YAML or JSON engagement file into an EngagementSpec."""
    p = Path(path)
    if not p.exists():
        raise ConfigError(f"Engagement file not found: {p}", details={"path": str(p)})
    raw = p.read_text(encoding="utf-8")
    try:
        data: Any = json.loads(raw) if p.suffix.lower() in {".json"} else yaml.safe_load(raw)
    except (json.JSONDecodeError, yaml.YAMLError) as exc:
        raise ConfigError(f"Engagement file is not valid YAML/JSON: {p}", details={"error": str(exc)}) from exc
    if not isinstance(data, dict):
        raise ConfigError(f"Engagement file must contain a mapping at the top level: {p}")
    return parse_spec_dict(data)


def parse_spec_dict(data: dict[str, Any]) -> EngagementSpec:
    interpolated = interpolate_env(data)
    try:
        return EngagementSpec.model_validate(interpolated)
    except ValidationError as exc:
        issues = "; ".join(f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors())
        raise ConfigError(f"Engagement configuration invalid: {issues}") from exc


def resolve_credentials_ref(ref: str) -> str:
    """Resolve a credentials_ref to a secret value from the environment.

    The reference names an environment variable. Values are never logged.
    """
    value = os.environ.get(ref)
    if not value:
        raise ConfigError(
            f"Secret for credentials_ref '{ref}' is not available in the environment",
            details={"credentials_ref": ref, "hint": f"set {ref} in the environment or .env"},
        )
    return value


def resolve_role_credentials(ref: str) -> tuple[str, str]:
    """Resolve a role's credentials via the ref prefix convention (D-028).

    ``credentials_ref: ACME_ADMIN`` resolves ``ACME_ADMIN_USERNAME`` and
    ``ACME_ADMIN_PASSWORD`` from the environment. Only the prefix is stored in
    configuration and the database; secret values never enter either.
    """
    username = os.environ.get(f"{ref}_USERNAME")
    password = os.environ.get(f"{ref}_PASSWORD")
    missing = [name for name, value in (("USERNAME", username), ("PASSWORD", password)) if value is None]
    if missing or username is None or password is None:
        raise ConfigError(
            f"Role credentials for ref '{ref}' incomplete: set "
            + ", ".join(f"{ref}_{m}" for m in missing or ("USERNAME", "PASSWORD")),
            details={"credentials_ref": ref},
        )
    return username, password


def compiled_snapshot(spec: EngagementSpec) -> dict[str, Any]:
    """Serialize the spec for storage in engagements.configuration (as-run record).

    Credential references are kept as references; secret values never enter here.
    """
    return json.loads(spec.model_dump_json())
