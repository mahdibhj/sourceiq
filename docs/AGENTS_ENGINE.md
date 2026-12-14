# Agents Engine

The execution engine behind Agents Studio and Agents Workspace. A workflow drawn on the Studio canvas
(`WorkflowDefinition` / `WorkflowNode` / `WorkflowEdge`, see [`AGENT_BUILDER.md`](./AGENT_BUILDER.md)) is
compiled into a [LangGraph](https://github.com/langchain-ai/langgraph) `StateGraph`, executed by a Celery
worker, checkpointed in Postgres, and streamed to the browser over a Django Channels WebSocket.

Related documents:

- [`backend/COMPILER.md`](./backend/COMPILER.md) — the canvas → `StateGraph` translation in detail.
- [`AGENT_BUILDER.md`](./AGENT_BUILDER.md) — the node vocabulary, the Studio builder and the Agents Workspace chat.
- [`AUTONOMOUS_AGENT.md`](./AUTONOMOUS_AGENT.md) — agent planning (N1) and charter-driven autonomous runs (N2), which reuse this engine's run tables.

## 1. Scope and principles

The engine gives Studio workflows the capabilities expected of a modern agent runtime — typed shared state
with reducers, real cycles, checkpointing and resumption, native human-in-the-loop interrupts, token
streaming, sub-workflows and per-node retries — while keeping two structural guarantees:

- **Typed ports, never generic JSON between nodes.** Every value a node writes into the shared state is a
  tagged, typed output (§3.1). LangGraph only requires *a* state schema; this one is deliberately strict.
- **Draft, never decide.** An agent output that needs human review still waits for it. `project_intervention`
  is a real blocking pause, not a documentation convention (§5.4).

What the engine owns: compilation and execution of a saved graph. What it does not touch: the React Flow
canvas, the `WorkflowDefinition`/`WorkflowNode`/`WorkflowEdge` models as the editable source of truth, save-time
graph validation (`agents_studio/dag.py`, `graph_rules.py`), the SQL read-only guardrail of
`run_read_only_query`, authentication, permissions and multi-tenancy.

**No free-code node.** Studio is a closed canvas with a fixed node vocabulary. A node that runs arbitrary
user-written Python would break the no-code model and open a separate security surface (sandboxing, resource
limits, injection), so the canvas is intentionally less expressive than raw LangGraph.

**LangGraph only, not LangChain.** Every LLM call still goes through the shared client
`apps/llm/client.py` (`generate_structured`, `generate_text_stream`; providers Claude, ChatGPT, Azure OpenAI).
A LangGraph node function is a plain Python wrapper around that client, returning a state delta.

## 2. Architecture

```
┌─────────────────────────────────────────────────────────────────────┐
│  Agents Studio                                                       │
│  React Flow canvas → WorkflowDefinition / WorkflowNode / WorkflowEdge │
│  Save-time validation (dag.py, WorkflowGraphSaveSerializer)          │
└───────────────────────────────┬─────────────────────────────────────┘
                                │ compile (once per run)
                                ▼
┌─────────────────────────────────────────────────────────────────────┐
│  apps.agents_runtime — WorkflowCompiler                              │
│  Django graph → langgraph.graph.StateGraph(AgentRunState)            │
│  NODE_EXECUTORS[node_type] → LangGraph node function                 │
└───────────────────────────────┬─────────────────────────────────────┘
                                │ .compile(checkpointer=PostgresSaver)
                                ▼
┌─────────────────────────────────────────────────────────────────────┐
│  Celery worker runs .invoke(...)                                     │
│  Every node publishes run events onto the session's Channels group   │
└───────────────────────────────┬─────────────────────────────────────┘
                                │ WS: /ws/agents-workspace/sessions/{id}/
                                ▼
┌─────────────────────────────────────────────────────────────────────┐
│  Agents Workspace / Studio Test Run (useSessionSocket)               │
│  Receives: run/node events, tokens, interrupt_requested              │
│  Answers a pause → resume → Command(resume=...)                      │
└─────────────────────────────────────────────────────────────────────┘
```

Three Django apps share the work:

| App | Responsibility |
|---|---|
| `agents_studio` | Workflow definitions, graph save/validation, versions, templates, test cases, secrets, charters. |
| `agents_runtime` | The compiler, node executors, typed state, run tables (`WorkflowRun`, `WorkflowNodeRun`), the autonomous reasoning loop. |
| `agents_realtime` | ASGI/WebSocket layer: JWT auth for sockets, the per-session consumer, run-event publishing, the resume task. |
| `agents_workspace` | Chat sessions/messages, per-node result caches, chat-reply finalization. |

Infrastructure reuses what already exists: **Redis** is both the Celery broker/result backend and the
Channels layer (`channels_redis`); **Postgres** holds the LangGraph checkpoint tables next to the product data.

## 3. Shared foundations

### 3.1 `AgentRunState` — the typed state (`agents_runtime/state.py`)

```python
class AgentRunState(TypedDict):
    node_outputs: Annotated[dict[str, TypedNodeOutput], merge_node_outputs]  # keyed by node label
    trigger: TriggerRef            # {session_id, message_id} — referenced, never copied
    run_id: NotRequired[int]       # the WorkflowRun, so LLM calls are attributed per run
    loop_stack: list[LoopFrame]    # {node_label, index, item} — one frame per enclosing ForEach
    repeat_counts: dict[str, int]  # body passes started, per repeat_until
```

`TypedNodeOutput` is a union discriminated by `kind`. Each variant references data by id + type
(`DsTableRef`, `ProjectKpiRef`, `AttachmentRef`) or carries a *sealed*, kind-tagged payload for LLM-shaped
data:

| `kind` | Produced by | Main fields |
|---|---|---|
| `prompt` | `prompt` | `message_id` |
| `catalog_data` | `catalog_data` | `datasource_id`, `groups`, `filtered`, `data` |
| `document` | `document` | `attachments`, `text` |
| `custom_input` | `custom_input` (Variable) | `input_type`, `text` |
| `json_extraction` | `json_extraction` | `value` |
| `get_answer` | `get_answer`, `call_agent` | `answer`, `error`, `response_value` |
| `execute_query` | `execute_query` | `query`, `result`, `error` |
| `ask_user` | `ask_user` | `answer`, `text` |
| `project_intervention` | `project_intervention` | `decision`, `edited_payload` |
| `http_tool` | `http_tool` | `status_code`, `body`, `error` |
| `filter_relevant_items` | `filter_relevant_items` | `items`, `text` |
| `chunk_input` | `chunk_input` | `chunks`, `text` |
| `loop_accumulator` | the reducer (never a node) | `by_index` |

**The reducer.** `merge_node_outputs` replaces by default (one value per label). A node running inside a
ForEach writes a `LoopContribution` (`{kind: "loop_contribution", index, value}`); the reducer folds it into
that label's `LoopAccumulator`, keyed by iteration index — order-independent, since iterations run in
parallel. This accumulator is what Incremental Variables and same-iteration references read.

`merge_node_outputs` is defined *before* `AgentRunState` on purpose: `Annotated[...]` evaluates its metadata
immediately, so a string or forward reference would silently be ignored as a reducer and the channel would
fall back to last-write-wins.

**Addressing.** State is keyed by node **label** — the same reference the Prompt Builder stores — while
LangGraph nodes are named by `str(node.id)`. Two nodes of different types sharing a label would collide in
`node_outputs`; a reference checks the output's `kind` against the step's `nodeType`, so a mismatch resolves
to nothing rather than to the wrong data.

### 3.2 The compiler

`WorkflowCompiler(workflow).build(run)` turns the current graph into a `StateGraph`; see
[`backend/COMPILER.md`](./backend/COMPILER.md) for the full rules. In short:

1. Loads every node and edge; `group` nodes are excluded (purely visual) but still walked through when
   resolving a node's enclosing container.
2. Resolves `NODE_EXECUTORS[node.node_type]` for each node; a type with no executor raises
   `NodeExecutorNotRegistered` at compile time.
3. Translates edges: `default` → `add_edge`; `on_success`/`on_failure` → one `add_conditional_edges` per
   source; `condition_true`/`condition_false` → the If router; `loop_body` → the Repeat Until back-edge;
   ForEach bodies → `Send` fan-out.
4. Compiles with the Postgres checkpointer. Pauses are produced by `interrupt()` calls inside the
   `ask_user`/`project_intervention` node functions, not by an `interrupt_before` list.

A run compiles its graph **once, when it starts** (and again on resume). Editing a workflow does not change
a run that is already executing.

### 3.3 Run records — `WorkflowRun` / `WorkflowNodeRun`

LangGraph's `PostgresSaver` checkpoints the full state at every super-step in its own tables
(`checkpoints`, `checkpoint_writes`, `checkpoint_blobs`). The Django run tables are a **lightweight mirror for
audit and run history**, never read by the engine to decide what runs next.

| Table | Role |
|---|---|
| `WorkflowRun` | One row per run: `kind` (`graph`/`autonomous`), `workflow`, `session`, `message` (the triggering chat message), `status` (`running`/`paused`/`completed`/`failed`/`cancelled`/`abandoned`), `langgraph_thread_id`, `parent_run` (set for `call_agent` sub-runs), `started_at`/`finished_at`. Autonomous runs additionally use `charter_version`, `result`, `pause_state`, `pending_interrupt`, `objective_override`, `eval_case_id`. |
| `WorkflowNodeRun` | One row per node **execution** — per ForEach iteration and per Repeat Until pass: `node_label`, `node_type`, `status` (`running`/`completed`/`failed`), `loop_index`, `error_message`, timings, `output` (autonomous runs only). Not a FK to `WorkflowNode`, because a graph save recreates nodes with new ids. |

Rows are written by the executor wrappers (`_tracked`, `_looped_tracked`, `_streaming_final_tracked`): a
`WorkflowNodeRun` is created when a node starts and closed as completed or failed. A node that pauses on an
`interrupt()` deletes its in-progress row; the node re-runs from the top on resume and records a fresh one.
Synthetic plumbing nodes (ForEach stage barriers, the Repeat Until counter) never get a row.

**Checkpoint isolation.** `langgraph_thread_id` is derived in `WorkflowRun.save()` as
`"{project_id}:{session_id}:{run_pk}"` (autonomous runs: `"{project_id}:autonomous:{run_pk}"`), never a bare
auto-increment id. A run in one project cannot structurally resume another project's checkpoint.

**Cost attribution.** `get_answer` calls pass `workflow_run_id` to the LLM client, so `LLMCallLog` rows can be
aggregated per run (`agents_runtime/costs.py`: `run_spend`, `run_spend_map`) as well as per agent
(`agent_spend`). Rates are indicative public list prices in USD, for visibility, not billing.

**Checkpointer setup.** `_postgres_checkpointer()` connects to the same database as Django with a separate
`psycopg` connection. `PostgresSaver.setup()` (idempotent DDL) runs once per process per database, not per
run, to avoid catalog-lock contention when many runs start concurrently.

## 4. Run lifecycle

```python
run = WorkflowRun.objects.create(workflow=workflow, session=session, message_id=...)
with _postgres_checkpointer() as checkpointer:
    graph = WorkflowCompiler(workflow, ...).build(run).compile(checkpointer=checkpointer)
    config = {"configurable": {"thread_id": run.langgraph_thread_id},
              "recursion_limit": compiler.recursion_limit}
    final_state = graph.invoke(initial_state, config=config)
```

Entry points:

| Entry point | Used by |
|---|---|
| `compiler.run_workflow(workflow, session, message_id, ...)` | Generic run; emits `run_started`. |
| `compiler.resume_workflow(run, resume_value, ...)` | Continues a `paused` run with `Command(resume=resume_value)`. |
| `chat_reply.run_workflow_for_message(session, message, assistant_message)` | A chat turn: runs the workflow, then finalizes or pauses the assistant reply. |
| `chat_reply.resume_workflow_for_message(run, payload)` | Resume side of a chat turn. |

Dispatch is asynchronous: posting a chat message (`AgentChatMessageView`) or a Studio Test Run
(`WorkflowTestRunView`) creates the user message and a pending assistant reply, then queues
`agents_workspace.tasks.run_get_answers_for_message_task`, which calls `run_workflow_for_message`. The HTTP
request returns immediately; long fan-outs never hit the web worker timeout.

Outcome handling in `_drive`:

- An exception (compile error, node failure, undecidable If, Repeat Until cap) marks the run `failed`, emits
  `run_failed`, and the chat reply is finalized with "This agent couldn't complete its run: …" instead of
  staying in a "thinking" state.
- An `interrupt()` (`__interrupt__` in the result) marks the run `paused` and emits `interrupt_requested`;
  the assistant reply becomes `pending_user_input` with the interrupt payload and `run_id` in
  `pending_interrupt`.
- Otherwise the run is `completed`, emits `run_completed`, and the chat reply is finalized from the
  workflow's final Get Answer node (see [`AGENT_BUILDER.md`](./AGENT_BUILDER.md) §9.3).

**Live progress narration.** While a chat run executes, each tracked node writes a short label to the
assistant message's `current_step` ("Running “Extract Line Items”…", "Running across 5 items in …",
"Preparing the final answer…"), which the chat screen shows in place of a generic spinner.

**Recursion limit.** LangGraph counts every super-step against a recursion limit (default 25). The compiler
raises it by each Repeat Until's worst case (`max_iterations × (body size + 4)`), so the thing that stops a
loop is always the engine's own `max_iterations` cap, never an opaque `GraphRecursionError`.

## 5. Node execution

### 5.1 Triggers

`prompt` is the graph entry point (`add_edge(START, prompt)`); exactly one is required. Its node function
writes a `PromptOutput` referencing the triggering message — no LLM call. Its `config.trigger_type`
(`explore_data_source` / `sql_dev`) controls Agents Workspace eligibility.

### 5.2 Inputs / outputs (`inputs_outputs.py`)

Pure, deterministic functions, never an LLM call:

| Node | Behaviour |
|---|---|
| `catalog_data` | `build_catalog_export(datasource, groups)` for the session's data source, once per run. If its **Filter** is enabled and its field belongs to a configured group, the matching group is narrowed by the connected JSON Extraction node's array of ids (`catalog_filter.py`, IN / NOT IN). |
| `document` | The triggering message's attachments (by reference) and its text. |
| `custom_input` (Variable) | `url` / `manual_entry` / `prompt_input` resolve to the triggering message's text. `incremental` assembles a loop's per-iteration results (§5.5). |
| `json_extraction` | `loop_stack[-1].item[extract_attribute.key]` — the current loop item's attribute. |

### 5.3 Actions

| Node | Behaviour |
|---|---|
| `get_answer` | Builds the prompt from its Prompt Builder steps (manual text, the Answer Structure instruction, and Workflow Input references resolved from `node_outputs` or the current loop item), calls `generate_structured`, caches the result in `AgentChatMessageGetAnswer` keyed by `(message, node_id, loop_index)`, and extracts its configured `response_value` once. An empty prompt skips the call (an empty, non-error answer). An `LLMError` is cached and returned as the output's `error`, not raised. |
| `execute_query` | Resolves Query Content (manual SQL, or a linked Get Answer's `response_value` — the same-iteration one when both are in one ForEach) and runs `run_read_only_query` against the session's data source (single read-only `SELECT`/`WITH`, 1000-row cap, 30 s timeout). Cached in `AgentChatMessageExecuteQuery`. Errors are cached and returned as `error`. |
| `filter_relevant_items` | Reads a referenced upstream output, coerces it to a list, and keeps the items matching a deterministic keyword rule (`any`/`all`, optional case sensitivity). |
| `chunk_input` | Reads a referenced upstream output as text and slices it into chunks (default 2000 chars, max 20 000, optional overlap, at most 500 chunks). |
| `http_tool` | An outbound HTTP call (§5.7). |
| `call_agent` | Runs another workflow as a sub-workflow (§5.6). |
| `ask_user`, `project_intervention` | Human-in-the-loop pauses (§5.4). |

### 5.4 Human-in-the-loop interrupts (`interventions.py`)

Both nodes call LangGraph's `interrupt()`, which checkpoints the whole state and hands control back; the run
becomes `paused`. On resume the node runs again from the top, `interrupt()` returns the human's answer, and
the answer is written to `node_outputs[label]`.

- **`ask_user`** — the agent asks the *chat user* a question. The question is composed with the same Prompt
  Builder as `get_answer`. `answer_mode` is `free_text`, `single_choice` or `multi_choice`. Choices come from
  `choices_source`: `static` (the default when unset; the list typed in the inspector), `workflow_input` (an
  upstream output's `answer` list) or `llm_generated` (one extra `generate_structured` call returning
  `{"choices": [...]}`). Choices are resolved **before** `interrupt()`, so the user always sees a fixed list.
  The reply is stored as a `UserAnswerOutput` whose `text` is referenceable downstream like a Variable.
- **`project_intervention`** — a project reviewer approves or rejects (and, with
  `intervention_mode: approve_reject_edit`, edits) a slice of the state named by `payload_state_key`, with
  free-text `instructions`. The verdict is stored as an `InterventionOutput`
  (`decision`, `edited_payload`).

Neither node accepts a `retry_policy`: retrying a pause that waits for a human is meaningless.

**Answering a pause.** The pending assistant reply carries the interrupt payload. The answer reaches the run
either through `POST /agents-workspace/sessions/{id}/answer/` (`AgentChatAnswerView`) or a `resume` message on
the session's WebSocket. Both check that the run belongs to the session and is `paused`, then queue
`agents_realtime.tasks.resume_workflow_task`, which is idempotent (a non-paused run is a no-op).

**Cancelling a pause.** `POST /agent-workflows/{id}/runs/{run_id}/cancel/` moves a `paused` run to `cancelled`
and finalizes its pending chat reply. A run that is actively executing cannot be cancelled (409).

### 5.5 Loops and conditions

**ForEach — parallel fan-out with `Send`.** A `for_each` reads its items from the Get Answer node that has
an edge pointing *into* it (`config.loop_items.key` on that node's real answer). Its body is every node
nested inside it (`parent_node`, possibly through `group` containers). The body runs in four stages
separated by synthetic barrier nodes, because LangGraph gives no ordering guarantee between parallel
branches of one dispatch:

| Stage | Nodes | Why this order |
|---|---|---|
| 0 | `json_extraction` | Depends only on the current loop item. |
| A | `get_answer`, `catalog_data`, `document`, non-incremental `custom_input` | A Catalog Data Filter may need the iteration's JSON Extraction value. |
| B | `execute_query` | May read a sibling Get Answer's Response Value for the same iteration. |
| C | Incremental Variables | Read every iteration's completed history; run once, not per item. |

Stages 0–B send one `Send` per (item, node), each with a `LoopFrame` pushed on `loop_stack`. Results are
written as `LoopContribution`s and accumulated by index. An empty or unresolved item list runs zero
iterations and flows straight to the post-loop continuation (a ForEach may have one `default` outgoing edge
to a node that runs once after the loop). Supported body types: `get_answer`, `execute_query`,
`custom_input`, `catalog_data`, `document`, `json_extraction`.

**Incremental Variable.** A `custom_input` with `input_type: incremental`, nested directly in a ForEach.
Each of its `increment_value_steps` (manual text, or a "related item": the loop item's attribute, or a
sibling Get Answer's answer / Execute Query's result / Catalog Data's content for that iteration) is
resolved per iteration, joined into one element, and all elements are joined as a numbered list
(`"1. …\n2. …"`). Empty iterations are omitted.

**If.** An `if_condition` contains exactly one `get_answer` child. The If node has a static edge into the
child; the routing function is attached to the child and compares the child's `response_value` with the
If's `success_condition` (`equals`, `contains`, `starts_with`, `ends_with`, and numeric `gte`/`lte`/`lt`/`gt`)
to choose the `condition_true` or `condition_false` target (or `END`). If the condition cannot be evaluated
(child errored, no Response Value, no condition configured) the run fails with `IfConditionNotEvaluable`
rather than guessing a branch.

**Repeat Until — the one real cycle.** A `repeat_until` has a body of nested nodes wired by their own edges,
one `default` edge into the body (the entry), at most one `default` edge out (the continuation), and exactly
one `loop_body` back-edge from a body `get_answer` to the Repeat Until. The router evaluates
`repeat_condition` against that Get Answer's `response_value`: met → exit; not met and under the cap → a
counter node increments `repeat_counts` and re-enters the body; not met at `max_iterations` → the run fails
with `RepeatUntilExceededCap`. `max_iterations` is mandatory (≥ 1, no default). The body always runs at
least once. Body nodes overwrite their own output on each pass, so a downstream reference sees the last
pass's value.

### 5.6 Sub-workflows — `call_agent`

`call_agent` runs `config.target_workflow_id` as a child run: its own `WorkflowRun` (`parent_run` set, its
own `langgraph_thread_id`), its own isolated `AgentRunState`, on the parent's session and triggering message.
The child's single final Get Answer answer is bound as the node's output (a `get_answer`-kind output, so it is
referenced like any Get Answer); with no unambiguous final node the output is an empty answer.

Guardrails:

- The target must be in the **same project** — enforced at save (`WorkflowGraphSaveSerializer`) and again
  at run time, together with `status == active`; otherwise the node fails with `CallAgentError`.
- The cross-workflow call graph must stay acyclic (A → B → A, or A → A): `dag.find_workflow_call_cycle`
  rejects such a save.
- A child run that pauses on an `interrupt()` fails the `call_agent` node; pauses do not propagate to the
  parent.

### 5.7 Outbound HTTP — `http_tool` (`http_tool.py`)

Methods `GET`/`POST`/`PUT`/`PATCH`/`DELETE`, http(s) only. Every resolved IP of the host is checked and
private, loopback, link-local and reserved targets are refused (SSRF protection); redirects are not followed;
an optional domain allowlist (`AGENTS_HTTP_TOOL_ALLOWED_DOMAINS`) restricts hosts further. Timeout defaults to
10 s (max 30 s); the response body is truncated to 20 000 characters. `response_path` extracts one top-level
JSON key. `{{secrets.NAME}}` placeholders in the URL, headers and body are resolved server-side from the
project's encrypted `WorkflowSecret` store before validation; an undefined secret fails the node without
sending the request. Failures (blocked URL, timeout, non-2xx) are returned as the output's `error`, so
`on_success`/`on_failure` routing applies.

### 5.8 Routing on outcome and retries

**`on_success` / `on_failure`.** There is no separate status channel: a failable output (`get_answer`,
`execute_query`, `http_tool`, …) carries an `error` field, and the router picks the failure target when it is
non-empty. A missing target routes to `END`. Node types that cannot fail simply have no `error` key.

**Per-node retries.** `config.retry_policy = {max_attempts, backoff_seconds}` maps to
`langgraph.types.RetryPolicy` for `get_answer`, `execute_query`, `filter_relevant_items`, `chunk_input`,
`call_agent` and `http_tool` (`max_attempts` counts the first try; values below 2 mean no retry). A retry
fires on a *raised* exception — a transient fault — not on a business failure, which these nodes return as
`error` for `on_failure` routing. Retry policies apply to top-level nodes only; they are not applied to
nodes nested in a ForEach, a Repeat Until or an If.

### 5.9 Streaming the final answer

When the workflow's final Get Answer node (the single top-level Get Answer with no outgoing edges) has
`config.stream: true`, it runs through `stream_get_answer_node`: it asks the LLM for **plain text**
(`generate_text_stream`), publishes a `token` event per delta, and writes the assembled text to the
assistant reply once, at the end. Only the final node streams; a streamed node has no Answer Expected
Structure semantics — its answer is `{"text": …}`.

## 6. Realtime layer — Django Channels (`agents_realtime`)

**Serving.** The `backend` service runs `gunicorn config.asgi:application -k uvicorn.workers.UvicornWorker`.
`config/asgi.py` routes HTTP to the normal Django app and WebSockets through `JWTAuthMiddleware` to
`agents_realtime.routing`. The Celery worker runs the engine and publishes events through the Redis channel
layer, so any number of backend replicas can serve sockets without sticky sessions.

**Proxy.** A Traefik `proxy` service (Docker label discovery, constrained to this Compose project) is the
single entry point: `/ws/*` goes to `backend`, everything else to `frontend`. This keeps the socket
same-origin with the page. `docker-compose.tls.yml` adds HTTPS with ACME certificates. See
[`OPERATIONS.md`](./OPERATIONS.md).

**Endpoint.** `ws/agents-workspace/sessions/{session_id}/`. The consumer closes with `4401` for an
unauthenticated socket and `4403` for a user who is not a member of the session's project.

**Authentication.** The JWT access token is read from the httpOnly `access_token` cookie (the browser path —
same-origin behind the proxy) or, as a fallback for non-browser clients, a `?token=` query parameter. It is
validated exactly like REST `JWTAuthentication`.

**Group.** One Channels group per session (`agents_session_{session_id}`). Every event carries its `run_id`,
so a client ignores late events from an older run.

**Server → client events.**

| Event | Payload |
|---|---|
| `run_started` | `run_id` |
| `node_started` | `node_label`, `node_type`, `loop_index` (ForEach bodies) |
| `node_finished` | `node_label`, `node_type`, `status` (`completed`/`failed`), `loop_index` |
| `token` | `node_label`, `text` — a streamed delta of the final answer |
| `interrupt_requested` | `interrupts` — the interrupt payloads (question/choices or review payload) |
| `run_completed` | — |
| `run_failed` | `error` |

**Client → server messages.** `ping` (answered with `pong`, used as keep-alive) and
`resume` (`{run_id, payload}`), which queues `resume_workflow_task` after checking the run belongs to this
session.

**Best-effort.** `publish_run_event` swallows and logs channel-layer errors: a dropped event never fails a
run.

**Frontend.** `hooks/useSessionSocket.ts` connects to the origin-relative `/ws/…` URL, reconnects with backoff
(up to 30 s), pings every 25 s, and turns each event into a refetch of the chat session; `token` events are
accumulated into a live `streamingText` instead. While the socket is connected, `useChatSession` stops
polling; without it (frontend reached without the proxy, or a dropped connection) it polls every 3 s while a
reply is pending, so realtime is an enhancement, never a requirement. `hooks/useTestRunSocket.ts` does the
same for the Studio Test Run panel.

## 7. Guardrails

| Guardrail | How the engine applies it |
|---|---|
| Typed ports, no generic JSON between nodes | `AgentRunState` / `TypedNodeOutput`; references check the output `kind`. |
| Conditions are field / operator / value, never a free-form expression | `if_condition.success_condition` and `repeat_until.repeat_condition` share one evaluator (`evaluate_success_condition_operator`), mirrored in the frontend. |
| A node cannot skip a required human review | `project_intervention` really blocks the run. |
| No unbounded loops | `repeat_until.max_iterations` is mandatory; reaching it fails the run. |
| ForEach iterates real data | Items come from a real Get Answer answer, never a literal list typed in the canvas. |
| SQL stays read-only | `execute_query` always goes through `run_read_only_query` / `validate_read_only_select`. |
| No SSRF from agents | `http_tool` blocks private/internal targets and redirects. |
| Checkpoints are tenant-isolated | `langgraph_thread_id` embeds project and session. |
| Unsupported shapes fail early | Compile-time exceptions (`NodeExecutorNotRegistered`, `UnsupportedEdgeType`, `UnsupportedLoopBody`), surfaced before running by the Studio's validation panel (`graph_rules.py`). |

## 8. Failure modes

| Failure | Behaviour |
|---|---|
| A paused run is never answered | It stays `paused` (no silent timeout with an invented default). An operator can cancel it from the Studio's Runs panel. |
| `repeat_until` never meets its condition | `max_iterations` stops it with an explicit failure. |
| `call_agent` target became `draft`/`archived` after the save | Explicit failure when the sub-workflow starts ("is no longer active"). |
| Workflow edited while a run is paused | The run recompiles the current graph on resume; a structurally incompatible edit fails the resumed run. |
| Realtime layer unavailable | Events are dropped and logged; the run continues and the frontend falls back to polling. |
| `backend` and `celery` images drift apart | They are built from the same context but tagged as separate images: rebuild both together (`docker compose build backend celery`). |

## 9. Dependencies

Pinned in `backend/requirements.txt`: `langgraph`, `langgraph-checkpoint-postgres`, `channels`,
`channels-redis`, `uvicorn`.

## 10. Not yet implemented

- **`abandoned` status transition.** The status exists on `WorkflowRun`, but no scheduled task yet moves
  long-paused runs to it.
- **Pauses inside sub-workflows.** A `call_agent` child that hits an `interrupt()` fails the parent node
  instead of pausing it.
- **ForEach concurrency cap.** The Studio stores `config.max_parallel_executions`, but the engine dispatches
  every item of a stage in one super-step and does not enforce the cap.
- **Nested loops.** A ForEach inside a ForEach, and any container inside a Repeat Until, are rejected at
  compile time (the loop contribution carries a single index).
- **If over Execute Query.** An If whose child is `execute_query` is accepted by the save but not compiled.
- **ForEach items from other sources.** Loop items can only come from a Get Answer node with an edge into the
  ForEach (not from an If-wrapped Get Answer, or a `chunk_input`).
- **Scheduled and webhook triggers.** Only the `prompt` trigger exists; a new trigger would be a new entry
  point building an initial `AgentRunState`, with no compiler change.
- **Cancelling an actively executing graph run.** Only paused runs can be cancelled.
- **Retries for nested nodes.** `retry_policy` is honoured on top-level nodes only.
