# Architecture Review — web-discovery-engine

**Status:** APPROVED 2026-12-04. Decisions Q1–Q9 accepted as recommended; Q10 modified — LLM model selection is an operator decision and no default models are prescribed (LLM roles remain configurable per engagement). All §11 amendments have been applied to `plan.md`; decisions are recorded in `docs/DECISIONS_LOG.md`. Phase 0 has started; no engine code has been written yet.
**Input:** `plan.md` v2 (complete specification, 21 sections, including all approved corrections).
**Method:** Full-specification analysis against the §20 Phase 0 gate: requirement traceability, conflict detection, gap analysis, technical risk assessment, dependency review, and proposed (not applied) amendments.

---

## 1. Verdict

The specification is implementable and internally consistent after the v2 corrections. The vision — evidence-driven, application-agnostic, UI-first discovery with LLM-assisted but deterministic-governed coverage — is sound and the safety model is appropriate for client engagements.

The principal finding: **the spec defines *what* each module must do extremely well, but does not yet define four mechanisms that determine whether the system works at all.** These are proposed as explicit architectural components below:

1. **Path replay / state restoration** — how the engine returns to a nested workflow state after navigation, crash or resume.
2. **State-space bounding** — how exploration avoids combinatorial explosion across conditional branches, roles and data states.
3. **Capture filtering** — how the API inventory avoids drowning in static assets, analytics and third-party noise.
4. **Rescan control** — how MutationObserver-driven rescans are coalesced so dynamic pages do not trigger scan storms.

Additionally, 13 functional gaps, 5 remaining requirement conflicts, and 7 unrealistic assumptions are identified. All proposed amendments preserve the original objectives; none simplify scope silently.

---

## 2. Proposed runtime architecture

### 2.1 Process model

**One asyncio Python process per running engagement.** Playwright async API throughout.

- The CLI (start / pause / resume / stop) manipulates engagement state in PostgreSQL and signals the process.
- All components are in-process services behind interfaces. No microservices, no external broker.
- PostgreSQL is the integration point between components and the recovery mechanism between runs. Any component can crash and be restarted without corrupting others, because all shared state flows through the database, not through memory.

This resolves the stack-table entry "Background execution: persistent task queue": the queue is **database-backed, scheduler-polled in-process**. Distributed execution (Celery/Redis) is explicitly out of scope per Rule 7 unless Phase 10 demonstrates a measurable need.

### 2.2 Component decomposition

```
CLI (Typer)
  └─> Engagement Manager ── config load/validate, secrets resolve, profile/policy assembly
        └─> Orchestrator (the §11 loop)
              ├─ Task Scheduler          deterministic priority ordering over DB queue
              ├─ Planner (LLM, optional) prerequisite planning, ambiguity resolution
              ├─ Browser Controller      Playwright lifecycle, contexts per role, session guardian
              ├─ Discovery Engine        DOM / a11y / visual / event / mutation subscribers
              ├─ Scrolling Engine        viewport + nested containers + stabilization passes
              ├─ Network Recorder        request/response capture, per-action recording segments,
              │                          static/third-party classifier, path normalization
              ├─ Correlator              baseline subtraction, initiator check, confidence scoring
              ├─ Evidence Store          filesystem writer, hashing, manifest, retention
              ├─ Hierarchy Builder       element → page → module tree, dedup via identity_hash
              ├─ Coverage Engine         deterministic task/page/workflow state transitions
              ├─ Auditor                 independent reconciliation passes, discrepancy tasks
              ├─ Cost Controller         token/cost ledger, budget cap enforcement
              └─ Path Replay             state restoration: re-drive the UI to a recorded state
                    │
                    └──> PostgreSQL (queue, ledger, hierarchy, endpoints, checkpoints)
                    └──> Filesystem (evidence, bodies, HAR, screenshots) + manifest
```

Mapping to the §15 `src/` layout: `state/` gains `path_replay.py`, `network/` gains `filters.py`, `browser/` gains `session_guardian.py`. No structural reorganization required.

### 2.3 LLM placement

Four distinct LLM roles, each independently configurable (model, temperature, budget):

| Role | Used for | Default tier |
|---|---|---|
| Planner | prerequisites, branch selection, ambiguous navigation | cost-effective |
| Classifier | CRUD/functionality classification, risk suggestion | cost-effective |
| Vision | C3 visual discovery, H1 auditor visual pass | capable/vision |
| Auditor-reasoner | discrepancy analysis, workflow interpretation | capable |

The Cost Controller enforces the engagement budget cap across all roles; cap breach → pause + report (§4).

---

## 3. Requirement traceability (P01–P18)

Every §2 problem maps to at least one named mechanism. This is the traceability matrix seed for `docs/IMPLEMENTATION_STATUS.md`.

| Problem | Primary mechanism | Verified by |
|---|---|---|
| P01 bundle.js reliance | C1–C3 UI-first discovery; §18 rule 1 | Fixture scenarios 1–6 |
| P02 high-level only | Planner recursion + Hierarchy Builder + task queue | Scenario 2, 4 |
| P03 nested functionality | F3 workflow stack + C5 mutation rescan | Scenarios 6–8 |
| P04 same-page skips | Persistent element ledger + I4 reconciliation gate | Scenario 4 |
| P05 missed elements | Auditor H1–H3 + multi-source discovery | Phase 6 negative test |
| P06 viewport-only | Module G progressive + nested scrolling | Scenarios 13–17 |
| P07 dynamic controls | C5 rescan + G3 dynamic content | Scenarios 9–11, 15–17 |
| P08 first-step forms | F5 multi-stage workflow state | Scenario 8 |
| P09 conditional functionality | F4 dependency exploration | Scenario 9 |
| P10 progress loss | I5 checkpoints + DB-backed queue | Scenario 26 |
| P11 no request context | §6.3 + §6.8 correlation algorithm | Scenario 21 |
| P12 missing bodies | §6.1–6.2 capture + filesystem evidence | Phase 1 acceptance |
| P13 false completion | I2/I3/I4 evidence gates + §12 metrics | Phase 9 acceptance |
| P14 repeated actions | identity_hash + uniqueness constraint | Phase 2 acceptance |
| P15 role handling | §8 separate contexts + role_visibility | Scenario 20 |
| P16 silent failure | BLOCKED/FAILED states + §13 recording | Scenario 25–27 |
| P17 destructive actions | §9 profiles + external-side-effects policy | Scenario 27 |
| P18 business logic | §7 workflow/state extraction | Phase 8 acceptance |

**No problem is left without a mechanism.** Three mechanisms (identity, correlation, rescan control) are the highest-risk and carry dedicated mitigations in §7.

---

## 4. Remaining requirement conflicts

These are the conflicts still present in v2. Each needs a decision; proposed resolutions are stated and await approval.

| # | Conflict | Proposed resolution |
|---|---|---|
| C1 | §1 promises discovery of "the complete application hierarchy"; H4/§12/§18.14 correctly state exhaustive discovery is impossible | Reword §1 objective to "maximally complete discovery of reachable functionality, with honest uncertainty reporting." Coverage semantics unchanged. |
| C2 | Stack table "persistent task queue" implies broker infrastructure; Rule 7 forbids premature complexity; CLI model is single-process | DB-backed queue, in-process scheduler (§2.1). Distributed execution only if Phase 10 demonstrates need. |
| C3 | §10 promises SQLite for initial development and PostgreSQL for production; feature parity is not real (JSONB, partial indexes, constraint behavior) | PostgreSQL canonical from Phase 0 (migrations via Alembic). SQLite permitted for throwaway prototyping only, retired by end of Phase 2. |
| C4 | §6.1 requires capturing "everything" listed; §6.6 requires redaction; unbounded capture of response bodies harms target performance and storage | Capture-all-raw **with** configurable size caps, content-type limits and static-asset classification; redact at inventory/report generation; raw retention governed by engagement policy. |
| C5 | §6.1 lists WebSocket/SSE capture alongside correlated HTTP; §6.8 correlation is defined for HTTP request/response | WS/SSE frames are recorded as supplementary evidence **only**; they are not correlation candidates. State explicitly. |
| C6 | Module E says the planner "decides what should be explored next"; I1 requires deterministic queue control | Deterministic priority ordering decides *which task runs*; the LLM plans *how* (prerequisites, branch order) and never reorders or removes queue entries. State explicitly in Module E. |
| C7 | C3 visual discovery produces screenshot-coordinate candidates; DOM elements cannot be located reliably from pixels | Mandate coordinate→element resolution via `document.elementFromPoint` and bounding-box intersection; unresolved candidates are recorded as UNCERTAIN observations, never auto-clicked. |

---

## 5. Missing functionality (gaps)

Requirements absent from the spec, each mapped to where it belongs. None reduce scope; all extend it and require approval.

| # | Gap | Why it matters | Proposed home |
|---|---|---|---|
| G1 | **Hover and focus exploration.** Navigation menus, toolbars and admin controls that reveal content only on hover/focus are extremely common; click-only exploration misses them systematically | Directly serves P03/P07 | New F-section (Module F) + Phase 4 |
| G2 | **Drag-and-drop interactions.** File drop zones (upload without `<input type=file>`), sortable lists, kanban-style state changes | Multipart capture exists; the *interaction* does not | New F-section + Phase 5 |
| G3 | **Keyboard surfaces.** Command palettes (Ctrl/Cmd+K), keyboard shortcuts, shortcut hints | Common in modern admin apps | Phase 10, behind an opt-in config flag |
| G4 | **Static-asset and third-party traffic classification.** Without filtering, the API inventory drowns in js/css/images/analytics | Inventory usability; correlation precision | `network/filters.py`; §6.1 amendment |
| G5 | **Path replay / state restoration engine.** F3 requires "return to the parent workflow and resume from preserved state" — in SPAs this usually requires re-driving the UI, not browser-back | The single largest unaddressed mechanism; without it, nested exploration and crash resume degrade to best-effort | New component `state/path_replay.py`; §3.4 and F3 amendment |
| G6 | **Session guardian.** §13 lists session expiration as handled, but no component owns detection (401s, login-page redirects) and reaction | Prevents mass task failure on session loss | `browser/session_guardian.py`; Module B amendment |
| G7 | **Evidence retention and pruning policy.** Thousands of elements × screenshots + bodies = unbounded disk | Operational necessity for long engagements | Evidence Store; §6.6/§10 amendment |
| G8 | **Evidence integrity.** Hashed manifest of all evidence files for chain of custody | Pentest deliverable credibility | Evidence Store |
| G9 | **Prerequisite orchestration through test data.** Some functionality (e.g., "Return Asset") is only reachable after creating a record ("Assign Asset") | The planner "identifies prerequisites" (Module E) but there is no mechanism to satisfy them; must interlock with Category 2 test-data policy | Planner + created_test_records; §9 amendment |
| G10 | **Authorization acknowledgment.** Engagement config should record that target authorization exists (who authorized, when) | Professional/legal hygiene for a pentest tool | Module A amendment |
| G11 | **Two-phase execution protocol.** "Never blindly repeat a potentially destructive operation after a crash" (I5) needs a mechanism: write an *intent record* before acting; on resume, an IN_PROGRESS task without completion becomes SUSPECT — verify the effect first, then decide to repeat | Turns rule I5 from aspiration into algorithm | Coverage Engine + §11 amendment |
| G12 | **Rescan storm controls.** "Every meaningful DOM state change should trigger a controlled rescan" (C5) — dynamic pages mutate hundreds of times per second | Without debounce/coalescing and a per-page rescan budget, discovery cost explodes | Discovery Engine; C5 amendment |
| G13 | **Generic right-click/context-menu exploration.** F7 covers table row context menus only | Same class as G1 | Extend G1's section |

---

## 6. Technical challenges, ranked by risk

### R1 — Stable element identity (critical; spike already mandated in Phase 0)
Everything downstream depends on it: dedup, duplicate-task prevention, coverage counts, cross-role matching, and the LLM analysis cache. Modern apps re-render DOM subtrees wholesale, randomize class names per build, and virtualize lists. Mitigations: multi-signal fingerprint (role+name+ancestry signature+form association+text), `(page_id, identity_hash)` uniqueness constraint, uncertainty → UNCERTAIN state instead of silent dedup, Phase 0 spike comparing ≥2 schemes on the fixture app. **Remaining risk is real even after the spike; the design must treat identity as probabilistic, not absolute.**

### R2 — Path replay / state restoration (critical; currently unspecified)
Workflow stack entries must record enough to *re-reach* a state: navigation path, prerequisite actions, form entries, and the last-known element references. Two restoration strategies are needed and both must exist: (a) in-session back-navigation when the app supports it, (b) full path replay by re-driving recorded steps. Some states are unrecoverable (one-time actions, expired data) — these must land in the UNCERTAIN/INACCESSIBLE taxonomy rather than fail silently.

### R3 — State explosion (high)
Conditional fields × branch selections × roles × data states grow combinatorially. A form with five dependent dropdowns can imply hundreds of branch combinations. Mitigation: per-workflow exploration budget, branch deduplication via page `state_fingerprint` equivalence, deterministic branch prioritization (unexplored-first), and honest reporting of unexplored branches (already required by §7 output). The spec's max-depth/max-time are necessary but not sufficient without branch equivalence rules.

### R4 — Network capture fidelity (high)
Playwright-specific realities the architecture must absorb:
- Response bodies must be explicitly fetched (`response.body()`) inside the event handler before garbage collection; large/streamed bodies need size caps and failure tolerance.
- Cached responses and service-worker-served responses may not surface as page request events. WS/SSE need dedicated handling (C5 resolution). CDP `Network` domain on the worker target is the fallback.
- Request *initiator* information is not exposed on Playwright `Request` objects — the Correlator needs a raw CDP session per page. This is a hard dependency of §6.8.

### R5 — Accessibility tree acquisition (medium)
Playwright's `page.accessibility.snapshot()` is deprecated in recent versions; ARIA snapshots are per-element. For C2's full-tree requirement, use CDP `Accessibility.getFullAXTree`. This must be encapsulated in the discovery adapter so browser-version churn does not leak into module code.

### R6 — Visual discovery mapping (medium)
Vision models return bounding boxes/coordinates, not elements. Resolution per C7: `elementFromPoint` + bounding-box intersection, verified against the DOM inventory. Visual-only candidates are never clicked without DOM verification. Treat vision as a *recall improvement* signal, not an independent authority (aligned with H4's honesty).

### R7 — LLM context and cost at scale (high, partially mitigated)
A complex page can expose 5,000–50,000 DOM nodes. The "structured information rather than unrestricted page dumps" requirement needs a concrete **DOM summarization schema** (element record: identity, role, name, type, context, form membership, visibility, prior-exploration status) with per-page element caps and chunking. Combined with the §4 optimization policy, this is the difference between hundreds and tens of thousands of LLM calls per engagement.

### R8 — Dynamic-page verification stability (medium)
"Page verified" is a point-in-time claim for apps that change continuously. Verification records must carry capture timestamps (and app version when discoverable) so reports can express staleness. The coverage engine must treat re-verification after major state change as a distinct task type.

### R9 — Multi-role matching (medium)
Cross-role comparison (§8) requires recognizing "the same functionality" across independent browser contexts — i.e., element identity across sessions. Depends directly on R1. Where identity differs across roles, `role_visibility` records the discrepancy rather than asserting equivalence.

### R10 — Evidence volume (medium)
Screenshots per element, bodies per observation, HAR per action. Bounds come from G7 (retention/pruning) and C4 (size caps); otherwise disk grows without limit on large engagements.

---

## 7. Unrealistic assumptions in the spec

| # | Assumption | Correction (objective preserved) |
|---|---|---|
| A1 | "Complete application hierarchy" is literally achievable | Some functionality is data-dependent, time-dependent, permission-dependent, or simply unreachable. §1 rewording (C1) + honest taxonomy carry this. |
| A2 | Vision-capable LLM will reliably find elements DOM inspection misses | Vision is a secondary recall signal with coordinate-mapping fragility (R6). |
| A3 | An independent AI auditor will catch the discovery agent's misses | H4 already concedes correlated blindness. The auditor's *deterministic* reconciliation (scroll-state comparison, fresh scans under different timing) is the primary defense; the AI pass is secondary. Architecture must not oversell "independence." |
| A4 | Page state at verification time remains representative | See R8 — timestamp and re-verify on major change. |
| A5 | Fixture-app success implies client-app success | Scenario 29 (bot detection) helps; real WAFs, SSO chains and legacy iframes will still surprise. Phase 10's multi-application testing is the mitigation; expectations must stay calibrated. |
| A6 | LLM providers are stable, fast and affordable at exploration scale | Provider adapter needs rate-limit handling, backoff, and per-role failover; Cost Controller pauses on budget breach. |
| A7 | Full response-body capture is harmless to the target | C4 — capture caps and filters protect the client environment (also an operational courtesy consistent with §9). |

---

## 8. Dependency decisions

| Dependency | Decision | Notes |
|---|---|---|
| Python | 3.11+ | asyncio maturity, TaskGroup |
| CLI | Typer | commands per §19 operator workflow |
| Browser automation | Playwright, pinned minor version | API churn risk (R5); adapter isolates it |
| CDP | Raw CDP sessions where Playwright lacks surface | initiator (R4), full a11y tree (R5), event listener inspection |
| DB | PostgreSQL 15+, SQLAlchemy 2.0 async + asyncpg, Alembic | SQLite prototyping only (C3) |
| Config | Pydantic v2 settings + YAML/JSON engagement files | validation at engagement creation |
| Logging | structlog | redaction-aware handlers (§6.6) |
| LLM | Provider-independent adapter | per-role model config, retries, token accounting (§4) |
| Burp | Optional upstream proxy | no hard dependency, per §4 |
| Reports | JSON canonical; CSV/XLSX/HTML exporters | §14 |

---

## 9. Database review

The v2 schema is structurally sound. Entity relationships:

- `engagements` 1—N `users_and_roles`, `application_nodes`, `workflows`, `api_endpoints`, `exploration_tasks`, `evidence`, `checkpoints`, `scope_rules`, `created_test_records`, `llm_usage`
- `application_nodes` self-referencing tree (parent_id), 1—N `pages`
- `pages` 1—N `interactive_elements`, `audit_results`; elements self-reference via `parent_element_id`
- `interactive_elements` 1—N `exploration_tasks`; `workflows` self-referencing (parent_workflow_id), 1—N `form_fields`, referenced by tasks
- `api_endpoints` 1—N `api_observations`; observations reference task and role
- `role_visibility` joins roles × pages/elements — enables the §8 comparison matrix

Required enforcement (Phase 0 migration work): unique `(page_id, identity_hash)`; unique `(engagement_id, host, method, path_template)` on endpoints; unique `(api_endpoint_id, role_id, request_body_hash)` to prevent variant loss while bounding growth; partial index on `exploration_tasks(execution_status)` for scheduler queries; FK cascade policy (engagement deletion).

Two notes: `pages.state_fingerprint` doubles as the branch-equivalence key (R3) and the LLM analysis cache key (§4) — its derivation must be specified alongside the identity spike. `llm_usage.estimated_cost` requires a configurable per-model price table in configuration.

---

## 10. Areas requiring clarification (decisions requested)

| # | Question | Recommendation |
|---|---|---|
| Q1 | Task queue implementation | DB-backed queue + in-process scheduler (C2) |
| Q2 | Database posture | PostgreSQL canonical from Phase 0; SQLite prototyping retired by Phase 2 (C3) |
| Q3 | v1 authentication scope | Credentials-form login + `storageState` session reuse; OAuth/SAML/SSO deferred to a later phase, MFA/2FA → pause-for-human per §13 |
| Q4 | Session-loss behavior | Session guardian auto-re-authenticates within scope and records the event; pauses if MFA intervenes |
| Q5 | Capture filtering | Classify and exclude static assets + known third-party/analytics from the *inventory*; raw evidence retains everything subject to size caps (C4) |
| Q6 | New interaction surfaces | Hover/focus in Phase 4–5 (G1/G13); file drag-drop in Phase 5 (G2); keyboard/command palette deferred behind opt-in flag (G3) |
| Q7 | Path replay engine | Approve as a named component (G5) — it is the largest unspecified mechanism |
| Q8 | Evidence retention | Keep all evidence while engagement is open; configurable pruning after final export (e.g., drop screenshots/bodies for VERIFIED tasks, retain manifests and hashes) (G7) |
| Q9 | §1 wording | "Maximally complete discovery of reachable functionality with honest uncertainty reporting" (C1) |
| Q10 | LLM default tiering | Planner/Classifier on cost-effective model; Vision/Auditor on capable model; per-engagement overrides (§4) |

---

## 11. Proposed spec amendments (pending approval — nothing applied)

If the clarifications above are approved, the following amendments to `plan.md` are proposed. Each preserves the original objectives; none removes an existing requirement.

1. §1 — objective rewording per C1.
2. §4 — stack table: task queue → "database-backed task queue, in-process scheduler."
3. §4 — LLM roles table (planner/classifier/vision/auditor) with per-role model configuration.
4. Module A — authorization acknowledgment field; auth method scope note (Q3).
5. Module B — session guardian responsibility (G6).
6. Module C/C5 — rescan coalescing rules: debounce window, per-page rescan budget, change-signature dedup (G12).
7. Module E — explicit split: deterministic scheduler owns *ordering*; LLM plans *how*; planner may propose prerequisite tasks (G9) but never delete/reorder queue entries (C6).
8. Module F — new subsections: hover/focus exploration (G1/G13), drag-and-drop (G2); prerequisite-satisfaction loop with test-data policy (G9).
9. Module G — no change.
10. §6.1 — capture filters and size caps; static/third-party classification (C4, G4); WS/SSE as supplementary-only (C5).
11. §6.8 — note the CDP initiator dependency (R4).
12. §9 — prerequisite orchestration interlock (G9); authorization acknowledgment (G10).
13. §10 — endpoint and observation uniqueness constraints; `pages.state_fingerprint` derivation note; `llm_usage` price table.
14. §11 — two-phase execution protocol / SUSPECT state on resume (G11); path replay in the resume sequence (G5).
15. §12 — verification timestamp/staleness note (R8).
16. §15 — `state/path_replay.py`, `network/filters.py`, `browser/session_guardian.py`.
17. §16 — Phase 4 adds hover exploration; Phase 5 adds drag-drop; Phase 10 adds optional keyboard surfaces; Phase 0 adds DOM summarization schema design alongside the identity spike.
18. §17 — fixture scenarios for hover-revealed menus, drag-drop upload, context menus, session-loss recovery (extends 28–29).
19. C3 resolution — SQLite retirement note.

---

## 12. Proposed Phase 0 exit criteria

Phase 0 is complete when:

1. All clarifications (§10) are decided and the approved amendments are applied to `plan.md` and `docs/MASTER_REQUIREMENTS.md` exists.
2. `docs/SYSTEM_ARCHITECTURE.md`, `docs/08_database_design.md` (ERD), component interface definitions, and the DOM summarization schema are written.
3. The **element identity spike** has run against the fixture app: ≥2 fingerprint schemes compared on re-render, navigate-away-and-back, and modal-reopen scenarios; results and the selected scheme recorded in `docs/DECISIONS_LOG.md`.
4. Project skeleton, configuration system (engagement YAML/JSON + secrets resolution), logging with redaction, DB migrations, and test infrastructure exist and pass.
5. `docs/IMPLEMENTATION_STATUS.md` and `docs/CURRENT_TASK.md` reflect the true state.

---

*This review changes no requirement. Implementation begins only after approval of §10 decisions and the amendments in §11.*
