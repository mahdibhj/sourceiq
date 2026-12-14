# Autonomous agents

Agents Studio workflows are normally drawn by hand: a person decides which steps run, in which order, how
often, and when the run ends. SourceIQ also lets an agent take over those decisions, at two levels:

| Level | Name | The agent decides | The human decides |
|---|---|---|---|
| **N1** | Assisted planning | the whole plan, rendered as a draft workflow | reviews/edits the draft, then runs it like any workflow |
| **N2** | Autonomous execution | which tool to call next, with which arguments, how often, and when to stop | the charter (objective, authority, budgets) and the outcome of escalations |

Both levels reuse the existing engine and its run tables ([`AGENTS_ENGINE.md`](./AGENTS_ENGINE.md)) and the
Studio ([`AGENT_BUILDER.md`](./AGENT_BUILDER.md)). Code lives in `backend/apps/agents_runtime`
(`perception.py`, `planner.py`, `render.py`, `tools.py`, `tool_runtime.py`, `reasoning.py`, `costs.py`) and
`backend/apps/agents_studio` (charter models, endpoints, eval tasks).

## 1. Principle: autonomy over the path, governance over the effect

An agent cannot be autonomous about the source of its authority: someone decides that it exists, which data
it may touch, and who pays for its tokens. What it *can* own is the process — which steps, in which order,
how many times, whether the result is good enough, when to stop.

| Decision | Drawn workflow | Autonomous run (N2) |
|---|---|---|
| Which steps, in which order, how often | Human, on the canvas | Agent, at run time |
| What data to look for | Human (Prompt Builder) | Agent |
| Whether the result is good / when to stop | Human (conditions, graph end) | Agent, gated by a critic and runtime limits |
| **What the objective is** | Human | **Human** |
| **What the agent may do** | Human | **Human** (the charter) |
| **Who pays, and how much** | Human | **Human** (the charter's budgets) |

Guardrails therefore move **from the graph to a contract**. In a drawn workflow, authority is implicit in the
shape of the graph; an autonomous run has no graph, so its authority is written explicitly in an
`AgentCharter` — readable, versioned and auditable.

The run still produces a graph-shaped trace: an autonomous run is a `WorkflowRun(kind="autonomous")` with one
`WorkflowNodeRun` per action, so the same run tables, cost aggregation and Ops views apply.

## 2. N1 — assisted planning

`POST /api/v1/projects/{project_id}/plan-agent/` (`PlanAgentView`; Studio: **Plan an agent** on the Agents
Studio list) takes an objective, a data source and optionally a list of granted tools (default: every
read-authority tool). Nothing executes; the output is a draft workflow.

1. **PERCEIVE** (`perception.relevant_catalog_context`). A compact catalog summary — tables with up to 30 key
   columns each (`name:type`, `*` for primary keys) and truncated descriptions, at most 80 tables and 12 000
   characters, truncation flagged explicitly. One LLM call narrows it to the tables relevant to the objective;
   any provider failure or unusable answer falls back to the full bounded summary.
2. **PLAN** (`planner.plan`). One `generate_structured` call returns
   `{reasoning, steps: [{intent, tool, args, expected_output_kind, why}], unknowns, confidence}`. The plan is
   validated before anything is written: every `tool` must be granted and every `expected_output_kind` must be
   a real `TypedNodeOutput` kind. An invalid plan returns 400 (`plan_error`); a provider error returns 502.
3. **RENDER** (`render.create_proposed_workflow`). A `prompt` trigger plus one node per step, wired by
   sequential `default` edges, written through the same full-replace path as a normal save
   (`graph_ops.apply_graph`). `filter_relevant_items`/`chunk_input` steps are auto-wired to read the previous
   node. The workflow is created as a `draft` with `is_agent_generated=True`, `generated_from_objective` and
   `generated_plan`; the canvas shows a "generated from" banner.

The approved plan *is* a `WorkflowDefinition`, editable in the Studio like any other — N1 makes building
faster rather than competing with the builder.

## 3. N2 — the charter (`AgentCharter`)

```python
class AgentCharter(models.Model):
    # Intention
    objective            # free text: the goal
    success_definition   # how success is judged (read by the critic, §4.4)
    out_of_scope         # what the agent must not attempt
    # Authority (deny by default)
    granted_tools        # whitelist of ToolSpec slugs
    data_scope           # {"datasource_ids": [...], "domains": [...]}, validated against the project
    write_authority      # "none" | "draft_only" (default)
    # Per-run hard budgets — each ceiling is terminal
    max_iterations       # default 20
    max_tool_calls       # default 50
    max_tokens           # default 200 000, aggregated from LLMCallLog
    max_wall_clock_s     # default 600
    max_cost_usd         # default 1.0, tokens × indicative provider rate
    # Per-period budget (admission control)
    period               # day | week | month (rolling window)
    period_max_cost_usd  # default 50.0
    # Escalation
    escalation_target    # a project role
    on_budget_exhausted  # halt | escalate (default) | return_partial
```

Three principles are enforced by the runtime, never delegated to the model:

- **Deny by default.** `granted_tools` is a whitelist. A tool that is not granted is never presented to the
  model; if the model asks for it anyway, the action is recorded as failed and the run stops.
- **Budgets are hard ceilings.** They are checked before every turn; the model cannot grant itself one more.
- **Write authority is capped at `draft_only`.** There is no "write with approval" choice: it cannot be
  stored. An agent is free on its *path*, never on its *effect* — whatever it produces is a draft a human
  promotes.

**Versioning.** Every create or update snapshots the authority-relevant fields into an immutable
`AgentCharterVersion` (`version_number`, `snapshot`). A run pins the latest version
(`WorkflowRun.charter_version`), so it is always auditable against the exact contract it ran under.

**Admission control.** Before a run (or an eval case) starts, the charter's estimated spend over the rolling
period window is compared with `period_max_cost_usd`; when exhausted the request is refused with 429
(`period_budget_exhausted`).

## 4. N2 — the reasoning loop (`reasoning.py`)

`POST /projects/{project_id}/agent-charters/{id}/run/` creates a `WorkflowRun(kind="autonomous")` and
returns its id at once; `drive_autonomous_run_task` (Celery) drives the loop:

```
charter ─▶ PERCEIVE (once) ─▶ ┌─ budget / cancel check
                              │   DECIDE (one LLM turn: next action, or finish)
                              │   ├─ action ─▶ EXECUTE granted tool ─▶ record WorkflowNodeRun ─┐
                              │   └─ finish ─▶ CRITIQUE ─┬─ PASS ─────▶ completed            │
                              │                          ├─ ABORT ────▶ failed               │
                              │                          ├─ ESCALATE ─▶ paused (inbox)       │
                              └──────────────────────────┴─ RETRY ────▶ continue ◀───────────┘
```

### 4.1 Perceive

`relevant_catalog_context` (§2) on the charter's data source — the first data source in `data_scope`, else
the project's first. Computed once at the start of the run and carried through pauses.

### 4.2 Decide

Each turn is one `generate_structured` call given the objective, `success_definition`, `out_of_scope`, the
catalog summary, the history of previous steps and the menu of granted, executable tools. It returns
`{reasoning, finish, action: {tool, args, intent}, answer, coverage}`. Tool selection uses structured output,
not provider-native tool calling, so the provider-agnostic LLM client is unchanged and every call is logged
the same way (`LLMCallLog.ScopeType.AGENT_AUTONOMOUS`, attributed to the run).

### 4.3 Execute — the tool registry

`tools.py` declares one `ToolSpec` per plannable capability: `slug`, a model-facing `description`, a light
`args_schema`, the `output_kind` it produces, an `authority` (`read`/`write`), an `indicative_cost` and a
`build_config(args)` that produces the real node config. The registry re-exposes existing node types:
`catalog_data`, `document`, `custom_input`, `json_extraction`, `filter_relevant_items`, `chunk_input`,
`get_answer`, `execute_query`, `http_tool` (write authority) and `call_agent`. `GET
/projects/{id}/agent-tools/` serves it to the charter editor.

In an autonomous run, `tool_runtime.execute_tool` executes **`get_answer`** (an LLM call) and
**`execute_query`** (read-only SQL against the charter's data source). Both go through the same primitives
and guardrails as the graph engine — `run_read_only_query` keeps `validate_read_only_select`, the row cap and
the timeout. An autonomous agent inherits every existing guardrail and adds its own. Catalog context comes
from PERCEIVE, so `catalog_data` is not needed as a tool. Each action records a `WorkflowNodeRun` with the
tool's bounded output; history entries are truncated (1 500 characters per result) to keep the context
bounded.

### 4.4 Critique

A `finish` must include a non-empty `coverage` statement (what was and was **not** covered); a finish without
one is rejected and the loop continues. A valid finish is then judged by an adversarial critic
(one `generate_structured` call):

- instructed to **refute** that the answer meets `success_definition`, defaulting to non-PASS when uncertain;
- shown the answer, the agent's coverage claim and **mechanical evidence** (each query's row count and
  columns), but **not** the reasoning that produced the answer — so it judges the result, not the
  justification.

It returns `{verdict: PASS|RETRY|ESCALATE|ABORT, gaps, evidence}`. Only PASS ends the run as `completed`.
RETRY feeds the gaps back into the history and continues — at most three times, after which the run fails.
ABORT fails the run. ESCALATE pauses it for a human. The verdict is stored in `result.critic_verdict`, and
the charter's run list reports the **critic PASS rate** — a critic that passes nearly everything is broken,
not excellent.

### 4.5 Termination, budgets and loop pathologies

Checked by the runtime, in this order, before each turn:

| Condition | Outcome |
|---|---|
| Run status set to `cancelled` (kill switch) | Stops at the turn boundary, `cancelled`. |
| A per-run budget reached (iterations, tool calls, wall clock, tokens, cost) | `on_budget_exhausted`: `escalate` → paused, resumable; `halt` → completed with "Halted: … budget exhausted"; `return_partial` → completed with the best answer so far. |
| Same `(tool, args)` requested three times (oscillation) | Paused for escalation. |
| Three consecutive failed actions (no progress) | Paused for escalation. |
| Planning call fails (`LLMError`) | Failed. |
| Ungranted tool requested | Failed, with a failed `WorkflowNodeRun` recording the refusal. |

A run's final `result` is `{answer, coverage}` (plus `critic_verdict` when a critic ruled).

## 5. N2 — escalation, Ops inbox and kill switch

**Escalation is the exception path, triggered by rules** (critic ESCALATE, oscillation, no progress, an
exhausted budget with `on_budget_exhausted=escalate`), not by a node's position in a graph. The loop's working
state (history, counters, perception, best answer) is checkpointed as JSON in `WorkflowRun.pause_state`, and
`pending_interrupt` records `{reason, gaps}` for the human.

| Endpoint | Purpose |
|---|---|
| `GET /projects/{id}/agent-escalations/` | The **escalation inbox**: this project's paused autonomous runs with their reason and gaps. |
| `POST /projects/{id}/agent-runs/{run_id}/resume/` | Resume with optional human guidance (`answer`), appended to the history; the loop continues from the checkpoint. Requires the `approve` permission. |
| `POST /projects/{id}/agent-runs/{run_id}/cancel/` | **Kill switch**: a paused run is finalized immediately; a running one is flagged `cancelled` and stops at the next turn (cooperative cancel). |
| `GET /projects/{id}/agent-runs/{run_id}/trace/` | Live trace: status, steps (tool, intent, output, error, timing), result, pending escalation and estimated spend. The UI polls it while the run is active. |
| `GET /projects/{id}/agent-charters/{id}/runs/` | The charter's recent runs (eval runs flagged by `eval_case_id`) and the critic PASS rate. |

Permissions follow the Agents Studio module (`view`/`edit`/`run`/`approve`); see
[`ROLES_AND_PERMISSIONS.md`](./ROLES_AND_PERMISSIONS.md).

## 6. N2 — evaluation per charter

`AgentCharterEvalCase` is a replayable case: an optional `objective` override (blank = the charter's own
objective, the most important regression case) and an assertion on the run's final answer, using the same
operator language as Studio test cases and If conditions (`equals`, `contains`, `starts_with`, `ends_with`,
`gte`, `lte`, `lt`, `gt`).

`POST …/eval-cases/{id}/run/` and `…/eval-cases/run-all/` queue `run_charter_eval_case_task` per case. Each
case drives the **real** reasoning loop under the charter's contract — same budgets, critic and escalation
rules — and counts toward the charter's period spend (re-checked inside the task, so a large suite cannot
overspend). The case records `last_status` (`passed`/`failed`, or `error` when the run ended without a final
answer — escalated, failed, cancelled or halted), `last_actual`, `last_run_id`, `last_critic_verdict` and
`last_cost_usd`, so a suite reports quality and price per case. The run itself stores what it pursued in
`WorkflowRun.objective_override`.

## 7. Frontend

The Agents Studio list page offers **Plan an agent** (N1) and **Charters** (`charters-manager.tsx`): charter
create/edit (objective, write authority, budgets, tools), run launch, the charter's run list with live trace,
the escalation inbox with resume/cancel, and the eval panel (add cases, run one, run all). See
[`frontend/FRONTEND_SCREENS.md`](./frontend/FRONTEND_SCREENS.md).

## 8. Failure modes and mitigations

| Failure mode | Mitigation in place |
|---|---|
| Non-convergence (turns without progress) | `max_iterations`, plus the no-progress rule (three failed actions in a row → escalate). |
| Cost explosion | Runtime-enforced token/cost/wall-clock ceilings per run, period admission control per charter, live spend in the trace. |
| Plausible but wrong result | Adversarial critic with mechanical evidence; `draft_only` write authority; read-only SQL. |
| Context drift | Bounded perception (12 000 chars) and truncated per-step history. |
| Tool oscillation | `(tool, args)` repetition detection → escalation. |
| Silent partial success | A finish without a coverage statement is rejected. |
| Critic rubber-stamping | Critic PASS rate reported per charter. |

## 9. Not yet implemented

- **N3 — full autonomy:** spawning sub-agents with strictly decreasing budgets (`call_agent` and
  `parent_run` exist for graph runs, not for autonomous runs), procedural memory learned from previous runs,
  and reformulating the objective.
- **More autonomous tools:** `http_tool`, `call_agent`, `filter_relevant_items` and `chunk_input` are in the
  registry but not executable in an autonomous run (only `get_answer` and `execute_query` are).
- **Native provider tool calling**, a generic `tool` node usable in drawn graphs, and MCP servers as extra
  tool sources.
- **LangGraph form of the loop:** the reasoning loop is a Python loop with a JSON checkpoint
  (`pause_state`), not a checkpointed `StateGraph`, and it publishes no realtime events (its trace is polled).
- **Plan-confidence escalation:** the planner's `confidence`/`unknowns` are recorded for N1 plans but are not
  escalation triggers in N2.
- **N1 control flow:** planned workflows are linear; loops, branches and human pauses are added by hand in
  the Studio.
- **Role-based escalation routing:** `escalation_target` is stored but the inbox lists every paused run of
  the project.
