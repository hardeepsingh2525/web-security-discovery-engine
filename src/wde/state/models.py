"""ORM models for the approved schema (docs/08_database_design.md).

Principles: constraints are truth (unique constraints enforce identity and
dedup), blobs live on the filesystem with references here, and status
transitions are audited through task_events. The Alembic migration chain is
the implementable form of this module.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from wde.ids import uuid7


class Base(DeclarativeBase):
    pass


def pk() -> Mapped[Any]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid7)


def fk(target: str, *, nullable: bool = True) -> Mapped[Any]:
    return mapped_column(UUID(as_uuid=True), ForeignKey(target, ondelete="CASCADE"), nullable=nullable)


def ts(*, onupdate: bool = False) -> Mapped[Any]:
    return mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now() if onupdate else None,
        nullable=False,
    )


class Engagement(Base):
    __tablename__ = "engagements"
    id: Mapped[uuid.UUID] = pk()
    name: Mapped[str] = mapped_column(Text, unique=True)
    target_url: Mapped[str] = mapped_column(Text)
    environment: Mapped[str] = mapped_column(Text, default="unspecified")
    execution_profile: Mapped[str] = mapped_column(
        Text, default="prod", nullable=False
    )
    external_side_effects: Mapped[str] = mapped_column(Text, default="deny", nullable=False)
    configuration: Mapped[dict] = mapped_column(JSONB, default=dict)
    authorization_ack: Mapped[dict] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(
        Text, default="created", nullable=False
    )
    control_state: Mapped[str] = mapped_column(
        Text, default="STOPPED", nullable=False
    )
    budget_cap_usd: Mapped[Decimal] = mapped_column(Numeric(12, 4), default=0)
    created_at: Mapped[datetime] = ts()
    updated_at: Mapped[datetime] = ts(onupdate=True)
    __table_args__ = (
        CheckConstraint(
            "execution_profile IN ('lower-env','prod')", name="ck_engagements_profile"
        ),
        CheckConstraint(
            "external_side_effects IN ('allow','deny')", name="ck_engagements_side_effects"
        ),
        CheckConstraint(
            "status IN ('created','running','paused','stopped','completed','failed')",
            name="ck_engagements_status",
        ),
        CheckConstraint(
            "control_state IN ('RUNNING','PAUSE_REQUESTED','STOP_REQUESTED','PAUSED','STOPPED')",
            name="ck_engagements_control",
        ),
    )


class Role(Base):
    __tablename__ = "roles"
    id: Mapped[uuid.UUID] = pk()
    engagement_id: Mapped[uuid.UUID] = fk("engagements.id", nullable=False)
    role_name: Mapped[str] = mapped_column(Text)
    credentials_ref: Mapped[str] = mapped_column(Text)
    login_url: Mapped[str] = mapped_column(Text)
    selectors: Mapped[dict] = mapped_column(JSONB, default=dict)
    success_indicator: Mapped[str] = mapped_column(Text, default="")
    session_state_ref: Mapped[uuid.UUID | None] = fk("evidence.id")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = ts()
    __table_args__ = (UniqueConstraint("engagement_id", "role_name", name="uq_roles"),)


class ApplicationNode(Base):
    __tablename__ = "application_nodes"
    id: Mapped[uuid.UUID] = pk()
    engagement_id: Mapped[uuid.UUID] = fk("engagements.id", nullable=False)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("application_nodes.id", ondelete="CASCADE"), nullable=True
    )
    node_type: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    route: Mapped[str | None] = mapped_column(Text, nullable=True)
    description: Mapped[str] = mapped_column(Text, default="")
    discovery_status: Mapped[str] = mapped_column(Text, default="discovered")
    created_at: Mapped[datetime] = ts()
    updated_at: Mapped[datetime] = ts(onupdate=True)
    __table_args__ = (
        Index(
            "uq_application_nodes_identity",
            text("engagement_id, parent_id, name, COALESCE(route, '')"),
            unique=True,
        ),
    )


class Page(Base):
    __tablename__ = "pages"
    id: Mapped[uuid.UUID] = pk()
    application_node_id: Mapped[uuid.UUID] = fk("application_nodes.id", nullable=False)
    route: Mapped[str] = mapped_column(Text, default="")
    page_title: Mapped[str] = mapped_column(Text, default="")
    state_fingerprint: Mapped[str | None] = mapped_column(Text, nullable=True)
    scroll_status: Mapped[str] = mapped_column(Text, default="not_scrolled")
    verification_status: Mapped[str] = mapped_column(Text, default="unverified")
    verified_at: Mapped[datetime | None] = mapped_column(nullable=True)
    app_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    first_seen_at: Mapped[datetime] = ts()
    last_seen_at: Mapped[datetime] = ts()
    __table_args__ = (
        Index(
            "uq_pages_state",
            text("application_node_id, state_fingerprint"),
            unique=True,
            postgresql_where=text("state_fingerprint IS NOT NULL"),
        ),
    )


class InteractiveElement(Base):
    __tablename__ = "interactive_elements"
    id: Mapped[uuid.UUID] = pk()
    page_id: Mapped[uuid.UUID] = fk("pages.id", nullable=False)
    role_id: Mapped[uuid.UUID] = fk("roles.id", nullable=False)  # RF-1: per-role observation
    parent_element_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("interactive_elements.id", ondelete="CASCADE"), nullable=True
    )
    element_type: Mapped[str] = mapped_column(Text)
    accessible_name: Mapped[str] = mapped_column(Text, default="")
    selector_candidates: Mapped[dict] = mapped_column(JSONB, default=dict)
    dom_fingerprint: Mapped[str] = mapped_column(Text, default="")
    identity_hash: Mapped[str] = mapped_column(Text, nullable=False)
    visual_coords: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    discovery_sources: Mapped[list] = mapped_column(JSONB, default=list)
    interaction_status: Mapped[str] = mapped_column(Text, default="not_interacted")
    first_seen_at: Mapped[datetime] = ts()
    last_seen_at: Mapped[datetime] = ts()
    __table_args__ = (
        UniqueConstraint("page_id", "role_id", "identity_hash", name="uq_elements_identity"),
        Index("ix_elements_page", "page_id"),
    )


class ExplorationTask(Base):
    __tablename__ = "exploration_tasks"
    id: Mapped[uuid.UUID] = pk()
    engagement_id: Mapped[uuid.UUID] = fk("engagements.id", nullable=False)
    element_id: Mapped[uuid.UUID | None] = fk("interactive_elements.id")
    workflow_id: Mapped[uuid.UUID | None] = fk("workflows.id")
    role_id: Mapped[uuid.UUID | None] = fk("roles.id")
    task_type: Mapped[str] = mapped_column(Text, nullable=False)
    priority: Mapped[int] = mapped_column(Integer, default=100)
    execution_status: Mapped[str] = mapped_column(Text, default="DISCOVERED", nullable=False)
    risk_category: Mapped[str] = mapped_column(Text, default="unknown")
    expected_network_evidence: Mapped[str] = mapped_column(Text, default="unknown", nullable=False)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    blocker: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    intent: Mapped[dict | None] = mapped_column(JSONB, nullable=True)  # D-019 two-phase
    dedup_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = ts()
    updated_at: Mapped[datetime] = ts(onupdate=True)
    __table_args__ = (
        CheckConstraint(
            "expected_network_evidence IN ('none','unknown','required')",
            name="ck_tasks_ene",
        ),
        CheckConstraint(
            "risk_category IN ('1','2','3','unknown')", name="ck_tasks_risk"
        ),
        Index(
            "uq_tasks_dedup",
            text("engagement_id, dedup_key"),
            unique=True,
            postgresql_where=text("dedup_key IS NOT NULL"),
        ),
        Index(
            "ix_tasks_queue",
            "engagement_id",
            "priority",
            "created_at",
            postgresql_where=text("execution_status = 'QUEUED'"),
        ),
    )


class TaskEvent(Base):
    __tablename__ = "task_events"
    id: Mapped[uuid.UUID] = pk()
    task_id: Mapped[uuid.UUID] = fk("exploration_tasks.id", nullable=False)
    event_type: Mapped[str] = mapped_column(Text)
    from_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    to_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    actor: Mapped[str] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text, default="")
    payload: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = ts()


class Workflow(Base):
    __tablename__ = "workflows"
    id: Mapped[uuid.UUID] = pk()
    engagement_id: Mapped[uuid.UUID] = fk("engagements.id", nullable=False)
    parent_workflow_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workflows.id", ondelete="CASCADE"), nullable=True
    )
    role_id: Mapped[uuid.UUID | None] = fk("roles.id")
    name: Mapped[str] = mapped_column(Text)
    workflow_type: Mapped[str] = mapped_column(Text, default="other")
    current_step: Mapped[int] = mapped_column(Integer, default=0)
    workflow_status: Mapped[str] = mapped_column(Text, default="open")
    created_at: Mapped[datetime] = ts()
    updated_at: Mapped[datetime] = ts(onupdate=True)


class WorkflowStep(Base):
    __tablename__ = "workflow_steps"
    id: Mapped[uuid.UUID] = pk()
    workflow_id: Mapped[uuid.UUID] = fk("workflows.id", nullable=False)
    step_index: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(Text)
    page_id: Mapped[uuid.UUID | None] = fk("pages.id")
    entered_via: Mapped[dict] = mapped_column(JSONB, default=dict)
    capture: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = ts()
    __table_args__ = (UniqueConstraint("workflow_id", "step_index", name="uq_workflow_steps"),)


class FormField(Base):
    __tablename__ = "form_fields"
    id: Mapped[uuid.UUID] = pk()
    workflow_id: Mapped[uuid.UUID] = fk("workflows.id", nullable=False)
    workflow_step_id: Mapped[uuid.UUID | None] = fk("workflow_steps.id")
    field_name: Mapped[str] = mapped_column(Text)
    field_label: Mapped[str] = mapped_column(Text, default="")
    input_type: Mapped[str] = mapped_column(Text, default="text")
    required: Mapped[bool] = mapped_column(Boolean, default=False)
    validation_rules: Mapped[dict] = mapped_column(JSONB, default=dict)
    conditional_dependencies: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = ts()


class NavigationPath(Base):
    __tablename__ = "navigation_paths"
    id: Mapped[uuid.UUID] = pk()
    engagement_id: Mapped[uuid.UUID] = fk("engagements.id", nullable=False)
    role_id: Mapped[uuid.UUID] = fk("roles.id", nullable=False)
    workflow_id: Mapped[uuid.UUID | None] = fk("workflows.id")
    origin_task_id: Mapped[uuid.UUID | None] = fk("exploration_tasks.id")
    steps: Mapped[list] = mapped_column(JSONB, default=list)
    target_fingerprint: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(Text, default="active")
    created_at: Mapped[datetime] = ts()
    updated_at: Mapped[datetime] = ts(onupdate=True)


class Checkpoint(Base):
    __tablename__ = "checkpoints"
    id: Mapped[uuid.UUID] = pk()
    engagement_id: Mapped[uuid.UUID] = fk("engagements.id", nullable=False)
    role_id: Mapped[uuid.UUID | None] = fk("roles.id")
    browser_state_ref: Mapped[uuid.UUID | None] = fk("evidence.id")
    current_task_id: Mapped[uuid.UUID | None] = fk("exploration_tasks.id")
    workflow_state: Mapped[dict] = mapped_column(JSONB, default=dict)
    navigation_path_id: Mapped[uuid.UUID | None] = fk("navigation_paths.id")
    created_at: Mapped[datetime] = ts()


class ApiEndpoint(Base):
    __tablename__ = "api_endpoints"
    id: Mapped[uuid.UUID] = pk()
    engagement_id: Mapped[uuid.UUID] = fk("engagements.id", nullable=False)
    host: Mapped[str] = mapped_column(Text, nullable=False)
    method: Mapped[str] = mapped_column(Text, nullable=False)
    endpoint_path: Mapped[str] = mapped_column(Text, nullable=False)
    path_template: Mapped[str] = mapped_column(Text, nullable=False)
    content_type: Mapped[str] = mapped_column(Text, default="")
    normalized_schema: Mapped[dict] = mapped_column(JSONB, default=dict)
    first_seen_at: Mapped[datetime] = ts()
    last_seen_at: Mapped[datetime] = ts()
    __table_args__ = (
        UniqueConstraint(
            "engagement_id", "host", "method", "path_template", name="uq_api_endpoints"
        ),
    )


class ApiObservation(Base):
    __tablename__ = "api_observations"
    id: Mapped[uuid.UUID] = pk()
    api_endpoint_id: Mapped[uuid.UUID] = fk("api_endpoints.id", nullable=False)
    task_id: Mapped[uuid.UUID | None] = fk("exploration_tasks.id")
    role_id: Mapped[uuid.UUID | None] = fk("roles.id")
    recording_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    request_headers: Mapped[dict] = mapped_column(JSONB, default=dict)
    request_body_ref: Mapped[uuid.UUID | None] = fk("evidence.id")
    request_body_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    response_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    response_headers: Mapped[dict] = mapped_column(JSONB, default=dict)
    response_body_ref: Mapped[uuid.UUID | None] = fk("evidence.id")
    response_body_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    correlation_confidence: Mapped[Decimal | None] = mapped_column(Numeric(4, 3), nullable=True)
    attribution: Mapped[str] = mapped_column(Text, default="unattributed")
    classification: Mapped[str] = mapped_column(Text, default="first_party")
    redaction_status: Mapped[str] = mapped_column(Text, default="redacted")
    observation_count: Mapped[int] = mapped_column(Integer, default=1)
    observed_at: Mapped[datetime] = ts()
    __table_args__ = (
        Index(
            "uq_api_observation_variant",
            text("api_endpoint_id, role_id, request_body_hash"),
            unique=True,
            postgresql_where=text("role_id IS NOT NULL AND request_body_hash IS NOT NULL"),
        ),
        Index("ix_api_obs_endpoint", "api_endpoint_id"),
    )


class Evidence(Base):
    __tablename__ = "evidence"
    id: Mapped[uuid.UUID] = pk()
    engagement_id: Mapped[uuid.UUID] = fk("engagements.id", nullable=False)
    task_id: Mapped[uuid.UUID | None] = fk("exploration_tasks.id")
    evidence_type: Mapped[str] = mapped_column(String(64))
    file_reference: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(Integer)
    metadata_json: Mapped[dict] = mapped_column("metadata", JSONB, default=dict)
    created_at: Mapped[datetime] = ts()
    __table_args__ = (UniqueConstraint("engagement_id", "sha256", name="uq_evidence_sha"),)


class AuditResult(Base):
    __tablename__ = "audit_results"
    id: Mapped[uuid.UUID] = pk()
    page_id: Mapped[uuid.UUID] = fk("pages.id", nullable=False)
    auditor_type: Mapped[str] = mapped_column(Text)
    discrepancy: Mapped[dict] = mapped_column(JSONB, default=dict)
    severity: Mapped[str] = mapped_column(Text, default="info")
    resolution_status: Mapped[str] = mapped_column(Text, default="open")
    created_at: Mapped[datetime] = ts()


class RoleVisibility(Base):
    __tablename__ = "role_visibility"
    id: Mapped[uuid.UUID] = pk()
    engagement_id: Mapped[uuid.UUID] = fk("engagements.id", nullable=False)
    role_id: Mapped[uuid.UUID] = fk("roles.id", nullable=False)
    page_id: Mapped[uuid.UUID] = fk("pages.id", nullable=False)
    element_id: Mapped[uuid.UUID] = fk("interactive_elements.id", nullable=False)
    visibility_status: Mapped[str] = mapped_column(Text, default="visible")
    evidence_reference: Mapped[uuid.UUID | None] = fk("evidence.id")
    created_at: Mapped[datetime] = ts()


class ScopeRule(Base):
    __tablename__ = "scope_rules"
    id: Mapped[uuid.UUID] = pk()
    engagement_id: Mapped[uuid.UUID] = fk("engagements.id", nullable=False)
    rule_type: Mapped[str] = mapped_column(Text)  # allow | deny
    url_pattern: Mapped[str] = mapped_column(Text)
    applies_to: Mapped[str] = mapped_column(Text, default="both")
    priority: Mapped[int] = mapped_column(Integer, default=100)
    created_at: Mapped[datetime] = ts()
    __table_args__ = (
        CheckConstraint("rule_type IN ('allow','deny')", name="ck_scope_rule_type"),
    )


class CreatedTestRecord(Base):
    __tablename__ = "created_test_records"
    id: Mapped[uuid.UUID] = pk()
    engagement_id: Mapped[uuid.UUID] = fk("engagements.id", nullable=False)
    task_id: Mapped[uuid.UUID | None] = fk("exploration_tasks.id")
    record_type: Mapped[str] = mapped_column(Text)
    record_reference: Mapped[dict] = mapped_column(JSONB, default=dict)
    creation_evidence_ref: Mapped[uuid.UUID | None] = fk("evidence.id")
    cleanup_status: Mapped[str] = mapped_column(Text, default="pending")
    cleanup_evidence_ref: Mapped[uuid.UUID | None] = fk("evidence.id")
    created_at: Mapped[datetime] = ts()


class LlmUsage(Base):
    __tablename__ = "llm_usage"
    id: Mapped[uuid.UUID] = pk()
    engagement_id: Mapped[uuid.UUID] = fk("engagements.id", nullable=False)
    task_id: Mapped[uuid.UUID | None] = fk("exploration_tasks.id")
    role: Mapped[str] = mapped_column(Text)
    provider: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    purpose: Mapped[str] = mapped_column(Text, default="")
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    estimated_cost: Mapped[Decimal] = mapped_column(Numeric(12, 6), default=0)
    cache_hit: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = ts()
    __table_args__ = (Index("ix_llm_usage_engagement", "engagement_id", "created_at"),)


class LlmAnalysisCache(Base):
    __tablename__ = "llm_analysis_cache"
    id: Mapped[uuid.UUID] = pk()
    engagement_id: Mapped[uuid.UUID] = fk("engagements.id", nullable=False)
    role: Mapped[str] = mapped_column(Text)
    prompt_hash: Mapped[str] = mapped_column(Text)
    state_fingerprint: Mapped[str] = mapped_column(Text)
    result: Mapped[dict] = mapped_column(JSONB, default=dict)
    model: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = ts()
    __table_args__ = (
        UniqueConstraint(
            "engagement_id", "role", "prompt_hash", "state_fingerprint", name="uq_llm_cache"
        ),
    )


class SessionEvent(Base):
    __tablename__ = "session_events"
    id: Mapped[uuid.UUID] = pk()
    engagement_id: Mapped[uuid.UUID] = fk("engagements.id", nullable=False)
    role_id: Mapped[uuid.UUID] = fk("roles.id", nullable=False)
    event_type: Mapped[str] = mapped_column(Text)
    evidence_ref: Mapped[uuid.UUID | None] = fk("evidence.id")
    created_at: Mapped[datetime] = ts()
