# iExplorer — web-discovery-engine

An AI-powered, application-agnostic **web application discovery engine**. It explores a web application through a real browser (Playwright), maps the complete UI hierarchy, captures and correlates the API traffic each action generates, and produces an **evidence-based inventory** used as the baseline for penetration testing.

> **CLI-only. No dashboard. NOT a vulnerability scanner** — it finds and documents what an application exposes and how it behaves; it never labels anything "vulnerable".

---

## 1. What is this tool and what does it do?

Think of it as a **systematic explorer + evidence collector** for web applications.

Given a URL and (optionally) login roles, it:

1. **Logs in** with each configured role (separate browser context per role).
2. **Maps every screen** — including content that needs scrolling, modals, tabs, dropdowns, hover menus, keyboard-only overlays (command palettes), and dynamically inserted controls.
3. **Uses every safe control** — clicks buttons, fills forms (including multi-stage wizards and conditional fields), selects options, uploads test files, drags in drop zones — and records what happened.
4. **Captures the API traffic** each action generates, and correlates which click caused which request.
5. **Probes form validation** (optional): submits deliberately-invalid values to see whether the declared rule is enforced by the browser, the server, or not at all.
6. **Re-checks itself** — an independent auditor pass re-scans pages (fresh timing, accessibility tree, bottom-of-page, live mutations, keyboard traversal) to catch controls the first pass missed.
7. **Produces reports**: application hierarchy, functionality inventory, API inventory, forms inventory, business-logic/workflow map, coverage report, gaps report ("what couldn't be reached and why"), LLM cost report, evidence manifest.

Everything it reports is backed by stored evidence (request/response bodies kept as hashed files). Coverage claims are status-derived: a page is `complete` or `partial` — the tool is built so it **cannot** claim "100%" it can't prove.

## 2. What problem does it solve, and how?

**The problem:** before pentesting (or auditing) a web app, someone must map what exists. Doing this manually or by asking an AI to "click around" is slow, incomplete and unverifiable:

| Manual / ad-hoc recon fails at… | How this tool handles it |
|---|---|
| Controls hidden behind modals, tabs, hover menus, keyboard shortcuts | Recursive exploration + hover/focus/keyboard passes |
| "It's in the JS bundle so it must exist" assumptions | UI-first discovery: elements are found in the live page, not from source |
| Only seeing the first viewport | Scrolling engine: lazy-load, infinite scroll, virtualized lists, nested scroll containers, pagination |
| Forgetting what was already clicked / revisiting | Persistent ledger in PostgreSQL: every element is a task with a status and recorded evidence |
| "I think I covered everything" | Coverage is **computed** from the ledger + an independent auditor re-check; gaps are reported explicitly |
| Not knowing which API call a button triggered | Every action runs in a recording segment; requests are attributed with confidence scores |
| Repeating destructive actions after a crash | Two-phase execution (intent recorded before, outcome after) + suspend/resume |
| Safety depending on whoever is clicking | **PolicyGate**: safety is enforced by code, not by judgment |
| One user's view of the app | Multi-role exploration + role-visibility comparison matrix |

## 3. Design (in simple terms)

- **One CLI** (`wde`) drives everything. No frontend.
- **A real browser** (Playwright + Chromium) does the interacting; multiple "senses" discover the page: DOM scan, browser accessibility tree, event instrumentation, optional vision model.
- **A database ledger** (PostgreSQL) is the single source of truth: engagements, pages, elements, tasks, statuses, findings. If the process dies, work resumes from the ledger.
- **The pipeline:** authenticate roles → scroll+discover page → enqueue one task per element/operation → execute each task through the **PolicyGate** → capture + correlate network traffic → audit for misses → report.
- **Safety is code, not judgment:** every operation is risk-classified (1 = read-only, 2 = reversible change, 3 = destructive/irreversible). `lower-env` profile auto-executes all; `prod` profile default-denies 2 and 3. Emails/notifications/external side effects can be denied independently. Rate limiting and an LLM budget cap are built in.
- **Deterministic-first:** the engine runs on rules, not AI. AI slots exist but are optional and never authoritative — an AI may *propose* work; it can never reorder the queue, delete tasks, or authorize an action.
- **Evidence:** request/response bodies are stored as content-addressed files (sha256, deduped, integrity-checked); the database keeps references, hashes and sizes. Credentials never appear in logs or reports (redaction is recursive).
- **MCP server** (`wde-mcp`) exposes the same engine to AI assistants as a set of tools — same rules, same safety, no bypass path.

## 4. Setup

Requirements: Python 3.13, Docker (for PostgreSQL), Playwright Chromium.

```bash
python3.13 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/playwright install chromium

docker compose up -d postgres        # PostgreSQL 15 on localhost:5433
cp .env.example .env                 # set WDE_DATABASE_URL (+ secrets when needed)
.venv/bin/wde db upgrade             # create the 22-table schema

.venv/bin/wde selftest browser       # sanity: browser launches and navigates
```

Optional: MCP adapter + AI brain → `.venv/bin/pip install -e ".[mcp]"`, then run `.venv/bin/wde-mcp`. The AI-driving procedure (loop, stopping condition, white-box cross-check) is in `docs/AI_DRIVER.md`; `wde converge <id>` drives engine rounds to the checkable stopping condition.

## 5. Usage

```bash
# 1. validate + create an engagement from a config file
.venv/bin/wde engagement validate --file configs/example.yaml
.venv/bin/wde engagement create --file configs/example.yaml

# 2. run it (foreground; pause/stop are cooperative, work is resumable)
.venv/bin/wde run <engagement-id>
.venv/bin/wde pause <engagement-id>     # stops at the next task boundary
.venv/bin/wde resume <engagement-id>    # reconciles unfinished work, continues
.venv/bin/wde status <engagement-id>

# 3. inspect results
.venv/bin/wde report show coverage --engagement <id>
.venv/bin/wde report export api --engagement <id> --format xlsx --out api.xlsx
.venv/bin/wde api-export <id>           # observed-facts API inventory (JSON)
.venv/bin/wde evidence list <id>
.venv/bin/wde report compare <id1> <id2>
```

### Configuration (engagement YAML) — main options and values

| Section | Key | Values (default) | Meaning |
|---|---|---|---|
| `engagement` | `name`, `target_url` | — | What to explore |
| `engagement.authorization` | `acknowledged_by` | required | You must acknowledge you're authorized to test the target; without it creation is refused |
| `execution` | `profile` | `lower-env` \| `prod` (default `prod`) | `lower-env` auto-executes risk categories 1–3; `prod` default-denies 2 and 3 |
| `execution` | `external_side_effects` | `allow` \| `deny` (default `deny`) | Blocks emails/notifications/third-party integrations regardless of profile |
| `execution` | `allowed_operations` | list | Explicit Category-2/3 allowances in prod (e.g. `edit`, `delete`) |
| `execution` | `denied_url_patterns` | list | URLs never touched |
| `execution` | `max_depth`, `max_runtime_minutes` | 6 / 480 | Exploration bounds |
| `scope` | `include` / `exclude` | URL patterns | Where the browser may go |
| `roles[]` | `credentials_ref` | e.g. `ACME_ADMIN` | Secrets resolve from env: `ACME_ADMIN_USERNAME`, `ACME_ADMIN_PASSWORD` (never stored in config/DB) |
| `rate_limit` | `enabled`, `max_requests_per_second`, `action_delay_ms` | true / 5.0 / 750 | Load control (fully disableable) |
| `test_data` | `markers.prefix` | `wt-` | All test values are visibly marked |
| `test_data` | `negative_probing` | false (default) | **Opt-in** invalid-value probes of declared form constraints; still policy-gated |
| `exploration` | `keyboard_exploration` | false (default) | **Opt-in** Tab sweep + command-palette probe per page |
| `exploration` | `audit.max_rounds`, `audit.settle_ms` | 2 / 900 | Independent re-check budget |
| `browser` | `proxy.server`, `proxy.bypass` | — | e.g. route all traffic through Burp |
| `llm_budget` | cap | — | Engagement pauses if AI spend reaches the cap |

A full worked example lives in `configs/example.yaml`.

## 6. "Why not just tell an AI to explore it with Playwright?"

**This tool uses Playwright too — but it is not "an AI clicking around."** The engine is deterministic; the AI, when present, is a managed assistant. The difference matters:

| | AI + Playwright (raw) | iExplorer |
|---|---|---|
| Coverage | Whatever the AI happens to click | Ledger-driven: every discovered element becomes a task; nothing is silently skipped |
| Memory | None — context window, then gone | PostgreSQL ledger; runs pause/resume across hours or days |
| Evidence | Chat transcript | Hashed request/response bodies, screenshots, per-task audit trail |
| "Did we see everything?" | Unanswerable | Computed: statuses per element/page + gaps report + auditor re-check |
| Safety | The AI's judgment in the moment | PolicyGate: risk-classified operations, prod default-deny, side-effect denial, rate limits — enforced in code |
| Repeatability | Different every time | Same config → same systematic procedure; results are queryable and comparable |
| API correlation | Usually missed | Action-attributed request capture with confidence scores |

**Does it use Playwright with AI?** Playwright: always. AI: optional and auxiliary by design — the visual-discovery pass can use a vision model, and an LLM planning role is specified for ambiguous cases (deliberately not yet enabled; the engine stays fully functional without any AI).

**What changes when the AI drives *this tool* instead of raw Playwright?** With raw Playwright MCP, the AI is the worker improvising browser actions. With this tool's MCP, the AI is a manager: it calls high-level tools (`run_start`, `run_status`, `report_show`, `api_inventory`, …) and the engine does systematic, policy-enforced, ledger-backed exploration. The AI gets reliable structured answers with evidence instead of improvising — and it cannot talk the engine into doing anything PolicyGate forbids, because there is no bypass path.

## 7. Reports you get

- **Hierarchy** — application tree with page states and scroll status
- **Functionality** — every element with its task status or explicit disposition
- **API inventory** — observed endpoints (method, path template, request examples) — observed facts only, nothing inferred
- **Forms** — fields, labels, types, declared validation rules, conditional-field dependencies, negative-probe results (`rejected_by: html5 | server | accepted`)
- **Business logic** — observed workflows, action-level transitions, URL-structure relationship candidates
- **Coverage** — task/page statuses, completion claim (`complete` | `partial` — never a percentage)
- **Gaps** — pending/blocked work, open audit findings, uncertain elements, unverified pages, role "not_observed" entries
- **Cost** — LLM usage by task/model/engagement (zero if no AI used)
- **Evidence** — the manifest of stored artifacts

JSON is canonical; CSV/HTML/XLSX exports are flat projections.

## 8. Testing

```bash
.venv/bin/python -m pytest tests -q
```

259 tests (unit + integration + acceptance), each run against its own ephemeral `wde_test_<uuid>` database. Requires the Docker Postgres up. `ruff` and `mypy` clean.

## 9. Project layout

```
src/wde/            engine packages (browser, discovery, exploration, forms, scrolling,
                    network, correlation, roles, business_logic, auditor, reporting,
                    evidence, state, ai, engagement, cli, mcp_server)
migrations/         Alembic schema (22 tables)
tests/              unit / integration / acceptance + fixture apps + fixtures
docs/               authoritative docs: requirements, architecture, DB design,
                    decisions log (D-001…), known issues (KI-001…), implementation status
plan.md             approved specification
configs/example.yaml   worked engagement configuration
```

## 10. Status and honest limits

Implementation roadmap (Phases 0–10) complete; post-roadmap refinements implemented (auditor keyboard pass, fingerprint normalization, negative-value probing, MCP server). Known limitations are recorded openly in `docs/KNOWN_ISSUES.md` — notably: element identity is probabilistic by design (uncertain cases are flagged, never silently merged), the auditor shares the explorer's fundamental blindness, real-client factors (WAFs, SSO, bot detection) need engagement-time calibration, and proxy TLS interception is unverified against a live Burp. Where the tool *can't* know something, reports say "needs review" — never a confident guess.
