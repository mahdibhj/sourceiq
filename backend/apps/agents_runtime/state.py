"""The typed LangGraph run state (`docs/AGENTS_ENGINE.md`).

LangGraph requires a state schema but doesn't dictate its shape — this module
is where `AGENT_BUILDER.md`'s "typed ports, never generic JSON between
nodes" guardrail is re-asserted explicitly. Every value a node writes into
`node_outputs` is a `TypedNodeOutput` — a union discriminated by a `kind`
tag, each variant referencing real data by **id + type** (`DsTableRef`,
`ProjectKpiRef`, …) or, for genuinely LLM-shaped data, a *sealed* JSON dict
that's still tagged with its kind rather than floating as a bare blob.

This module is pure data structures + the reducer — no compiler, no node
functions, no DB. The reducer's ForEach-accumulation branch supports **one**
nesting level only (a single `for_each`, not nested loops) — nested-loop
accumulation is explicitly deferred, guarded below rather than silently
mis-handled.
"""

from typing import Annotated, Literal, NotRequired, TypedDict, Union

# --- Reference types: id + type, never a raw row copy -----------------------
# Nodes reference each other by (node_type, label); these types turn that
# convention into first-class, tagged references that live *in* the shared
# state instead of being looked up on the fly.


class DsTableRef(TypedDict):
    kind: Literal["ds_table"]
    id: int


class ProjectKpiRef(TypedDict):
    kind: Literal["project_kpi"]
    id: int


class AttachmentRef(TypedDict):
    kind: Literal["attachment"]
    id: int


# --- Per-node output variants (the discriminated union) ---------------------
# One variant per node type that produces an output. Each carries only
# references or a sealed payload — never an untyped blob. The compiler
# rejects at compile time any node whose function returns a delta outside
# this union ("rejected at compilation, not detected at runtime").


class PromptOutput(TypedDict):
    kind: Literal["prompt"]
    # The triggering message, by reference — never its text copied into state.
    message_id: int


class CatalogExportOutput(TypedDict):
    kind: Literal["catalog_data"]
    datasource_id: int
    groups: list[str]
    # True once this node's own Filter (AGENT_BUILDER.md) has already
    # narrowed the export — computed once per run inside the node function,
    # not recalculated per referencing Prompt Builder step (§5's note).
    filtered: bool
    # The real export — a *sealed* dict (same posture as GetAnswerOutput
    # .answer/ExecuteQueryOutput.result, §3.1), not a raw untyped blob
    # floating outside this tagged shape. Already the precedent this app
    # accepts today: a Catalog Data export is already embedded whole into
    # real LLM-bound prompt JSON by the current engine.
    data: dict


class DocumentOutput(TypedDict):
    kind: Literal["document"]
    attachments: list[AttachmentRef]
    # The triggering message's own text — Document resolves as a Workflow
    # Input source exactly like a Variable does (`_resolve_workflow_input_step`'s
    # DOCUMENT branch). Carried here so the
    # get_answer node function can read it straight from `node_outputs`
    # rather than re-fetching the message itself.
    text: str


class VariableOutput(TypedDict):
    kind: Literal["custom_input"]
    input_type: str  # url / manual_entry / prompt_input / incremental
    text: str


class JsonExtractionOutput(TypedDict):
    kind: Literal["json_extraction"]
    # The extracted attribute's value — a sealed scalar/JSON payload, tagged.
    value: object


class GetAnswerOutput(TypedDict):
    kind: Literal["get_answer"]
    # The LLM's structured answer — a *sealed* JSON dict (§3.1). Opaque in
    # shape (the user defines answer_expected_structure), but tagged with its
    # kind, never a bare untyped dict floating in the state.
    answer: dict
    error: str
    # This node's own configured `response_value.key`, already extracted from
    # `answer` (or None) — computed once here, by the only node
    # function that still has this node's own `config` in scope, rather than
    # re-extracted by every downstream reader (Execute Query's own
    # response_value source, `actions.py`).
    response_value: "str | None"


class ExecuteQueryOutput(TypedDict):
    kind: Literal["execute_query"]
    query: str
    # columns+rows preview shape, sealed — same PreviewSample the current
    # execute-query result page already renders.
    result: object
    error: str


class UserAnswerOutput(TypedDict):
    """The chat user's answer to an `ask_user` node — what
    that node's own `interrupt()` produced once the user responded via
    `Command(resume=...)`. `answer` is the raw response (free text, or the
    selected choice(s)); `text` is its flattened string form so a downstream
    Prompt Builder `workflow_input` step resolves it exactly like a Variable
    or a Get Answer's own text — no new input concept to learn."""

    kind: Literal["ask_user"]
    answer: object
    text: str


class InterventionOutput(TypedDict):
    """A human review decision — what a `project_intervention`
    node's own `interrupt()` produced once a reviewer responded via
    `Command(resume=...)`. `decision` is the reviewer's verdict
    (approve/reject); `edited_payload` is their optional edit of the shown
    state slice (`intervention_mode == approve_reject_edit`), a sealed dict,
    tagged not bare — downstream nodes reference it like any other output."""

    kind: Literal["project_intervention"]
    decision: str
    edited_payload: object


class HttpToolOutput(TypedDict):
    """An outbound HTTP call's result. `body` is the response text (or the JSON-
    extracted value when the node's `response_path` is set), a sealed payload
    tagged with its kind, referenceable downstream like any Variable. `error`
    carries a bounded failure (bad/blocked URL, timeout, non-2xx) so
    on_success/on_failure routing works; `status_code` is 0 when no response
    was received."""

    kind: Literal["http_tool"]
    status_code: int
    body: str
    error: str


class FilterRelevantItemsOutput(TypedDict):
    """A narrowed list. Reads a
    referenced upstream output, coerces it to a list, and keeps only the items
    matching the node's deterministic keyword rule — aimed at the 53k-token catalog-dump pain. `items` is
    the kept subset, a sealed list tagged with its kind (never a bare blob);
    `text` is its flattened JSON form so a downstream Prompt Builder
    `workflow_input` step resolves it exactly like a Variable. LLM/semantic
    relevance and catalog-dict filtering are separately-scoped follow-ups."""

    kind: Literal["filter_relevant_items"]
    items: list
    text: str


class ChunkInputOutput(TypedDict):
    """A text input split into bounded chunks. Reads a referenced upstream output as text
    and slices it into `chunks` (by character size, with optional overlap) — a
    sealed list tagged with its kind. `text` is the flattened JSON form for a
    downstream Variable-style reference. Feeding a `for_each`'s loop_items
    directly from these chunks is a documented follow-up (needs the loop-items
    sourcing model, today Get-Answer-only, to accept a chunk_input source)."""

    kind: Literal["chunk_input"]
    chunks: list
    text: str


class LoopAccumulator(TypedDict):
    """The stored form of a node nested inside a ForEach — every iteration's
    own output, keyed by iteration index (order-independent, since a ForEach's
    iterations run concurrently — Dix-huitième étape — and can arrive in any
    order). Produced by `merge_node_outputs` accumulating `LoopContribution`
    updates, never written directly by a node function. Downstream references
    (e.g. Incremental Variable reading all iterations) read this shape."""

    kind: Literal["loop_accumulator"]
    by_index: dict[int, "TypedNodeOutput"]


TypedNodeOutput = Union[
    PromptOutput,
    CatalogExportOutput,
    DocumentOutput,
    VariableOutput,
    JsonExtractionOutput,
    GetAnswerOutput,
    ExecuteQueryOutput,
    UserAnswerOutput,
    InterventionOutput,
    HttpToolOutput,
    FilterRelevantItemsOutput,
    ChunkInputOutput,
    LoopAccumulator,
]


# --- Loop contribution: the *update* shape for a node inside a ForEach -------
# A node nested in a ForEach doesn't write its output directly under its label
# (that would let a later iteration clobber an earlier one). It writes a
# LoopContribution, which the reducer folds into that label's LoopAccumulator
# at the contribution's own index.


class LoopContribution(TypedDict):
    kind: Literal["loop_contribution"]
    index: int
    value: TypedNodeOutput


def _is_loop_contribution(value: object) -> bool:
    return isinstance(value, dict) and value.get("kind") == "loop_contribution"


def _is_loop_accumulator(value: object) -> bool:
    return isinstance(value, dict) and value.get("kind") == "loop_accumulator"


def merge_node_outputs(
    existing: "dict[str, TypedNodeOutput] | None",
    incoming: dict[str, object],
) -> dict[str, TypedNodeOutput]:
    """The `node_outputs` reducer. Replace by default — one value per
    label — except a `LoopContribution` update, which accumulates into that
    label's `LoopAccumulator` keyed by iteration index — native per-iteration
    accumulation, with no hand-built shared state.

    `existing is None` on the channel's very first update — treated as an
    empty dict. Never mutates `existing` in place (LangGraph may reuse it).

    **Defined above `AgentRunState` deliberately**: `Annotated[...]` evaluates its
    metadata argument immediately at class-body execution time, not lazily —
    a forward reference to a function defined later in the module silently
    can't be *quoted* into working the way a forward-referenced *type* can,
    it just needs to already exist.

    **One nesting level only, by design** — a `LoopContribution`
    carries a single `index`, so a node nested two loops deep isn't
    representable yet. Guarded, not silently mishandled: a contribution
    arriving while its target label already holds a *non-accumulator, non-empty*
    value that isn't itself an accumulator would be a nested-loop case; that's
    out of scope until `index` is generalized to an index path.
    """
    merged: dict[str, TypedNodeOutput] = dict(existing) if existing else {}
    for label, update in incoming.items():
        if _is_loop_contribution(update):
            bucket = merged.get(label)
            by_index: dict[int, TypedNodeOutput] = (
                dict(bucket["by_index"]) if _is_loop_accumulator(bucket) else {}
            )
            by_index[update["index"]] = update["value"]
            merged[label] = LoopAccumulator(kind="loop_accumulator", by_index=by_index)
        else:
            merged[label] = update  # type: ignore[assignment]
    return merged


class TriggerRef(TypedDict):
    session_id: int
    message_id: int


class LoopFrame(TypedDict):
    """One entry per enclosing ForEach — the position in the loop stack *is*
    the "which iteration am I in" information, replacing today's repeated
    `_enclosing_for_each` graph re-traversal (§5's json_extraction note)."""

    node_label: str
    index: int
    # The current loop item, by reference — a sealed JSON payload (loop items
    # come from a resolved array, often an LLM answer), tagged not bare.
    item: object


class AgentRunState(TypedDict):
    # Key = the label of the node that produced it (the (node_type, label)
    # convention used across node references) — a real shared-state key
    # rather than an on-the-fly lookup.
    node_outputs: Annotated[dict[str, TypedNodeOutput], merge_node_outputs]
    # The triggering session/message — never copied, only referenced.
    trigger: TriggerRef
    # The WorkflowRun this execution belongs to (set at run start, carried
    # through the checkpoint). Lets a node stamp its LLM call with the run id so
    # cost can be aggregated *per run* (Ops console), not just per agent.
    # NotRequired: the direct/test callers that build a state by hand may omit
    # it — a node reads it with `.get("run_id")`, never assuming its presence.
    run_id: NotRequired[int]
    # Current iteration stack, one entry per enclosing ForEach/Repeat Until.
    loop_stack: list[LoopFrame]
    # How many body passes each `repeat_until` (keyed by label) has started
    # A plain key — only the loop's own increment node writes it,
    # sequentially, so last-write-wins is correct; no reducer needed the way
    # `node_outputs` does. Empty until a `repeat_until` runs. One nesting level
    # only in v1 (a repeat_until inside a for_each would carry its count across
    # activations — out of scope, same posture as the LoopContribution index).
    repeat_counts: dict[str, int]
