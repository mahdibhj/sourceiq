"""ACTIONS node functions (`docs/AGENTS_ENGINE.md`). `get_answer`/`execute_query`
make real LLM/query calls (`generate_structured`/`run_read_only_query`) and
cache their results in `AgentChatMessageGetAnswer`/
`AgentChatMessageExecuteQuery`, so every view/serializer that reads those
tables works unmodified. A Prompt Builder's `workflow_input` steps resolve
against `state["node_outputs"][label]` directly, keyed by the same label the
Studio's Prompt Builder stores. `TypedNodeOutput`'s own `kind` tag is what
disambiguates a reference's real node type, so a plain label lookup is
enough — the "typed ports" discipline pays for itself here.

**A tracked, known gap, not silently papered over**: `node_outputs` is keyed
by label alone (`AgentRunState`), not `(node_type, label)`. Two *different*
node types sharing the same label in one workflow would collide here (last
one to run wins) — unreachable through the Studio UI today (labels are
per-node free text, not deduplicated across types, but no real workflow has
needed this).
"""

import json

from apps.agents_studio.models import WorkflowNode
from apps.agents_workspace.models import AgentChatMessageExecuteQuery, AgentChatMessageGetAnswer
from apps.datasources.connectors import run_read_only_query
from apps.llm.client import LLMError, generate_structured, generate_text_stream
from apps.llm.models import LLMCallLog

from .inputs_outputs import NotYetSupported, _message_for, _session_for
from .state import AgentRunState, ExecuteQueryOutput, GetAnswerOutput

_KIND_BY_STEP_NODE_TYPE = {
    "custom_input": "custom_input",
    "document": "document",
    "catalog_data": "catalog_data",
    # ask_user's answer is referenceable downstream exactly like a Variable
    # — resolves to its own flattened `text`, no new input concept.
    "ask_user": "ask_user",
    # http_tool's response body — referenceable like a Variable.
    "http_tool": "http_tool",
    # filter_relevant_items / chunk_input — their flattened `text`
    # (kept-items JSON / chunks JSON) is referenceable like a Variable.
    "filter_relevant_items": "filter_relevant_items",
    "chunk_input": "chunk_input",
}


def _answer_structure_text(structure: dict) -> str:
    # Mirrors prompt-builder-dialog.tsx's answerStructureStepText exactly.
    return (
        "Return your final answer strictly as JSON matching this exact structure — no extra text:\n"
        f"{json.dumps(structure, indent=2)}"
    )


def _resolve_workflow_input_step(step: dict, state: AgentRunState):
    """A `workflow_input` step's real, resolved contribution — read straight
    from `state["node_outputs"]`, keyed by the step's own stored
    `nodeLabel` (the same key every node function in this engine already
    writes under). `step["nodeType"]` is checked against the output's own
    `kind` tag (not trusted alone) — a stale step whose referenced node was
    since retyped resolves to nothing, same graceful-degradation posture as
    a dangling reference anywhere else in this app.

    Four source kinds:
    - `custom_input`/`document` — the resolved text, verbatim.
    - `catalog_data` — the step's own `catalogGroup`, re-wrapped as a single-
      key `{group: [...]}` dict and dumped as JSON — byte-identical to
      `_resolve_catalog_data_content`'s own return shape (a *fresh*,
      single-group-scoped `build_catalog_export` call), even though this
      engine's `catalog_data_node` computes its *whole* configured group set
      once, up front, rather than recomputing lazily per reference.
    - `for_each` — this iteration's own loop item, at the step's configured
      attribute — read from `state["loop_stack"]`'s innermost
      frame, not `node_outputs` at all (a for_each never writes its own
      node_outputs entry, `compiler.py`'s `_for_each_marker_node`), and only
      when that frame's own `node_label` matches the step's — a step can't
      reference a *different*, unrelated for_each than the one this node is
      actually nested in, mirroring `_resolve_workflow_input_step`'s own
      `current_for_each is None or ref_node.id != current_for_each.id`
      restriction exactly.

    A `loop_accumulator`-kinded output (a *different* nested node,
    referenced from outside its own iteration) is a real, tracked gap —
    Incremental Variable's own cross-sibling resolution isn't built yet
    (`compiler.py`'s `UnsupportedLoopBody` already rejects it at compile
    time for the one case this app can construct today, `custom_input`'s
    `incremental` sub-type) — raised here too, not silently resolved as
    nothing, in case a future node type ever produces one another way.
    """
    node_type = step.get("nodeType")
    node_label = step.get("nodeLabel")
    if not node_label:
        return None

    if node_type == "for_each":
        loop_stack = state.get("loop_stack") or []
        if not loop_stack or loop_stack[-1].get("node_label") != node_label:
            return None
        attribute = step.get("loopItemAttribute")
        item = loop_stack[-1].get("item")
        if not attribute or not isinstance(item, dict) or attribute not in item:
            return None
        value = item[attribute]
        return value if isinstance(value, str) else json.dumps(value)

    output = state["node_outputs"].get(node_label)
    if output is None:
        return None
    kind = output.get("kind")

    if kind == "loop_accumulator":
        raise NotYetSupported(
            f"workflow_input step referencing node {node_label!r}: reading a nested node's accumulated "
            "per-iteration history (Incremental Variable's own job) isn't supported outside its own "
            "iteration yet."
        )
    if _KIND_BY_STEP_NODE_TYPE.get(node_type) != kind:
        return None

    if kind in ("custom_input", "document", "ask_user", "filter_relevant_items", "chunk_input"):
        return output.get("text") or None

    if kind == "http_tool":
        return output.get("body") or None

    if kind == "catalog_data":
        catalog_group = step.get("catalogGroup")
        if not catalog_group:
            return None
        # build_catalog_export maps the Studio's "ds" group name onto a
        # "datasource" dict key (apps/catalog/services.py) — mirrored here so
        # the re-wrapped single-key dict matches what a fresh, group-scoped
        # build_catalog_export call would have produced.
        data_key = "datasource" if catalog_group == "ds" else catalog_group
        data = output.get("data") or {}
        if data_key not in data:
            return None
        return json.dumps({data_key: data[data_key]}, indent=2)

    return None


def _build_prompt(node: WorkflowNode, state: AgentRunState) -> str:
    """Concatenates a `get_answer` node's Prompt Builder steps (manual text,
    `answer_structure`, `workflow_input`), resolving the last kind against
    `state["node_outputs"]` instead of a graph scan."""
    steps = ((node.config or {}).get("prompt_builder") or {}).get("steps") or []
    parts = []
    for step in steps:
        step_type = step.get("type")
        if step_type == "manual":
            parts.append(step.get("text", ""))
        elif step_type == "answer_structure":
            structure = (node.config or {}).get("answer_expected_structure") or {}
            parts.append(_answer_structure_text(structure))
        elif step_type == "workflow_input":
            resolved = _resolve_workflow_input_step(step, state)
            if resolved:
                parts.append(resolved)
    return "\n".join(part for part in parts if part)


def _resolve_response_value(node: WorkflowNode, answer: dict):
    """This node's own configured `response_value.key`, extracted from its
    own `answer`, computed once here instead of by every downstream
    reader."""
    response_value = (node.config or {}).get("response_value") or {}
    key = response_value.get("key")
    if not key or not isinstance(answer, dict) or key not in answer:
        return None
    value = answer[key]
    if value is None:
        return None
    return value if isinstance(value, str) else json.dumps(value)


def _current_loop_index(state: AgentRunState):
    """The iteration index this call runs under, or None at top level. A
    `for_each` body node is dispatched with a `LoopFrame` pushed onto
    `loop_stack` (`compiler._for_each_stage_dispatch`); its cache row
    (`AgentChatMessageGetAnswer`/`ExecuteQuery`) must be keyed by that real
    index, **not** a hardcoded None. With `loop_index=None`, every parallel
    iteration of the same node collided on the one `(message, node_id, None)`
    key — and since NULL never violates the `unique_together`, the concurrent
    `update_or_create`s raced into *duplicate* rows, after which the next one's
    own `.get()` blew up with `MultipleObjectsReturned` and failed the node
    (and so the whole run). The legacy runner keyed by the real `loop_index`
    all along; this restores that."""
    loop_stack = state.get("loop_stack") or []
    return loop_stack[-1]["index"] if loop_stack else None


def get_answer_node(state: AgentRunState, node: WorkflowNode) -> dict:
    """The `get_answer` ACTION — an LLM call via
    `generate_structured`, unchanged in substance from `_run_one`. An empty
    (or whitespace-only) built prompt skips the LLM call entirely, same as
    today — not an `error` (there's nothing wrong, just nothing to send),
    so `on_success`/`on_failure` routing treats it as a success
    with an empty answer, matching `_run_one`'s own "no row, no reply"
    posture as closely as a discriminated-union output can (a slot always
    exists here, since every node in this engine always writes one)."""
    prompt = _build_prompt(node, state)
    if not prompt.strip():
        return {"node_outputs": {node.label: GetAnswerOutput(kind="get_answer", answer={}, error="", response_value=None)}}

    message = _message_for(state)
    session = _session_for(state)
    try:
        answer = generate_structured(
            project=session.project,
            task_name="agents_workspace_get_answer",
            prompt=prompt,
            scope_type=LLMCallLog.ScopeType.GET_ANSWER,
            scope_id=session.workflow_id,
            triggered_by=session.created_by,
            workflow_run_id=state.get("run_id"),
        )
        AgentChatMessageGetAnswer.objects.update_or_create(
            message=message, node_id=node.id, loop_index=_current_loop_index(state),
            defaults={"prompt": prompt, "answer": answer, "error": ""},
        )
        return {
            "node_outputs": {
                node.label: GetAnswerOutput(
                    kind="get_answer", answer=answer, error="", response_value=_resolve_response_value(node, answer)
                )
            }
        }
    except LLMError as exc:
        AgentChatMessageGetAnswer.objects.update_or_create(
            message=message, node_id=node.id, loop_index=_current_loop_index(state),
            defaults={"prompt": prompt, "answer": None, "error": str(exc)},
        )
        return {"node_outputs": {node.label: GetAnswerOutput(kind="get_answer", answer={}, error=str(exc), response_value=None)}}


def stream_get_answer_node(state: AgentRunState, node: WorkflowNode, emit_token) -> "tuple[dict, str]":
    """The streaming variant of
    `get_answer_node`, used *only* for the workflow's final Get Answer node
    when it's flagged `config.stream` (`chat_reply` picks it; the compiler
    wires it). Two deliberate differences from the structured path above:

    - It asks the LLM for **plain text**, not JSON (`generate_text_stream`),
      because this path streams the final *human-readable* reply token by token —
      streaming half-built JSON to a chat bubble would be meaningless. So this
      node has no `answer_expected_structure`/`response_value` semantics: its
      whole answer *is* the streamed text.
    - `emit_token(delta)` is invoked per delta (the compiler passes a callback
      that publishes a `token` event on the session's realtime channel), so the
      browser renders the reply as it's generated.

    Returns a `(node_outputs_delta, full_text)` pair — the delta to merge into
    state (so a downstream reference still resolves to the text, though a final
    node has none), and the assembled reply text for the caller to set as the
    chat reply. An empty prompt or an LLM failure degrades exactly as
    `get_answer_node` does: a graceful empty/error result, never a crash."""
    prompt = _build_prompt(node, state)
    if not prompt.strip():
        return {"node_outputs": {node.label: GetAnswerOutput(kind="get_answer", answer={}, error="", response_value=None)}}, ""

    message = _message_for(state)
    session = _session_for(state)
    parts: list[str] = []
    try:
        stream = generate_text_stream(
            project=session.project,
            task_name="agents_workspace_get_answer_stream",
            prompt=prompt,
            scope_type=LLMCallLog.ScopeType.GET_ANSWER,
            scope_id=session.workflow_id,
            triggered_by=session.created_by,
            workflow_run_id=state.get("run_id"),
        )
        for delta in stream:
            parts.append(delta)
            emit_token(delta)
        text = "".join(parts)
        # Stored under the same AgentChatMessageGetAnswer row every Get Answer
        # writes (so run history/Executor keep working) — the streamed text
        # kept under an explicit `text` key, since this node has no structured
        # answer shape. response_value carries the same text so a (terminal,
        # so unlikely) downstream reference still resolves to something real.
        AgentChatMessageGetAnswer.objects.update_or_create(
            message=message, node_id=node.id, loop_index=None,
            defaults={"prompt": prompt, "answer": {"text": text}, "error": ""},
        )
        return {"node_outputs": {node.label: GetAnswerOutput(kind="get_answer", answer={"text": text}, error="", response_value=text)}}, text
    except LLMError as exc:
        AgentChatMessageGetAnswer.objects.update_or_create(
            message=message, node_id=node.id, loop_index=None,
            defaults={"prompt": prompt, "answer": None, "error": str(exc)},
        )
        return {"node_outputs": {node.label: GetAnswerOutput(kind="get_answer", answer={}, error=str(exc), response_value=None)}}, ""


def _resolve_query_content(node: WorkflowNode, state: AgentRunState):
    """Execute Query's "Query Content" field — `manual` free text, or
    `response_value` reading a linked `get_answer` node's own already-resolved
    `response_value` straight from `state["node_outputs"]` (replacing
    `_resolve_referenced_get_answer`'s graph-scan-plus-loop-alignment logic).
    The `response_value.key` config lives on the *referenced* `get_answer`
    node, not this Execute Query node — `get_answer_node` already extracted
    it into its own output's `response_value` field, so no cross-node config
    lookup is needed here.

    The referenced node may itself be nested in the *same* `for_each` as
    this Execute Query (a nested
    `execute_query` reading a nested `get_answer`'s per-iteration Response
    Value): its `node_outputs` entry is then a `LoopAccumulator`, not a
    plain `GetAnswerOutput` — resolved at *this* call's own current
    iteration index (`state["loop_stack"]`'s innermost frame) — the aligned
    same-iteration case, which is the natural, common shape (both nodes are
    siblings in one loop body). An execute_query reading a
    *different* for_each's nested get_answer isn't supported, and there is
    no fallback-to-first-iteration case."""
    query_content = (node.config or {}).get("query_content") or {}
    source = query_content.get("source")
    if source == "manual":
        text = query_content.get("text")
        return text.strip() if isinstance(text, str) and text.strip() else None
    if source == "response_value":
        node_label = query_content.get("nodeLabel")
        if not node_label:
            return None
        output = state["node_outputs"].get(node_label)
        if output is None:
            return None
        kind = output.get("kind")
        if kind == "loop_accumulator":
            loop_stack = state.get("loop_stack") or []
            if not loop_stack:
                return None
            per_item = (output.get("by_index") or {}).get(loop_stack[-1]["index"])
            if per_item is None or per_item.get("kind") != "get_answer":
                return None
            return per_item.get("response_value")
        if kind != "get_answer":
            return None
        return output.get("response_value")
    return None


def execute_query_node(state: AgentRunState, node: WorkflowNode) -> dict:
    """The `execute_query` ACTION — `run_read_only_query`
    against the session's own datasource, unchanged in substance from
    `_run_query_once`. An unresolved query skips execution entirely, same
    "no row, no error" posture as an empty Get Answer prompt above."""
    sql = _resolve_query_content(node, state)
    if not sql:
        return {"node_outputs": {node.label: ExecuteQueryOutput(kind="execute_query", query="", result=None, error="")}}

    session = _session_for(state)
    message = _message_for(state)
    try:
        result = run_read_only_query(session.datasource, sql)
        AgentChatMessageExecuteQuery.objects.update_or_create(
            message=message, node_id=node.id, loop_index=_current_loop_index(state),
            defaults={"query": sql, "result": result, "error": ""},
        )
        return {"node_outputs": {node.label: ExecuteQueryOutput(kind="execute_query", query=sql, result=result, error="")}}
    except Exception as exc:  # noqa: BLE001 — surfaced verbatim, same posture as _run_query_once
        AgentChatMessageExecuteQuery.objects.update_or_create(
            message=message, node_id=node.id, loop_index=_current_loop_index(state),
            defaults={"query": sql, "result": None, "error": str(exc)},
        )
        return {"node_outputs": {node.label: ExecuteQueryOutput(kind="execute_query", query=sql, result=None, error=str(exc))}}


def _inert_placeholder_node(state: AgentRunState, node: WorkflowNode) -> dict:
    """A true no-op executor — writes nothing at all (no `node_outputs` key in
    the returned delta). Kept as the canonical "registered but inert" node so a
    graph containing such a node compiles rather than failing at
    `NodeExecutorNotRegistered`.

    No node type is currently wired to it: `project_intervention` has a real
    `interrupt()` (`interventions.py`), and `filter_relevant_items`/`chunk_input`
    have real executors (`transforms.py`). Retained (with its own unit test) for any future
    node type that should compile-but-do-nothing, rather than deleted."""
    return {}


# filter_relevant_items / chunk_input have a real executor (`transforms.py`).
# `transforms` depends only on `state`/`models`, never back on `actions`, so this import is one-directional.
from .transforms import chunk_input_node, filter_relevant_items_node  # noqa: E402

ACTIONS_EXECUTORS = {
    WorkflowNode.NodeType.GET_ANSWER: get_answer_node,
    WorkflowNode.NodeType.EXECUTE_QUERY: execute_query_node,
    WorkflowNode.NodeType.FILTER_RELEVANT_ITEMS: filter_relevant_items_node,
    WorkflowNode.NodeType.CHUNK_INPUT: chunk_input_node,
}
