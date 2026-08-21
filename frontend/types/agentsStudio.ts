// "legacy" — superuser-only: a platform-wide
// default agent, visible and usable from every project in every
// organization. Only the Agents Studio status pill's hover menu offers it,
// and only to a superuser (useCurrentUser().data?.is_superuser) — the
// Edit dialog's Status <select> deliberately still only offers
// draft/active/archived, unchanged.
export type WorkflowStatus = "draft" | "active" | "archived" | "legacy";

// The palette taxonomy (AGENT_BUILDER.md).
// `document` is a standalone node type, not a custom_input sub-type (see
// CustomInputType's comment below): its Executor Content is the message
// attachments, and it is eligible as a Workflow Input source.
export type WorkflowNodeType =
  | "prompt"
  | "catalog_data"
  | "document"
  | "custom_input"
  | "json_extraction"
  | "filter_relevant_items"
  | "chunk_input"
  | "get_answer"
  | "execute_query"
  | "project_intervention"
  // ask_user (docs/AGENTS_ENGINE.md) — the interactive-agent node: the agent asks the chat user a question
  // mid-run and waits for their answer (a real interrupt() pause).
  | "ask_user"
  // call_agent (docs/AGENTS_ENGINE.md) — multi-agent composition: invokes another workflow (same project, active)
  // as a sub-workflow; its final Get Answer answer becomes this node's output.
  | "call_agent"
  // http_tool — the agent *acts* on an external HTTP API (not just reads the catalogued data):
  // a bounded, SSRF-guarded outbound request whose response body is
  // referenceable downstream like a Variable.
  | "http_tool"
  | "for_each"
  | "if_condition"
  // repeat_until (docs/AGENTS_ENGINE.md) — a loop with real cycle semantics:
  // repeats its body subgraph
  // until its repeat_condition is met against the loop-tail Get Answer's
  // response_value, or a mandatory max_iterations cap. The only node type
  // that compiles to a real cycle (a loop_body back-edge).
  | "repeat_until"
  | "group";

// INPUTS/OUTPUTS covers both data sources and json_extraction.
export type PaletteSection = "TRIGGERS" | "INPUTS/OUTPUTS" | "ACTIONS" | "LOOPS";

export const PALETTE_SECTIONS: { title: PaletteSection; nodeTypes: WorkflowNodeType[] }[] = [
  { title: "TRIGGERS", nodeTypes: ["prompt"] },
  { title: "INPUTS/OUTPUTS", nodeTypes: ["catalog_data", "document", "custom_input", "json_extraction"] },
  {
    title: "ACTIONS",
    nodeTypes: [
      "filter_relevant_items",
      "chunk_input",
      "get_answer",
      "execute_query",
      "project_intervention",
      "ask_user",
      "call_agent",
      "http_tool",
    ],
  },
  // There is no while_loop: `repeat_until` provides loops with real cycle
  // semantics.
  { title: "LOOPS", nodeTypes: ["for_each", "if_condition", "repeat_until", "group"] },
];

// for_each/if_condition/group all render as the same resizable
// container/regrouping-zone form — other nodes
// can be dragged inside them (WorkflowNode.parent_node). group has zero
// execution meaning; for_each/if_condition still keep connection handles
// since they're real (eventually-runnable) control-flow steps, just drawn as
// a box instead of a small card.
// `repeat_until` joins them — its body is likewise the
// nodes nested inside it, though unlike a for_each body those nodes are a
// real sequential subgraph wired by their own edges.
export const CONTAINER_NODE_TYPES = new Set<WorkflowNodeType>([
  "for_each",
  "if_condition",
  "repeat_until",
  "group",
]);

// Node types the inspector's "chat with AI" Config (JSON) affordance is
// available for — ACTIONS only, mirroring
// apps/agents_studio/config_suggester.ASSISTABLE_NODE_TYPES on the backend.
export const AI_CONFIG_ASSIST_NODE_TYPES = new Set<WorkflowNodeType>([
  "filter_relevant_items",
  "chunk_input",
  "get_answer",
  "execute_query",
  "project_intervention",
]);

// An `if_condition` may only ever contain a single child, and only one of
// these two action types — enforced both here
// (blocks the nest before it happens) and server-side
// (WorkflowGraphSaveSerializer.validate), not just left as a config-only
// convention. Mirrors AGENT_BUILDER.md's "constrained field/operator/value
// condition builder" note for if_condition.
export const IF_CONDITION_ALLOWED_CHILD_TYPES = new Set<WorkflowNodeType>(["get_answer", "execute_query"]);

// The inspector's "Success Condition" section —
// shown only when an if_condition's single child is one of the two types
// above, and stored in that if_condition's own config.success_condition
// (config is otherwise generic/unvalidated JSON, same as every other node).
// execute_query's numeric comparators aren't offered for get_answer, whose
// output is treated as free text.
export type SuccessConditionOperator = "equals" | "contains" | "starts_with" | "ends_with" | "gte" | "lte" | "lt" | "gt";

export const GET_ANSWER_SUCCESS_CONDITION_OPERATORS: SuccessConditionOperator[] = [
  "equals",
  "contains",
  "starts_with",
  "ends_with",
];

export const EXECUTE_QUERY_SUCCESS_CONDITION_OPERATORS: SuccessConditionOperator[] = [
  ...GET_ANSWER_SUCCESS_CONDITION_OPERATORS,
  "gte",
  "lte",
  "lt",
  "gt",
];

export const SUCCESS_CONDITION_OPERATOR_LABELS: Record<SuccessConditionOperator, string> = {
  equals: "is equal",
  contains: "contains",
  starts_with: "starts with",
  ends_with: "ends with",
  gte: ">=",
  lte: "<=",
  lt: "<",
  gt: ">",
};

export type SuccessCondition = {
  operator: SuccessConditionOperator;
  value: string;
};

// repeat_until config (docs/AGENTS_ENGINE.md).
// `repeat_condition` deliberately reuses `SuccessCondition` — the very same
// field/operator/value builder if_condition already uses, never a second
// condition language (an invariant of the engine spec). It's evaluated against the
// *loop-tail* Get Answer's response_value: the body node the user draws the
// `loop_body` back-edge from, which the compiler requires to be a Get Answer
// for exactly the same reason if_condition restricts its own evaluable child.
//
// `max_iterations` is **mandatory with no infinite default** — a loop that
// would never converge stops at the cap with an explicit run failure
// (RepeatUntilExceededCap), never an unbounded run. The compiler refuses to
// build a repeat_until without a valid one rather than inventing a number, so
// the inspector seeds REPEAT_UNTIL_DEFAULT_MAX_ITERATIONS at creation time
// (same posture as Prompt's trigger_type default) instead of leaving it a
// display-only fallback.
export const REPEAT_UNTIL_DEFAULT_MAX_ITERATIONS = 5;
export const REPEAT_UNTIL_HARD_MAX_ITERATIONS = 50;

export type RepeatUntilConfig = {
  repeat_condition?: SuccessCondition;
  max_iterations?: number;
};

// ask_user config (docs/AGENTS_ENGINE.md).
// The question is composed by the same Prompt Builder as Get Answer
// (config.prompt_builder). `answer_mode` picks how the chat user answers;
// `choices_source` (ignored for free_text) picks where a choice list comes
// from — mirrors apps/agents_runtime/interventions.ask_user_node.
export type AskUserAnswerMode = "free_text" | "single_choice" | "multi_choice";
export type AskUserChoicesSource = "static" | "workflow_input" | "llm_generated";

export const ASK_USER_ANSWER_MODE_LABELS: Record<AskUserAnswerMode, string> = {
  free_text: "Free text",
  single_choice: "Single choice",
  multi_choice: "Multiple choice",
};

export const ASK_USER_CHOICES_SOURCE_LABELS: Record<AskUserChoicesSource, string> = {
  static: "A fixed list",
  workflow_input: "Another node's output",
  llm_generated: "Generated by the LLM",
};

export type AskUserConfig = {
  prompt_builder?: PromptBuilderConfig;
  answer_mode?: AskUserAnswerMode;
  choices_source?: AskUserChoicesSource;
  choices?: string[];
  choices_source_label?: string;
};

// Get Answer's "Answer Expected Structure" + "Response Value" — Get Answer
// only. The user drafts a sample JSON shape of
// what the LLM's answer is expected to look like (config.answer_expected_structure,
// the same generic/unvalidated JSON slot every other config uses), and
// "Response Value" is a dropdown over that shape's *scalar* top-level keys
// only (string/number/boolean/null) — objects and arrays are excluded, as
// the selection is a single scalar value.
// Picking one snapshots that key's current value at selection
// time into config.response_value — not a live reference, so editing the
// structure afterward doesn't retroactively change it until re-selected.
export type JsonScalarValue = string | number | boolean | null;

export type ResponseValueSelection = {
  key: string;
  value: JsonScalarValue;
};

export function isJsonScalar(value: unknown): value is JsonScalarValue {
  return value === null || typeof value === "string" || typeof value === "number" || typeof value === "boolean";
}

// Execute Query's "Query Content", stored in
// config.query_content — Manual (free text SQL, typed directly) or the
// real, live Response Value of a linked Get Answer node (any node directly
// connected by an edge, either direction — same symmetric rule Catalog
// Data's Filter uses for its own linked JSON Extraction node). Resolved by
// (nodeType, label), not id, same reference convention every other
// cross-node reference in this file uses (WorkflowGraphView.put reassigns
// ids on every save). "Response Value" is deliberately *not* a config-time
// snapshot the way Response Value's own Studio-side selection is — at real
// execution time (backend get_answer_runner.py), it always resolves to
// that linked node's actual, current answer for the message being
// processed, never a frozen sample string (see AGENT_BUILDER.md).
export type QueryContentSelection = { source: "manual"; text: string } | { source: "response_value"; nodeLabel: string };

// ForEach's "Loop Items", stored in
// config.loop_items — a dropdown over the *array-typed* top-level keys
// (any element type, including arrays of objects) of the Answer Expected
// Structure belonging to whichever Get Answer node "feeds" this ForEach: a
// Get Answer node with an edge pointing directly at this ForEach, or —
// failing that — an If node with an edge pointing at this ForEach whose own
// nested child is a Get Answer node (mirrors a real workflow shape: If ->
// condition_true -> ForEach, Get Answer nested inside the If). Only the key
// is stored, not a value snapshot (unlike Response Value) — there's nothing
// useful to snapshot here since a loop's items are inherently a live
// per-message list that the engine iterates at run time.
export type LoopItemsSelection = { key: string };

// ForEach's own "Max Parallel Executions" —
// config.max_parallel_executions, a plain number. Iterations of a nested
// Get Answer/Execute Query node run concurrently instead of one at a time
// (get_answer_runner.py's `_run_concurrently`), bounded by this ForEach's
// own value — defaults to, and is hard-capped at,
// FOR_EACH_MAX_PARALLEL_EXECUTIONS (10), mirrored in get_answer_runner.py's
// own `FOR_EACH_MAX_PARALLEL_EXECUTIONS`/`FOR_EACH_DEFAULT_PARALLEL_EXECUTIONS`
// so the Studio's own number input can never configure a value the runner
// wouldn't honor anyway.
export const FOR_EACH_DEFAULT_MAX_PARALLEL_EXECUTIONS = 10;
export const FOR_EACH_HARD_MAX_PARALLEL_EXECUTIONS = 10;

// JSON Extraction's "Attribute to Extract",
// stored in config.extract_attribute — only shown for a `json_extraction`
// node nested inside a ForEach (parent_node — possibly through one or more
// intervening Group containers, which have no execution meaning of their
// own; see findEnclosingForEach in workflow-canvas.tsx, which walks through
// them rather than only checking the direct parent) — this
// node processes each loop iteration's item, so it needs an enclosing loop
// to have anything to extract from. A dropdown over that ForEach's resolved
// Loop Items array's *first sample element's* own top-level keys — only
// offered when that sample element is an object; a ForEach whose Loop Items
// is an array of scalars has no per-item attributes to extract, so the
// dropdown is empty/disabled instead (there's nothing else useful an
// object-attribute picker could show).
export type ExtractAttributeSelection = { key: string };

// prompt's "Type" dropdown, stored in config.trigger_type — same generic/unvalidated
// config slot as every other node-type-specific field in this file.
export type PromptTriggerType = "explore_data_source" | "sql_dev";

export const PROMPT_TRIGGER_TYPE_LABELS: Record<PromptTriggerType, string> = {
  explore_data_source: "Explore Data Source",
  sql_dev: "SQL Dev",
};

// custom_input's sub-type is chosen after it's dropped on the canvas (node
// inspector), stored in config.input_type — not a separate node type per
// variant. `incremental` is only meaningful nested inside a ForEach, see
// IncrementValueStep below. Document is not a sub-type here: it is its own
// standalone node type (`document` in WorkflowNodeType above).
export type CustomInputType = "url" | "manual_entry" | "prompt_input" | "incremental";

export const CUSTOM_INPUT_TYPE_LABELS: Record<CustomInputType, string> = {
  url: "URL",
  manual_entry: "Manual entry",
  prompt_input: "Prompt Input",
  incremental: "Incremental",
};

// Catalog Data's "Groups of Catalog Data" —
// which slice(s) of apps.catalog's DataSource/DsTable/DsColumn/TableRelation
// data this node holds, stored as `config.catalog_data_groups` (a multi-select
// array, not a single value — a node can hold several groups at once). Each
// group is atomic by design: "Columns Catalog" is only columns,
// not columns nested under tables — mirrors the backend's
// DataSourceCatalogExportView `groups` query param exactly, so the execution
// view's "See all data" link can request precisely what a node is configured
// to hold.
export type CatalogDataGroup = "ds" | "tables" | "columns" | "relations";

export const CATALOG_DATA_GROUPS: CatalogDataGroup[] = ["ds", "tables", "columns", "relations"];

export const CATALOG_DATA_GROUP_LABELS: Record<CatalogDataGroup, string> = {
  ds: "DS Catalog",
  tables: "Tables Catalog",
  columns: "Columns Catalog",
  relations: "Relations Catalog",
};

// Incremental Variable's "Increment Value" — an ordered step list (the
// "Increment Value Editor") deliberately close to Get Answer's own Prompt
// Builder, both in shape and in UI, since the underlying need is identical:
// assemble text from Manual text and references to other nodes' real data.
// Only configurable on a custom_input node whose own sub-type is
// "incremental" AND that's nested inside a ForEach (findEnclosingForEach).
// A "related_item" step has no separate Source field — the node picker offers Get Answer/Execute Query/Catalog
// Data/ForEach candidates directly, restricted to ones with a *direct
// relation*: nested in that exact same ForEach (an unlooped action has one
// value, not "iteration elements" to accumulate), or the ForEach itself for
// its own current loop item attribute (mirrors Prompt Builder's own
// "for_each" source exactly). A Catalog Data related item always takes its
// *whole* configured content (every enabled Catalog Data group, narrowed by
// its own Filter where configured) — not one selected group, unlike Query
// Content's/Prompt Builder's own catalog_data sources.
//
// Multiple steps are allowed — within *one* iteration, every
// step's resolved text concatenates into that iteration's own single
// element, exactly like Prompt Builder assembles a whole prompt from
// several steps; real execution (get_answer_runner.py) then joins every
// iteration's own assembled element into one numbered, newline-separated
// text, usable from any Get Answer node's Prompt Builder as a Workflow
// Input, same as any other Variable.
export type IncrementValueStep =
  | { id: string; type: "manual"; text: string }
  | {
      id: string;
      type: "related_item";
      nodeType: "get_answer" | "execute_query" | "catalog_data" | "for_each";
      nodeLabel: string;
      // Only for nodeType "for_each" — which of the loop's current item's
      // own top-level keys to use, same loopItemAttributeKeys mechanism
      // Prompt Builder's own "for_each" source and JSON Extraction's
      // Attribute to Extract already use.
      loopItemAttribute?: string;
    };

// Catalog Data's "Filter" — only shown when this
// node has an edge directly connecting it to a JSON Extraction node (any
// edge type, either direction — same "structurally adjacent" rule as
// ForEach's Loop Items, just symmetric here since neither node is the
// other's source/target specifically). A toggle (config.filter.enabled);
// once checked, two more fields appear: which filterable field of this
// node's own catalog schema to test (config.filter.field, scoped to
// whichever Catalog Data Groups are currently enabled on this same node —
// CATALOG_FILTER_FIELDS_BY_GROUP) and an IN/NOT IN operator
// (config.filter.operator) against the connected JSON Extraction node's own
// already-selected Attribute to Extract — shown read-only here (mirrors
// If's static "Get Answer Action Label" field), since it's that *other*
// node's own selection, not configured here.
export type CatalogFilterOperator = "in" | "not_in";

export const CATALOG_FILTER_OPERATOR_LABELS: Record<CatalogFilterOperator, string> = {
  in: "IN",
  not_in: "NOT IN",
};

export type CatalogDataFilter = {
  enabled: boolean;
  field?: string;
  operator?: CatalogFilterOperator;
};

// Tables/Columns/Relations filter by id, not name — the Executor resolves the filter by comparing
// one or more of a real catalog record's own numeric id(s) — see
// workflow-execution-view.tsx's catalogFilterCompareValues for exactly
// which property each field key below reads — against the connected JSON
// Extraction node's current value (expected to be an array of ids, e.g. a
// loop item's "rel_tables": [3, 7, 12]), then — the actual point of
// filtering by id instead of name — looks up and displays those matched
// records' *real* human-readable data (name, description, etc.) in the
// Executor, not just the bare ids
// (resolveCatalogFilterComparisonArray/filterCatalogRecordsById). "DS
// Catalog" deliberately stays name-based: a Catalog Data node is always
// scoped to one specific Data Source already, so filtering the DS itself by
// id isn't meaningful the way it is for a *list* of tables/columns/relations.
// Each field's key is globally unique across groups (not the raw serializer
// field name, which collides — e.g. DsColumn.name vs. DataSource.name) so a
// single flat config.filter.field value is unambiguous regardless of which
// group(s) are enabled.
//
// Columns' "Parent Table ID" filters by the column's *own* parent table's
// id (DsColumn.ds_table, present in the export), not the column's own id.
//
// Relations' three id fields beyond "Relation ID" rely on
// TableRelationSerializer exposing from_table_id/to_table_id directly
// alongside from_table_name/to_table_name (mirrors how the names
// are already resolved one hop through each column's own ds_table).
// "From/To Table ID" is a single field that matches a relation touching
// *either* table — under "NOT IN" that means excluded only when **neither**
// side is in the set (the natural negation of "matches if either side
// matches"), not merely "at least one side excluded".
export const CATALOG_FILTER_FIELDS_BY_GROUP: Record<CatalogDataGroup, { key: string; label: string }[]> = {
  ds: [
    { key: "ds_name", label: "DS Name" },
    { key: "ds_database_name", label: "Database Name" },
  ],
  tables: [{ key: "table_id", label: "Table ID" }],
  columns: [
    { key: "column_id", label: "Column ID" },
    { key: "column_parent_table_id", label: "Parent Table ID" },
  ],
  relations: [
    { key: "relation_id", label: "Relation ID" },
    { key: "relation_from_table_id", label: "From Table ID" },
    { key: "relation_to_table_id", label: "To Table ID" },
    { key: "relation_from_or_to_table_id", label: "From/To Table ID" },
  ],
};

// Get Answer's "Prompt Builder" — an ordered list
// of steps assembling a prompt, stored in config.prompt_builder. Reorderable
// (drag-and-drop). A "workflow_input" step references another node *directly
// connected to this Get Answer node by an edge* — the only structural
// relationship between nodes that exists today, same rule the execution
// view's Content panels already use. A Catalog Data reference also picks one
// of that node's own configured groups (mirrors the node's own multi-select);
// a Variable reference needs no further picking — its "Content" is
// unambiguous, same as the execution view's Variable panel. An
// "answer_structure" step has no fields of its own — its content is always
// this same node's *current* `config.answer_expected_structure`, resolved
// live wherever it's shown (never a frozen snapshot), forcing the model to
// return its answer in that exact shape. A new Get Answer node gets one of
// these seeded as its only, last step by default (`defaultConfigForNewNode`),
// same reasoning as Prompt's `trigger_type` default being baked in at
// creation time rather than left as a display-only fallback.
//
// A "workflow_input" step references its node by (nodeType, nodeLabel) —
// not by id — because WorkflowGraphView.put deletes and
// recreates every node on every save, reassigning real ids even to unchanged
// nodes. A node created in the same editing session as the step referencing
// it would have its id go stale before the step's own save round-trip even
// finished, silently dropping that step's content from the executed prompt.
// A label survives saves verbatim, so the picker only offers nodes that have
// a non-empty label (blank labels would collide) and resolution — both this
// dialog's preview and the backend runner — matches by type+label against
// the current graph, not by id.
//
// A third source, "for_each" — only offered when
// this Get Answer node is itself nested inside a ForEach (parent_node,
// possibly through Group containers — findEnclosingForEach), same structural
// rule JSON Extraction's Attribute to Extract already uses. The "Source
// node" is that enclosing ForEach's own Label (not an edge-connected node,
// since Catalog Data/Variable sources are); `loopItemAttribute` (the
// "group"-equivalent selector) is one of that ForEach's *resolved Loop
// Items array's first sample element's* own top-level keys — the same
// `loopItemAttributeKeys` helper Attribute to Extract's own dropdown uses.
// The live preview here shows a chip, same as every other Workflow Input
// step type; get_answer_runner.py's _resolve_workflow_input_step degrades
// gracefully for any node type it doesn't recognize.
export type PromptBuilderStep =
  | { id: string; type: "manual"; text: string }
  | {
      id: string;
      type: "workflow_input";
      // ask_user: a downstream Prompt
      // Builder can reference an Ask User node's answer exactly like a
      // Variable, resolving to the answer text (backend
      // _resolve_workflow_input_step).
      // http_tool: a downstream Prompt Builder
      // can reference an HTTP Tool node's response body exactly like a
      // Variable (backend _resolve_workflow_input_step's http_tool branch).
      // filter_relevant_items / chunk_input:
      // their flattened kept-list / chunks text is referenceable the same way.
      nodeType:
        | "catalog_data"
        | "custom_input"
        | "document"
        | "for_each"
        | "ask_user"
        | "http_tool"
        | "filter_relevant_items"
        | "chunk_input";
      nodeLabel: string;
      catalogGroup?: CatalogDataGroup;
      loopItemAttribute?: string;
    }
  | { id: string; type: "answer_structure" };

export type PromptBuilderConfig = { steps: PromptBuilderStep[] };

// call_agent config (docs/AGENTS_ENGINE.md) —
// which other workflow (by id, same project) this node invokes as a sub-
// workflow. The sub-workflow's own final Get Answer answer is bound as this
// node's output; per-key input_mapping / output_binding is not supported, so
// the config is just the target.
export type CallAgentConfig = {
  target_workflow_id?: number;
};

// retry_policy (docs/AGENTS_ENGINE.md) — a shared
// ACTION-node attribute, stored in config.retry_policy, mapped server-side onto
// langgraph.types.RetryPolicy. A retryable node that *raises* a transient error
// is retried up to max_attempts (the first try counts). Deliberately NOT
// offered on ask_user/project_intervention (RETRY_POLICY_NODE_TYPES excludes
// them): retrying a pause that waits for a human is meaningless, so the field
// doesn't exist in their inspector schema — an explicit guardrail, mirrored
// from the backend's own _RETRYABLE_NODE_TYPES. Also excludes the pure
// INPUTS/OUTPUTS nodes (nothing transient to retry).
export const RETRY_POLICY_NODE_TYPES = new Set<WorkflowNodeType>([
  "filter_relevant_items",
  "chunk_input",
  "get_answer",
  "execute_query",
  "call_agent",
  "http_tool",
]);

export const RETRY_POLICY_DEFAULT_MAX_ATTEMPTS = 3;
export const RETRY_POLICY_HARD_MAX_ATTEMPTS = 10;

export type RetryPolicyConfig = {
  max_attempts: number;
  backoff_seconds: number;
};

// Mirrors apps/agents_studio/models.py WorkflowEdge.EdgeType. Every type is
// now really interpreted by the LangGraph engine: `condition_true`/
// `condition_false` route an if_condition, and `loop_body`
// is a repeat_until's back-edge — the one cycle a graph may
// contain, and only from a node inside a repeat_until back to that same
// repeat_until (dag.py's repeat_until_back_edges; isRepeatUntilBackEdge
// here).
export type WorkflowEdgeType =
  | "default"
  | "on_success"
  | "on_failure"
  | "loop_body"
  | "condition_true"
  | "condition_false";

export type WorkflowListItem = {
  id: number;
  project: number;
  name: string;
  description: string;
  status: WorkflowStatus;
  // Reusable starting point offered in "Start from template".
  is_template: boolean;
  // Proposed by the planner from an objective (autonomous agents), not drawn.
  is_agent_generated: boolean;
  generated_from_objective: string;
  node_count: number;
  edge_count: number;
  created_by: number | null;
  created_at: string;
  updated_at: string;
};

export type WorkflowNode = {
  id: number;
  node_type: WorkflowNodeType;
  label: string;
  config: Record<string, unknown>;
  position_x: number;
  position_y: number;
  // Visual nesting inside a CONTAINER_NODE_TYPES node (for_each/if_condition/
  // group) — no execution semantics of its own. Null for a top-level node.
  parent_node: number | null;
};

export type WorkflowEdge = {
  id: number;
  source_node: number;
  target_node: number;
  edge_type: WorkflowEdgeType;
};

export type WorkflowGraph = {
  id: number;
  name: string;
  status: WorkflowStatus;
  is_agent_generated: boolean;
  generated_from_objective: string;
  nodes: WorkflowNode[];
  edges: WorkflowEdge[];
  updated_at: string;
};

// Save payload shape — `client_id` is ephemeral (AGENT_BUILDER.md's
// WorkflowGraphSaveSerializer): the frontend re-keys nodes it already loaded
// with their real numeric id (as a string) and invents a fresh string for a
// brand-new node. The server never persists client_id itself.
export type WorkflowNodeInput = {
  client_id: string;
  node_type: WorkflowNodeType;
  label?: string;
  config?: Record<string, unknown>;
  position_x?: number;
  position_y?: number;
  // Another node's client_id in this same save, or null/omitted for a
  // top-level node.
  parent_client_id?: string | null;
};

export type WorkflowEdgeInput = {
  source_client_id: string;
  target_client_id: string;
  edge_type?: WorkflowEdgeType;
};

export type WorkflowGraphSaveInput = {
  nodes: WorkflowNodeInput[];
  edges: WorkflowEdgeInput[];
};

// Live graph validation — the
// warn-only structural problems the LangGraph compiler would reject at run
// time (an If child with its own outgoing edge, a malformed Repeat Until, …).
// Never blocks a save; drives the Studio's warnings panel. `node_client_id`
// (the node's canvas id, which the save payload uses as client_id) points the
// panel at the offending node for click-to-focus.
export type GraphProblem = {
  code: string;
  message: string;
  node_client_id: string | null;
};

// Studio « Test Run » — run the
// saved graph on a sample input and watch it live. The endpoint returns the
// ids of the (hidden) test session it ran on; the Studio opens that session's
// realtime socket and, on completion, fetches the run trace.
export type TestRunResponse = {
  session_id: number;
  message_id: number;
  assistant_message_id: number;
};

export type TraceNode = {
  node_label: string;
  node_type: string;
  loop_index: number | null;
  status: string; // "running" | "completed" | "failed"
  started_at: string | null;
  finished_at: string | null;
  error: string;
  prompt?: string;
  answer?: unknown;
  query?: string;
  result?: unknown;
};

export type RunTrace = {
  run: { id: number; status: string; started_at: string | null; finished_at: string | null };
  nodes: TraceNode[];
};

// Per-agent observability — the recent runs of a workflow plus a
// status summary.
export type WorkflowRunListItem = {
  id: number;
  status: string;
  started_at: string | null;
  finished_at: string | null;
  duration_seconds: number | null;
  is_test: boolean;
  node_count: number;
  // Per-run estimated spend (Ops console — cost per run, not just per agent).
  total_tokens: number;
  estimated_cost_usd: number;
};

// Per-agent LLM spend — estimated, for visibility.
export type AgentSpend = {
  llm_calls: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  estimated_cost_usd: number;
};

export type WorkflowRunsResponse = {
  summary: Record<string, number>; // { total, running, completed, failed, ... }
  runs: WorkflowRunListItem[];
  spend: AgentSpend;
};

// Versioning — an immutable snapshot of a workflow's graph.
export type WorkflowVersion = {
  id: number;
  version_number: number;
  label: string;
  node_count: number;
  edge_count: number;
  created_by: number | null;
  created_at: string;
};

// One frozen node/edge inside a version's snapshot — the client_id-keyed shape
// the full-replace save speaks (client_id is the node's real id at snapshot
// time, not stable across saves; the diff matches by (node_type, label)).
export type WorkflowVersionSnapshotNode = {
  client_id: string;
  node_type: WorkflowNodeType;
  label: string;
  config: Record<string, unknown>;
  position_x: number;
  position_y: number;
  parent_client_id: string | null;
};

export type WorkflowVersionSnapshotEdge = {
  source_client_id: string;
  target_client_id: string;
  edge_type: WorkflowEdgeType;
};

export type WorkflowVersionSnapshot = {
  meta: { name: string; description: string };
  nodes: WorkflowVersionSnapshotNode[];
  edges: WorkflowVersionSnapshotEdge[];
};

export type WorkflowVersionDetail = WorkflowVersion & {
  snapshot: WorkflowVersionSnapshot;
};

// Autonomous agents — the authority contract (AUTONOMOUS_AGENT.md).
export type AgentToolInfo = {
  slug: string;
  title: string;
  description: string;
  authority: "read" | "write";
  output_kind: string;
  indicative_cost: string;
};

export type AgentCharter = {
  id: number;
  name: string;
  objective: string;
  success_definition: string;
  out_of_scope: string;
  granted_tools: string[];
  data_scope: { datasource_ids?: number[]; domains?: string[] };
  write_authority: "none" | "draft_only";
  max_iterations: number;
  max_tool_calls: number;
  max_tokens: number;
  max_wall_clock_s: number;
  max_cost_usd: number;
  period: "day" | "week" | "month";
  period_max_cost_usd: number;
  escalation_target: string;
  on_budget_exhausted: "halt" | "escalate" | "return_partial";
  created_by: number | null;
  created_at: string;
  updated_at: string;
};

export type AgentCharterInput = Partial<Omit<AgentCharter, "id" | "created_by" | "created_at" | "updated_at">> & {
  name: string;
  objective: string;
};

export type AgentCharterVersion = {
  id: number;
  version_number: number;
  snapshot: Record<string, unknown>;
  created_by: number | null;
  created_at: string;
};

// An autonomous run of a charter — the reasoning loop's record.
export type AgentCharterRun = {
  id: number;
  status: string;
  started_at: string | null;
  finished_at: string | null;
  node_count: number;
  result: { answer?: string; coverage?: string; critic_verdict?: string } | null;
  // Non-null when this run was launched by an eval case.
  eval_case_id: number | null;
};

// One replayable evaluation case of a charter — an objective + an
// assertion on the run's final answer. A blank `objective` runs the charter's own.
export type AgentCharterEvalCase = {
  id: number;
  name: string;
  objective: string;
  assert_operator: "equals" | "contains" | "starts_with" | "ends_with" | "gte" | "lte" | "lt" | "gt";
  assert_value: string;
  last_status: "unknown" | "running" | "passed" | "failed" | "error";
  last_actual: string;
  last_run_at: string | null;
  last_run_id: number | null;
  last_critic_verdict: string;
  last_cost_usd: number | null;
  created_at: string;
  updated_at: string;
};

export type AgentCharterEvalCaseInput = {
  name?: string;
  objective?: string;
  assert_operator?: AgentCharterEvalCase["assert_operator"];
  assert_value?: string;
};

// Charter runs + the critic PASS rate (a critic at ~98% PASS is broken, not
// excellent). pass_rate is null until a run reaches a verdict.
export type AgentCharterRunsResponse = {
  runs: AgentCharterRun[];
  pass_rate: number | null;
};

// The live trace of an autonomous run — its reasoning steps.
export type AgentRunStep = {
  node_label: string;
  node_type: string;
  status: string;
  output: Record<string, unknown> | null;
  error: string;
  started_at: string | null;
  finished_at: string | null;
};

export type AgentRunTrace = {
  id: number;
  status: string;
  result: { answer?: string; coverage?: string; critic_verdict?: string } | null;
  pending_interrupt: { reason?: string; gaps?: string[] | null } | null;
  spend: AgentSpend;
  steps: AgentRunStep[];
};

// An escalated (paused) autonomous run awaiting a human (Ops inbox).
export type AgentEscalation = {
  id: number;
  charter_id: number | null;
  charter_name: string;
  started_at: string | null;
  pending_interrupt: { reason?: string; gaps?: string[] | null } | null;
  result: { answer?: string; coverage?: string } | null;
};

// Project-scoped secret store — an HTTP Tool node
// references one as {{secrets.NAME}}. The value is write-only: it's never
// returned, only its name + whether a value is set.
export type WorkflowSecret = {
  id: number;
  name: string;
  has_value: boolean;
  created_by: number | null;
  created_at: string;
  updated_at: string;
};

// Agent evaluation cases — a sample input + an assertion on the
// agent's final reply, replayable, with the last verdict.
export type AgentTestCase = {
  id: number;
  name: string;
  input: string;
  datasource: number;
  assert_operator: SuccessConditionOperator;
  assert_value: string;
  last_status: "unknown" | "running" | "passed" | "failed" | "error";
  last_actual: string;
  last_run_at: string | null;
};

export type AgentTestCaseInput = {
  name?: string;
  input: string;
  datasource: number;
  assert_operator: SuccessConditionOperator;
  assert_value: string;
};

// Request/response shape for the inspector's "chat with AI" Config (JSON)
// affordance — single-shot, never persisted server-side (AGENT_BUILDER.md's
// note on this feature): the frontend only writes the accepted proposal into
// the node's real config, saved via the existing graph-save endpoint above.
export type WorkflowNodeConfigSuggestionInput = {
  node_type: WorkflowNodeType;
  config: Record<string, unknown>;
  prompt: string;
};

export type WorkflowNodeConfigSuggestionResult = {
  config: Record<string, unknown>;
};

// Request/response shape for Get Answer's "Chat with AI" affordance under
// Answer Expected Structure (separate from the generic Config (JSON)
// affordance above) — see
// backend/apps/agents_studio/config_suggester.suggest_answer_structure.
// Same single-shot, never-persisted-server-side posture.
export type WorkflowNodeAnswerStructureSuggestionInput = {
  structure: Record<string, unknown>;
  prompt: string;
};

export type WorkflowNodeAnswerStructureSuggestionResult = {
  structure: Record<string, unknown>;
};

export const NODE_TYPE_LABELS: Record<WorkflowNodeType, string> = {
  prompt: "Prompt",
  catalog_data: "Catalog Data",
  document: "Document",
  custom_input: "Variable",
  json_extraction: "JSON Extraction",
  filter_relevant_items: "Filter Relevant Items",
  chunk_input: "Chunk Input",
  get_answer: "Get Answer",
  execute_query: "Execute Query",
  project_intervention: "Project Intervention",
  ask_user: "Ask User",
  call_agent: "Call Agent",
  http_tool: "HTTP Tool",
  for_each: "ForEach",
  if_condition: "If",
  repeat_until: "Repeat Until",
  group: "Group",
};

export const EDGE_TYPE_LABELS: Record<WorkflowEdgeType, string> = {
  default: "Default",
  on_success: "On success",
  on_failure: "On failure",
  loop_body: "Loop body",
  condition_true: "Condition true",
  condition_false: "Condition false",
};
