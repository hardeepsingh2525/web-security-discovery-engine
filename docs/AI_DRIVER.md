# Driving the engine with an AI brain (D-049)

This is the operating procedure for an AI assistant (e.g. a subscription Claude
session with this project's MCP server connected) to drive the discovery engine
to converged coverage. The division of labor is fixed:

| Component | Role | Hard rule |
|---|---|---|
| **Engine** | discovers, executes, records, refuses to finish while work remains | cannot bluff |
| **AI brain** | reads evidence, judges, requests targeted work | can only *request* — `enqueue_task` is its only write path |
| **Ledger** | every action is a task with recorded evidence | nothing happens outside it |

The AI has **no raw HTTP send capability** and **no path around PolicyGate**.
Every request it makes becomes a dedup-keyed, policy-gated, recorded task that
the executor performs on the next round — exactly like every other task.

## The tools (all via the `wde-mcp` server)

| Tool | Direction | Purpose |
|---|---|---|
| `run_status` | read | control state + coverage summary |
| `report_show` / `report_export` | read | all nine reports (start with `coverage` and `gaps`) |
| `api_inventory` | read | observed-facts API inventory |
| `review_queue` | read | NEEDS_REVIEW / FAILED / BLOCKED tasks with reasons, element context, evidence pointers |
| `task_exchanges` | read | captured request/response pairs for one task (redacted bodies) |
| `enqueue_task` | **write** | request one targeted action: `op` + `element_id` + `reason` (+ `input_value` for fill). Dedup-keyed: identical re-requests collapse. |
| `converge` | drive | engine+auditor rounds to the checkable stopping condition |
| `run_start` / `run_resume` / `run_control` | drive | raw run control (the AI rarely needs these; `converge` wraps them) |

## The loop

```
1. converge(engagement_id, max_rounds=3)     # engine explores everything it can
2. review_queue(engagement_id)               # what needs judgment
3. for each review item worth resolving:
     task_exchanges(task_id)                 # read the failing request/response
     decide the better value/op
     enqueue_task(element_id, op, input_value, reason="why this value")   # request it
4. converge again                            # engine executes the requests
5. repeat 2–4 until the stopping condition holds
```

## The stopping condition (never "the AI feels done")

Convergence is a **checkable** ledger state, computed by `converge`/`run_status`:

- **converged = true** requires: `open_tasks == 0` **and** `open_audit_findings == 0`
  (actionable findings; informational mutation notes are named residuals).
- Terminal `NEEDS_REVIEW` / `FAILED` / `BLOCKED` tasks never silently disappear:
  they are named residuals in the `gaps` report. The brain should attempt to
  resolve them via `enqueue_task`; whatever remains unresolved is *reported as
  unresolved*, which is the honest result.
- The loop terminates when a full round produces nothing new, or the round cap
  is hit — either way the final state and residuals are stated explicitly.

**Report to the operator, always:** converged true/false + the residual list
(from `report_show gaps`) + what was attempted. "Partial with named residuals"
is a valid, honest outcome; a bluff is not.

## Rules for the brain

1. Every `enqueue_task` needs a real `reason` (what the evidence showed, what
   you're trying). Blank or fabricated reasons are refused.
2. Only ops the engine supports: `click, fill, select, hover, focus, upload,
   dropzone, drag, key_sweep`. Nothing else exists — there is no delete, no
   raw request, no scope change.
3. Use `task_exchanges` *before* requesting: cite the actual response (e.g.
   "422: coupon code invalid") in the reason.
4. Never assume an endpoint or field the inventory doesn't show ("never invent").
5. You cannot: reorder the queue, delete tasks, change the profile/scope/side-
   effect policy, or execute anything directly. This is by design (D-049).

## White-box cross-check (the independent validator)

The engine is black-box by design — it can never *prove* it found everything.
The strongest independent check is a **different pair of eyes: the
application's own code**. If the operator can provide source access (repo,
routes file, sitemap, OpenAPI/Swagger spec), the brain adds this phase:

```
1. api_inventory(engagement_id)      # what the engine OBSERVED
2. functionality_report(...)         # what UI the engine SAW
3. read the application source       # routes, views, controllers, OpenAPI
4. diff: endpoints/surfaces defined in code but absent from the inventory
5. for each gap: request exploration via enqueue_task (if it is UI-reachable)
   or report it as "exists in code, not UI-reachable" — a named finding
```

Output: a coverage verdict with three named lists — **observed**, **exists but
not UI-reachable**, and **unknown**. This is the closest thing to a guarantee
black-box exploration can have: the code says what exists; the engine says what
it reached; the diff is the truth about coverage.

## Safety reminders

- The engagement's `execution.profile` still governs everything: in `prod`,
  Category-2/3 requests (including AI-requested submits) are default-denied and
  recorded as BLOCKED. The brain works within the policy; it cannot loosen it.
- `external_side_effects: deny` blocks email/notification flows regardless of
  who requested them.
- Credentials stay in environment variables; they never appear in reports,
  exchanges (redacted), or AI context.
