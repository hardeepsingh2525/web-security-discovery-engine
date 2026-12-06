# System Architecture — web-discovery-engine

**Status:** PENDING APPROVAL — no implementation has started.
**Date:** 2026-12-04
**Inputs:** `plan.md` (approved spec), `ARCHITECTURE_REVIEW.md` (approved 2026-12-04), `docs/DECISIONS_LOG.md` (D-001…D-024).
**On approval:** this document and `docs/08_database_design.md` become authoritative alongside `plan.md` (§21 context rules).

---

## 1. Requirements coverage

Every capability the architecture must support, and where it is realized.

| Requirement | Realized by |
|---|---|
| CLI-based execution | Typer CLI (§3), DB control flags + signals (§3.3) |
| YAML/JSON configuration | Pydantic v2 config model + engagement file schema (§10) |
| LLM provider independence | `LLMAdapter` protocol + HTTP backends, per-role models (§8) |
| Browser abstraction | `BrowserDriver` protocol, Chromium+CDP first (§9) |
| Recursive UI discovery | DiscoveryEngine + ElementRegistry + task queue feedback loop (§5.9) |
| API intelligence | NetworkRecorder + Correlator + endpoint/observation schema (§5.13–5.14) |
| Independent auditing | Auditor component, deterministic-first (§5.17) |
| Cost management | CostController + llm_usage ledger + budget pause (§5.18, §13.3) |
| Resumable engagements | DB as integration bus, checkpoints, path replay, two-phase intents (§11) |
| Evidence integrity | Content-addressed evidence store + manifest (§5.15, DB doc §9) |
| Safety policies | PolicyGate evaluated at execution layer, not prompts (§13.1) |

---

## 2. Architectural style

**Modular monolith, one process per running engagement, PostgreSQL as the integration bus.**

- All components are in-process Python services behind Protocol interfaces.
- Components never share memory state for anything that must survive a crash; all durable state flows through PostgreSQL or the evidence store.
- Any component can crash independently: the process dies, `resume` reloads state from the database, and path replay rebuilds browser position. This is the entire resumability strategy and it is why there is no in-memory queue, cache, or scheduler state of record.
- No message broker, no microservices (D-009, Rule 7).

---

## 3. Runtime model

### 3.1 Process

One asyncio process per engagement run: `discovery-engine run <engagement>`.

- Single event loop. Browser I/O (Playwright async), database I/O (asyncpg), and LLM I/O (httpx) are all async.
- CPU-bound work (hashing large evidence files, response parsing) is offloaded with `asyncio.to_thread`.
- Concurrency inside a run: **one browser action at a time per role** (rate limiter enforces `max_concurrent_actions`, default 1). Network capture, mutation watching, and evidence writing run concurrently with actions — they are I/O-bound observers, not actors.

### 3.2 CLI commands (Phase 0–1 scope, per §19 operator workflow)

```
discovery-engine engagement create  --file engagement.yaml   # validate + persist, refuses without authorization ack
discovery-engine engagement list | show <id>
discovery-engine run <id>                                    # start (foreground)
discovery-engine pause <id> | resume <id> | stop <id> [--force]
discovery-engine status <id>                                 # tasks by state, pages, cost so far
discovery-engine tasks list <id> [--status ...] | approve <task_id>
# Phase 9 adds: report / export / evidence / hierarchy / api commands
```

### 3.3 Control flow: pause / resume / stop

Control is **database-first**: `engagements.control_state` (`RUNNING | PAUSE_REQUESTED | STOP_REQUESTED | PAUSED | STOPPED`). The orchestrator polls it at task boundaries.

- **pause** → CLI sets `PAUSE_REQUESTED` → orchestrator finishes (or safely aborts) the current task at the next safe point, writes a checkpoint, closes the browser, sets `PAUSED`.
- **stop** → same as pause but terminal. `--force` escalates SIGTERM → SIGKILL after a grace period; state recovery relies on checkpoints and the two-phase protocol.
- **resume** → CLI sets `RUNNING`, starts a process: reload config, re-authenticate roles (SessionGuardian), reconcile SUSPECT/IN_PROGRESS tasks, path-replay to the interrupted location, continue the loop.
- SIGINT/SIGTERM handlers perform the same safe-point shutdown for Ctrl-C.

Reasoning: DB flags work across terminals, machines and process loss; signals alone do not.

### 3.4 The FastAPI service layer

The service layer is **framework-agnostic Python**. The CLI imports services directly, in-process. A thin FastAPI app (`api/app.py`) mounts the same services but **no HTTP server runs by default** in v1. It exists so a future dashboard or remote control has a ready, non-rewritten surface (D-001). Nothing in the engine depends on HTTP.

### 3.5 Future MCP integration (recorded constraint, deliberately not built)

An MCP server is a **future third adapter** alongside the CLI and the FastAPI wrapper (TD-004, NFR-8). Implementers must compose existing services (`EngagementManager`, `Orchestrator`, `CoverageEngine`, the Phase 9 reporting service) — never engine internals and never a reimplementation. The CLI already demonstrates the required pattern: parse → call service → format, zero business logic.

Binding constraints for that adapter, whenever it is built:

- **PolicyGate is the non-bypassable authorization point.** AI-assistant callers pass through the same config-driven gate as the CLI (§9); no MCP tool may authorize an operation the engagement configuration forbids, and risk suggestion never authorizes (D-002/D-003).
- **Long-running engagements** are managed through the engagement control state (TD-003): an MCP tool starts a run as a background asyncio task and exposes `status` / `pause` / `resume` / `stop` through the same database flags the CLI uses — no second control mechanism.
- Service returns must remain JSON-friendly (dataclasses/dicts) — they already are; keep it that way in future phases.
- **Implementation trigger:** after Phase 9 (reporting/exports exist — the capabilities worth exposing) or on the first real MCP consumer, whichever comes first (D-040). Building earlier violates Rule 7.

---

## 4. Layers and package map

```
CLI (typer)                       src/cli/
Service layer (plain Python)      src/engagement/ src/orchestrator.py
Domain engines                    src/discovery/ src/exploration/ src/forms/ src/scrolling/
                                  src/network/ src/correlation/ src/hierarchy/
                                  src/auditor/ src/coverage/ src/business_logic/
Infrastructure adapters           src/browser/ src/ai/ src/state/ src/evidence/ src/reporting/
Cross-cutting                     src/instrumentation/ src/authentication/
Interfaces (Protocols + DTOs)     src/interfaces/
```

Dependency rule: layers depend downward only — CLI → services → engines → adapters/interfaces. Engines never import the CLI; adapters never import engines. Interfaces carry no behavior.

---

## 5. Component specifications

Format: **Responsibility / Interface / Owns / Calls / Notes.** All interfaces are `Protocol` classes in `src/interfaces/`; only signatures shown.

### 5.1 EngagementManager — `src/engagement/manager.py`
- **Responsibility:** create, validate and load engagements; refuse to start without an authorization acknowledgment; resolve secret references into credentials at runtime (never logged, never prompted).
- **Interface:** `create(spec_file) -> Engagement`, `load(id) -> LoadedEngagement`, `validate(spec) -> list[ValidationIssue]`.
- **Owns:** engagement lifecycle status; configuration compilation into an immutable `EngagementConfig`.

### 5.2 ConfigService — `src/engagement/config.py`
- **Responsibility:** Pydantic v2 model of the full engagement schema (§10); YAML/JSON loading with `${VAR}` secret interpolation; per-model price table (D-008, D-018).
- **Owns:** the single source of parsed configuration. Engines receive typed slices, never raw dicts.

### 5.3 Orchestrator — `src/orchestrator.py`
- **Responsibility:** the §11 loop. Dispatch tasks, enforce budget and control flags, coordinate per-task pipeline (§12), drive checkpoint cadence, reconcile SUSPECT tasks on resume.
- **Interface:** `run(engagement_id)`, `resume(engagement_id)`.
- **Owns:** nothing durable. It reads control state, delegates everything else.
- **Note:** the orchestrator is the only component that dispatches tasks; it never edits task status directly — it asks the CoverageEngine.

### 5.4 TaskScheduler — `src/state/scheduler.py`
- **Responsibility:** deterministic next-task selection.
- **Interface:** `next_task(engagement_id) -> TaskRecord | None` — `SELECT … WHERE execution_status='QUEUED' ORDER BY priority, created_at FOR UPDATE SKIP LOCKED`.
- **Owns:** nothing; a query discipline over the queue.
- **Reasoning:** `SKIP LOCKED` makes the query safe if Phase 10 ever adds a second worker process, with zero cost today (D-009, D-021).

### 5.5 Planner — `src/planner/planner.py`
- **Responsibility:** produce an `ExecutionPlan` for a task: steps, target element resolution strategy, risk suggestion, prerequisites. LLM role `planner` (D-018); deterministic fallback for simple tasks (Rule 5: LLM only when genuinely needed).
- **Interface:** `plan(task, page_summary) -> ExecutionPlan`.
- **Calls:** TaskRepository (may *propose* new tasks — insert as DISCOVERED; never reorder/remove, D-021).
- **Owns:** nothing durable.

### 5.6 BrowserController — `src/browser/controller.py`
- **Responsibility:** Playwright lifecycle behind the `BrowserDriver` protocol (§9); per-role contexts with storageState; navigation, frames, popups, dialogs, downloads; screenshots; rate-limited action execution.
- **Interface:** `start(cfg)`, `context_for(role) -> ContextHandle`, `execute(op: BrowserOp) -> BrowserOpResult` (the rate limiter wraps every op), `shutdown()`.
- **Owns:** live browser resources only; persisted session state goes to the evidence store via `roles.session_state_ref`.

### 5.7 SessionGuardian — `src/browser/session_guardian.py`
- **Responsibility:** detect session loss (configurable response-status and URL matchers, e.g. 401/403, login-page redirect fingerprint); re-authenticate within scope (D-012); record `session_events`; pause on MFA detection (D-011).
- **Interface:** `check(page, last_responses) -> SessionVerdict` (`OK | REAUTHING | PAUSE_REQUIRED`).
- **Owns:** nothing; emits events, asks Authenticator.

### 5.8 Authenticator — `src/authentication/`
- **Responsibility:** v1 credentials-form login (D-011). Selectors are **explicit in the engagement config** (username/password/submit + success indicator). An LLM-assisted login-form finder is a flagged experimental fallback, off by default.
- **Reasoning:** login is the one place a wrong click is guaranteed useless; explicit selectors keep bootstrap deterministic and debuggable. Auto-discovery moves to a later phase after the discovery engine exists.
- **Interface:** `login(context, role) -> AuthResult`, `restore(context, role) -> bool` (storageState).

### 5.9 DiscoveryEngine — `src/discovery/`
- **Responsibility:** find everything that might be interactive (C1–C5), reconcile into a deduplicated element inventory, never interact.
- **Sources (each behind one interface, `ElementSource`):** `DomScanner`, `A11yScanner` (CDP full a11y tree, KI-002), `VisualScanner` (vision LLM → coordinates → `elementFromPoint` verification, D-024), `EventInstrumentor` (init-script injection, per-frame), `MutationWatcher` (debounced, budgeted — D-020).
- **Interface:** `scan(page_ctx) -> DiscoveryResult`; `reconcile(sources) -> list[DiscoveredElement]`.
- **ElementRegistry** (`discovery/registry.py`): identity hashing (scheme from the Phase 0 spike), upsert with uniqueness constraint handling; a constraint collision means "already known" — updated `last_seen_at`, `discovery_sources`, never a duplicate row (D-004, KI-004).
- **Owns:** the in-memory page element set during a scan; durable elements go through the repository.

### 5.10 ScrollingEngine — `src/scrolling/`
- **Responsibility:** Module G — progressive main-document scrolling with overlapping regions, nested scroll-container discovery (computed overflow + scroll dimensions), lazy-load stabilization passes, per-page budget. Emits scroll-state records consumed by discovery and the auditor (G4 page certification input).

### 5.11 FormExplorer — `src/forms/`
- **Responsibility:** F4/F5 — field extraction, mandatory/optional inference from validation probing, conditional-field discovery by controlled selection changes, multi-step workflow state with per-step capture, dependent dropdowns opened before option enumeration (F6).
- **Interface:** `explore(workflow_ctx, form_el) -> FormRecord`; `probe_conditionals(form, field, value) -> FieldDelta`.
- **Owns:** in-flight form state; persists via WorkflowRepository.

### 5.12 PathReplay — `src/state/path_replay.py`
- **Responsibility:** the restoration mechanism (D-015). Every executed navigation/action appends a `PathStep` to the active `navigation_paths` row. `restore()` re-drives steps (in-session back-navigation first, then full replay), verifies arrival by `state_fingerprint` match (with tolerance), and reports `RESTORED | DRIFTED | UNRECOVERABLE`. Unrecoverable → task becomes UNCERTAIN/BLOCKED via CoverageEngine, never silent (§11).
- **Interface:** `begin(ctx) -> PathHandle`, `record(step)`, `restore(path_id, upto) -> RestoreResult`.
- **Owns:** navigation_paths rows.

### 5.13 NetworkRecorder — `src/network/recorder.py`
- **Responsibility:** primary capture via Playwright request/response events; **mandatory raw CDP session per page for initiator chains** (KI-001); per-action recording segments (`recording_id` stamped on each event between action-start and quiescence); size caps (D-013); bodies written content-addressed to the evidence store; static/third-party classification via `network/filters.py` (rule set: content-type, file extension, configured third-party host patterns; deterministic, configurable, unclassified stays in inventory — D-013).
- **Interface:** `attach(context, role)`, `begin_segment(action_ctx) -> RecordingSegment`, `end_segment() -> SegmentSummary`.
- **Owns:** recording segments in flight; durable requests/observations go through the repository after correlation.

### 5.14 Correlator — `src/correlation/`
- **Responsibility:** §6.8 algorithm — baseline subtraction, quiescence detection, initiator confirmation, confidence scoring; unattributed requests stay unattributed. Path normalization (§6.7) collapses ID segments into `path_template`; uncertain normalizations flagged for review. Writes `api_endpoints` + `api_observations` with correlation metadata.
- **Interface:** `correlate(segment, baseline) -> list[CorrelationResult]`, `normalize(url) -> PathTemplate`.

### 5.15 EvidenceStore — `src/evidence/store.py`
- **Responsibility:** content-addressed blob storage (path = `evidence/<engagement>/<aa>/<sha256>`), sha256 + size recorded in `evidence` rows (the manifest, G8); retention policy (D-016): keep-all while engagement open, prune screenshots/bodies for VERIFIED work after final export, manifests always retained; integrity verification = on-demand rehash against the manifest.
- **Interface:** `put(engagement_id, kind, bytes, meta) -> EvidenceRef`, `get(ref)`, `verify(engagement_id) -> IntegrityReport`, `prune(engagement_id, policy)`.
- **Owns:** files + manifest rows. Directory permissions 0700.

### 5.16 HierarchyBuilder — `src/hierarchy/builder.py`
- **Responsibility:** turn discovered evidence into the application node tree (Module D); parent-child links from navigation context; module naming assisted by the classifier LLM **only from observed evidence** — no invention (§Module D rule).

### 5.17 Auditor — `src/auditor/`
- **Responsibility:** H1–H3. Deterministic-first reconciliation: fresh DOM scan under different timing, a11y scan, scroll-state comparison, mutation history review; visual pass via vision LLM as secondary (KI-005). Any discrepancy → `audit_results` row + a new DISCOVERED task. **Cannot** modify task statuses (D-021) — only the CoverageEngine can, and only it reads auditor output to re-open pages.

### 5.18 CostController — `src/ai/cost.py`
- **Responsibility:** every LLMAdapter call passes through it: estimate cost from the configured price table, write `llm_usage`, compare engagement spend against `budget_cap_usd`; at cap → set control state `PAUSE_REQUESTED` with a cost-blocker reason (D-008). Cache hits (§8.3) are recorded with zero cost.

### 5.19 CoverageEngine — `src/coverage/engine.py`
- **Responsibility:** the **only** writer of task/page/workflow status. Implements the state machine (DB doc §8), I3 evidence requirements incl. `expected_network_evidence` (D-007), I4 page reconciliation gate, I5 two-phase protocol: intent rows before execution, SUSPECT on resume-unfinished, verify-then-repeat (D-019). Computes §12 metrics.
- **Interface:** `apply(task, outcome: TaskOutcome) -> TaskStatus`, `reconcile_page(page_id) -> PageVerdict`, `verify_intent(task_id) -> IntentVerdict`, `metrics(engagement_id) -> CoverageMetrics`.
- **Reasoning:** centralizing transitions here is what makes "the LLM never certifies its own work" (§18.16) mechanically true — there is no other code path.

### 5.20 ReportingService — `src/reporting/` (Phase 9)
- JSON canonical; CSV (stdlib), XLSX (openpyxl), HTML (jinja2) exporters reading the repository; redaction applied at export (§6.6).

### 5.21 Repository layer — `src/state/`
- `repository.py` (tasks, elements, pages), `workflow_repo.py`, `network_repo.py`, `evidence_repo.py`, `config_repo.py`. All SQL lives here (SQLAlchemy 2.0 async). Status transitions route through CoverageEngine-only methods; `task_events` rows are written automatically on every transition with actor=`coverage_engine` (TD-011).

---

## 6. Communication and data contracts

- **In-process async calls** — no bus, no HTTP between components.
- **Contracts** are Pydantic v2 models in `src/interfaces/models.py`: `EngagementConfig`, `DiscoveredElement`, `PageState`, `ExecutionPlan`, `BrowserOp/BrowserOpResult`, `RecordingSegment/SegmentSummary`, `CorrelationResult`, `PathStep/RestoreResult`, `TaskOutcome`, `LLMResult`, `EvidenceRef`, `SessionVerdict`.
- **Observer feeds:** MutationWatcher and network events push into bounded `asyncio.Queue`s; the orchestrator consumes at safe points (post-action, post-scroll, debounced). Overflow policy: drop-and-record (a missed mutation is recoverable by the next scan; a blocked pipeline is not).
- **Serialization boundary:** the database stores JSONB for flexible payloads (selectors, headers, fingerprints) typed at the repository edge.

---

## 7. Technology stack (finalized)

| Concern | Choice | Reasoning |
|---|---|---|
| Language | Python 3.11+ | asyncio maturity, TaskGroup, team-standard |
| CLI | Typer + Rich | typed commands per §19; readable output |
| Config | Pydantic v2 + PyYAML | validation at engagement creation; YAML/JSON both parse to the same model |
| Browser | Playwright (pinned minor) + raw CDP sessions | spec decision; CDP required for initiator + full a11y tree (KI-001/002) |
| Database | PostgreSQL 15+, SQLAlchemy 2.0 async, asyncpg | D-010; JSONB, partial indexes, `SKIP LOCKED` |
| Migrations | Alembic | standard; migrations are the schema's source of truth in code |
| Logging | structlog | JSON logs, redaction as processors (§6.6) |
| LLM HTTP | httpx (async) | provider-agnostic, no SDK lock-in (TD-005) |
| Retries | tenacity | backoff for LLM/DB/network |
| Exports | stdlib csv, openpyxl, jinja2 | §14 formats without pandas weight |
| JSON | orjson | fast (de)serialization of captures |
| Tests | pytest, pytest-asyncio | + Dockerized Postgres (TD-016) |

Pinning policy: exact pins in `pyproject.toml`; Playwright browser build pinned via `playwright install <version>`; Dependabot-style bump reviews, never silent majors.

---

## 8. LLM provider independence (D-018)

### 8.1 Adapter

```python
class LLMAdapter(Protocol):
    async def complete(self, role: LLMRole, messages: list[Message],
                       *, schema: type[BaseModel] | None = None,
                       max_tokens: int | None = None) -> LLMResult: ...
    async def vision(self, role: LLMRole, prompt: str, image: EvidenceRef,
                     *, schema: type[BaseModel] | None = None) -> LLMResult: ...
```

- `LLMRole` ∈ `planner | classifier | vision | auditor` — each maps to a provider+model from engagement config; **no defaults prescribed** (D-018).
- Backends: `AnthropicBackend`, `OpenAICompatibleBackend` (covers OpenAI, Azure OpenAI, vLLM, Ollama, any OpenAI-compatible gateway). Selected purely by config.
- Structured output: when `schema` is given, the backend requests JSON and validates with Pydantic; invalid output → one repair round-trip with the validation error appended, then fail → task FAILED (visible, never silently degraded).

### 8.2 Resilience and accounting
- Retries with exponential backoff + provider rate-limit respect (tenacity). Provider outage → task FAILED with typed blocker; the queue continues elsewhere.
- All usage → `llm_usage` (role, provider, model, tokens, cost, cache_hit) via CostController.

### 8.3 Analysis reuse (§4 caching)
- Cache key = `(role, normalized_prompt_hash, page.state_fingerprint)`. Stored in `llm_analysis_cache` (DB doc). Hit → zero-cost reuse, recorded with `cache_hit=true`.
- **Validity depends on the fingerprint algorithms — Phase 0 spike deliverables** (TD-014). Until then the cache is designed but disabled.

### 8.4 Context discipline
- The only LLM input for page reasoning is the **DOM summarization schema** record set (Phase 0 deliverable) — never raw HTML dumps (§Module E). Per-page element caps and chunking are schema properties.

---

## 9. Browser abstraction

```python
class BrowserDriver(Protocol):
    async def start(self, cfg: BrowserConfig) -> None: ...
    async def context_for(self, role: RoleName) -> ContextHandle: ...   # storageState load
    async def execute(self, op: BrowserOp) -> BrowserOpResult: ...      # rate-limited, timed
    async def save_session(self, role: RoleName) -> EvidenceRef: ...
    async def shutdown(self) -> None: ...
```

- `ChromiumDriver` is the v1 implementation (Chromium + CDP capabilities).
- `BrowserOp` covers: navigate, click, fill, select, hover, focus, press-key, drag-drop, upload, scroll, wait-quiescent, screenshot, evaluate (instrumentation only).
- Firefox/WebKit later = new driver, no engine changes; CDP-dependent features degrade with explicit `capability_report` in the engagement summary rather than silently (Rule 8).
- The rate limiter (D-006) wraps `execute`, not the drivers underneath — one enforcement point (§9 Load and rate limiting).

---

## 10. Configuration model (YAML; JSON accepted identically)

```yaml
engagement:
  name: acme-uat-01
  target_url: https://uat.acme.example
  environment: uat
  authorization: { acknowledged_by: "J. Smith", authorized_on: "2026-12-01", reference: "PT-2026-114" }

execution:
  profile: lower-env                 # lower-env | prod          (D-002)
  external_side_effects: deny        # allow | deny              (D-003)
  allowed_operations: [create, edit, upload]   # Category 2/3 opt-ins, honored per profile
  denied_url_patterns: ["*/payments/*"]
  max_depth: 6
  max_runtime_minutes: 480

test_data:
  enabled: true                      # gates Category 2 (§9)
  markers: { prefix: "wt-", email_domain: "wt.invalid" }
  cleanup: verify                    # none | best_effort | verify

scope:
  include: ["https://uat.acme.example/*"]
  exclude: ["*/logout"]

rate_limit:                          # enabled: false => unlimited (D-006)
  enabled: true
  max_requests_per_second: 5
  action_delay_ms: 750
  max_concurrent_actions: 1

roles:
  - name: admin
    login_url: https://uat.acme.example/login
    credentials_ref: ACME_UAT_ADMIN        # resolves ACME_UAT_ADMIN_USERNAME/_PASSWORD from the environment (D-028)
    selectors:                             # explicit in v1 (TD-008)
      username: "input[name='username']"
      password: "input[name='password']"
      submit:  "button[type='submit']"
    success_indicator: "text=Dashboard"

session:                                 # session guardian (D-012)
  unauthorized_statuses: [401, 403]
  login_path_patterns: ["/login", "/signin", "/auth", "/session/new"]
  auto_reauth: true

browser:
  headless: true
  viewport: { width: 1440, height: 900 }
  locale: "en-US"
  proxy: { server: "http://127.0.0.1:8080", bypass: "" }   # optional upstream (e.g., Burp)
  dialog_policy: accept                                    # accept | dismiss

network_capture:
  max_body_bytes: 2000000
  inventory_excludes: [static, third_party]        # D-013
  third_party_hosts: ["*.google-analytics.com", "*.doubleclick.net"]

evidence: { retention: keep_until_export, prune_after_export: [screenshots, bodies] }   # D-016

ai:                                                  # models are the operator's choice (D-018)
  budget_cap_usd: 25.0
  roles:
    planner:    { provider: anthropic, model: "!SET_BY_OPERATOR", max_tokens: 2048 }
    classifier: { provider: anthropic, model: "!SET_BY_OPERATOR" }
    vision:     { provider: anthropic, model: "!SET_BY_OPERATOR" }
    auditor:    { provider: anthropic, model: "!SET_BY_OPERATOR" }
  price_table: { "anthropic/<model>": { input_per_1k: 0.0, output_per_1k: 0.0 } }

exploration:
  rescan: { debounce_ms: 800, max_per_page: 12 }               # D-020
  branch_budget: { max_states_per_workflow: 25 }
  login_form_autodiscovery: false                              # TD-008 experimental flag
```

Validation happens at `engagement create`; the engine refuses to run an invalid or unacknowledged engagement.

---

## 11. Persistent state management and resumability

**Ownership map:** queue/tasks/pages/elements/endpoints/observations/workflows/checkpoints → PostgreSQL. Screenshots/bodies/HAR/sessions → evidence store (content-addressed). Live browser state → ephemeral by design; only `storageState` per role persists (`roles.session_state_ref`).

**Checkpoint cadence:** after every task transition, every workflow-step change, and every control-state change. A checkpoint row references current task, workflow state, and active path (`navigation_paths`).

**Resume algorithm (ordered):**
1. Load engagement + config; verify authorization acknowledgment and scope rules.
2. Reconcile tasks: IN_PROGRESS with a completed intent but no completion → SUSPECT → `verify_intent` (did the operation take effect? via captured request evidence + UI state) → VERIFIED or re-QUEUED (D-019).
3. For each role: restore storageState; SessionGuardian validates; re-auth if expired.
4. For the interrupted task: `PathReplay.restore()` to the recorded point; drift → re-plan from the nearest stable ancestor path.
5. Continue the §11 loop.

**Crash matrix:** process kill → resume path above. Browser crash → recreate context, replay. DB connection loss → tenacity backoff, task aborted to QUEUED (intent not completed → SUSPECT on resume). LLM failure → task FAILED + typed blocker, queue continues. Session expiry mid-task → SessionGuardian re-auth, path replay, task resumed (never FAILED for auth reasons alone).

---

## 12. End-to-end data flow (one task)

`click "Create Resource"` under role `manager`:

1. Scheduler returns the QUEUED task (`FOR UPDATE SKIP LOCKED`).
2. Orchestrator asks CoverageEngine to transition `QUEUED→IN_PROGRESS` (task_events row written).
3. Planner produces an ExecutionPlan (deterministic fast-path for simple clicks; LLM only if context is ambiguous).
4. **Two-phase:** CoverageEngine writes the intent record (action + target identity + path position).
5. PathReplay restores the recorded path to the element's page/state (usually already there → no-op).
6. NetworkRecorder opens a recording segment; Correlator refreshes the page's background baseline.
7. BrowserController executes the click (rate-limited).
8. SessionGuardian checks the response window; SessionGuardian re-auth + replay if expired.
9. Recorder waits for quiescence, closes the segment; Correlator subtracts baseline, checks initiator, scores confidence; normalizes paths; upserts endpoint/observation rows (bodies already in evidence store).
10. DiscoveryEngine post-action scan (mutation coalesced) → new elements → new DISCOVERED tasks; HierarchyBuilder links them.
11. ScrollingEngine/auditor checks happen at page-certification time, not per click.
12. Evidence written (screenshot before/after, DOM snapshot, segment HAR slice).
13. CoverageEngine evaluates the outcome against I3 + `expected_network_evidence` → VERIFIED / PARTIAL / BLOCKED / NEEDS_REVIEW; CostController checks spend.
14. Checkpoint row updated. Loop takes the next task.

---

## 13. Cross-cutting concerns

### 13.1 Safety enforcement (PolicyGate — `src/exploration/policy.py`)
A deterministic gate consulted before every `BrowserOp` that mutates state: execution profile + `external_side_effects` + allowed/denied operations + scope rules + risk category (AI may *suggest* category, never authorize — §9). Violation → op refused, task BLOCKED with reason. Scope rules additionally gate navigation and are checked against every captured request's URL (`scope_rules.applies_to`).

### 13.2 Redaction
structlog processors + repository-level header scrubbing for `Authorization`, `Cookie`, `Set-Cookie`, and configured field-name patterns; applied before any log or report emission. Raw evidence keeps originals under 0700 permissions (§6.6, D-013).

### 13.3 Observability
structlog JSON logs keyed by engagement/task; `status` CLI reads live DB state; no metrics stack in v1. Every status transition is auditable through `task_events`.

### 13.4 Time and ids
UUIDv7 primary keys (time-ordered, index-friendly); all timestamps `timestamptz` UTC.

---

## 14. Technical decision record

Status column: all PENDING APPROVAL — recorded here and in DECISIONS_LOG (D-025) per §21 rule 4.

| ID | Decision | Reasoning | Alternatives rejected |
|---|---|---|---|
| TD-001 | Single asyncio process; PostgreSQL is the only integration bus between components and runs | Resumability without broker infrastructure; component isolation via durable state (§2) | Celery/Redis; in-memory state + snapshots |
| TD-002 | Queue = SQL `FOR UPDATE SKIP LOCKED` ordering by (priority, created_at) | Deterministic (D-021), zero infra, safe if a second worker is ever added | Redis queue; in-process heap |
| TD-003 | Control (pause/stop) via DB `control_state` polled at safe points + signal handlers | Works across terminals/machines; survives process loss | Signals only; PID files |
| TD-004 | Services framework-agnostic; FastAPI is a thin, default-off wrapper | D-001 honored without running an unused server | CLI coupled to FastAPI; dropping FastAPI from stack |
| TD-005 | LLM backends over plain HTTP (httpx), not vendor SDKs | Provider independence is a spec requirement; two backends cover all OpenAI-compatible + Anthropic endpoints | Official SDKs per provider (lock-in + version churn) |
| TD-006 | Structured LLM output = JSON + Pydantic validation + one repair round-trip | Deterministic parsing; visible failure over silent degradation (Rule 8) | Free-text parsing; function-calling-only (provider-specific) |
| TD-007 | LLM analysis cache keyed `(role, prompt_hash, state_fingerprint)`; disabled until fingerprints are designed | §4 reuse requirement; correctness depends on the spike (KI-004) | No cache (cost); time-based cache (stale reuse) |
| TD-008 | v1 login: explicit selectors in engagement config; LLM autodiscovery behind an experimental flag (default off) | Bootstrap must be deterministic; login misfires waste entire sessions | LLM-found login fields by default |
| TD-009 | Elements are observed **per role**: `interactive_elements.role_id`, uniqueness `(page_id, role_id, identity_hash)`; cross-role matching via identity_hash; `role_visibility` records the comparison | §8 requires per-role discovery observations; role-scoped observations need role-scoped auth evidence | Shared elements + visibility flags only (cannot express "never rendered for role X" with evidence) |
| TD-010 | New entities: `workflow_steps`, `navigation_paths`, `task_events`, `session_events`, `llm_analysis_cache` | F5 multi-step state; D-015 replay; D-019 auditability; D-012 trail; TD-007 cache | Overloading JSONB blobs on workflows/checkpoints |
| TD-011 | Only the CoverageEngine may change task status; every transition writes a `task_events` row with actor | Makes §18.15/16 mechanically true and auditable | Distributed status writes |
| TD-012 | Content-addressed evidence (sha256 paths) + manifest rows; integrity = rehash | G8 chain of custody; dedup of identical screenshots/bodies | Append-only logs; DB-resident blobs (contradicts §10) |
| TD-013 | Correlation segments = recording_id stamped via action timing + CDP initiator confirmation | Playwright lacks initiator (KI-001); baseline subtraction is required by §6.8 | Post-hoc time-window guessing |
| TD-014 | `identity_hash` and `state_fingerprint` algorithms are deliberate Phase 0 spike outputs; schema columns exist now, algorithms later | Highest-risk unknowns; design must not guess them (KI-004) | Hardcoding a fingerprint scheme now |
| TD-015 | Exports: csv stdlib + openpyxl + jinja2 | §14 without pandas dependency weight | pandas; xlsxwriter |
| TD-016 | Dev/test database via Docker Compose; testcontainers for CI | Reproducible Postgres 15+ behavior (JSONB, partial indexes) | SQLite in tests (masks PG-specific features, D-010) |
| TD-017 | UUIDv7 keys, timestamptz UTC everywhere | Time-ordered indexes; unambiguous timing for correlation | Serial ints (leaks volume, merge-unfriendly); naive timestamps |
| TD-018 | Observer feeds (mutation, network) are bounded asyncio queues with drop-and-record overflow | Observers must never block or crash the actor; misses are recoverable by the next scan | Unbounded queues (memory); blocking consumers (stalls actions) |

---

## 15. Dependencies

**Runtime:** Python ≥3.11; PostgreSQL ≥15 (Docker in dev); Playwright + pinned Chromium build; network access to the configured LLM provider; local disk for evidence (sized per engagement, D-016).
**Python packages:** `pydantic>=2`, `sqlalchemy>=2.0`, `asyncpg`, `alembic`, `playwright`, `typer`, `rich`, `pyyaml`, `structlog`, `httpx`, `tenacity`, `orjson`, `openpyxl`, `jinja2`.
**Dev:** `pytest`, `pytest-asyncio`, `ruff`, `mypy`, Docker Compose.
**External constraints:** LLM provider rate limits/quotas (adapter backoff); target application load (rate limiter, D-006); Chromium-only CDP features (capability report on other engines).

---

## 16. Open items (not blockers for approval, resolved in Phase 0/2)

1. Fingerprint algorithms for `identity_hash` and `state_fingerprint` — spike deliverables (TD-014).
2. DOM summarization schema field list — next Phase 0 deliverable (§8.4).
3. Initial third-party host / static-asset classifier ruleset — seeded from common lists, refined during Phase 1.
4. `llm_analysis_cache` eviction policy (simple: delete when page pruned; revisit if needed).
5. Vision backend capability differences (image size/limits) — adapter normalizes.

---

## 17. Approval checklist

Approving this design means approving: the component decomposition (§5), contracts (§6), stack (§7), LLM/browser abstractions (§8–9), config schema (§10), state management (§11), decision record TD-001…TD-018 (§14), and the database design in `docs/08_database_design.md` — including its five schema refinements over plan.md §10 (DB doc §6). Implementation starts only after approval.
