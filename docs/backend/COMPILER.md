# The compiler — Studio diagram → LangGraph

Explains the **translation logic** implemented in
[`compiler.py`](../../backend/apps/agents_runtime/compiler.py). The engine as a whole (state, run records,
realtime layer, interrupts) is described in [`AGENTS_ENGINE.md`](../AGENTS_ENGINE.md); the node vocabulary
and the Studio builder in [`AGENT_BUILDER.md`](../AGENT_BUILDER.md). This document covers the compilation
mechanism itself.

## 1. The contract in one sentence

The React Flow canvas remains **the only editable source of truth**. The compiler never modifies a
`WorkflowNode`/`WorkflowEdge`: it **reads** them on every run and derives an executable LangGraph
`StateGraph` from them. Nothing on the Studio side needs to know LangGraph exists.

```
WorkflowDefinition (Django, editable)
  ├── WorkflowNode[]   ──┐
  └── WorkflowEdge[]   ──┤
                         │  WorkflowCompiler(workflow).build(run)
                         ▼
                   StateGraph(AgentRunState)
                         │  .compile(checkpointer=PostgresSaver)
                         ▼
                   CompiledStateGraph  ──.invoke()──▶  final_state
                         │
                         └── side effect: WorkflowRun + WorkflowNodeRun[]
```

## 2. Why a compiler rather than an interpreter

An interpreter re-traverses the graph every time a node needs another node's data (find the referenced
node, find the enclosing loop, resolve its items…), and every new node type adds special cases to that walk.

The compiler moves the work: the graph is traversed **once**, at compile time, and produces a structure in
which each node only has to *read a dict*. `json_extraction_node` (`inputs_outputs.py`) shows the effect:
`state["loop_stack"][-1]["item"]` replaces any search for the enclosing ForEach.

Second consequence: **a run compiles its graph once, when it starts** (and once more on resume). The
`CompiledStateGraph` it executes is frozen — editing the workflow while a run is executing changes nothing
underneath it. This is a property of calling `WorkflowCompiler` once per run, not of anything inside the
class.

## 3. The three translations

| Studio concept | LangGraph concept | Where |
|---|---|---|
| `WorkflowNode` | a node named `str(node.id)`, whose body is a function `(state) -> delta` | node registration in `build()` |
| `WorkflowEdge` | a static edge (`add_edge`), a routing function (`add_conditional_edges`) or a `Send` fan-out | edge wiring in `build()` |
| Inter-node reference `(nodeType, label)` | a key of `state["node_outputs"][label]` | `state.py` + each node function |

### 3.1 Nodes — the `NODE_EXECUTORS` registry

```python
NODE_EXECUTORS = {
    WorkflowNode.NodeType.PROMPT: _prompt_node,
    **INPUTS_OUTPUTS_EXECUTORS,   # catalog_data, document, custom_input, json_extraction
    **ACTIONS_EXECUTORS,          # get_answer, execute_query, filter_relevant_items, chunk_input
    WorkflowNode.NodeType.PROJECT_INTERVENTION: project_intervention_node,
    WorkflowNode.NodeType.ASK_USER: ask_user_node,
    WorkflowNode.NodeType.HTTP_TOOL: http_tool_node,
}
```

A dict `{NodeType: Callable[[AgentRunState, WorkflowNode], dict]}`. Each function receives the current
state **and its own `WorkflowNode`** (to read `node.config` and `node.label`) and returns a **state delta**,
never the whole state.

Three node kinds are not plain registry lookups:

- **Containers** (`for_each`, `if_condition`, `repeat_until`) get a no-op marker function
  (`_for_each_marker_node`); their behaviour is the routing wired after them (§3.4–3.6).
- **`call_agent`** gets an executor built per run (`_call_agent_executor(run)`), because it needs the parent
  run to create its child run.
- **The streamed final Get Answer** (when `stream_final_node_id` is set) gets `_streaming_final_tracked`
  instead of the plain wrapper.

A `node_type` absent from the registry raises `NodeExecutorNotRegistered` **at compile time** — never a
silently skipped node, never an error discovered mid-run.

Two addressing details matter:

- **The LangGraph node is named `str(node.id)`** — stable and unique within the compiled graph, even if two
  nodes share a label.
- **The state is keyed by `node.label`** — because that is the reference visible in the Prompt Builder UI.
  Studio's `(nodeType, label)` reference survives a graph save (which recreates nodes with new ids); only its
  resolution changes from a graph scan to a dict lookup.

`_prompt_node` falls back to the fixed key `"Prompt"` when unlabeled, which is safe because
`WorkflowGraphSaveSerializer.validate` guarantees exactly one Prompt node per workflow.

### 3.2 Nodes — the tracking wrappers

Each executor is wrapped before being added to the graph:

```python
graph.add_node(str(node.id), _tracked(executor, node, run, assistant_message), retry_policy=retry_policy)
```

| Wrapper | Used for | Adds |
|---|---|---|
| `_tracked` | top-level nodes, Repeat Until bodies, an If's child, Incremental Variables | a `WorkflowNodeRun` row, `node_started`/`node_finished` events, the chat's `current_step` narration |
| `_looped_tracked` | ForEach body nodes | the same, plus `loop_index` from `loop_stack[-1]`, and rewraps the output as a `LoopContribution` so the reducer accumulates per iteration |
| `_streaming_final_tracked` | the final Get Answer when `config.stream` is set | token events and the final write of the chat reply |

The wrappers create one `WorkflowNodeRun` **per invocation**, not per node — one per ForEach iteration, per
Repeat Until pass, per retry attempt. On exception the row becomes `failed` with `error_message` and the
exception is **re-raised** (the run fails; nothing is swallowed). An `interrupt()` pause (`GraphBubbleUp`) is
not a failure: the in-progress row is deleted and LangGraph pauses; the node runs again from the top on
resume.

These tables are a **lightweight Django mirror, not a competing source of truth**: LangGraph already
checkpoints the full `AgentRunState` in its own Postgres tables. `WorkflowRun`/`WorkflowNodeRun` serve audit
and run history only — the engine never reads them to decide what runs next.

### 3.3 Edges — routing

**The start point.** `add_edge(START, prompt_node)`. `build()` requires exactly one top-level Prompt node,
otherwise `ValueError`.

**`default` edges.** Direct translation: `add_edge(source, target)`. An edge whose target is inside a
container body is dropped unless it comes from inside that same body (a ForEach or If body is reached only
through its container's dispatch; a Repeat Until body only through its router).

**`on_success` / `on_failure` edges.** Translated into **one** `add_conditional_edges` per source node, with
the router built by `_status_router`:

```python
def route(state):
    output = state["node_outputs"].get(node_label)
    target = failure_target if _has_error(output) else success_target
    return target or END
```

Two design decisions worth stating:

1. **No separate status channel in the state.** The failure signal travels on the output variant itself —
   `GetAnswerOutput.error`, `ExecuteQueryOutput.error`, `HttpToolOutput.error`. A node that structurally
   cannot fail (every INPUTS/OUTPUTS node) has no `error` key, and absence means "not failable", not
   "unknown status". This avoids a second status system beside the typed state.
2. **No `path_map`.** The router's return value *is* the decision: a node id, or `END`. The closure is the
   complete routing contract for that node.

**Nodes without an outgoing edge** are wired to `END` (except inside a Repeat Until body, where that is a
compile error — §3.6).

**`condition_true` / `condition_false`** are only valid from an `if_condition` (§3.5). **`loop_body`** is only
valid as a Repeat Until back-edge (§3.6). Any other use raises `UnsupportedEdgeType` at compile time.

### 3.4 ForEach — `Send` fan-out in stages

A `for_each`'s body is every node whose nearest structural container (walking `parent_node` through any
number of `group`s) is that ForEach. Body nodes are registered with `_looped_tracked` and reached only via
`Send`, never via a static edge.

The items are read at run time from the Get Answer node that has an edge pointing into the ForEach
(`_loop_items_source_node`, resolved at compile time), at `config.loop_items.key` of its real answer.

The body is dispatched in four stages separated by synthetic barrier nodes (`_stage_barrier_noop`,
`__for_each_{id}_stage_a|b|c`, then `__for_each_{id}_done`):

```
for_each ─Send(item × stage 0)→ json_extraction… ─→ barrier A
barrier A ─Send(item × stage A)→ get_answer, catalog_data, document, custom_input… ─→ barrier B
barrier B ─Send(item × stage B)→ execute_query… ─→ barrier C
barrier C ─Send(once per node)→ incremental custom_input… ─→ done ─→ continuation (or END)
```

A barrier is a shared next node, so LangGraph runs it once, after every parallel branch of the previous
stage has finished — the only reliable ordering between parallel branches. Each per-item `Send` pushes a
`LoopFrame(node_label, index, item)` onto `loop_stack`. A stage with no nodes passes straight through to the
next barrier. An empty or unresolved item list dispatches nothing and, from the ForEach itself, goes
directly to `done`, so a post-loop continuation still runs.

A ForEach may only have `default` outgoing edges (its post-loop continuation). Body node types are limited
to `get_answer`, `execute_query`, `custom_input`, `catalog_data`, `document` and `json_extraction`; anything
else — including a nested `for_each` — raises `UnsupportedLoopBody`.

### 3.5 If — routing attached to the child

An `if_condition` must contain exactly one child, a `get_answer`, with no outgoing edges of its own. The
compiler wires `if_condition → child` statically and attaches the conditional routing to the **child**
(`_if_condition_router`), because the `response_value` it evaluates only exists once the child has run. The
router evaluates the If's `success_condition` with `evaluate_success_condition_operator` (a Python mirror of
the frontend's `evaluateSuccessConditionOperator`) and returns the `condition_true` or `condition_false`
target, or `END`. An undecidable condition raises `IfConditionNotEvaluable` at run time.

### 3.6 Repeat Until — the one real cycle

The compiled shape:

```
upstream ─default→ repeat_until ─(router: not met)→ incr ─→ bodyEntry → … → tail
                                └─(router: met)────→ exitTarget (or END)
tail ─loop_body→ repeat_until            (the back-edge — the cycle)
```

Compile-time requirements (each raises `UnsupportedLoopBody` or `UnsupportedEdgeType`): a non-empty body;
no nested container in the body; only `default` outgoing edges on the Repeat Until, exactly one landing
inside the body (the entry) and at most one outside (the exit); exactly one `loop_body` back-edge, starting at
one of its own body nodes, which must be a `get_answer`; every body node leads somewhere; `max_iterations`
an integer ≥ 1.

The counter node (`__repeat_until_{id}_incr`) increments `repeat_counts[label]` before each pass. The router
exits when the tail Get Answer's `response_value` meets `repeat_condition`, loops otherwise, and raises
`RepeatUntilExceededCap` once the count reaches `max_iterations`. On the first pass the tail has not run, so
the body always executes at least once.

The compiler raises LangGraph's `recursion_limit` above the default 25 by each loop's worst case
(`max_iterations × (body size + 4)`), so the engine's own cap is always what stops a loop.

### 3.7 `group` nodes

Excluded from the graph from the first line of `build()`. A `group` is purely visual: the compiler ignores
its existence and only looks at its children. The full node set (groups included) is kept only to walk
`parent_node` chains when finding a node's structural container; edges are filtered to those whose **both**
ends survive the exclusion.

### 3.8 Retries

`_retry_policy_for(node)` maps `config.retry_policy` (`{max_attempts, backoff_seconds}`) onto
`RetryPolicy(max_attempts, initial_interval, retry_on=(Exception,))` for `get_answer`, `execute_query`,
`filter_relevant_items`, `chunk_input`, `call_agent` and `http_tool`, when registered as top-level nodes.
`max_attempts` below 2 (or invalid) means no retry. `ask_user`/`project_intervention` never get one.

## 4. The state — why it carries all the weight

`state.py` defines `AgentRunState`: `node_outputs`, `trigger`, `run_id`, `loop_stack`, `repeat_counts`. The
compiler does not write it, but depends on it entirely.

The key is the **reducer**:

```python
node_outputs: Annotated[dict[str, TypedNodeOutput], merge_node_outputs]
```

When two nodes (or two parallel branches) write into `node_outputs`, LangGraph does not overwrite — it calls
`merge_node_outputs`. Behaviour: **replace by default** (one value per label), **accumulate** when the update
is a `LoopContribution` (one ForEach iteration), keyed by iteration index rather than arrival order, since
iterations run in parallel and arrive in any order. This accumulator is what Incremental Variables and
same-iteration Response Value references read.

> **Pitfall — do not reproduce elsewhere.** A reducer must be referenced as the function itself, and the
> function must be defined before the `TypedDict`. `Annotated[...]` evaluates its metadata immediately; a
> *string* there (`Annotated[..., "merge_node_outputs"]`) is an inert object, silently ignored as a reducer,
> and the channel falls back to last-write-wins. The graph compiles and runs without error; only a test
> asserting that an *earlier* node's output still survives at the end reveals it. A passing test suite
> proves what it asserts, not what it exercises.

## 5. The lifecycle of a run — `run_workflow()` / `_drive()`

```python
run = WorkflowRun.objects.create(workflow=workflow, session=session, message_id=...)
with _postgres_checkpointer() as checkpointer:
    graph = WorkflowCompiler(workflow).build(run).compile(checkpointer=checkpointer)
    config = {"configurable": {"thread_id": run.langgraph_thread_id},
              "recursion_limit": compiler.recursion_limit}
    final_state = graph.invoke(initial_state, config=config)
```

- **The checkpointer is a real `PostgresSaver`** on the database the project already uses — no new
  datastore. LangGraph creates its own tables (`checkpoints`, `checkpoint_writes`, `checkpoint_blobs`) via
  `.setup()`, which runs once per process per database. Its `psycopg` connection is **separate** from
  Django's ORM connection — which is why the engine's tests use `TransactionTestCase`.
- **`thread_id` = `"{project_id}:{session_id}:{run_pk}"`**, derived in `WorkflowRun.save()`, never a bare
  auto-increment id. A run in one project cannot structurally resume another project's checkpoint, even if
  the value leaked.
- **`.invoke()`, synchronously, in a Celery worker.** Progress reaches the browser through the events the
  wrappers publish, not through `.stream()`.
- **Resume** (`resume_workflow`) recompiles the same workflow and invokes `Command(resume=value)` against the
  same `thread_id`; the paused `interrupt()` returns `value`.
- **Outcome**: `__interrupt__` in the result → `paused` + `interrupt_requested`; an exception → `failed` +
  `run_failed` (re-raised); otherwise `completed` + `run_completed`.

## 6. Translation coverage

### Node types

| Type | Compiled as |
|---|---|
| `prompt` | Graph entry; writes `trigger` reference, no LLM call |
| `catalog_data` | Real `build_catalog_export`; Filter narrowing via a connected JSON Extraction in the same ForEach |
| `document` | Message attachments + text |
| `custom_input` | `url`/`manual_entry`/`prompt_input` → message text; `incremental` → ForEach stage C |
| `json_extraction` | Reads `loop_stack[-1]` |
| `get_answer` | `generate_structured` (or `generate_text_stream` when it is the streamed final node) |
| `execute_query` | `run_read_only_query` |
| `filter_relevant_items`, `chunk_input` | Deterministic transforms (`transforms.py`) |
| `http_tool` | Guarded outbound HTTP (`http_tool.py`) |
| `call_agent` | Child run (`_run_subworkflow`) |
| `ask_user`, `project_intervention` | `interrupt()` pauses (`interventions.py`) |
| `for_each` | Staged `Send` fan-out |
| `if_condition` | Router attached to its single `get_answer` child |
| `repeat_until` | Counter node + router + `loop_body` back-edge |
| `group` | Excluded, by design |

### Edge types

| Type | Compiled as |
|---|---|
| `default` | `add_edge` |
| `on_success` / `on_failure` | `add_conditional_edges` + `_status_router` |
| `condition_true` / `condition_false` | `_if_condition_router` on the If's child |
| `loop_body` | Repeat Until back-edge |

### Shapes rejected at compile time

Nested ForEach, any container inside a Repeat Until, an If whose child is not a `get_answer` (or has its own
outgoing edges), a ForEach with a non-`default` outgoing edge, and the malformed Repeat Until shapes listed
in §3.6. The same rules are checked on the unsaved graph by `agents_studio/graph_rules.py`
(`POST /agent-workflows/{id}/graph/validate/`), so the Studio warns before a run fails.

## 7. How to add a node type

1. Add its output variant to `state.py` (`TypedNodeOutput`, discriminated by `kind`, never an untyped blob).
   If the node can fail, give it an `error` field — that is what `_status_router` reads.
2. Write the `(state, node) -> dict` function in its category module (`inputs_outputs.py`, `actions.py`,
   `transforms.py`, …).
3. Register it in that module's executor dict, aggregated into `NODE_EXECUTORS`. If downstream Prompt
   Builder steps should reference it, map its `nodeType` to its `kind` in `actions._KIND_BY_STEP_NODE_TYPE`.
4. Add the type to `WorkflowNode.NodeType`, the frontend `WorkflowNodeType`/`PALETTE_SECTIONS`, and — if it
   is retryable or a valid loop-body type — `_RETRYABLE_NODE_TYPES` / `_SUPPORTED_LOOP_BODY_TYPES`.
5. Write a test that checks **an earlier node's output survives** the run, not only that the node under
   test produced the right value.
