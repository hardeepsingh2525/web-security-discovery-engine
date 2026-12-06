# Database Design — web-discovery-engine

**Status:** PENDING APPROVAL (with `docs/SYSTEM_ARCHITECTURE.md`)
**Date:** 2026-12-04
**Sources:** `plan.md` §10, approved review §9, DECISIONS_LOG D-005/D-007/D-009/D-013/D-015/D-016/D-019/D-023, TD-009/010/011/012/014/017.
**On approval:** this document is the authoritative schema; plan.md §10 is annotated to reference it. Migrations implement it exactly (Alembic, TD-016).

---

## 1. Design principles

1. **PostgreSQL is the integration bus** — the only state shared across component lifetimes and process restarts (TD-001).
2. **Constraints are truth.** Identity, endpoint dedup and variant preservation are enforced by unique constraints, not application discipline (D-023, KI-004: a collision must surface, not duplicate).
3. **Blobs live on the filesystem.** Bodies, screenshots, HAR, sessions are content-addressed files; the DB keeps references, hashes, sizes (D-005, TD-012).
4. **The LLM writes none of this state directly.** Status transitions flow only through the CoverageEngine; every transition leaves a `task_events` audit row (TD-011).
5. UUIDv7 primary keys, `timestamptz` UTC, snake_case, `engagement_id` on every engagement-scoped table (TD-017).

## 2. Entity relationship overview

```
engagements ─┬─< roles ──< session_events
             ├─< scope_rules
             ├─< application_nodes (self tree via parent_id) ──< pages ──< interactive_elements (self via parent_element_id)
             │                                                      │              └─< exploration_tasks >─┐
             ├─< workflows (self tree via parent_workflow_id) ──< workflow_steps ──< form_fields            │
             │        └────────────────────< exploration_tasks (workflow_id) >──────────────────────────────┤
             ├─< navigation_paths >── checkpoints (current_task_id >─ exploration_tasks)                    │
             ├─< api_endpoints ──< api_observations >── roles / exploration_tasks                          │
             ├─< evidence (manifest; referenced by bodies, screenshots, session storageState, HAR)         │
             ├─< role_visibility >── roles / pages / interactive_elements                                  │
             ├─< created_test_records >── exploration_tasks                                                │
             ├─< llm_usage >── exploration_tasks                                                           │
             ├─< llm_analysis_cache                                                                        │
             └─< audit_results >── pages
```

## 3. Tables

Types: `id uuid` (PK, UUIDv7 unless noted) everywhere; FKs `on delete cascade` to `engagements` unless noted; `created_at`/`updated_at timestamptz` default `now()` on all tables (omitted below for brevity).

### 3.1 engagements
| Column | Type | Notes |
|---|---|---|
| name | text | unique per installation |
| target_url | text | |
| environment | text | |
| execution_profile | text | `lower-env` \| `prod` (D-002), CHECK constraint |
| external_side_effects | text | `allow` \| `deny` (D-003), CHECK |
| configuration | jsonb | compiled `EngagementConfig` snapshot (auditable as-run) |
| authorization_ack | jsonb | who/when/reference; NOT NULL — engine refuses start otherwise (G10) |
| status | text | `created \| running \| paused \| stopped \| completed \| failed` |
| control_state | text | `RUNNING \| PAUSE_REQUESTED \| STOP_REQUESTED \| PAUSED \| STOPPED` (TD-003) |
| budget_cap_usd | numeric(12,4) | from config; CostController compares spend against this |

### 3.2 roles
| engagement_id FK · role_name text · credentials_ref text (secret-store key, never a value) · login_url text · selectors jsonb · success_indicator text · session_state_ref uuid FK evidence (storageState) · active bool | UNIQUE (engagement_id, role_name) |

### 3.3 application_nodes
| engagement_id FK · parent_id FK self (nullable) · node_type text (`application\|module\|submodule\|page\|component\|functionality`) · name text · route text nullable · description text · discovery_status text | UNIQUE (engagement_id, parent_id, name, COALESCE(route,'')) |

### 3.4 pages
| application_node_id FK · route text · page_title text · state_fingerprint text nullable (spike algorithm, TD-014) · scroll_status text (`not_scrolled\|partial\|exhausted\|limited`) · verification_status text (`unverified\|verified\|needs_review\|stale`) · verified_at timestamptz · app_version text · first_seen_at / last_seen_at |
UNIQUE (application_node_id, state_fingerprint) — partial index WHERE state_fingerprint IS NOT NULL. `state_fingerprint` is also the LLM analysis cache key (TD-007) and branch-equivalence key (R3).

### 3.5 interactive_elements
| page_id FK · role_id FK roles (TD-009) · parent_element_id FK self nullable · element_type text · accessible_name text · selector_candidates jsonb · dom_fingerprint text · identity_hash text (spike algorithm) · visual_coords jsonb nullable · discovery_sources jsonb (`dom\|a11y\|visual\|event\|mutation`) · interaction_status text · first_seen_at / last_seen_at |
**UNIQUE (page_id, role_id, identity_hash)** — the dedup guarantee (D-004). Collision ⇒ known element, update `last_seen_at`/sources only.

### 3.6 exploration_tasks
| engagement_id FK · element_id FK nullable · workflow_id FK nullable · role_id FK nullable · task_type text · priority int · execution_status text (state machine, §8) · risk_category text (`1\|2\|3\|unknown`) · expected_network_evidence text (`none\|unknown\|required`, D-007) · retry_count int default 0 · blocker jsonb nullable · intent jsonb nullable (two-phase: action, target_identity, path_position, written_at — D-019) · dedup_key text |
UNIQUE (engagement_id, dedup_key) where dedup_key = hash(role, element identity, task_type) — duplicate-task prevention (P14).
Partial index on (engagement_id, priority, created_at) WHERE execution_status = 'QUEUED' — the scheduler's only hot query (TD-002).

### 3.7 task_events
| task_id FK · event_type text (`transition\|intent\|verification\|recovery`) · from_status / to_status text nullable · actor text (always `coverage_engine` for transitions) · reason text · payload jsonb |
Audit trail proving only the CoverageEngine changes status (TD-011).

### 3.8 workflows
| engagement_id FK · parent_workflow_id FK self nullable · role_id FK · name text · workflow_type text (`crud\|multi_step_form\|wizard\|approval\|other`) · current_step int · workflow_status text |

### 3.9 workflow_steps
| workflow_id FK · step_index int · name text · page_id FK nullable · entered_via jsonb (path position) · capture jsonb (fields seen, requests triggered) | UNIQUE (workflow_id, step_index) — F5 multi-stage state (TD-010).

### 3.10 form_fields
| workflow_id FK · workflow_step_id FK nullable · field_name text · field_label text · input_type text · required bool · validation_rules jsonb · conditional_dependencies jsonb (parent field, revealing values, revealed fields — F4) |

### 3.11 navigation_paths
| engagement_id FK · role_id FK · workflow_id FK nullable · origin_task_id FK nullable · steps jsonb (ordered PathStep: op, target identity, inputs, url, timestamp) · target_fingerprint text nullable · status text (`active\|completed\|drifted\|unrecoverable`) |
The path-replay store (D-015, TD-010). One active row per in-flight workflow restoration.

### 3.12 checkpoints
| engagement_id FK · role_id FK · browser_state_ref FK evidence nullable · current_task_id FK nullable · workflow_state jsonb · navigation_path_id FK nullable |

### 3.13 api_endpoints
| engagement_id FK · host text · method text · endpoint_path text (representative raw) · path_template text (§6.7 normalized) · content_type text · normalized_schema jsonb · first_seen_at / last_seen_at |
**UNIQUE (engagement_id, host, method, path_template)** (D-023). Uncertain normalization ⇒ template flagged in normalized_schema (`requires_review: true`), never silently merged (§6.7).

### 3.14 api_observations
| api_endpoint_id FK · task_id FK nullable · role_id FK nullable · recording_id uuid (correlation segment) · request_headers jsonb (redacted) · request_body_ref FK evidence · request_body_hash text · response_status int · response_headers jsonb · response_body_ref FK evidence nullable · response_body_hash text nullable · correlation_confidence numeric(4,3) · attribution text (`action\|baseline_excluded\|unattributed`) · classification text (`first_party\|third_party\|static`, D-013) · redaction_status text · observation_count int default 1 · observed_at |
UNIQUE (api_endpoint_id, role_id, request_body_hash) — identical retry collapses by incrementing observation_count; **distinct variants are preserved, never overwritten** (§6.4, D-023).

### 3.15 evidence
| engagement_id FK · task_id FK nullable · evidence_type text (`screenshot\|dom_snapshot\|response_body\|request_body\|har_slice\|browser_session\|log\|export`) · file_reference text (content-addressed path) · sha256 text · size_bytes bigint · metadata jsonb |
UNIQUE (engagement_id, sha256) — dedup; the full table is the integrity manifest (G8, TD-012).

### 3.16 audit_results
| page_id FK · auditor_type text (`dom_rescan\|a11y\|visual\|scroll_compare\|mutation_review`) · discrepancy jsonb · severity text · resolution_status text (`open\|task_created\|dismissed\|confirmed`) |

### 3.17 role_visibility
| engagement_id FK · role_id FK · page_id FK · element_id FK (canonical element) · visibility_status text (`visible\|not_observed\|blocked`) · evidence_reference FK evidence nullable |
The §8 comparison matrix (TD-009).

### 3.18 scope_rules
| engagement_id FK · rule_type text (`allow\|deny`) · url_pattern text · applies_to text (`navigation\|network\|both`) · priority int |
Evaluated by PolicyGate for navigation and by the recorder for every captured request URL (§13.1).

### 3.19 created_test_records
| engagement_id FK · task_id FK · record_type text · record_reference jsonb (identity hints for locating the record) · creation_evidence_ref FK · cleanup_status text (`pending\|done\|failed\|verified`) · cleanup_evidence_ref FK nullable |
Cleanup verification required when `test_data.cleanup: verify` (§9 Category 2 coupling).

### 3.20 llm_usage
| engagement_id FK · task_id FK nullable · role text (`planner\|classifier\|vision\|auditor`) · provider text · model text · purpose text · input_tokens int · output_tokens int · estimated_cost numeric(12,6) · cache_hit bool |
Cost source of truth for the budget cap (D-008) and per-engagement cost reports.

### 3.21 llm_analysis_cache
| engagement_id FK · role text · prompt_hash text · state_fingerprint text · result jsonb · model text |
UNIQUE (engagement_id, role, prompt_hash, state_fingerprint). Disabled until fingerprints exist (TD-007/014); evicted with page pruning.

### 3.22 session_events
| engagement_id FK · role_id FK · event_type text (`expired\|reauth\|mfa_pause\|restored`) · evidence_ref FK nullable |
SessionGuardian trail (D-012).

## 4. Task state machine (authoritative)

```
DISCOVERED → QUEUED → IN_PROGRESS → VERIFIED
                    ↘ (resume, intent open) SUSPECT → VERIFIED | QUEUED (re-run)
IN_PROGRESS → PARTIAL | BLOCKED | FAILED | NEEDS_REVIEW
NEEDS_APPROVAL → QUEUED            (human, via CLI)
any → NOT_APPLICABLE               (human, with recorded disposition)
```

Transitions performed **only** by the CoverageEngine; each writes a `task_events` row (TD-011). `SUSPECT` means: intent written, completion missing — verify effect before repeating (D-019). FAILED tasks retry while `retry_count < limit`, incrementing on each attempt.

## 5. Indexing strategy

- `exploration_tasks`: partial (engagement_id, priority, created_at) WHERE execution_status='QUEUED'; (engagement_id, element_id); (engagement_id, execution_status) for status listings.
- `interactive_elements`: the unique constraint covers the hot lookup; add (page_id) for page reconciliation scans.
- `api_observations`: (api_endpoint_id), (task_id), (recording_id).
- `evidence`: unique (engagement_id, sha256); (engagement_id, evidence_type) for retention pruning.
- `llm_usage`: (engagement_id, created_at) for budget summation.

## 6. Refinements over plan.md §10 (explicit, for approval)

| # | Refinement | Reason |
|---|---|---|
| RF-1 | `interactive_elements.role_id` added; uniqueness becomes `(page_id, role_id, identity_hash)` | §8 requires per-role discovery observations; role-scoped elements carry role-scoped evidence (TD-009) |
| RF-2 | New tables: `workflow_steps`, `navigation_paths`, `task_events`, `session_events`, `llm_analysis_cache` | F5 multi-step state, D-015 replay, D-019/D-011 auditability, D-012 trail, TD-007 cache |
| RF-3 | `exploration_tasks` gains `intent`, `dedup_key` (unique per engagement), `role_id`; plan.md already carried `expected_network_evidence` | Two-phase protocol + duplicate prevention (P14) |
| RF-4 | `api_observations` gains `recording_id`, `attribution`, `classification`, `observation_count`, body hashes; bodies are evidence references, not columns | §6.8 correlation segments, D-013 classification, D-005 filesystem storage |
| RF-5 | `evidence` becomes the content-addressed manifest (`sha256` unique per engagement); `engagements` gains `control_state`, `authorization_ack`, `budget_cap_usd` | G8 integrity; TD-003 control; G10 acknowledgment; D-008 cap |

No plan.md requirement is removed; these extend §10 to implement it.

## 7. Retention and integrity

- Retention per engagement config (D-016): keep-all while open; after final export, prune `screenshot`/`response_body`/`request_body` files for VERIFIED work per `prune_after_export`; manifest rows are never pruned; `verify()` rehashes remaining files against the manifest.
- Evidence directories 0700; raw secrets in evidence only (redacted copies in DB JSONB).

## 8. Migration strategy

Alembic, one migration per approved schema change, forward-only; the migration chain is the implementable form of this document. Dev/test databases run real PostgreSQL 15+ via Docker Compose (TD-016) — SQLite never runs the migrations (D-010).
