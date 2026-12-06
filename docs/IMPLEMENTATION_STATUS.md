# Implementation Status

Status legend: `NOT STARTED` → `IN PROGRESS` → `IMPLEMENTED` (code exists) → `VERIFIED` (acceptance criteria pass with evidence).

**Test evidence (2026-12-06, AI brain D-049):** `pytest tests -q` → **271 passed, two consecutive green runs**; `ruff check src tests` clean; `mypy src/wde` clean (76 files, 0 errors). Tests run against per-run ephemeral databases (`wde_test_<uuid>`); the Docker Postgres server must be up (`docker compose up -d postgres`). Per-phase evidence in the phase sections below.

## Phase status

| Phase | Scope | Status |
|---|---|---|
| 0 | Architecture and engineering foundation | **IMPLEMENTED — see open items below** |
| 1 | Browser and network foundation | **IMPLEMENTED** (2026-12-04, evidence below) |
| 2 | Multi-layer discovery | **IMPLEMENTED** (2026-12-05, evidence below) |
| 3 | Full-page exploration | **IMPLEMENTED** (2026-12-05, evidence below) |
| 4 | Recursive functionality exploration | **IMPLEMENTED** (2026-12-05, evidence below) |
| 5 | Advanced form exploration | **IMPLEMENTED** (2026-12-05, evidence below) |
| 6 | Independent Discovery Auditor | **IMPLEMENTED** (2026-12-05, evidence below) |
| 7 | Network intelligence and API inventory | **IMPLEMENTED** (2026-12-05, evidence below) |
| 8 | Business logic and role exploration | **IMPLEMENTED** (2026-12-06, evidence below) |
| 9 | Coverage, reporting and CLI inspection | **IMPLEMENTED** (2026-12-06, evidence below) |
| 10 | Hardening and validation | **IMPLEMENTED** (2026-12-06, evidence below) |

## Post-roadmap refinements (2026-12-06, operator-approved items 1–4)

**Test evidence:** full suite **259 passed, two consecutive green runs** (15:22 / 15:27), `ruff check src tests` clean, `mypy src/wde` clean (75 files, 0 errors). Git history: one commit per item on top of the roadmap-complete checkpoint (`09e4840`).

| Item | Status | Evidence |
|---|---|---|
| Git checkpoint | DONE | commit `09e4840` — the verified 245/245 roadmap-complete state (local; not pushed) |
| Auditor keyboard-traversal pass (KI-005/023) | VERIFIED | sixth audit pass in `auditor.py` + shared `wde/exploration/keyboard.py` (one implementation for the executor's `key_sweep` op and the auditor); fixture `/palette` page; tests: palette control detected + proposed task, zero false positives on a fully-recorded surface, executor refactor behavior-identical |
| Fingerprint scan-mode normalization (KI-017/027) | VERIFIED | `DiscoveryEngine.scan` fingerprints from the DOM-sourced identity set; `fingerprint_of` reuses the scan's fingerprint; test: dom-only and full scans → same fingerprint → one pages row; fingerprint-sensitive suites green |
| Negative-value probing (KI-020, D-047) | VERIFIED | `FormExplorer` probes (max 2/form) record `rejected_by: html5 / server / accepted` on `validation_rules`; dual-gated (config flag + PolicyGate Category 2); pattern candidates verified under HTML5 anchoring semantics; fixture `/validation` (server-enforced range 422, unenforced pattern 201, html5-blocked); 3 integration tests |
| MCP server (D-040) | VERIFIED | `src/wde/mcp_server.py`: 12 thin tools over the CLI's own services; PolicyGate non-bypassable (run tools → Orchestrator); optional `[mcp]` extra, lazy import; tool-surface drift pinned vs CLI registry; live tool-call integration tests; stdio protocol smoke-verified (initialize + tools/list) |

**Deferred for later (recorded in `docs/CURRENT_TASK.md`):** KI-001 (CDP initiator confirmation), KI-014 (per-node a11y matching), KI-021 (form-less forms), KI-022 (autocomplete markers), KI-028 (per-role isolated test data), KI-015 (container persistence), KI-029 (richer Excel sheets), KI-019 (LLM planner — needs operator API keys + intent), KI-004/KI-013 (permanent platform limits), §17 scenario 29 (bot-detection fixture).

## Phase 10 work items (2026-12-06)

**Test evidence:** full suite **245 passed** (unit+integration 192 / acceptance+verification 53), `ruff check src tests` clean, **`mypy src/wde` clean (73 files, 0 errors — newly enforced)**, two consecutive green runs. Phase 10 acceptance in `tests/acceptance/test_phase10_acceptance.py` (6 tests) + `tests/acceptance/test_proxy_verification.py` (1 test).

| Item | Status | Evidence |
|---|---|---|
| Static typing gate (open item since Phase 0) | VERIFIED | mypy configured (`pyproject.toml`), **0 errors across 73 source files**; ruff clean. Residual strict-mode debt: none in `src/wde` (typing of `get_logger` return as `Any` documented in place). |
| Per-run ephemeral test databases (KI-009) | VERIFIED | `tests/conftest.py`: each pytest session creates `wde_test_<uuid>`, applies Alembic `0001`, drops it at session end; the suite no longer touches the dev database and concurrent suite runs are isolated from each other |
| Retry backoff (KI-018 mitigation) | VERIFIED | `CoverageEngine.requeue_failed` → `TaskRepository.defer()` requeues FAILED tasks at priority +100 with an audited reason; cascade retries sink below fresh work |
| Concurrency controls | VERIFIED | orchestrator refuses to start while control state is RUNNING unless `resume=True` (two orchestrators cannot drive one ledger); multi-batch pause/resume chain acceptance test |
| Session isolation | VERIFIED | two role contexts in one browser hold independent cookies (`wde_sid` differs); manager identity never leaks into the employee context |
| Failure recovery | VERIFIED | hard context close mid-task: driver recovers (in-place handle rebinding, D-036), ledger completes the task with an explicit disposition — never lost |
| Destructive-action control (AC3) | VERIFIED | prod profile: delete-class click → policy refusal → BLOCKED, action never dispatched |
| Multiple application compatibility (AC1) | VERIFIED | pipeline exercised against TWO structurally different apps: the server-rendered multi-user fixture AND the client-rendered hash-routed spike app (`tests/fixtures/spike_app`) |
| Opt-in keyboard / command-palette exploration (G3/D-014) | VERIFIED | `exploration.keyboard_exploration` (default off) → one page-scoped `key_sweep` task per role surface (dedup `key_sweep:{role}:{fingerprint}`); executor records bounded Tab sweep (≤15 steps) + Ctrl+K palette probe in the disposition; risk class read-only (Category 1) |
| Proxy verification (KI-011) | VERIFIED | `tests/fixtures/proxy.py` recording forward proxy: GET navigation, POST login, and sub-resources all traverse the configured upstream; recorder classifies the proxied POST `first_party`. TLS/CONNECT interception remains unverified against a real Burp upstream |
| Long-running engagement (bounded synthetic) | VERIFIED | 3 capped batches across 3 orchestrator invocations + final uncapped drain → all-terminal, no loss, >30 real tasks |
| Regression tests | VERIFIED | full suite green twice consecutively; all previous-phase acceptance files unchanged and passing |

**Phase 10 acceptance criteria (plan.md §16):**
1. Works against multiple structurally different test applications — ✅ AC1
2. Browser failures do not corrupt task state — ✅ AC2
3. Destructive actions are controlled — ✅ AC3
4. All documented limitations are visible — ✅ AC4 (`docs/KNOWN_ISSUES.md` current: KI-001…KI-030 with closed/mitigated statuses recorded inline; residual limitations restated in `docs/CURRENT_TASK.md`)

**Phase 10 finding recorded honestly:** the `exploration.keyboard_exploration` config flag existed (defined in Phase 0's schema) but was **not consumed** — no producer enqueued `key_sweep` tasks. Closed in Phase 10: the orchestrator now creates the sweep task when the flag is on, and the acceptance test proves enqueue → execution → disposition. This was caught during Phase 10's wiring review, not by the suite (nothing asserted the flag had an effect).

## Phase 9 work items (2026-12-06)

**Test evidence:** full suite **238 passed** (unit 91+ / integration 100+ / acceptance 35+), ruff clean. Phase 9 acceptance in `tests/acceptance/test_phase9_acceptance.py` (7 tests: statuses, evidence trail, CLI visibility, cost report, completion claim, four-format exporters, redaction-in-exports).

| Item | Status | Evidence |
|---|---|---|
| ReportingService (§14) | VERIFIED | one method per report: hierarchy, functionality, api, forms, business-logic, coverage, gaps, cost, evidence, engagement comparison |
| Coverage status commands | VERIFIED | `wde report show/export coverage` — status-derived completion (complete/partial), **never a percentage** (asserted: the string "100%" cannot appear) |
| Hierarchy export | VERIFIED | node tree + page rows with verification/scroll status |
| Functionality inventory | VERIFIED | every element with task-status or explicit disposition (AC1) |
| API inventory query/export | VERIFIED | delegates to build_inventory (Phase 7); `wde api-export` retained |
| Form inventory | VERIFIED | form fields with redacted validation rules + conditional dependencies |
| Workflow / business-logic export | VERIFIED | delegates to build_business_logic_inventory (Phase 8) |
| Task/blocker listing (gaps report, §14 R7) | VERIFIED | problem tasks, open audit findings, uncertain elements, unverified pages, role not_observed |
| Evidence listing | VERIFIED | manifest report + `wde evidence list` |
| LLM cost report (§12/AC4) | VERIFIED | by task/model/engagement; zero-usage engagements still produce the report |
| Engagement comparison (§14) | IMPLEMENTED | service + CLI `report compare` (covered by unit-level invocation; content assertions via coverage summaries) |
| JSON/CSV/HTML/XLSX exporters | VERIFIED | all four formats written and content-checked; JSON canonical |
| Redaction honored in exports (§6.6) | VERIFIED | recursive dict+list redaction; credentials never in exports (asserted) |
| Evidence-retention hook (D-016) | IMPLEMENTED | `wde evidence prune` command (store.prune tested in Phase 0); proxy/engagement-path note KI-011 unaffected |
| Pending/blocked visible from CLI (AC3) | VERIFIED | real-CLI subprocess invocation: completion partial + QUEUED + BLOCKED visible |
| Completion-claim guard (AC5) | VERIFIED | capped run ⇒ `partial`; no 100% claim constructible |

**Phase 9 acceptance criteria (plan.md §16):**
1. Every discovered functionality has a status — ✅ AC1
2. Every completed functionality has evidence — ✅ AC2 (audit trail per VERIFIED task)
3. Pending and blocked work is visible from the CLI — ✅ AC3
4. Every engagement produces an LLM usage and cost report — ✅ AC4 (incl. zero-usage engagements)
5. No unsupported 100% completion claim — ✅ AC5

## Phase 8 work items (2026-12-06)

**Test evidence:** full suite **231 passed** (unit 84+ / integration 100+ / acceptance 26+), ruff clean, two consecutive green runs (~10.5 min — the multi-role end-to-end runs 2 roles × full exploration + execution). Phase 8 acceptance in `tests/acceptance/test_phase8_acceptance.py` against a two-role engagement (employee + manager) on the fixture app extended with: manager-only approve control, nested asset API (`POST /api/v2/resource/{id}/assets`), multi-user login.

| Item | Status | Evidence |
|---|---|---|
| Multi-role contexts (§8) | VERIFIED | `_authenticate_roles`: ALL active roles authenticated, one context each; per-role exploration + execution (role-resolved dispatch by task.role_id) |
| Role comparison matrix (§8) | VERIFIED | `roles/comparison.py`: engagement-level role ledgers compared by identity_hash; `role_visibility` rows persisted (visible / not_observed — never "unauthorized"); manager-only control: manager=visible, other=not_observed |
| Workflow extraction (§7) | VERIFIED | `business_logic/inventory.py`: workflow map from persisted workflows + steps; page-surface frames record every action step |
| State transition mapping (§7) | VERIFIED | action-level transitions from step captures (classification + network evidence); business state names NOT inferred (documented boundary) |
| Business relationship mapping (§7) | VERIFIED | URL-structure candidates: POST nested under parameterized parent template; evidence observations linked; never invented without a parameterized parent |
| Business logic inventory export (§7) | VERIFIED | `build_business_logic_inventory` — JSON-serializable workflow map + transitions + relationship candidates |
| Role-scoped dedup (D-044) | VERIFIED | `op:role:identity` dedup keys — two roles never collide on one task |
| Evidence store factory wiring | VERIFIED | D-030 pattern applied in the orchestrator (Phase 7 leftover fixed: live session was passed instead of factory) |

**Phase 8 acceptance criteria (plan.md §16):**
1. Document observed workflows — ✅ AC1 (form workflows with steps in the §7 inventory)
2. Identify reachable state transitions — ✅ AC2 (action-level transitions with classification + network evidence)
3. Compare functionality across authorized roles — ✅ AC3 (manager-only approve: manager visible / other not_observed)
4. Maintain evidence for each relationship — ✅ AC4 (every candidate's evidence observations resolve to real rows)

## Phase 7 work items (2026-12-05)

**Test evidence:** full suite **222 passed** (unit 91 / integration 96 / acceptance 35), ruff clean, two consecutive green runs. Acceptance criteria verified in `tests/acceptance/test_phase7_acceptance.py` against the fixture's new versioned-resource API (`/api/v2/resource/{id}` GET/POST).

| Item | Status | Evidence |
|---|---|---|
| Request/response body parsing | VERIFIED (Phase 1) + refined | body sha256 on exchanges (variant hashing, D-023); evidence refs resolved via `store.get_by_ref` |
| Path parameter normalization (§6.7) | VERIFIED | `correlation/normalize.py`: numeric/UUID/hex/token placeholders; word segments untouched; query excluded; `requires_review` flag (14 unit tests) |
| UI→API correlation (§6.8) | VERIFIED | `correlation/correlator.py`: segment window, noise filter, baseline subtraction (poll excluded), token overlap, mutating-verb bonus; initiator recorded absent (KI-001); confidence inputs persisted |
| Endpoint dedup + variant preservation (§6.4, D-023) | VERIFIED | `(engagement, host, method, path_template)` unique; `(endpoint, role, body-hash)` observation unique — distinct variants preserved, identical re-executions increment count |
| Observations persisted with refs | VERIFIED | body refs → evidence store; statuses, confidence, attribution recorded; orchestrator wiring after every executed task (failures noted, never fatal) |
| API inventory export (§6.5/§14) | VERIFIED | `build_inventory` observed-facts-only (no inferred schema fields asserted) + `wde api-export` CLI command |
| Missing evidence reporting (AC4) | VERIFIED | none→VERIFIED; unknown-without-capture→NEEDS_REVIEW; required-without-capture→NEEDS_REVIEW |
| Multiple requests per action (AC1) | VERIFIED | resource GET action-attributed; poll baseline-excluded with lower confidence |

**Phase 7 acceptance criteria (plan.md §16):**
1. Multiple requests from one UI action captured AND correlated — ✅ AC1 (action vs baseline attribution)
2. API variants preserved — ✅ AC2 (distinct bodies distinct rows; identical collapse into observation_count)
3. Examples linked to workflows — ✅ AC3 (observation.task_id → task; body examples resolve via evidence refs)
4. Missing network evidence reported accurately — ✅ AC4 (all three disposition paths asserted)

## Phase 6 work items (2026-12-05)

**Test evidence:** full suite **206 passed** (unit 84 / integration 96 / acceptance 26), ruff clean, two consecutive green runs. Acceptance criteria verified in `tests/acceptance/test_phase6_acceptance.py` (controlled deliberately-omitted scenarios + certification gate) and `tests/integration/test_auditor.py` (5 auditor tests incl. visual-pass mock and no-false-positives).

| Item | Status | Evidence |
|---|---|---|
| Independent DOM inspection (H1) | VERIFIED | timed fresh rescan (dom-only) after auditor settle delay; fresh engine instance per audit (independent in-memory state) |
| Accessibility reconciliation (H1/H2) | VERIFIED | full multi-source scan vs ledger; **KI-014 refinement**: a11y name-matching now requires a plausible control element (structural ancestors excluded) — false positives on a stable surface eliminated |
| Scroll-state comparison (H1) | VERIFIED | bottom-of-document scan diffed against the ledger |
| Dynamic state comparison (H1) | VERIFIED | live mutation review pass; mutations observed → informational finding |
| Visual comparison (H1, secondary) | VERIFIED | vision callable → boxes → shared-extractor resolution (D-024); mock-tested omission detection |
| Missing element detection (H2/H3) | VERIFIED | controlled deliberate omission: 2 removed ledger entries both detected, tasks proposed (AC1+AC3) |
| Discrepancy tracking | VERIFIED | `audit_results` rows persisted (auditor_type/severity/discrepancy/resolution_status); findings deduped across passes with `detected_by` |
| Re-exploration workflow (H3) | VERIFIED | proposals → CoverageEngine.queue_auditor_proposals → QUEUED → executed by the orchestrator loop (bounded rounds) |
| Certification gate (AC2) | VERIFIED | `reconcile_page`: open audit findings ⇒ `certifiable: false`; resolving findings unblocks |
| Auditor independence discipline (TD-011) | VERIFIED | auditor proposals stay DISCOVERED; only the CoverageEngine queues (asserted) |
| Orchestrator integration | VERIFIED | audit rounds run after queue drain, bounded by `exploration.audit.max_rounds`; no false positives on the fully-explored stable surface (integration acceptance) |

**Phase 6 acceptance criteria (plan.md §16):**
1. Deliberately omitted elements detected by ≥1 independent method (controlled scenarios) — ✅ AC1
2. Unresolved discrepancies prevent certification — ✅ AC2
3. Auditor findings create new exploration tasks — ✅ AC3

## Phase 5 work items (2026-12-05)

**Test evidence:** full suite **198 passed** (unit 84 / integration 90 / acceptance 24), ruff clean, two consecutive green runs. Acceptance criteria verified in `tests/acceptance/test_phase4_acceptance.py` (orchestrator end-to-end on the grown fixture) plus `tests/integration/test_forms_explorer.py` (9 live form tests).

| Item | Status | Evidence |
|---|---|---|
| Form detection | VERIFIED | visible `<form>` discovery with struct-ctx identity (D-026); form-less surfaces limited (KI-021) |
| Field extraction (F4) | VERIFIED | name/label(4 strategies)/type/required/default/options per field |
| Validation discovery | VERIFIED | declared constraints (pattern/min/max/length/type) + browser validationMessage, captured without submitting (KI-020 for server-side) |
| Multi-stage forms (F5) | VERIFIED | wizard traversed Next→stage 2; stages recorded as workflow_steps + form_fields rows; wizard submit POST /api/workflow captured |
| Conditional fields (F4) | VERIFIED | select-option exercise + field-set diff: `wiz_type=vendor` → `vendor_rate` revealed and recorded on the controlling field, then reverted |
| Dependent dropdowns / autocomplete (F6) | VERIFIED | typeahead fill → revealed options captured (bounded 2 inputs) |
| File upload metadata (§6.2) | VERIFIED | executor `upload` op: generated in-memory payload set via set_input_files; metadata (field/file/size) recorded, content ours |
| Drag-and-drop (F9/D-014) | VERIFIED | dropzone dispatch (real multipart POST /api/upload captured) + sortable reorder via DataTransfer event dispatch (HTML5 DnD needs events, not mouse dragging) |
| Form state preservation (F5) | VERIFIED | stage-1 test values survive Next (asserted); type-aware values (D-041) |
| Orchestrator integration | VERIFIED | FormExplorer runs after initial exploration; revealed conditional fields rescan-enqueued; run returns to the initial route afterwards |
| Task ops updated | VERIFIED | file inputs now enqueue `upload` tasks (Phase 4 skip removed); dropzone/sortable enqueue dropzone/drag tasks |

**Phase 5 acceptance criteria (plan.md §16):**
1. Capture all reachable form steps — ✅ AC1 (wizard stage 1 + stage 2 recorded)
2. Record fields and validations — ✅ AC2 (required/type/min/max + validationMessage)
3. Identify conditional branches — ✅ AC3 (vendor → vendor_rate dependency recorded)
4. Capture requests generated by form interactions — ✅ AC4 (wizard submit POST /api/workflow; dropzone multipart POST /api/upload)

## Phase 4 work items (2026-12-05)

**Test evidence:** full suite **189 passed** (unit 78 / integration 85 / acceptance 26), ruff clean. Acceptance criteria verified in `tests/acceptance/test_phase4_acceptance.py` with **end-to-end orchestrator runs** against the fixture app (extended with: workflow modal with form + select + submit/cancel, tabbed panels, CSS-hover admin menu, delete control with DELETE API).

| Item | Status | Evidence |
|---|---|---|
| Exploration queue | VERIFIED | DB-backed queue (Phase 0) now fed by discovery: per-(role, identity, op) dedup keys, ensure_queued/ensure_not_applicable discipline (D-038) |
| Task state machine | VERIFIED | CoverageEngine as sole status writer; evidence gates per D-007 (none→VERIFIED, unknown-without-network→NEEDS_REVIEW, required-without-network→NEEDS_REVIEW, policy→BLOCKED, exception→FAILED→bounded retries) |
| Element interaction engine | VERIFIED | `exploration/executor.py`: click/fill/select/hover/focus with policy gate, network segments, CRUD classification from observed exchanges (F2: network evidence wins over labels) |
| Modal handling | VERIFIED | modal detected while open → surface scanned (nested discovery) → closed (labelled control then Escape); workflow frames pushed/popped |
| Dropdown exploration (F6) | VERIFIED | options enumerated and exercised (bounded 6), original value restored |
| Tab exploration | VERIFIED | role=tab activation switches panels; hidden-panel actions verified |
| Nested functionality (F3) | VERIFIED | modal controls discovered with path-replay prerequisites; nested tasks execute via prerequisite restoration (AC2) |
| Workflow stack | IMPLEMENTED | `exploration/workflow_stack.py`: modal/dropdown frames persisted to `workflows` + `workflow_steps` |
| Hover exploration (F8, D-014) | VERIFIED | hover candidates bounded to navigation surfaces (≤12/page); CSS-hover admin menu revealed and discovered |
| CRUD classification (F2) | VERIFIED | create/delete/update/read/search from observed method+path; label fallback |
| Path replay (D-015) | VERIFIED | `state/path_replay.py`: step recording with fingerprints; restore re-drives origin + steps; RESTORED/DRIFTED/UNRECOVERABLE outcomes |
| Checkpointing | VERIFIED | checkpoint per task with current_task_id |
| Orchestrator loop (§11) | VERIFIED | end-to-end run: bootstrap → auth → scroll-explore → enqueue → execute-all → complete; control flags (pause/stop), runtime + task caps |
| CLI run/pause/resume/stop/status | IMPLEMENTED | Typer commands wired to the orchestrator and control flags |
| Resume (I5/D-019) | VERIFIED | SUSPECT reconciliation on resume: verify-then-repeat (safe→re-queued, risky→NEEDS_REVIEW) (AC3) |
| PolicyGate (§9) | VERIFIED | profiles, external side effects, scope/denied patterns, risk suggestion (AI never authorizes) (AC-level: prod refusals tested at executor level) |

**Phase 4 acceptance criteria (plan.md §16):**
1. Explore all discovered safe controls — ✅ AC1 (full run: every task terminal)
2. Discover nested functionality — ✅ AC2 (modal surface + prerequisites)
3. Resume unfinished tasks — ✅ AC3 (SUSPECT reconciliation drains the queue)
4. Every task records an expected_network_evidence disposition — ✅ AC4
5. Never silently skip pending functionality — ✅ AC5 (terminal-or-dispositioned, incl. logout → NOT_APPLICABLE)

## Phase 3 work items (2026-12-05)

**Test evidence:** full suite **161 passed** (unit 68 / integration 70 / acceptance 23), ruff clean, two consecutive green runs. Acceptance criteria verified in `tests/acceptance/test_phase3_acceptance.py` against new fixture pages: `/long` (12 below-fold sections, nested scrollable div, 120-item virtualized list, IntersectionObserver lazy section, capped infinite feed, pagination controls) and `/stuck` (scroll-hijacking page).

| Item | Status | Evidence |
|---|---|---|
| Main document scrolling (G1) | VERIFIED | progressive scroll with 70% steps (overlapping regions), discovery rescan per step; below-fold controls detected (AC1) |
| Nested scroll containers (G2) | VERIFIED | computed-overflow detection with instrumentation markers for exact relocation; per-container exploration record (identity, iterations, status, new elements); inner-scroll + virtualized containers both explored (AC2) |
| Lazy loading / dynamic content (G3) | VERIFIED | IntersectionObserver section and capped infinite feed discovered (AC3); stabilization rounds run at the bottom (D-035) |
| Virtualized lists (G3) | VERIFIED | 120-item virtualized list: only ~12 in DOM at any instant; union across scroll positions collected all 120 (fixture-verified live) |
| Dynamic content monitoring | VERIFIED | growth-aware loop: feed appends extend the document; loop continues until the bottom stabilizes |
| Pagination detection | VERIFIED | conservative matcher (rel=next/prev, pager aria-labels, pager text); 4 paginators detected on /long, non-pagers excluded (unit + integration) |
| Scroll-state tracking (G4) | VERIFIED | `pages.scroll_status` persisted via HierarchyBuilder; `exhausted` (bottom+stabilized, incl. unscrollable), `limited` (cap hit, reason recorded), `partial` (scroll stalled) — all three live-tested (AC4) |
| Cost discipline | VERIFIED | per-step DOM-only scans; one full multi-source scan at the final position (D-035) |

**Phase 3 acceptance criteria (plan.md §16):**
1. Detect controls below the initial viewport — ✅ AC1
2. Detect nested scrollable content — ✅ AC2 (with per-container records)
3. Discover dynamically loaded content — ✅ AC3 (lazy + infinite + virtualized)
4. Report incomplete or exhausted scrolling accurately — ✅ AC4 (exhausted / limited / partial all exercised live)

## Phase 2 work items (2026-12-05)

**Test evidence:** full suite **139 passed** (unit 60 / integration 61 / acceptance 18), ruff clean, two consecutive green runs. Acceptance criteria verified in `tests/acceptance/test_phase2_acceptance.py` against the fixture app extended with custom (`div`/`span`) controls, a dynamically-inserted control, an a11y-only `<summary>` disclosure, and a contenteditable editor.

| Item | Status | Evidence |
|---|---|---|
| DOM scanner (C1) | VERIFIED | `discovery/sources.py` DomScanner: broad selector incl. `[role]`, `[tabindex]`, `summary`; ordinary + custom elements detected (AC1) |
| Accessibility scanner (C2, KI-002) | VERIFIED | CDP `Accessibility.getFullAXTree` candidate enumeration + one-round-trip resolution (D-033); `<summary>` found as a11y-only (DOM selectors miss it); `<div role=slider>` corroborated by both sources |
| Interactive element classification | IMPLEMENTED | element records carry tag/role/aria/text metadata; CRUD classification is Phase 4 (needs observed behaviour) |
| Visual discovery interface (C3, D-024) | VERIFIED | `discovery/visual.py`: vision callable → screenshot → boxes → `elementFromPoint` via the shared extractor; merged source for a matched element; background box → UNCERTAIN, never merged/clicked |
| Event instrumentation (C4) | VERIFIED | capture-phase listeners (click/change/submit/keydown), init-script survival across navigation; click corroboration adds the `event` source |
| MutationObserver (C5, D-020) | VERIFIED | debounce + per-page rescan budget + change-signature dedup; inserted control detected (AC2); budget exhaustion blocks further rescans (tested) |
| Element deduplication (C6) | VERIFIED | `discovery/reconcile.py` + unified `element_key` (D-034): multi-source merge into one element; same-hash/different-structure surfaced as UNCERTAIN collision, never merged |
| ElementRegistry | VERIFIED | identity-preserving upserts against `(page_id, role_id, identity_hash)`: rescan → same row ids, sources merge, zero duplicates; collision recorded as uncertain |
| Hierarchy builder (Module D slice) | VERIFIED | application root + page nodes find-or-create; new state on same route → new page row, same node; SPA fragment routes distinct |
| Element identity across rescans | VERIFIED | same identity hashes + same DB row ids across rescans (AC4) |
| Page state fingerprint (D-032, deferred from Phase 0) | VERIFIED | `identity/state.py`: route(path+fragment) + sorted element identity set; surface change → new state, reload → same state, navigation → new state |
| Page summary (DOM_SUMMARIZATION_SCHEMA) | VERIFIED | bounded at 200 elements with visible `omitted_count` and section list |

**Phase 2 acceptance criteria (plan.md §16):**
1. Detect ordinary and custom interactive elements — ✅ AC1
2. Detect newly inserted controls — ✅ AC2 (mutation-triggered rescan)
3. Identify elements across different discovery sources — ✅ AC3 (dom+a11y merged; a11y-only; event corroboration)
4. Preserve element identity across rescans — ✅ AC4 (in-memory hashes and DB row ids)

## Phase 1 work items (2026-12-04)

**Test evidence:** full suite **102 passed** (unit 47, integration 38, acceptance 17), ruff clean, three consecutive green runs. Phase 1 acceptance criteria verified in `tests/acceptance/test_phase1_acceptance.py` against the new authenticated application fixture (`tests/fixtures/app/server.py`: form login, cookie sessions, JSON/urlencoded/multipart APIs, background poll noise, iframe, popup, dialog, download, session expiry).

| Item | Status | Evidence |
|---|---|---|
| Playwright browser lifecycle | VERIFIED | `browser/driver.py`: launch (proxy wired), per-role contexts, storageState, HAR recording, shutdown; live navigation |
| Authentication | VERIFIED | `authentication/authenticator.py` — explicit selectors (TD-008), success indicator, visible failure; D-028 credential convention; 5 tests incl. failed login + missing secrets |
| Session handling | VERIFIED | storageState save/restore (AC5); session guardian `check_response`/`handle` with auto-reauth and pause paths; `session_events` persisted |
| Tabs and popups | VERIFIED | `browser/observability.py` PageObserver: `context.on("page")` registry, popup classification, per-page navigation/dialog/download ledgers |
| Frames and iframes | VERIFIED | frame URL set incl. embedded iframe page |
| Dialogs | VERIFIED | configurable accept/dismiss policy, recorded type/message/action; page keeps flowing |
| Screenshots | VERIFIED | PNG capture (Phase 0 + Phase 1 tests) |
| Downloads | VERIFIED | download events recorded and saved to the configured directory |
| Browser recovery | VERIFIED | `recover()` restarts the browser, rebinding ContextHandles **in place**, preserving per-role storageState; navigation retries once after recovery |
| Navigation monitoring | VERIFIED | main-frame navigations + SPA-observable frame URLs recorded |
| Request/response capture | VERIFIED | `network/recorder.py`: method, URL, redacted headers, bodies, status, redacted response headers, timing, resource type, frame, classification; background noise captured |
| Body handling | VERIFIED | JSON and urlencoded bodies preserved and redacted (sensitive keys masked); size caps with truncation flags; bodies persisted to evidence store for xhr/fetch/document |
| Traffic classification | VERIFIED | `network/filters.py`: static by extension/resource-type, third-party by host (port/scheme normalized), first-party default; inventory-exclusion semantics |
| HAR export | VERIFIED | `record_har_path` per context; HAR written on close with login + API entries |
| Proxy support | VERIFIED (Phase 10) | launch wiring from `browser.proxy` config + `tests/acceptance/test_proxy_verification.py`: GET/POST/sub-resources traverse a recording forward proxy; TLS interception (CONNECT) still unverified against a real Burp upstream |
| Rate limiting / load throttling | VERIFIED | rate limiter wraps navigation at the driver boundary; disableable; pacing asserted |

**Phase 1 acceptance criteria (plan.md §16):**
1. Browser can authenticate to a test application — ✅ AC1
2. Requests and responses are captured — ✅ AC2
3. JSON and form request bodies are preserved — ✅ AC3
4. Sensitive data is redacted in ordinary logs — ✅ AC4 (headers + bodies + defensive JSONL re-redaction)
5. Browser state can be restored — ✅ AC5 (storageState → fresh context reaches the workspace)

## Phase 0 work items

| Item | Status | Evidence |
|---|---|---|
| Architecture review | VERIFIED | `ARCHITECTURE_REVIEW.md`, approved 2026-12-04 |
| Spec corrections v1→v2 + approved amendments | VERIFIED | 28 + 25 edits applied; `docs/DECISIONS_LOG.md` D-001…D-024 |
| Finalized architecture + DB design approved | VERIFIED | `docs/SYSTEM_ARCHITECTURE.md`, `docs/08_database_design.md`; D-025 Approved |
| Decision log | VERIFIED | append-only log maintained every phase: D-001…D-049 (last: D-049 AI-in-the-loop) |
| Project structure + environment | VERIFIED | `pyproject.toml`, `src/wde/` packages, venv on Python 3.13.9, pinned deps installed, Chromium installed |
| Configuration management | VERIFIED | `src/wde/engagement/config.py` — YAML/JSON, `${VAR}` interpolation, secret references, extra=forbid; 10 unit tests |
| Logging with redaction | VERIFIED | `src/wde/logging_setup.py` — pattern redaction + crash-safe stdout logger; 3 unit tests |
| Error handling | IMPLEMENTED | `src/wde/errors.py` typed hierarchy (ConfigError…IdentityError) |
| Database + migrations | VERIFIED | 22 tables, 54 FKs via Alembic `0001` (hand-written, dependency-ordered, cyclic FKs as ALTERs); PostgreSQL 15 Docker |
| State management | VERIFIED | `src/wde/state/repository.py` — engagements/roles/tasks with audited transitions (TD-011), SKIP LOCKED queue (TD-002), dedup keys, usage ledger |
| Checkpoint infrastructure | VERIFIED | `src/wde/state/checkpoints.py` + `CheckpointRepository`; resume-context ordering with UUIDv7 tie-break |
| Evidence store | VERIFIED | content-addressed, dedup, integrity rehash, prune-keep-manifest; 4 tests |
| Engagement manager | VERIFIED | create/validate/list/show, authorization enforcement, per-engagement config snapshots |
| Browser abstraction | VERIFIED | `BrowserDriver` protocol + `ChromiumDriver` (launch/context/navigate/screenshot/storageState) + rate limiter; live selftest passed |
| AI provider abstraction | VERIFIED | `LLMAdapter` + Anthropic/OpenAI-compatible backends over httpx (TD-005), structured output with repair (TD-006), retries, `CostController` budget pause (D-008); 11 tests |
| CLI foundation | VERIFIED | `wde engagement create/list/show/validate`, `db upgrade`, `selftest browser`, `spike identity`, `version` |
| Element identity spike | VERIFIED | 3 schemes vs fixture; **`struct-ctx` selected** (D-026); reports in `docs/spike/` |
| DOM summarization schema | VERIFIED | `docs/DOM_SUMMARIZATION_SCHEMA.md`; enforced by `build_page_summary` (bounded 200 + omitted_count, tested) |
| Master requirements | VERIFIED | `docs/MASTER_REQUIREMENTS.md`; requirement traceability table below |
| Testing framework | VERIFIED | pytest + pytest-asyncio, Docker Postgres, fixture app server; 60 tests |

## Phase 0 open items (reported, not silently skipped)

| Item | Status | Note |
|---|---|---|
| Page state fingerprint design (`pages.state_fingerprint` algorithm) | CLOSED (Phase 2, D-032) | state = route (path+fragment) + DOM-sourced identity set; validated in `tests/unit/test_state_fingerprint.py` + integration; scan-mode normalization added in Phase 10 (D-046) and refined to DOM-source identities post-roadmap (D-048). |
| mypy static typing | CLOSED (Phase 10) | mypy configured and enforced: `mypy src/wde` → 0 errors across 73 files (was 98 errors at first run in Phase 10; all fixed, no `# type: ignore` suppressions added). |
| `wde run` / pause / resume CLI commands | CLOSED (Phase 4) | `wde run/pause/resume/stop/status` wired to the orchestrator and control flags; `wde converge` added post-roadmap (D-049). |
| Spike validated against real-world framework apps | DEFERRED by design | Fixture validation satisfies the Phase 0 criterion; real-app identity validation is part of Phase 2 acceptance (KI-004 keeps identity probabilistic permanently). |

## Discovery problem traceability (plan.md §2, P01–P18)

| Req | Problem | Mechanism | Status |
|---|---|---|---|
| P01 | bundle.js reliance | UI-first discovery (C1–C3) | Designed (Phase 2) |
| P02 | high-level modules only | Recursive planner + hierarchy builder + queue | Designed (Phase 2/4) |
| P03 | nested functionality | Workflow stack + mutation rescan | Designed (Phase 4) |
| P04 | same-page skips | Element ledger + reconciliation gate | Designed (Phase 4/6) |
| P05 | missed elements | Auditor + multi-source discovery | Designed (Phase 6) |
| P06 | viewport-only | Scrolling engine (Module G) | Designed (Phase 3) |
| P07 | dynamic controls | Rescan coalescing (D-020) + dynamic content | Designed (Phase 3) |
| P08 | first-step forms | Multi-stage workflow state (F5) | Designed (Phase 5) |
| P09 | conditional functionality | Field dependency exploration (F4) | Designed (Phase 5) |
| P10 | progress loss | Checkpoints + DB-backed queue (D-009) | **Infrastructure VERIFIED** (Phase 0); loop wiring Phase 4 |
| P11 | requests without context | Correlation algorithm (§6.8) | Designed (Phase 7) |
| P12 | missing bodies | Capture + filesystem evidence (D-005) | Capture design Phase 1; storage VERIFIED (Phase 0) |
| P13 | false completion | Evidence gates + coverage metrics | Designed (Phase 4/9) |
| P14 | repeated actions | identity_hash + uniqueness constraints | **Identity scheme VERIFIED** (D-026); constraints in schema VERIFIED |
| P15 | roles | Separate contexts + role_visibility (RF-1) | Schema VERIFIED (Phase 0); runtime Phase 8 |
| P16 | silent failure | BLOCKED/FAILED states + failure recording | State machine VERIFIED (Phase 0) |
| P17 | destructive actions | Execution profiles + side-effects policy (D-002/D-003) | Config VERIFIED (Phase 0); PolicyGate Phase 4 |
| P18 | business logic | Workflow/state extraction (§7) | Designed (Phase 8) |

## Approved gap implementations (review §5)

| Gap | Mechanism | Status |
|---|---|---|
| G1/G13 hover, focus, context menus (F8) | Module F | Designed (Phase 4) |
| G2 drag-and-drop (F9) | Module F | Designed (Phase 5) |
| G3 keyboard surfaces | opt-in flag | **IMPLEMENTED** (Phase 10 — `exploration.keyboard_exploration`, `key_sweep` op; flag-producer gap closed, see Phase 10 section) |
| G4 capture filters | network/filters.py | Designed (Phase 1) |
| G5 path replay | state/path_replay.py | Schema+paths table VERIFIED; engine Phase 4 |
| G6 session guardian | browser/session_guardian.py | Designed (Phase 1) |
| G7 evidence retention | EvidenceStore.prune | **VERIFIED** (Phase 0) |
| G8 evidence integrity | manifest + rehash | **VERIFIED** (Phase 0) |
| G9 prerequisite orchestration | F10 | Designed (Phase 4/5) |
| G10 authorization acknowledgment | manager validation | **VERIFIED** (Phase 0) |
| G11 two-phase execution | intent records | **VERIFIED** (Phase 0, repository level) |
| G12 rescan controls | config schema | Config VERIFIED; runtime Phase 3 |

## Documentation set

`CLAUDE.md`, `plan.md`, `ARCHITECTURE_REVIEW.md`, `docs/DECISIONS_LOG.md`, `docs/IMPLEMENTATION_STATUS.md`, `docs/CURRENT_TASK.md`, `docs/KNOWN_ISSUES.md`, `docs/SYSTEM_ARCHITECTURE.md`, `docs/08_database_design.md`, `docs/MASTER_REQUIREMENTS.md`, `docs/DOM_SUMMARIZATION_SCHEMA.md`, `docs/spike/identity_spike_report.md` (+ JSON), `README.md`.
