# Agents Studio & Agents Workspace

**Agents Studio** is a visual, drag-and-drop canvas (n8n-style) where a project member composes a custom
agent by wiring nodes together: a trigger, inputs, actions, loops and conditions, connected by typed edges.
**Agents Workspace** is the chat screen where an active agent is *used*: each message runs the agent's
workflow and the reply is the workflow's result.

This document describes the builder, the node vocabulary and the chat. How a saved graph is compiled and
executed (LangGraph, checkpoints, WebSocket events, interrupts) is in [`AGENTS_ENGINE.md`](./AGENTS_ENGINE.md)
and [`backend/COMPILER.md`](./backend/COMPILER.md); planning an agent from an objective and charter-driven
autonomous runs are in [`AUTONOMOUS_AGENT.md`](./AUTONOMOUS_AGENT.md).

## 1. Relationship to the documentation agents

[`DATASOURCE_DOC_AGENTS.md`](./DATASOURCE_DOC_AGENTS.md) describes SourceIQ's fixed documentation agents
(Schema Narrator, Relationship Interpreter, KPI Extractor, Lineage Mapper, SQL Dev Agent). Agents Studio is a
separate, opt-in surface and does not replace that pipeline: a project that never opens the builder keeps the
documented flow unchanged.

Studio nodes do not call those agents' functions. They work on the same underlying data — the catalog export,
the project's data sources, the shared LLM client — with their own general-purpose vocabulary (§3). The
product-wide rule from that document still applies: **draft, never decide**. A workflow changes *how* work is
orchestrated, never *who* may promote a result; an agent cannot flip a table's documentation status or
validate a KPI on its own.

## 2. Data model and API

### 2.1 Tables (`apps.agents_studio`)

| Table | Columns |
|---|---|
| **WorkflowDefinition** | project (FK), name, description, status (`draft` / `active` / `archived` / `legacy`), is_template, is_agent_generated, generated_from_objective, generated_plan (JSON), created_by, created_at, updated_at — *unique (project, name)* |
| **WorkflowNode** | workflow (FK), node_type (§3), label, config (JSON, node-type-specific), position_x / position_y (relative to `parent_node` when set), parent_node (FK → self, nullable — nesting inside a container) |
| **WorkflowEdge** | workflow (FK, set from `source_node`), source_node, target_node, edge_type (`default` / `on_success` / `on_failure` / `loop_body` / `condition_true` / `condition_false`) — *unique (source_node, target_node, edge_type)* |
| **WorkflowDefinitionVersion** | workflow, version_number (1-based, never renumbered), label, snapshot (the full graph payload), node_count, edge_count, created_by |
| **AgentTestCase** | workflow, datasource, name, input, assert_operator, assert_value, last_status, last_actual, last_run_at |
| **WorkflowSecret** | project, name (`[A-Za-z0-9_-]+`), value_encrypted (Fernet, write-only through the API) — *unique (project, name)* |

Charters and their versions/eval cases are described in [`AUTONOMOUS_AGENT.md`](./AUTONOMOUS_AGENT.md); run
records (`WorkflowRun`, `WorkflowNodeRun`) in [`AGENTS_ENGINE.md`](./AGENTS_ENGINE.md) §3.3.

**Statuses.** `draft` while authoring; `active` makes the workflow usable as an agent in Agents Workspace;
`archived` retires it. `legacy` is a **platform-wide agent**: only a superuser can set or clear it, and a
legacy workflow is visible and usable from every project, in every organization (its graph is readable by
non-members for that purpose; editing stays restricted to its own project's roles). A legacy template is
likewise offered to every project.

### 2.2 Endpoints (`/api/v1/`)

| Endpoint | Purpose |
|---|---|
| `GET/POST projects/{id}/agent-workflows/` | List / create workflows |
| `GET/PATCH/DELETE agent-workflows/{id}/` | Read / edit name, description, status, is_template / delete |
| `GET/PUT agent-workflows/{id}/graph/` | Read the graph / save it (full replace, validated) |
| `POST agent-workflows/{id}/graph/validate/` | Report compile-time problems of an unsaved graph (§6.6) |
| `POST agent-workflows/{id}/duplicate/` | Deep-copy into a new draft |
| `GET projects/{id}/agent-workflow-templates/` · `POST …/{template_id}/create/` | Template library |
| `GET/POST agent-workflows/{id}/versions/` · `GET …/versions/{vid}/` · `POST …/versions/{vid}/restore/` | Versions |
| `POST agent-workflows/{id}/test-run/` | Run the saved graph on a sample input (§6.7) |
| `GET agent-workflows/{id}/runs/` · `GET …/runs/{run_id}/trace/` · `POST …/runs/{run_id}/cancel/` | Run history, trace, cancel a paused run |
| `GET/POST agent-workflows/{id}/test-cases/` · `PATCH/PUT/DELETE …/{tc}/` · `POST …/{tc}/run/` | Test cases |
| `GET/POST projects/{id}/agent-secrets/` · `PATCH/DELETE …/{pk}/` | Project secrets for HTTP Tool |
| `POST agent-workflows/{id}/suggest-node-config/` · `…/suggest-answer-structure/` | AI config assist (§6.5) |
| `POST projects/{id}/plan-agent/` | Plan an agent from an objective (see [`AUTONOMOUS_AGENT.md`](./AUTONOMOUS_AGENT.md)) |

Access is governed by the **Agents Studio** module permissions (`view`, `edit`, `run`, `approve`, `manage`);
running, test runs, validation and planning require `run`; secrets require `manage`. See
[`ROLES_AND_PERMISSIONS.md`](./ROLES_AND_PERMISSIONS.md).

**Graph save.** `PUT …/graph/` is a full replace: the client sends every node (keyed by an ephemeral
`client_id`, with `parent_client_id` for nesting) and every edge (referencing those `client_id`s). The server
validates the whole payload, then deletes and recreates the workflow's nodes and edges in one transaction
(`graph_ops.apply_graph` — the single write path also used by duplicate, templates, version restore and
planned agents). Node ids therefore change on every save, which is why every cross-node reference in a
config uses `(nodeType, label)`, never an id. Save-blocking checks (`WorkflowGraphSaveSerializer`):

- unique `client_id`s; at most one Prompt trigger;
- `parent_client_id` references an existing node, never itself, without a nesting cycle;
- an If contains at most one child, which must be a `get_answer` or `execute_query`;
- edges reference existing nodes, never a self-edge, no duplicates;
- a `loop_body` edge only from a node inside a Repeat Until back to that Repeat Until;
- the graph is a DAG apart from those back-edges (`dag.find_cycle`, depth-first search with
  white/gray/black colouring);
- a Call Agent target belongs to the same project, and the cross-workflow call graph stays acyclic.

**Delete.** Deleting a workflow cascades to its graph, sessions and runs; a foreign-key conflict is returned
as a JSON 409 rather than a server error.

## 3. Node types

The palette is organized in four collapsible sections (`PALETTE_SECTIONS` in `types/agentsStudio.ts`,
mirroring `WorkflowNode.NodeType`):

| Section | Node type | Purpose |
|---|---|---|
| TRIGGERS | `prompt` | Graph entry point — the chat message that starts the run |
| INPUTS/OUTPUTS | `catalog_data` | The session data source's catalog (selected groups, optionally filtered) |
| INPUTS/OUTPUTS | `document` | The triggering message's text and file attachments |
| INPUTS/OUTPUTS | `custom_input` (shown as **Variable**) | A text input, or an Incremental accumulation over a loop |
| INPUTS/OUTPUTS | `json_extraction` | One attribute of the current loop item |
| ACTIONS | `filter_relevant_items` | Keep the items of an upstream list that match keywords |
| ACTIONS | `chunk_input` | Split an upstream text into bounded chunks |
| ACTIONS | `get_answer` | An LLM call with an assembled prompt and an expected answer structure |
| ACTIONS | `execute_query` | A read-only SQL query against the session's data source |
| ACTIONS | `project_intervention` | Pause for a project reviewer to approve / reject / edit |
| ACTIONS | `ask_user` | Pause to ask the chat user a question |
| ACTIONS | `call_agent` | Run another active agent of the project as a sub-workflow |
| ACTIONS | `http_tool` | Call an external HTTP API |
| LOOPS | `for_each` | Run the nested nodes once per item of a list, in parallel |
| LOOPS | `if_condition` | Branch on a condition over its child's answer |
| LOOPS | `repeat_until` | Repeat a nested subgraph until a condition holds, with a mandatory cap |
| LOOPS | `group` | Visual grouping only — no execution meaning |

Every node has a free-text **label**. Labels are how other nodes reference it, so a node must be labeled to
be offered in a reference picker.

### 3.1 Prompt (trigger)

`config.trigger_type`: `explore_data_source` (default, written into the config when the node is created) or
`sql_dev`. Only workflows whose Prompt is Explore Data Source (or has no type) appear as agents in Agents
Workspace. Only one Prompt is allowed per workflow: the palette entry disables itself once one exists, the
drop handler re-checks, and the save rejects a second one.

### 3.2 Catalog Data

- **Groups** (`config.catalog_data_groups`, multi-select): `ds` (the data source's own fields — never its
  password, which is write-only in the serializer), `tables` (every `DsTable`), `columns` (every `DsColumn`,
  flat, each with its `ds_table` id) and `relations` (every `TableRelation` touching the data source, with
  `from_table_id`/`to_table_id`). One level each, never nested. Served by
  `GET /datasources/{id}/catalog-export/?groups=…` (`build_catalog_export` in `apps/catalog/services.py`); an
  omitted group is absent from the response, an unknown one is a 400.
- **Filter** (`config.filter = {enabled, field, operator}`), shown once the node is linked by an edge (either
  direction) to a JSON Extraction node. `field` is one of: `table_id`; `column_id`, `column_parent_table_id`;
  `relation_id`, `relation_from_table_id`, `relation_to_table_id`, `relation_from_or_to_table_id`; or the
  name-based `ds_name`/`ds_database_name`. `operator` is `in` / `not_in`. The comparison set is the linked
  JSON Extraction's current value, which must be an array of ids; a third, read-only field mirrors that node's
  attribute. Only the group the field belongs to is narrowed; values are compared as strings so `3` and
  `"3"` match; for `relation_from_or_to_table_id` a relation matches when either side matches. The DS fields
  filter by name and are not applied by id. The matching logic is implemented twice and kept in sync:
  `frontend/lib/utils/catalogFilter.ts` and `backend/apps/agents_workspace/catalog_filter.py`.

### 3.3 Document

No configuration. As a Workflow Input it resolves to the triggering message's text; in the Executor its
Content is the message's file attachments.

### 3.4 Variable (`custom_input`)

`config.input_type`, chosen in the inspector after dropping the node:

- `url`, `manual_entry`, `prompt_input` — resolve to the triggering message's text.
- `incremental` — only meaningful nested directly in a ForEach. Its **Increment Value Editor**
  (`config.increment_value_steps`, a drag-reorderable step list modelled on the Prompt Builder) combines
  `manual` text and `related_item` steps. A related item is chosen from one grouped picker: a Get Answer,
  Execute Query or Catalog Data node nested in the **same** ForEach (contributing its whole answer / result /
  configured content for that iteration, Filter applied), or the ForEach itself (an attribute of the current
  loop item). Each iteration's steps are joined into one element and the elements into a numbered list
  (`1. …`, `2. …`); empty iterations are omitted. Outside a ForEach the inspector explains that the node
  must be nested.

### 3.5 JSON Extraction

`config.extract_attribute = {key}`. Only meaningful inside a ForEach (possibly through Groups): the picker
offers the top-level keys of the first sample element of that ForEach's Loop Items array (empty for an array
of scalars). Resolves to `item[key]` for the current iteration.

### 3.6 Get Answer

- **Prompt Builder** (`config.prompt_builder.steps`), edited in a wide dialog with a drag-reorderable step
  list (`@dnd-kit/sortable`) and a live preview:
  - **Manual input** — free text.
  - **Workflow Input** — another node's output, stored as `{nodeType, nodeLabel, …}`. Sources: Catalog Data
    (one of its groups), Variable, Document, Ask User (the answer), HTTP Tool (the response body),
    Filter/Chunk (their JSON), all directly connected to this node by an edge; and, when the Get Answer is
    nested in a ForEach, that ForEach (an attribute of the current loop item, `loopItemAttribute`). A
    reference whose label no longer matches a connected node is flagged in the dialog for reselection.
  - **Answer Structure** — renders the node's current Answer Expected Structure as a "return your answer as
    JSON matching this structure" instruction. New Get Answer nodes are seeded with this one step; only one is
    allowed.
- **Answer Expected Structure** (`config.answer_expected_structure`) — a sample JSON of the expected answer.
- **Response Value** (`config.response_value = {key, value}`) — one top-level *scalar* key of that structure;
  the engine extracts that key from the real answer. It is what If, Repeat Until, Execute Query and the chat
  reply read.
- **Stream** (`config.stream`) — when this is the workflow's final Get Answer, the reply is generated as
  plain text and streamed token by token into the chat.
- **Retry policy** (§3.13).

In a ForEach, a Get Answer runs once per item.

### 3.7 Execute Query

**Query Content** (`config.query_content`): `{source: "manual", text}` (free SQL) or
`{source: "response_value", nodeLabel}` — the real Response Value of a Get Answer node directly connected by
an edge (a read-only field mirrors that node's configured key). The query runs through
`run_read_only_query` against the chat session's data source: a single `SELECT`/`WITH` statement, no
DDL/DML/EXEC keywords, 1 000-row cap, 30 s timeout — the same guard as SQL Dev's preview
([`SQL_DEV.md`](./SQL_DEV.md)), which matters because the SQL can be LLM-produced. In a ForEach it runs once
per item, reading the same iteration's Response Value when its Get Answer is a sibling in that loop.

### 3.8 Filter Relevant Items and Chunk Input

Both read a referenced upstream output (`config.source = {nodeType, label, itemsKey}`).

- `filter_relevant_items` coerces it to a list (optionally at `itemsKey`) and keeps items matching
  `config.keywords` (`match`: `any`/`all`, `case_sensitive`). No keywords → everything is kept.
- `chunk_input` reads it as text and splits it by `chunk_size` (default 2 000, max 20 000) with optional
  `overlap`, at most 500 chunks.

A missing or unusable source yields an empty result, never an error.

### 3.9 Ask User and Project Intervention

Human-in-the-loop pauses (engine details in [`AGENTS_ENGINE.md`](./AGENTS_ENGINE.md) §5.4).

- **Ask User** — `question` composed with the Prompt Builder; `answer_mode` `free_text` / `single_choice` /
  `multi_choice`; `choices_source` `static` (the typed `choices` list) / `workflow_input`
  (`choices_source_label`, an upstream answer's list) / `llm_generated`. The user's answer is referenceable
  downstream as a Workflow Input.
- **Project Intervention** — `payload_state_key` (which upstream output the reviewer sees),
  `intervention_mode` (`approve_reject` / `approve_reject_edit`), `instructions`.

### 3.10 Call Agent

`config.target_workflow_id` — another workflow of the same project; it must be `active` when the run
reaches the node. Its single final Get Answer answer becomes this node's output, referenced like a Get
Answer's. Cross-project targets and call cycles are rejected at save.

### 3.11 HTTP Tool

`url`, `method` (`GET`/`POST`/`PUT`/`PATCH`/`DELETE`), `headers` (JSON), `body`, `response_path` (one
top-level JSON key to extract), `timeout` (1–30 s, default 10). Private, loopback and link-local targets are
blocked, redirects are not followed, and an optional server allowlist (`AGENTS_HTTP_TOOL_ALLOWED_DOMAINS`)
restricts hosts. Credentials are written as `{{secrets.NAME}}` and resolved server-side from the project's
encrypted secret store (Secrets panel); an undefined secret fails the node without sending anything. A
non-2xx response is the node's `error`, so `on_failure` edges apply.

### 3.12 Containers: ForEach, If, Repeat Until, Group

All four render as resizable boxes; other nodes are nested by dragging them inside
(`WorkflowNode.parent_node`), and containers can nest inside each other on the canvas. `group` has no
connection handles and no execution meaning; the other three keep their handles.

- **ForEach** — **Loop Items** (`config.loop_items = {key}`): an *array* key of the Answer Expected
  Structure of the Get Answer node that has an edge pointing into the ForEach. The nested nodes run once per
  real item, in parallel; an empty list runs zero iterations and is not a failure. A ForEach may have one
  `default` outgoing edge to a node that runs once after the loop (for example a final Get Answer reading an
  Incremental Variable). **Max Parallel Executions** (`config.max_parallel_executions`, 1–10, default 10) is
  stored in the inspector.
- **If** — holds exactly one child, a Get Answer (an Execute Query child can be placed but is not executed
  by the engine). **Success Condition** (`config.success_condition = {operator, value}`) compares the child's
  Response Value: `equals`, `contains`, `starts_with`, `ends_with`, and for numeric values `gte`, `lte`, `lt`,
  `gt`. The If routes through its `condition_true` / `condition_false` edges; the child must not have its own
  outgoing edges. Placement is enforced twice: the canvas blocks a disallowed drop with a "Can't place inside
  If" dialog, and the save rejects it.
- **Repeat Until** — its nested nodes form a real subgraph wired by their own edges. One `default` edge from
  the Repeat Until into the body (the entry), an optional `default` edge out (the continuation), and exactly
  one **Loop body** edge from the last body Get Answer back to the Repeat Until. `repeat_condition` uses the
  same operators as If; **Max Iterations** (`config.max_iterations`) is mandatory — reaching it fails the run.
- **Group** — clusters nodes for readability. Nodes nested in a Group inside a ForEach still belong to that
  ForEach's body.

### 3.13 Edge types and outcome routing

| Edge | Meaning |
|---|---|
| `default` | Always followed |
| `on_success` / `on_failure` | Followed according to whether the source node's output carries an error (LLM error, query error, HTTP failure). A missing branch ends the run at that point. |
| `condition_true` / `condition_false` | From an If only |
| `loop_body` | From a Repeat Until body node back to its Repeat Until only |

**Retry policy** (`config.retry_policy = {max_attempts, backoff_seconds}`) is available on Get Answer, Execute
Query, Filter Relevant Items, Chunk Input, Call Agent and HTTP Tool, and retries a node that raised an
unexpected error. It is absent from Ask User and Project Intervention.

## 4. Typed data between nodes

n8n-style tools pass untyped JSON between nodes. SourceIQ's documentation agents are trustworthy because
their inputs and outputs are typed rows with real foreign keys; Agents Studio keeps that property at run
time: every node writes a kind-tagged, typed output into the shared run state, referencing real rows by
id + type where they exist (attachments, catalog data source) and sealing LLM-shaped payloads under their
kind. A Workflow Input reference resolves only when the referenced output's kind matches the step's node
type; otherwise it contributes nothing. See [`AGENTS_ENGINE.md`](./AGENTS_ENGINE.md) §3.1.

## 5. Guardrails

- Typed outputs only (§4) — no generic JSON pass-through between nodes.
- Conditions are field / operator / value, never a free-form expression evaluator.
- A node cannot skip the human review its result requires — Project Intervention genuinely pauses the run,
  and nothing a workflow produces bypasses the product's accept/validate steps.
- No unbounded loop — Repeat Until requires a cap; ForEach iterates a real, resolved list, never a literal
  list typed into the canvas.
- SQL stays read-only; outbound HTTP is SSRF-guarded; secrets never appear in a node's config.
- No free-code node: the palette is a fixed vocabulary.

## 6. Agents Studio — the builder

Routes: `orgs/[orgSlug]/projects/[projectId]/agents-studio/` (list) and `…/agents-studio/[workflowId]/`
(canvas). Screen inventory in [`frontend/FRONTEND_SCREENS.md`](./frontend/FRONTEND_SCREENS.md).

### 6.1 List page (`agents-studio-explorer.tsx`)

Create a workflow (blank or **Start from template**), **Edit** (name, description, status, "is template"),
**Duplicate**, Delete, **Plan an agent** (N1) and **Charters** (N2). Duplicate deep-copies nodes (including
nesting) and edges into a new workflow named "{name} (copy)", "(copy 2)", … — always as a `draft`, whatever
the source's status. Creating from a template uses the same clone.

### 6.2 Canvas (`workflow-canvas.tsx`)

Built on `@xyflow/react`: pan/zoom, MiniMap, palette, click a node or an edge to configure it in the side
inspector, connect nodes by dragging between handles. Nodes are placed by native HTML5 drag-and-drop from
the palette (`screenToFlowPosition`). **Save** is explicit (no autosave) and rebuilds the canvas from the
server response. Palette sections collapse independently. A **Fill screen** toggle uses the Fullscreen API on
the header, canvas and inspector together (the inspector stays usable), and re-fits the view on toggle.

### 6.3 Containers on the canvas

- **Nesting.** Dragging a node onto a container reparents it and converts its position to be relative to
  that container (and back to absolute when dragged out, through the full parent chain). The deepest
  overlapping container wins, so nesting works at any depth; a node can never be reparented into its own
  descendant (`isDescendantOf`). Deleting a container keeps its children at their absolute position.
  Rendering order is a topological sort so every parent precedes its children.
- **Confirmation.** Entering a ForEach, If or Repeat Until — by dragging an existing node or dropping a new
  one — asks "Place inside {label}?"; Cancel restores the node's exact previous position and parent, or
  never creates the dropped node. Groups nest immediately.
- **Auto-grow.** After a reparent, containers grow (never shrink) to fit their children's rendered extent,
  deepest first, with 24 px padding around plain nodes and 72 px around nested containers.
- **Resize.** Selected containers show resize handles (`NodeResizer`, minimum 220×140); the size is stored in
  `config.width`/`config.height`, the same slot auto-grow uses.

### 6.4 Inspector

Label, then a dedicated form per node type (§3) — Prompt type, Catalog Data groups and filter, Variable
sub-type and Increment Value Editor, Attribute to Extract, Prompt Builder, Answer Expected Structure and
Response Value, Query Content, Filter/Chunk source and rules, Ask User, Call Agent target, HTTP Tool, Loop
Items and Max Parallel Executions, Success/Repeat conditions, Max Iterations, retry policy — plus a raw
**Config (JSON)** editor for anything else. A selected edge shows its type.

### 6.5 AI config assist

- **Config (JSON) assist** — a chat button on the config editor of Filter Relevant Items, Chunk Input,
  Execute Query and Project Intervention (`AI_CONFIG_ASSIST_NODE_TYPES`; the backend also accepts Get Answer,
  `config_suggester.ASSISTABLE_NODE_TYPES`). One prompt in, one proposed config back
  (`suggest-node-config/`); **Accept** replaces the whole config (still requires Save), **Discard** closes.
- **Answer Structure assist** — on Get Answer, the same affordance on the Answer Expected Structure field
  drafts only that sample JSON (`suggest-answer-structure/`) and Accept replaces only that field.

Both call the project's configured LLM provider through `generate_structured` and are logged in
`LLMCallLog` (scope `workflow_node`); with no provider configured they return a clean 502 shown in the
popover. Nothing else is persisted.

### 6.6 Live validation

As the graph is edited, the Studio posts the unsaved graph to `graph/validate/`
(`agents_studio/graph_rules.py`) and shows a problems chip and panel pointing at the offending nodes: a
condition edge not from an If, an If child with its own outgoing edge, a ForEach with a non-default outgoing
edge, and every malformed Repeat Until shape (empty body, missing or invalid Max Iterations, nested
container, wrong number or source of Loop body edges). These **warn without blocking** a save, so an
unfinished graph stays saveable; the hard checks of §2.2 still block.

### 6.7 Test Run, Runs and Test cases

- **Test Run** — run the saved graph on a sample input against a chosen data source, from the canvas. It
  goes through exactly the same engine path as a chat message, on a hidden test session (`is_test`, one per
  user/workflow/data source), and shows the live trace over the session's WebSocket.
- **Runs** — the workflow's recent runs (status, timing, node count, tokens, estimated cost) with a status
  summary and the agent's total spend; each run opens its **trace**: per node execution (and per ForEach
  iteration) the status, timing and error, plus the real prompt/answer or query/result. A paused run can be
  **cancelled** here.
- **Test cases** — saved inputs with an assertion on the final reply (same operators as If). Running a case
  executes the workflow on a dedicated test session and records passed / failed / errored; a run that pauses
  for user input is reported as such.

### 6.8 Versions and Secrets

- **Versions** — "Save version" freezes the current graph as an immutable snapshot (optional label). The
  panel diffs a version against the current graph (added / removed / modified nodes and edges, matched by
  `(node_type, label)` since ids change on each save) and can
  **restore** one; a restore snapshots the current graph first, so it is never destructive.
- **Secrets** — create, update and delete project secrets for HTTP Tool; values are encrypted at rest and
  never returned.

## 7. Agents Workspace — the chat

Routes: `…/agents-workspace/` (agent and data source pickers, **Start chat**, recent chats) and
`…/agents-workspace/[sessionId]/` (the chat). App: `apps.agents_workspace`.

### 7.1 Agent eligibility

An agent is a workflow that is `active` in this project, or `legacy` from any project, with a Prompt trigger
whose type is Explore Data Source or unset. Creating a session re-checks eligibility and project ownership
server-side.

### 7.2 Models and endpoints

| Model | Fields |
|---|---|
| `AgentChatSession` | project, workflow, datasource, created_by, is_test, timestamps (`updated_at` bumped on every message, so recent chats sort by activity) |
| `AgentChatMessage` | session, role, content (blank allowed), status (`final` / `pending_workflow_result` / `pending_user_input`), current_step, pending_interrupt |
| `AgentChatAttachment` | message, file, original_filename |
| `AgentChatMessageGetAnswer` | message, node_id, loop_index, prompt, answer, error — *unique (message, node_id, loop_index)* |
| `AgentChatMessageExecuteQuery` | message, node_id, loop_index, query, result (`{columns, rows, row_count, truncated}`), error — same uniqueness |

`node_id` in the caches is a plain integer, not a foreign key: a chat message is a historical record and the
workflow may be re-saved afterwards.

| Endpoint | Purpose |
|---|---|
| `GET projects/{id}/agents-workspace/agents/` | Eligible agents |
| `GET/POST projects/{id}/agents-workspace/sessions/` | List / create sessions |
| `GET/DELETE agents-workspace/sessions/{id}/` | Session with messages / delete |
| `POST agents-workspace/sessions/{id}/messages/` | Send a message (multipart: text and files) |
| `POST agents-workspace/sessions/{id}/answer/` | Answer a paused run (`run_id`, `answer`) |
| `GET agents-workspace/sessions/{id}/messages/{mid}/get-answer/{node_id}/?loop_index=` | A Get Answer's cached result |
| `GET agents-workspace/sessions/{id}/messages/{mid}/execute-query/{node_id}/?loop_index=` | An Execute Query's cached result |

These use the **Agents Workspace** module permissions; sending a message and answering require `run`.

### 7.3 Sending a message

`POST …/messages/` stores the user message and its attachments, creates the assistant reply, and queues the
run on Celery; the response returns immediately.

- If the workflow has a single **final step** — one top-level Get Answer (not inside a ForEach) with no
  outgoing edges — the reply is created blank with status `pending_workflow_result`. When the run completes,
  it is filled with that node's Response Value if configured, otherwise the whole answer as formatted JSON;
  an error or a node that never ran produces an explanatory reply instead of silence. With **Stream** enabled,
  the reply appears token by token.
- With zero or several candidate final nodes, the reply is a fixed placeholder and the workflow still runs;
  its results are visible in the Executor.
- While the run executes, `current_step` shows what it is doing ("Running “…”…").
- If the run pauses on an Ask User or Project Intervention node, the reply becomes `pending_user_input`; the
  chat renders the question with a free-text box or choice buttons, and the answer resumes the run.
- If the run fails, the reply says so ("This agent couldn't complete its run: …").

The chat updates through the session WebSocket when available and otherwise polls every 3 s while a reply is
pending ([`AGENTS_ENGINE.md`](./AGENTS_ENGINE.md) §6).

### 7.4 The Executor ("See Workflow")

Right-clicking a user message opens **See Workflow**
(`…/agents-workspace/[sessionId]/execution/[messageId]/`, `workflow-execution-view.tsx`): the agent's graph,
rendered read-only with the same node components as the builder, scoped to that message. Reached nodes and
data-flow edges are highlighted, and the If branch actually taken is coloured green. Clicking a node opens
its panel:

| Node | Panel |
|---|---|
| Prompt | The message text, the data source, attachments as download links |
| Variable (Prompt Input) wired to the Prompt | **Content** — the message text |
| Catalog Data wired to the Prompt | **Content** — the data source name and **See all data** (the node's configured groups) |
| Document wired to the Prompt | The message's attachments |
| Catalog Data with a Filter | The filtered records, summarized (`schema.table`, `column (type) — description`, `from.col → to.col`), and **See all data** with the filter applied |
| Get Answer | **See full prompt and answer**; an iteration selector when inside a ForEach |
| Execute Query | The SQL query (fetched inline, retried briefly while the run is still in flight), **See all data**, an iteration selector when looped |
| ForEach | "Item N of M" selector and the selected item's JSON |
| JSON Extraction | The extracted value for the ForEach's selected iteration |
| Incremental Variable | The accumulated text, computed live from the cached per-iteration results |

The iteration selection is shared by every panel of the same loop. **See all data**, **See full prompt and
answer** and the query result open bare pages outside the app shell (`/catalog-data`, `/get-answer-result`,
`/execute-query-result`) that read cached results and render them as tables; they never trigger a new run
and stay behind authentication.

## 8. Failure modes

| Failure | Behaviour |
|---|---|
| A cyclic graph | Rejected at save, except a Repeat Until back-edge. |
| An unsupported shape (§6.6) | Warned in the Studio; the run fails at compile time with the reason shown in the chat. |
| ForEach over an empty or unresolved list | Zero iterations, the post-loop continuation still runs. |
| An LLM, query or HTTP error | Cached on the node, routed through `on_failure` when present; the run continues or ends cleanly. |
| A referenced node was renamed or removed | The reference resolves to nothing; the Prompt Builder flags it for reselection. |
| The final step errors | The chat reply explains the error instead of staying pending. |
| A Call Agent target is no longer active | The node fails with an explicit message. |
| Concurrent runs writing the same target | Each run writes only drafts and its own caches; no cross-run locking is performed. |

## 9. Not yet implemented

- **Port-level type checking on the canvas.** Outputs are typed in the run state, but the canvas does not yet
  restrict which handles may be connected by type.
- **Nested loops** (a ForEach inside a ForEach, or a container inside a Repeat Until) and an **If over
  Execute Query** are drawable but rejected by the engine.
- **ForEach concurrency cap.** Max Parallel Executions is stored but not enforced by the engine.
- **Loop items from other sources** than a Get Answer with an edge into the ForEach (for example an
  If-wrapped Get Answer, or Chunk Input).
- **Document outputs.** Document is input-only.
- **Scheduled and event triggers.** A run starts from a chat message, a Test Run or a test case.
- **Semantic relevance** for Filter Relevant Items (the rule is keyword-based).
- **Re-integration with the documentation agents** as Studio nodes.
