# web-discovery-engine (iExplorer)

AI-powered, application-agnostic web application **discovery** engine: explores web applications through a real browser, maps the complete UI hierarchy, captures and correlates API traffic, and produces an evidence-based application / API / business-logic inventory used as the baseline for penetration testing.

**CLI-only.** No dashboard. Not a vulnerability scanner — see `plan.md` §19.

## Status

**Implementation roadmap complete (Phases 0–10)** — see `docs/IMPLEMENTATION_STATUS.md`. Test evidence: 245/245 tests, ruff clean, mypy clean. Specification: `plan.md`. Architecture: `docs/SYSTEM_ARCHITECTURE.md`. Database: `docs/08_database_design.md`. Decisions: `docs/DECISIONS_LOG.md`. Open limitations: `docs/KNOWN_ISSUES.md`.

## Quick start

```bash
python3.13 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/playwright install chromium

docker compose up -d postgres      # PostgreSQL 15 on localhost:5433
cp .env.example .env               # set WDE_DATABASE_URL (and credentials/keys when needed)
.venv/bin/wde db upgrade           # apply migrations (22 tables)

# validate + create an engagement
.venv/bin/wde engagement validate --file configs/example.yaml
.venv/bin/wde engagement create --file configs/example.yaml

# verify the environment
.venv/bin/wde selftest browser     # Chromium launches and navigates
.venv/bin/wde spike identity       # element-identity spike (Phase 0 acceptance)
```

Run tests: `.venv/bin/python -m pytest tests -q` (unit tests run without Docker; integration/acceptance tests need the Postgres container up — each run creates its own ephemeral `wde_test_<uuid>` database and drops it afterwards).

## Layout

```
src/wde/            engine packages (engagement, state, browser, ai, identity, evidence, cli)
migrations/         Alembic chain — the implementable form of the schema
tests/              unit / integration / acceptance + fixture app (tests/fixtures/spike_app)
docs/               authoritative specification and design documents
plan.md             approved specification (single source of truth until docs/ docs supersede)
```
