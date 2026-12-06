"""phase 0 initial schema

Revision ID: 0001
Revises:
Create Date: 2026-12-04

Hand-written in dependency order; the schema has a cross-table FK cycle
(evidence <-> exploration_tasks <-> roles), so the cyclic foreign keys are
created as ALTER statements after all tables exist.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def _uuid() -> sa.Column:
    return sa.Column("id", UUID(as_uuid=True), primary_key=True)


def _ts(name: str, onupdate: bool = False) -> sa.Column:
    kwargs = {"nullable": False, "server_default": sa.text("now()")}
    if onupdate:
        kwargs["server_onupdate"] = sa.text("now()")
    return sa.Column(name, sa.DateTime(timezone=True), **kwargs)


def upgrade() -> None:
    # --- engagements -------------------------------------------------------
    op.create_table(
        "engagements",
        _uuid(),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("target_url", sa.Text(), nullable=False),
        sa.Column("environment", sa.Text(), nullable=False),
        sa.Column("execution_profile", sa.Text(), nullable=False),
        sa.Column("external_side_effects", sa.Text(), nullable=False),
        sa.Column("configuration", JSONB(), nullable=False),
        sa.Column("authorization_ack", JSONB(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("control_state", sa.Text(), nullable=False),
        sa.Column("budget_cap_usd", sa.Numeric(12, 4), nullable=True),
        _ts("created_at"),
        _ts("updated_at", onupdate=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name", name=op.f("uq_engagements_name")),
        sa.CheckConstraint("execution_profile IN ('lower-env','prod')", name="ck_engagements_profile"),
        sa.CheckConstraint("external_side_effects IN ('allow','deny')", name="ck_engagements_side_effects"),
        sa.CheckConstraint(
            "status IN ('created','running','paused','stopped','completed','failed')",
            name="ck_engagements_status",
        ),
        sa.CheckConstraint(
            "control_state IN ('RUNNING','PAUSE_REQUESTED','STOP_REQUESTED','PAUSED','STOPPED')",
            name="ck_engagements_control",
        ),
    )

    # --- evidence (manifest; task FK deferred) ------------------------------
    op.create_table(
        "evidence",
        _uuid(),
        sa.Column("engagement_id", UUID(as_uuid=True), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False),
        sa.Column("task_id", UUID(as_uuid=True), nullable=True),
        sa.Column("evidence_type", sa.String(64), nullable=False),
        sa.Column("file_reference", sa.Text(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("metadata", JSONB(), nullable=False),
        _ts("created_at"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("engagement_id", "sha256", name="uq_evidence_sha"),
    )

    # --- roles (session_state_ref FK deferred) ------------------------------
    op.create_table(
        "roles",
        _uuid(),
        sa.Column("engagement_id", UUID(as_uuid=True), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False),
        sa.Column("role_name", sa.Text(), nullable=False),
        sa.Column("credentials_ref", sa.Text(), nullable=False),
        sa.Column("login_url", sa.Text(), nullable=False),
        sa.Column("selectors", JSONB(), nullable=False),
        sa.Column("success_indicator", sa.Text(), nullable=False),
        sa.Column("session_state_ref", UUID(as_uuid=True), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False),
        _ts("created_at"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("engagement_id", "role_name", name="uq_roles"),
    )

    # --- application_nodes --------------------------------------------------
    op.create_table(
        "application_nodes",
        _uuid(),
        sa.Column("engagement_id", UUID(as_uuid=True), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False),
        sa.Column("parent_id", UUID(as_uuid=True), sa.ForeignKey("application_nodes.id", ondelete="CASCADE"), nullable=True),
        sa.Column("node_type", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("route", sa.Text(), nullable=True),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("discovery_status", sa.Text(), nullable=False),
        _ts("created_at"),
        _ts("updated_at", onupdate=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_application_nodes_identity",
        "application_nodes",
        ["engagement_id", "parent_id", "name"],
        unique=True,
        postgresql_where=sa.text("COALESCE(parent_id::text, '') || name || COALESCE(route, '') IS NOT NULL"),
    )

    # --- pages --------------------------------------------------------------
    op.create_table(
        "pages",
        _uuid(),
        sa.Column("application_node_id", UUID(as_uuid=True), sa.ForeignKey("application_nodes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("route", sa.Text(), nullable=False),
        sa.Column("page_title", sa.Text(), nullable=False),
        sa.Column("state_fingerprint", sa.Text(), nullable=True),
        sa.Column("scroll_status", sa.Text(), nullable=False),
        sa.Column("verification_status", sa.Text(), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("app_version", sa.Text(), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_pages_state",
        "pages",
        ["application_node_id", "state_fingerprint"],
        unique=True,
        postgresql_where=sa.text("state_fingerprint IS NOT NULL"),
    )

    # --- interactive_elements (RF-1: per role) ------------------------------
    op.create_table(
        "interactive_elements",
        _uuid(),
        sa.Column("page_id", UUID(as_uuid=True), sa.ForeignKey("pages.id", ondelete="CASCADE"), nullable=False),
        sa.Column("role_id", UUID(as_uuid=True), sa.ForeignKey("roles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("parent_element_id", UUID(as_uuid=True), sa.ForeignKey("interactive_elements.id", ondelete="CASCADE"), nullable=True),
        sa.Column("element_type", sa.Text(), nullable=False),
        sa.Column("accessible_name", sa.Text(), nullable=False),
        sa.Column("selector_candidates", JSONB(), nullable=False),
        sa.Column("dom_fingerprint", sa.Text(), nullable=False),
        sa.Column("identity_hash", sa.Text(), nullable=False),
        sa.Column("visual_coords", JSONB(), nullable=True),
        sa.Column("discovery_sources", JSONB(), nullable=False),
        sa.Column("interaction_status", sa.Text(), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("page_id", "role_id", "identity_hash", name="uq_elements_identity"),
    )
    op.create_index("ix_elements_page", "interactive_elements", ["page_id"])

    # --- workflows / steps / fields ----------------------------------------
    op.create_table(
        "workflows",
        _uuid(),
        sa.Column("engagement_id", UUID(as_uuid=True), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False),
        sa.Column("parent_workflow_id", UUID(as_uuid=True), sa.ForeignKey("workflows.id", ondelete="CASCADE"), nullable=True),
        sa.Column("role_id", UUID(as_uuid=True), sa.ForeignKey("roles.id", ondelete="CASCADE"), nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("workflow_type", sa.Text(), nullable=False),
        sa.Column("current_step", sa.Integer(), nullable=False),
        sa.Column("workflow_status", sa.Text(), nullable=False),
        _ts("created_at"),
        _ts("updated_at", onupdate=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "workflow_steps",
        _uuid(),
        sa.Column("workflow_id", UUID(as_uuid=True), sa.ForeignKey("workflows.id", ondelete="CASCADE"), nullable=False),
        sa.Column("step_index", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("page_id", UUID(as_uuid=True), sa.ForeignKey("pages.id", ondelete="CASCADE"), nullable=True),
        sa.Column("entered_via", JSONB(), nullable=False),
        sa.Column("capture", JSONB(), nullable=False),
        _ts("created_at"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("workflow_id", "step_index", name="uq_workflow_steps"),
    )
    op.create_table(
        "form_fields",
        _uuid(),
        sa.Column("workflow_id", UUID(as_uuid=True), sa.ForeignKey("workflows.id", ondelete="CASCADE"), nullable=False),
        sa.Column("workflow_step_id", UUID(as_uuid=True), sa.ForeignKey("workflow_steps.id", ondelete="CASCADE"), nullable=True),
        sa.Column("field_name", sa.Text(), nullable=False),
        sa.Column("field_label", sa.Text(), nullable=False),
        sa.Column("input_type", sa.Text(), nullable=False),
        sa.Column("required", sa.Boolean(), nullable=False),
        sa.Column("validation_rules", JSONB(), nullable=False),
        sa.Column("conditional_dependencies", JSONB(), nullable=False),
        _ts("created_at"),
        sa.PrimaryKeyConstraint("id"),
    )

    # --- exploration_tasks --------------------------------------------------
    op.create_table(
        "exploration_tasks",
        _uuid(),
        sa.Column("engagement_id", UUID(as_uuid=True), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False),
        sa.Column("element_id", UUID(as_uuid=True), sa.ForeignKey("interactive_elements.id", ondelete="CASCADE"), nullable=True),
        sa.Column("workflow_id", UUID(as_uuid=True), sa.ForeignKey("workflows.id", ondelete="CASCADE"), nullable=True),
        sa.Column("role_id", UUID(as_uuid=True), sa.ForeignKey("roles.id", ondelete="CASCADE"), nullable=True),
        sa.Column("task_type", sa.Text(), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("execution_status", sa.Text(), nullable=False),
        sa.Column("risk_category", sa.Text(), nullable=False),
        sa.Column("expected_network_evidence", sa.Text(), nullable=False),
        sa.Column("retry_count", sa.Integer(), nullable=False),
        sa.Column("blocker", JSONB(), nullable=True),
        sa.Column("intent", JSONB(), nullable=True),
        sa.Column("dedup_key", sa.Text(), nullable=True),
        _ts("created_at"),
        _ts("updated_at", onupdate=True),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("expected_network_evidence IN ('none','unknown','required')", name="ck_tasks_ene"),
        sa.CheckConstraint("risk_category IN ('1','2','3','unknown')", name="ck_tasks_risk"),
    )
    op.create_index(
        "uq_tasks_dedup",
        "exploration_tasks",
        ["engagement_id", "dedup_key"],
        unique=True,
        postgresql_where=sa.text("dedup_key IS NOT NULL"),
    )
    op.create_index(
        "ix_tasks_queue",
        "exploration_tasks",
        ["engagement_id", "priority", "created_at"],
        unique=False,
        postgresql_where=sa.text("execution_status = 'QUEUED'"),
    )

    op.create_table(
        "task_events",
        _uuid(),
        sa.Column("task_id", UUID(as_uuid=True), sa.ForeignKey("exploration_tasks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("from_status", sa.Text(), nullable=True),
        sa.Column("to_status", sa.Text(), nullable=True),
        sa.Column("actor", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("payload", JSONB(), nullable=False),
        _ts("created_at"),
        sa.PrimaryKeyConstraint("id"),
    )

    # --- navigation_paths / checkpoints ------------------------------------
    op.create_table(
        "navigation_paths",
        _uuid(),
        sa.Column("engagement_id", UUID(as_uuid=True), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False),
        sa.Column("role_id", UUID(as_uuid=True), sa.ForeignKey("roles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("workflow_id", UUID(as_uuid=True), sa.ForeignKey("workflows.id", ondelete="CASCADE"), nullable=True),
        sa.Column("origin_task_id", UUID(as_uuid=True), nullable=True),
        sa.Column("steps", JSONB(), nullable=False),
        sa.Column("target_fingerprint", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        _ts("created_at"),
        _ts("updated_at", onupdate=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "checkpoints",
        _uuid(),
        sa.Column("engagement_id", UUID(as_uuid=True), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False),
        sa.Column("role_id", UUID(as_uuid=True), sa.ForeignKey("roles.id", ondelete="CASCADE"), nullable=True),
        sa.Column("browser_state_ref", UUID(as_uuid=True), nullable=True),
        sa.Column("current_task_id", UUID(as_uuid=True), nullable=True),
        sa.Column("workflow_state", JSONB(), nullable=False),
        sa.Column("navigation_path_id", UUID(as_uuid=True), sa.ForeignKey("navigation_paths.id", ondelete="CASCADE"), nullable=True),
        _ts("created_at"),
        sa.PrimaryKeyConstraint("id"),
    )

    # --- api endpoints / observations ---------------------------------------
    op.create_table(
        "api_endpoints",
        _uuid(),
        sa.Column("engagement_id", UUID(as_uuid=True), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False),
        sa.Column("host", sa.Text(), nullable=False),
        sa.Column("method", sa.Text(), nullable=False),
        sa.Column("endpoint_path", sa.Text(), nullable=False),
        sa.Column("path_template", sa.Text(), nullable=False),
        sa.Column("content_type", sa.Text(), nullable=False),
        sa.Column("normalized_schema", JSONB(), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("engagement_id", "host", "method", "path_template", name="uq_api_endpoints"),
    )
    op.create_table(
        "api_observations",
        _uuid(),
        sa.Column("api_endpoint_id", UUID(as_uuid=True), sa.ForeignKey("api_endpoints.id", ondelete="CASCADE"), nullable=False),
        sa.Column("task_id", UUID(as_uuid=True), nullable=True),
        sa.Column("role_id", UUID(as_uuid=True), sa.ForeignKey("roles.id", ondelete="CASCADE"), nullable=True),
        sa.Column("recording_id", UUID(as_uuid=True), nullable=True),
        sa.Column("request_headers", JSONB(), nullable=False),
        sa.Column("request_body_ref", UUID(as_uuid=True), nullable=True),
        sa.Column("request_body_hash", sa.Text(), nullable=True),
        sa.Column("response_status", sa.Integer(), nullable=True),
        sa.Column("response_headers", JSONB(), nullable=False),
        sa.Column("response_body_ref", UUID(as_uuid=True), nullable=True),
        sa.Column("response_body_hash", sa.Text(), nullable=True),
        sa.Column("correlation_confidence", sa.Numeric(4, 3), nullable=True),
        sa.Column("attribution", sa.Text(), nullable=False),
        sa.Column("classification", sa.Text(), nullable=False),
        sa.Column("redaction_status", sa.Text(), nullable=False),
        sa.Column("observation_count", sa.Integer(), nullable=False),
        _ts("observed_at"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_api_observation_variant",
        "api_observations",
        ["api_endpoint_id", "role_id", "request_body_hash"],
        unique=True,
        postgresql_where=sa.text("role_id IS NOT NULL AND request_body_hash IS NOT NULL"),
    )
    op.create_index("ix_api_obs_endpoint", "api_observations", ["api_endpoint_id"])

    # --- audit / visibility / scope / test records --------------------------
    op.create_table(
        "audit_results",
        _uuid(),
        sa.Column("page_id", UUID(as_uuid=True), sa.ForeignKey("pages.id", ondelete="CASCADE"), nullable=False),
        sa.Column("auditor_type", sa.Text(), nullable=False),
        sa.Column("discrepancy", JSONB(), nullable=False),
        sa.Column("severity", sa.Text(), nullable=False),
        sa.Column("resolution_status", sa.Text(), nullable=False),
        _ts("created_at"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "role_visibility",
        _uuid(),
        sa.Column("engagement_id", UUID(as_uuid=True), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False),
        sa.Column("role_id", UUID(as_uuid=True), sa.ForeignKey("roles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("page_id", UUID(as_uuid=True), sa.ForeignKey("pages.id", ondelete="CASCADE"), nullable=False),
        sa.Column("element_id", UUID(as_uuid=True), sa.ForeignKey("interactive_elements.id", ondelete="CASCADE"), nullable=False),
        sa.Column("visibility_status", sa.Text(), nullable=False),
        sa.Column("evidence_reference", UUID(as_uuid=True), nullable=True),
        _ts("created_at"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "scope_rules",
        _uuid(),
        sa.Column("engagement_id", UUID(as_uuid=True), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False),
        sa.Column("rule_type", sa.Text(), nullable=False),
        sa.Column("url_pattern", sa.Text(), nullable=False),
        sa.Column("applies_to", sa.Text(), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        _ts("created_at"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("rule_type IN ('allow','deny')", name="ck_scope_rule_type"),
    )
    op.create_table(
        "created_test_records",
        _uuid(),
        sa.Column("engagement_id", UUID(as_uuid=True), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False),
        sa.Column("task_id", UUID(as_uuid=True), nullable=True),
        sa.Column("record_type", sa.Text(), nullable=False),
        sa.Column("record_reference", JSONB(), nullable=False),
        sa.Column("creation_evidence_ref", UUID(as_uuid=True), nullable=True),
        sa.Column("cleanup_status", sa.Text(), nullable=False),
        sa.Column("cleanup_evidence_ref", UUID(as_uuid=True), nullable=True),
        _ts("created_at"),
        sa.PrimaryKeyConstraint("id"),
    )

    # --- llm usage / cache / session events ---------------------------------
    op.create_table(
        "llm_usage",
        _uuid(),
        sa.Column("engagement_id", UUID(as_uuid=True), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False),
        sa.Column("task_id", UUID(as_uuid=True), nullable=True),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("purpose", sa.Text(), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("estimated_cost", sa.Numeric(12, 6), nullable=False),
        sa.Column("cache_hit", sa.Boolean(), nullable=False),
        _ts("created_at"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_llm_usage_engagement", "llm_usage", ["engagement_id", "created_at"])

    op.create_table(
        "llm_analysis_cache",
        _uuid(),
        sa.Column("engagement_id", UUID(as_uuid=True), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("prompt_hash", sa.Text(), nullable=False),
        sa.Column("state_fingerprint", sa.Text(), nullable=False),
        sa.Column("result", JSONB(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        _ts("created_at"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("engagement_id", "role", "prompt_hash", "state_fingerprint", name="uq_llm_cache"),
    )
    op.create_table(
        "session_events",
        _uuid(),
        sa.Column("engagement_id", UUID(as_uuid=True), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False),
        sa.Column("role_id", UUID(as_uuid=True), sa.ForeignKey("roles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("evidence_ref", UUID(as_uuid=True), nullable=True),
        _ts("created_at"),
        sa.PrimaryKeyConstraint("id"),
    )

    # --- deferred cyclic foreign keys ---------------------------------------
    op.create_foreign_key("fk_evidence_task", "evidence", "exploration_tasks", ["task_id"], ["id"], ondelete="CASCADE")
    op.create_foreign_key("fk_roles_session_state", "roles", "evidence", ["session_state_ref"], ["id"], ondelete="CASCADE")
    op.create_foreign_key("fk_navpaths_origin_task", "navigation_paths", "exploration_tasks", ["origin_task_id"], ["id"], ondelete="CASCADE")
    op.create_foreign_key("fk_checkpoints_browser_state", "checkpoints", "evidence", ["browser_state_ref"], ["id"], ondelete="CASCADE")
    op.create_foreign_key("fk_checkpoints_current_task", "checkpoints", "exploration_tasks", ["current_task_id"], ["id"], ondelete="CASCADE")
    op.create_foreign_key("fk_apiobs_task", "api_observations", "exploration_tasks", ["task_id"], ["id"], ondelete="CASCADE")
    op.create_foreign_key("fk_apiobs_req_body", "api_observations", "evidence", ["request_body_ref"], ["id"], ondelete="CASCADE")
    op.create_foreign_key("fk_apiobs_resp_body", "api_observations", "evidence", ["response_body_ref"], ["id"], ondelete="CASCADE")
    op.create_foreign_key("fk_rolevis_evidence", "role_visibility", "evidence", ["evidence_reference"], ["id"], ondelete="CASCADE")
    op.create_foreign_key("fk_testrec_task", "created_test_records", "exploration_tasks", ["task_id"], ["id"], ondelete="CASCADE")
    op.create_foreign_key("fk_testrec_creation", "created_test_records", "evidence", ["creation_evidence_ref"], ["id"], ondelete="CASCADE")
    op.create_foreign_key("fk_testrec_cleanup", "created_test_records", "evidence", ["cleanup_evidence_ref"], ["id"], ondelete="CASCADE")
    op.create_foreign_key("fk_llmusage_task", "llm_usage", "exploration_tasks", ["task_id"], ["id"], ondelete="CASCADE")
    op.create_foreign_key("fk_sessionev_evidence", "session_events", "evidence", ["evidence_ref"], ["id"], ondelete="CASCADE")

    # defaults that ORM-level `default=` provided in the models
    op.execute("ALTER TABLE engagements ALTER COLUMN environment SET DEFAULT 'unspecified'")
    op.execute("ALTER TABLE engagements ALTER COLUMN execution_profile SET DEFAULT 'prod'")
    op.execute("ALTER TABLE engagements ALTER COLUMN external_side_effects SET DEFAULT 'deny'")
    op.execute("ALTER TABLE engagements ALTER COLUMN status SET DEFAULT 'created'")
    op.execute("ALTER TABLE engagements ALTER COLUMN control_state SET DEFAULT 'STOPPED'")
    op.execute("ALTER TABLE engagements ALTER COLUMN budget_cap_usd SET DEFAULT 0")
    op.execute("ALTER TABLE engagements ALTER COLUMN configuration SET DEFAULT '{}'::jsonb")
    op.execute("ALTER TABLE engagements ALTER COLUMN authorization_ack SET DEFAULT '{}'::jsonb")
    op.execute("ALTER TABLE roles ALTER COLUMN active SET DEFAULT true")
    op.execute("ALTER TABLE roles ALTER COLUMN selectors SET DEFAULT '{}'::jsonb")
    op.execute("ALTER TABLE roles ALTER COLUMN success_indicator SET DEFAULT ''")
    op.execute("ALTER TABLE application_nodes ALTER COLUMN description SET DEFAULT ''")
    op.execute("ALTER TABLE application_nodes ALTER COLUMN discovery_status SET DEFAULT 'discovered'")
    op.execute("ALTER TABLE pages ALTER COLUMN route SET DEFAULT ''")
    op.execute("ALTER TABLE pages ALTER COLUMN page_title SET DEFAULT ''")
    op.execute("ALTER TABLE pages ALTER COLUMN scroll_status SET DEFAULT 'not_scrolled'")
    op.execute("ALTER TABLE pages ALTER COLUMN verification_status SET DEFAULT 'unverified'")
    op.execute("ALTER TABLE interactive_elements ALTER COLUMN accessible_name SET DEFAULT ''")
    op.execute("ALTER TABLE interactive_elements ALTER COLUMN selector_candidates SET DEFAULT '{}'::jsonb")
    op.execute("ALTER TABLE interactive_elements ALTER COLUMN dom_fingerprint SET DEFAULT ''")
    op.execute("ALTER TABLE interactive_elements ALTER COLUMN discovery_sources SET DEFAULT '[]'::jsonb")
    op.execute("ALTER TABLE interactive_elements ALTER COLUMN interaction_status SET DEFAULT 'not_interacted'")
    op.execute("ALTER TABLE exploration_tasks ALTER COLUMN priority SET DEFAULT 100")
    op.execute("ALTER TABLE exploration_tasks ALTER COLUMN execution_status SET DEFAULT 'DISCOVERED'")
    op.execute("ALTER TABLE exploration_tasks ALTER COLUMN risk_category SET DEFAULT 'unknown'")
    op.execute("ALTER TABLE exploration_tasks ALTER COLUMN expected_network_evidence SET DEFAULT 'unknown'")
    op.execute("ALTER TABLE exploration_tasks ALTER COLUMN retry_count SET DEFAULT 0")
    op.execute("ALTER TABLE task_events ALTER COLUMN reason SET DEFAULT ''")
    op.execute("ALTER TABLE task_events ALTER COLUMN payload SET DEFAULT '{}'::jsonb")
    op.execute("ALTER TABLE workflows ALTER COLUMN workflow_type SET DEFAULT 'other'")
    op.execute("ALTER TABLE workflows ALTER COLUMN current_step SET DEFAULT 0")
    op.execute("ALTER TABLE workflows ALTER COLUMN workflow_status SET DEFAULT 'open'")
    op.execute("ALTER TABLE workflow_steps ALTER COLUMN entered_via SET DEFAULT '{}'::jsonb")
    op.execute("ALTER TABLE workflow_steps ALTER COLUMN capture SET DEFAULT '{}'::jsonb")
    op.execute("ALTER TABLE form_fields ALTER COLUMN field_label SET DEFAULT ''")
    op.execute("ALTER TABLE form_fields ALTER COLUMN input_type SET DEFAULT 'text'")
    op.execute("ALTER TABLE form_fields ALTER COLUMN required SET DEFAULT false")
    op.execute("ALTER TABLE form_fields ALTER COLUMN validation_rules SET DEFAULT '{}'::jsonb")
    op.execute("ALTER TABLE form_fields ALTER COLUMN conditional_dependencies SET DEFAULT '{}'::jsonb")
    op.execute("ALTER TABLE navigation_paths ALTER COLUMN steps SET DEFAULT '[]'::jsonb")
    op.execute("ALTER TABLE navigation_paths ALTER COLUMN status SET DEFAULT 'active'")
    op.execute("ALTER TABLE checkpoints ALTER COLUMN workflow_state SET DEFAULT '{}'::jsonb")
    op.execute("ALTER TABLE api_endpoints ALTER COLUMN content_type SET DEFAULT ''")
    op.execute("ALTER TABLE api_endpoints ALTER COLUMN normalized_schema SET DEFAULT '{}'::jsonb")
    op.execute("ALTER TABLE api_observations ALTER COLUMN request_headers SET DEFAULT '{}'::jsonb")
    op.execute("ALTER TABLE api_observations ALTER COLUMN response_headers SET DEFAULT '{}'::jsonb")
    op.execute("ALTER TABLE api_observations ALTER COLUMN attribution SET DEFAULT 'unattributed'")
    op.execute("ALTER TABLE api_observations ALTER COLUMN classification SET DEFAULT 'first_party'")
    op.execute("ALTER TABLE api_observations ALTER COLUMN redaction_status SET DEFAULT 'redacted'")
    op.execute("ALTER TABLE api_observations ALTER COLUMN observation_count SET DEFAULT 1")
    op.execute("ALTER TABLE audit_results ALTER COLUMN discrepancy SET DEFAULT '{}'::jsonb")
    op.execute("ALTER TABLE audit_results ALTER COLUMN severity SET DEFAULT 'info'")
    op.execute("ALTER TABLE audit_results ALTER COLUMN resolution_status SET DEFAULT 'open'")
    op.execute("ALTER TABLE role_visibility ALTER COLUMN visibility_status SET DEFAULT 'visible'")
    op.execute("ALTER TABLE scope_rules ALTER COLUMN applies_to SET DEFAULT 'both'")
    op.execute("ALTER TABLE scope_rules ALTER COLUMN priority SET DEFAULT 100")
    op.execute("ALTER TABLE created_test_records ALTER COLUMN record_reference SET DEFAULT '{}'::jsonb")
    op.execute("ALTER TABLE created_test_records ALTER COLUMN cleanup_status SET DEFAULT 'pending'")
    op.execute("ALTER TABLE llm_usage ALTER COLUMN purpose SET DEFAULT ''")
    op.execute("ALTER TABLE llm_usage ALTER COLUMN input_tokens SET DEFAULT 0")
    op.execute("ALTER TABLE llm_usage ALTER COLUMN output_tokens SET DEFAULT 0")
    op.execute("ALTER TABLE llm_usage ALTER COLUMN estimated_cost SET DEFAULT 0")
    op.execute("ALTER TABLE llm_usage ALTER COLUMN cache_hit SET DEFAULT false")
    op.execute("ALTER TABLE llm_analysis_cache ALTER COLUMN result SET DEFAULT '{}'::jsonb")
    op.execute("ALTER TABLE llm_analysis_cache ALTER COLUMN model SET DEFAULT ''")


def downgrade() -> None:
    op.execute("DROP SCHEMA public CASCADE")
    op.execute("CREATE SCHEMA public")
