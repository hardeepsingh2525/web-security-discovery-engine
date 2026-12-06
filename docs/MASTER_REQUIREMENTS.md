# Master Requirements — web-discovery-engine

**Authority:** Authoritative source for project requirements (plan.md §21 rule 3). Extracted from `plan.md` (spec) with corrections and approved review decisions in `docs/DECISIONS_LOG.md`. Where this document and `plan.md` disagree, `plan.md` §21 hierarchy applies and this document must be corrected.

**Status legend:** the requirement *exists as specified*; implementation status lives in `docs/IMPLEMENTATION_STATUS.md`.

---

## 1. Product definition

| ID | Requirement | Spec ref |
|---|---|---|
| MR-01 | Reusable, application-agnostic discovery engine for UI-driven web application exploration before penetration testing | §1 |
| MR-02 | Behaves like an experienced manual pentester: discovers modules, submodules, pages, tabs, controls, forms, nested and multi-stage forms, CRUD, modals, dropdowns, pagination, conditional workflows, business processes, role-dependent functionality | §1 |
| MR-03 | For every functionality: explore the UI workflow, capture resulting API requests/responses, record bodies, build a structured inventory | §1 |
| MR-04 | Completion based on recorded evidence, systematic discovery and independent verification — never on "visited every menu" | §1, §12 |
| MR-05 | CLI-only engine: no frontend, dashboard or management UI; configuration via YAML/JSON; credentials via environment/secrets; CLI start/pause/resume/stop | §Interface, D-001 |
| MR-06 | Discovery-and-intelligence platform, not an automatic vulnerability certification system | §19 |
| MR-07 | Coverage wording: discover the hierarchy as completely as the application permits and honestly report what could not be discovered | §1 (D-017) |

## 2. Problems that must be solved (P01–P18)

All 18 problems from §2 remain binding. Traceability to mechanisms: `docs/IMPLEMENTATION_STATUS.md` §Traceability. Non-negotiable engineering rules §18 (18 rules) are binding constraints on all implementation.

## 3. Functional requirements by module

### FR-A Engagement Manager (Module A)
- FR-A1 Engagement configuration: name, target URL, environment, login URL, credential references, auth method, roles, browser/proxy/scope/exclusions/execution policies/test-data policy/depth/runtime/LLM config. §Module A
- FR-A2 Execution profile `lower-env | prod` and independent `external_side_effects: allow | deny` policy. §9, D-002/D-003
- FR-A3 Authorization acknowledgment recorded per engagement; engine refuses to run without it. §9 (G10)
- FR-A4 Secrets stored as references; resolved from environment; never logged or prompted. §Module A
- FR-A5 Per-engagement isolation: browser sessions, DB records, evidence. §Module A
- FR-A6 v1 auth: credentials-form login + session reuse; OAuth/SAML deferred; MFA pauses for a human. §Module A, D-011

### FR-B Browser Controller (Module B)
- FR-B1 Launch/shutdown, contexts, auth, cookies/sessions, navigation, page/tab management, frames/iframes, popups, screenshots, state preservation, downloads, dialogs, navigation recovery; SPA route changes ≠ full reload. §Module B
- FR-B2 Session guardian: detect expiration/401/login-redirect; re-authenticate within scope and record; pause on MFA; re-drive affected tasks via path replay. §Module B, D-012
- FR-B3 Configurable rate limiting enforced at the browser layer; fully disableable. §9, D-006

### FR-C Discovery (Module C)
- FR-C1 DOM inspection incl. non-standard interactive elements (div/span controls, ARIA roles, tabindex, custom components). §C1
- FR-C2 Accessibility tree inspection supplementing DOM. §C2
- FR-C3 Visual discovery via vision LLM producing verified candidates (coordinate→element resolution; never blind clicks). §C3, D-024
- FR-C4 Event instrumentation (click/pointer/keyboard/input/submit/focus/change; listener inspection where available). §C4
- FR-C5 MutationObserver monitoring with coalescing: debounce, per-page rescan budget, change-signature dedup. §C5, D-020
- FR-C6 Reconciliation with stable element identity (`struct-ctx` per D-026); uncertainty → UNCERTAIN, never silent dedup/skip. §C6, KI-004

### FR-D Hierarchy (Module D)
- FR-D1 Structured application hierarchy generated from evidence only; parent-child relations maintained; no invented modules. §Module D

### FR-E Planner (Module E)
- FR-E1 Retrieve pending tasks, understand state, select next functionality, identify prerequisites, generate plan, assign risk, request approval, dispatch, evaluate, create follow-on tasks. §Module E
- FR-E2 Deterministic scheduler owns ordering; LLM plans execution and may propose (never reorder/remove) tasks; prerequisites satisfied only via test-data policy. §Module E, D-021, F10

### FR-F Recursive exploration (Module F)
- FR-F1 Buttons/actions: purpose, safety, execute if authorized, record state, capture traffic, discover new elements, enqueue. §F1
- FR-F2 CRUD classification from observed behaviour, not labels. §F2
- FR-F3 Nested functionality with workflow stack and safe return via path replay. §F3, D-015
- FR-F4 Forms: full field inventory, validation, conditional/dependent fields, dropdowns opened before enumeration, autocomplete. §F4, F6
- FR-F5 Multi-stage forms: explicit step state, alternate branches, per-transition requests. §F5
- FR-F6 Tables: columns, row actions, search/filter/sort/pagination, expandable rows, context menus, bulk actions, export/import. §F7
- FR-F7 Hover/focus exploration; drag-and-drop (incl. file drop zones); keyboard surfaces behind an opt-in flag. §F8/F9, D-014
- FR-F8 Prerequisite orchestration through approved test data only. §F10

### FR-G Full-page exploration (Module G)
- FR-G1 Progressive scrolling with overlapping regions; nested scroll containers; lazy loading, infinite scroll, virtualized lists; stabilization passes; documented limits; max scroll/time bounds. §Module G

### FR-H Auditor (Module H)
- FR-H1 Independent inspection passes; comparison across discovery sources; discrepancies → new tasks; deterministic-first with AI as secondary; honest status taxonomy (verified/unexplored/partial/blocked/inaccessible/uncertain/N-A). §Module H, KI-005

### FR-I Coverage & state (Module I)
- FR-I1 Persistent task queue; state machine DISCOVERED→QUEUED→IN_PROGRESS→VERIFIED plus PARTIAL/BLOCKED/FAILED/NEEDS_APPROVAL/NEEDS_REVIEW/NOT_APPLICABLE/SUSPECT; only the CoverageEngine changes status; every transition audited. §Module I, D-019, TD-011
- FR-I2 Evidence requirements per functionality type incl. `expected_network_evidence` disposition (none/unknown/required). §I3, D-007
- FR-I3 Page reconciliation gate before certification. §I4
- FR-I4 Checkpoints after meaningful actions; resume without blindly repeating destructive ops (two-phase intent, SUSPECT verify-then-repeat). §I5, D-019

### FR-N Network intelligence (§6)
- FR-N1 Capture via Playwright events + CDP supplement; optional Burp; full field list incl. initiating page and associated UI action; WS/SSE supplementary-only. §6.1, D-022
- FR-N2 Body handling: JSON, form-encoded, multipart metadata, plain text, XML, GraphQL, binary metadata; size caps. §6.2, D-013
- FR-N3 UI-action correlation: baseline subtraction, recording segments, quiescence, initiator (CDP), confidence scoring; unattributed stays unattributed. §6.3, §6.8
- FR-N4 Endpoint dedup with variant preservation; path-parameter normalization; host-scoped uniqueness. §6.4, §6.7, D-023
- FR-N5 API inventory fields per §6.5; never invent fields/schemas; observed vs inferred distinguished.
- FR-N6 Redaction of secrets/PII in reports; filesystem bodies with hashes; retention policy; manifests always retained. §6.6, D-005, D-016
- FR-N7 Static/third-party classification excluded from inventory by default; deterministic and configurable. §6.1, D-013

### FR-L Business logic (§7) / Roles (§8)
- FR-L1 Business rules, workflow states/transitions, relationships; structured workflow map; observed-not-vulnerable framing. §7
- FR-L2 Per-role contexts and observations; role comparison matrix; invisible ≠ unauthorized/vulnerable. §8, RF-1

### FR-R Reporting (§14)
- FR-R1 Seven reports (hierarchy, functionality, API, form, business logic, coverage, unresolved gaps); JSON canonical; CSV/XLSX/HTML; no unsupported 100% claims; verification timestamps. §12, §14

## 4. Non-functional requirements

| ID | Requirement | Ref |
|---|---|---|
| NFR-1 | Safety: risk categories; lower-env auto-execute, prod default-deny Cat 2/3; never assume a click is harmless; stop out-of-scope | §9 |
| NFR-2 | Cost: deterministic-first, batching, state-based reuse, operator-chosen models per role, token/cost ledger by task/model/engagement, budget cap pauses | §4, D-008, D-018 |
| NFR-3 | Reliability: max limits, retries, timeouts, recovery, duplicate prevention, deadlock prevention, approval handling | §11, §13 |
| NFR-4 | Error handling incl. CAPTCHA/MFA/bot-detection → pause for human, never bypass/evade | §13 |
| NFR-5 | PostgreSQL canonical; SQLite prototyping only until Phase 2 | D-010 |
| NFR-6 | Evidence integrity: content-addressed store, manifest, rehash verification, 0700 private types | TD-012 |
| NFR-7 | Context continuity: §21 documentation system (CLAUDE.md, MASTER_REQUIREMENTS, SYSTEM_ARCHITECTURE, DECISIONS_LOG, IMPLEMENTATION_STATUS, CURRENT_TASK, KNOWN_ISSUES) | §21 |
| NFR-8 | **MCP readiness (binding constraint, deferred build):** all core capabilities — engagement management, discovery, exploration, API intelligence, coverage tracking, reporting — must remain callable as framework-agnostic service functions. The CLI and any future MCP server are both **thin adapters with zero business logic**; an MCP implementation must compose existing services, never duplicate or rewrite engine functionality. PolicyGate remains the **non-bypassable authorization point** for any caller, human or AI assistant. Implementation trigger: after Phase 9 (reporting/exports exist) or on first real MCP consumer, whichever comes first (D-040). | §3.4/§3.5, TD-004, D-040 |

## 5. Phase acceptance criteria (binding, from §16 as amended)

Each phase's acceptance criteria are reproduced in `plan.md` §16 and verified in `tests/acceptance/`. Phase 0's six criteria are implemented in `tests/acceptance/test_phase0_acceptance.py`.

## 6. Fixture application requirements (§17, 33 scenarios)

Binding before real-client use; scenarios 28–33 cover iframes, bot detection, hover menus, drag-drop upload, context menus, mid-workflow session loss.
