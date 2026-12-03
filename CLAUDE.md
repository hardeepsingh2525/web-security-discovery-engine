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

## Current state (as of 2026-12-03)

- Specification review complete; `plan.md` updated to v2 with all approved corrections.
- Phase 0 **not started**.
- Next step: Phase 0 — architecture review, requirement traceability matrix, component interfaces, ER design, technology and dependency decisions, initial documentation, and the mandatory element identity design spike.
