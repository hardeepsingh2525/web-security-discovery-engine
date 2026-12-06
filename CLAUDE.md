# CLAUDE.md — iExplorer (web-discovery-engine)

## What this project is

An AI-powered, application-agnostic web application discovery engine. It explores web applications through a real browser (Playwright), maps the complete UI hierarchy, captures and correlates API traffic, and produces an evidence-based application / API / business-logic inventory used as the baseline for subsequent penetration testing.

It is a **CLI-only** engine — no frontend, dashboard or management UI. It is a discovery and intelligence platform, **not** an automatic vulnerability scanner.

## Authoritative sources

- `plan.md` — the complete approved specification (v2). Vision, problems solved, architecture, modules, database design, safety model, roadmap, engineering rules, context management.
- `plan.v1-original.md` — the original pre-review spec, kept for history only. Do not implement from this.

Per `plan.md` section 21, these documentation files form the persistent context system once Phase 0 creates them:

- `docs/MASTER_REQUIREMENTS.md`, `docs/SYSTEM_ARCHITECTURE.md` — authoritative requirements and architecture.
- `docs/DECISIONS_LOG.md` — approved decisions, append-only.
- `docs/IMPLEMENTATION_STATUS.md`, `docs/CURRENT_TASK.md`, `docs/KNOWN_ISSUES.md` — status, task handover, open issues.

Until those exist, `plan.md` is the single source of truth.

## Session rules

1. Read this file and the relevant docs before starting work.
2. Check IMPLEMENTATION_STATUS.md, CURRENT_TASK.md, KNOWN_ISSUES.md and DECISIONS_LOG.md before modifying existing functionality.
3. Follow the incremental roadmap in plan.md section 16 — one phase at a time; do not start a new phase while critical acceptance criteria fail.
4. Never change an approved architectural decision without documenting the proposal and its impact in DECISIONS_LOG.md first.
5. Update the relevant context files after completing any task, and leave a handover in CURRENT_TASK.md before ending a session.
6. Never claim a feature is complete without implementation and acceptance-test evidence.

## Decisions already approved (do not relitigate)

- CLI-only interface. FastAPI is the internal service layer. No React dashboard.
- Execution posture is configuration-driven: `execution_profile: lower-env | prod`. Lower-env auto-executes all risk categories; prod default-denies Category 2 and 3.
- `external_side_effects: allow | deny` is an independent policy for emails, notifications and third-party integrations; `deny` is recommended.
- Element identity design spike is a **mandatory Phase 0 task** — fingerprint scheme must be validated against re-render, navigate-away-and-back and modal-reopen scenarios before the discovery engine is built.
- Request and response bodies are stored on the filesystem, not in PostgreSQL; the database keeps references, hashes and sizes.
- Rate limiting is configurable and can be fully disabled; an LLM budget cap pauses the engagement when reached.
- Every task carries `expected_network_evidence: none | unknown | required`; `unknown` keeps the task in NEEDS_REVIEW.
- LLM usage is deterministic-first, batched, state-cached and tiered by model; cost optimization must never skip functionality or audits.
- MCP-readiness is a binding constraint (NFR-8 / D-040): capabilities stay framework-agnostic service functions; the CLI and any future MCP server are thin adapters with no business logic; PolicyGate cannot be bypassed by any caller. Build only after Phase 9 or on first real consumer.

## Current state (as of 2026-12-06)

- Specification and architecture approved; **all roadmap phases (0–10) IMPLEMENTED**, plus post-roadmap refinements: auditor keyboard-traversal pass, fingerprint scan-mode normalization, negative-value probing (D-047), MCP server (`wde-mcp`, D-040 condition satisfied). Git: local `main`, one commit per feature on top of the roadmap checkpoint `09e4840`; not pushed. Deferred register: `docs/CURRENT_TASK.md`.
- Element identity spike complete: **`struct-ctx` scheme selected** (D-026), reports in `docs/spike/`.
- Authoritative docs now exist: `docs/MASTER_REQUIREMENTS.md`, `docs/SYSTEM_ARCHITECTURE.md`, `docs/08_database_design.md`, `docs/DOM_SUMMARIZATION_SCHEMA.md`, plus `docs/spike/identity_spike_report.md`.
- Environment: Python 3.13 venv (`.venv`), PostgreSQL 15 via `docker compose up -d postgres` (port 5433), `wde` CLI (`src/wde/cli/app.py`), Alembic migration `0001` applied.
- **Phase 10 IMPLEMENTED** (2026-12-06): hardening + validation — mypy clean on `src/wde` (0 errors, enforced), per-run ephemeral test databases (KI-009 closed), retry priority-penalty backoff (KI-018 mitigated), orchestrator concurrency guard, session-isolation + browser-failure + prod-profile + multi-application + multi-batch acceptance tests, opt-in keyboard/command-palette exploration (`exploration.keyboard_exploration` → `key_sweep` op; the flag-producer gap was found and closed in this phase), end-to-end proxy verification through a recording forward proxy (KI-011 closed for plain HTTP; CONNECT/TLS interception still unverified against a real Burp). Test evidence: 245/245 tests, ruff clean, mypy clean.
- **Phase 9 IMPLEMENTED** (2026-12-06): reporting — ReportingService (all seven §14 reports + comparison + cost + evidence), JSON/CSV/HTML/XLSX exporters, `wde report show/export/compare` + `wde evidence list/prune` CLI, status-derived completion claims (never percentages). 238/238 tests, ruff clean.
- **Phase 8 IMPLEMENTED** (2026-12-06): business logic + roles — multi-role orchestrator contexts (all roles authenticated/explored/executed), engagement-level role comparison into role_visibility (§8 matrix), business-logic inventory (workflow map, action-level transitions, URL-structure relationship candidates), role-scoped dedup keys. 231/231 tests, ruff clean.
- **Phase 7 IMPLEMENTED** (2026-12-06): network intelligence — path normalization (§6.7), confidence-scored correlation with baseline subtraction (§6.8), variant-preserving endpoint/observation persistence (D-023), observed-facts-only inventory export + `wde api-export`. 222/222 tests, ruff clean.
- **Phase 6 IMPLEMENTED** (2026-12-05): Independent Discovery Auditor — deterministic-first passes (timed rescan, a11y reconciliation, scroll-compare, mutation review, optional visual), discrepancy tracking to audit_results, proposal→queue→re-exploration workflow, certification gate. KI-014 refinement: plausible-control requirement in a11y matching. 206/206 tests, ruff clean.
- **Phase 5 IMPLEMENTED** (2026-12-05): advanced form exploration — FormExplorer (field/validation extraction, conditional-branch diff, multi-stage traversal, autocomplete), executor upload/dropzone/drag ops with type-aware test values (D-041). 198/198 tests, ruff clean.
- **Phase 4 IMPLEMENTED** (2026-12-05): recursive exploration — PolicyGate, deterministic planner, ElementExecutor (click/fill/select/hover + modal/dropdown/tab handling), workflow stack, CoverageEngine (sole status writer), PathReplay, Orchestrator loop, `wde run/pause/resume/stop/status`. 189/189 tests, ruff clean.
- **Phase 3 IMPLEMENTED** (2026-12-05): scrolling engine (Module G) — bottom-first progressive scrolling, nested container records, lazy/infinite/virtualized handling, exhausted/limited/partial reporting, pagination detection, `pages.scroll_status` persistence. Fixture gained `/long` and `/stuck` pages. 161/161 tests, ruff clean.
- **Phase 2 IMPLEMENTED** (2026-12-05): multi-layer discovery — DOM + CDP-a11y + event + visual sources, reconciliation with unified element_key collisions, ElementRegistry (identity-preserving upserts), hierarchy builder, state fingerprint (D-032). Fixture app gained custom/dynamic/a11y-only controls.
- **Phase 1 IMPLEMENTED** (2026-12-04): browser lifecycle/proxy/HAR, observability (popups/frames/dialogs/downloads/navigation), crash recovery with in-place handle rebinding, authenticator + session guardian, NetworkRecorder with classification + redaction, HAR + redacted JSONL export. Test evidence: 102/102 (3 consecutive runs), ruff clean.
- Test evidence: **245/245** after Phase 10, ruff clean, **mypy clean**; migrations at head (0001); tests run against per-run ephemeral `wde_test_<uuid>` databases (the dev DB is untouched by the suite). Residual disclosures: TLS/CONNECT proxy interception unverified against a real Burp upstream (KI-011 residual); a11y name-matching may over-match duplicate-named elements (KI-014); fingerprint scan-mode variance (KI-017); LLM planner not wired (KI-019); the rest of the register in `docs/KNOWN_ISSUES.md`.
