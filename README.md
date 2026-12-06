# iExplorer — web-discovery-engine

> **CLI-only. Not a vulnerability scanner.** It explores a web application through a real browser, records everything it finds with evidence, and produces an inventory used as the baseline for penetration testing. It never says "vulnerable" — it says "here is what exists, here is the proof, here is what I could not reach."

---

## 1. What is this tool and how does it work?

**In one sentence:** you give it a URL and login credentials; it logs in like a user, clicks/fills/opens every control it can find — including hidden ones — records what each action did to the server, and gives you a complete, evidence-backed map of the application.

### What happens behind the scenes

```
your config (target + roles + rules)
        │
        ▼
1. LOG IN ── one browser context per role, using selectors YOU provide
2. DISCOVER ── scan the page with 4 "senses":
       DOM scan · browser accessibility tree · event listeners · (optional) vision AI
3. SCROLL ── full page: lazy-load, infinite scroll, virtualized lists, pagination
4. QUEUE ── every control found becomes a TASK in a PostgreSQL ledger
5. ACT ── each task is executed (click/fill/select/upload/…)
       but ONLY if the safety policy (PolicyGate) allows it
6. RECORD ── while acting, every API request/response is captured,
       attributed to the action that caused it, and stored as hashed files
7. RECURSE ── a click opens a modal? The modal's controls become new tasks.
       A tab, a dropdown, a keyboard-only palette? Same — new tasks, automatically.
8. AUDIT ── an independent pass re-scans every page (new timing, accessibility,
       bottom-of-page, live changes, keyboard sweep) to catch anything missed
9. REPORT ── coverage is COMPUTED from the ledger, never claimed:
       done / not-done / blocked / needs-human-review, with named gaps
```

The engine is **pure code — no AI in the loop by default**. That is deliberate: code cannot get bored, skip steps, or declare victory early. It finishes only when the task queue is empty, and nothing can leave the queue without a recorded outcome.

### The technology

| Part | Technology | What it does |
|---|---|---|
| Browser automation | Python + Playwright (Chromium) | logs in, clicks, fills, scrolls — like a real user |
| The ledger | PostgreSQL (22 tables) | remembers every element, task, outcome, finding — survives restarts |
| Evidence store | sha256-addressed files on disk | stores actual request/response bodies, integrity-checkable |
| Safety | PolicyGate (code, not judgment) | classifies every action's risk and decides if it may run |
| Reports | JSON (canonical) + CSV/HTML/XLSX | the inventories you read |
| AI connection | MCP server (`wde-mcp`, optional) | lets an AI assistant read results and request follow-up work |

### Why not just ask an AI to click around?

An AI improvising with a browser forgets, rushes, skips, and cannot prove coverage. This tool replaces that with an obeying machine: **discovery is enumeration** (every control, not interesting-looking ones), **completion is computed** (empty queue, not "I think we're done"), and **skipping is impossible** (everything left un-done stays visible as a named gap). The AI, when you attach one, becomes a *manager* that reads evidence and requests follow-ups — the engine still does all the work and all the recording.

---

## 2. Setup

### 2.1 Basic setup (the tool alone)

Requirements: **Python 3.13**, **Docker**, macOS/Linux.

```bash
# 1. project + dependencies
python3.13 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/playwright install chromium

# 2. database
docker compose up -d postgres        # PostgreSQL 15 on localhost:5433
cp .env.example .env                 # then edit .env (see below)
.venv/bin/wde db upgrade             # creates the 22-table schema

# 3. sanity check
.venv/bin/wde selftest browser       # browser launches and navigates
```

In `.env`, set the database URL and your app's login credentials (the tool reads
secrets from environment variables, never from config files or the database):

```bash
WDE_DATABASE_URL=postgresql+asyncpg://wde:wde@localhost:5433/wde

# for each role in your config, e.g. credentials_ref: ACME_ADMIN
ACME_ADMIN_USERNAME=your-username
ACME_ADMIN_PASSWORD=your-password
```

### 2.2 Setup to work with AI

The tool ships with an MCP server — the standard protocol AI assistants (Claude,
and other MCP clients) use to operate tools. Install and register it:

```bash
.venv/bin/pip install -e ".[mcp]"     # installs the MCP adapter (optional extra)
```

Register the server with your AI client (example for Claude Desktop / Claude Code):

```json
{
  "mcpServers": {
    "web-discovery-engine": {
      "command": "/full/path/to/this/project/.venv/bin/wde-mcp"
    }
  }
}
```

### 2.3 How to use it with AI

Once connected, you talk to your AI in plain language — **the AI is the manager, the engine is the worker**:

> *"Explore http://staging.example.com with the admin role and give me the full inventory."*

What the AI then does (fully documented in `docs/AI_DRIVER.md`):

1. **`converge`** — starts the engine; it explores everything it can, recursively, until the task queue empties.
2. **`review_queue`** — reads everything that failed or needs judgment (with the actual error responses).
3. **`task_exchanges`** — reads the captured request/response of any task to understand *why* it failed.
4. **`enqueue_task`** — requests a smarter retry ("the server rejected the default value; fill with X instead"). This becomes a normal, policy-checked, recorded task.
5. **`converge`** again — the engine executes the requests.
6. Repeats until the **stopping condition** is met: no open tasks, no unresolved audit findings, and a full round that produced nothing new. The AI cannot stop early by feeling "done" — the ledger decides.

The AI **cannot** bypass safety: it has no raw-HTTP capability, cannot reorder or delete work, and cannot change your restrictions. It reads evidence and requests work; the engine executes and records.

---

## 3. Configuration — defaults, restrictions, and what to change

A full worked example: `configs/example.yaml`. This is the minimal skeleton:

```yaml
engagement:
  name: my-first-engagement
  target_url: https://staging.example.com
  environment: uat
  authorization:                      # required — the tool refuses to run without it
    acknowledged_by: Your Name
    authorized_on: '2026-12-07'
    reference: TICKET-123
execution:
  profile: lower-env                  # see the restriction table below
  external_side_effects: deny
scope:
  include: [ "https://staging.example.com/*" ]
  exclude: [ "*/logout" ]
roles:
  - name: admin
    login_url: https://staging.example.com/login
    credentials_ref: ACME_ADMIN       # resolved from env: ACME_ADMIN_USERNAME / _PASSWORD
    selectors:
      username: "input[name='username']"     # YOU tell it where the login boxes are
      password: "input[name='password']"
      submit: "button[type='submit']"
    success_indicator: "text=Dashboard"      # how it knows login worked
```

### The restriction levels — most important setting first

| Setting | Values (default **bold**) | What it means |
|---|---|---|
| `execution.profile` | **`prod`** (restricted) / `lower-env` (unrestricted) | **`prod` = safe mode**: read-only actions run automatically; anything that changes data (category 2) or is destructive (category 3) is refused and recorded as BLOCKED unless you list it in `allowed_operations`. **`lower-env` = full exploration**: all categories execute automatically — use only on test/staging environments you own. |
| `execution.external_side_effects` | **`deny`** / `allow` | Blocks anything that emails/notifies/contacts third parties, regardless of profile. Keep `deny` unless you explicitly want it. |
| `execution.allowed_operations` | list, default empty | In prod mode, explicitly permit e.g. `[create, edit]` |
| `scope.include` / `exclude` | URL patterns | Where the browser may and may not go |
| `test_data.negative_probing` | **`false`** / `true` | Opt-in: submits deliberately invalid values to test whether the server enforces its own declared rules. Off by default; still policy-checked even when on. |
| `exploration.keyboard_exploration` | **`false`** / `true` | Opt-in: keyboard Tab-sweep + command-palette probe per page |
| `rate_limit.*` | **enabled**, 5 req/s, 750 ms delay | Politeness/load control; disable only on your own test box |
| `browser.proxy.server` | unset | e.g. `http://127.0.0.1:8080` to route traffic through Burp |
| `ai.budget_cap_usd` | unset / value | Engagement pauses if AI spend reaches the cap |

**Recommended starting point:** `profile: lower-env` + `external_side_effects: deny` on a staging environment — full exploration, but no emails go out. Use `prod` profile (or `lower-env` + narrow `scope`) anywhere you cannot afford state changes.

---

## 4. How to run and review the output

### Running

```bash
# validate the config, then create the engagement (returns an engagement ID)
.venv/bin/wde engagement validate --file my-engagement.yaml
.venv/bin/wde engagement create --file my-engagement.yaml

# run it — and let the loop drive to the honest stopping condition
.venv/bin/wde converge <engagement-id>

# (or plain run / pause / resume / stop)
.venv/bin/wde run <engagement-id>
.venv/bin/wde pause <engagement-id>
.venv/bin/wde resume <engagement-id>
.venv/bin/wde status <engagement-id>       # live progress from the ledger
```

### Reviewing the output — start with these three

```bash
.venv/bin/wde report show coverage --engagement <id>   # 1. what got done?
.venv/bin/wde report show gaps --engagement <id>       # 2. what did NOT, and why?
.venv/bin/wde report show api --engagement <id>        # 3. what APIs were observed?
```

**Which files to open, in order:**

| Report | How to get it | How to read it |
|---|---|---|
| **Coverage** | `report show coverage` | `completion: complete` (ledger-proven) or `partial` (open work remains — the tool cannot say "100%"). Per-page status + scroll status. |
| **Gaps** | `report show gaps` | The honesty inventory: pending/blocked tasks, open audit findings, uncertain elements, unverified pages. **Anything not covered is listed here with its reason — nothing fails silently.** |
| **API inventory** | `report show api` or `api-export <id>` | Observed endpoints (method, path template, real request/response examples). Observed facts only — nothing inferred. |
| **Functionality** | `report show functionality` | Every element found + its task status or explicit disposition |
| **Forms** | `report show forms` | Fields, labels, declared validation rules, conditional fields, probe results (`rejected_by: html5 / server / accepted`) |
| **Business logic** | `report show business-logic` | Workflows, action-level transitions, URL-structure relationships |
| **Hierarchy** | `report show hierarchy` | The application tree with page states |
| **Evidence** | `evidence list <id>` | Manifest of stored request/response bodies (sha256-addressed files under `evidence/<engagement>/`) |

Export any of them: `report export api --engagement <id> --format xlsx --out api.xlsx` (`json` / `csv` / `html` / `xlsx`).

**Understanding the statuses** — every control ends in exactly one of these:

| Status | Meaning |
|---|---|
| `VERIFIED` | Executed; expected evidence captured (or none was expected) |
| `NEEDS_REVIEW` | Executed but the outcome needs human/AI judgment (e.g. no network evidence where some was expected) |
| `FAILED` | Could not execute — reason recorded |
| `BLOCKED` | The safety policy refused — reason recorded |
| `NOT_APPLICABLE` | Deliberately skipped, with a recorded disposition (e.g. logout button — clicking it would kill the session) |

If a status is `NEEDS_REVIEW`/`FAILED`/`BLOCKED`, the **gaps report** explains why — and if an AI is connected, it can read the captured evidence and request a smarter retry (`docs/AI_DRIVER.md`).

---

## 5. Testing & project layout

```bash
.venv/bin/python -m pytest tests -q    # 271 tests; needs the Docker Postgres up
```

Each test run creates its own throwaway database and drops it afterwards. `ruff` and `mypy` are clean.

```
src/wde/            the engine (browser, discovery, exploration, forms, scrolling,
                    network, correlation, roles, auditor, reporting, evidence,
                    state, ai, engagement, cli, mcp_server)
migrations/         database schema (Alembic, 22 tables)
tests/              unit / integration / acceptance + two fixture applications
docs/               architecture, database design, decisions log (D-001…),
                    known issues (KI-001…), AI driving guide (AI_DRIVER.md)
plan.md             the approved specification
configs/example.yaml   full worked configuration
```

## 6. Status and honest limits

Implementation roadmap (Phases 0–10) complete, plus post-roadmap work: auditor keyboard pass, fingerprint normalization, negative-value probing, the MCP server, and the AI-in-the-loop with a checkable stopping condition. Known limitations are recorded openly in `docs/KNOWN_ISSUES.md` — element identity is probabilistic by design (uncertain items are flagged, never silently merged), the auditor shares the explorer's fundamental senses, real-client factors (WAFs, SSO, bot detection) need engagement-time calibration. Where the tool *cannot* know something, it reports "needs review" — never a confident guess.
