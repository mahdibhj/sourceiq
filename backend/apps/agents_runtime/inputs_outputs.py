"""INPUTS/OUTPUTS node functions (`docs/AGENTS_ENGINE.md`). Pure,
deterministic, never an LLM call — readers/writers of typed state slices.
Each node writes under its own `node_outputs[label]`, so a reference is a
plain lookup rather than an on-the-fly `(node_type, label)` graph scan.

**`catalog_data`'s Filter and `custom_input`'s `incremental` sub-type** are
restricted to one canonical shape in both cases: the node(s) it depends on
(`json_extraction` for Filter; a `get_answer`/`execute_query`/`catalog_data`
"related item" for Incremental Variable) must be a *direct* sibling —
nested directly in the *same* `for_each` — filtered/assembled per-iteration
via the sibling's own `LoopAccumulator` (the same pattern already used for
`execute_query`'s Response Value) — "one calculation per run," not a
per-reference re-resolution. Every other
shape — a sibling in a *different* `for_each`, no connection at all, or not
nested in a loop — still raises `NotYetSupported`, a real and documented
remaining gap, not a regression.
"""

import json

from django.db.models import Q

from apps.agents_studio.models import WorkflowEdge, WorkflowNode
from apps.agents_workspace.catalog_filter import catalog_filter_field_group, filter_catalog_records_by_id
from apps.agents_workspace.models import AgentChatMessage, AgentChatSession
from apps.catalog.services import build_catalog_export

from .state import (
    AgentRunState,
    AttachmentRef,
    CatalogExportOutput,
    DocumentOutput,
    JsonExtractionOutput,
    VariableOutput,
)


class NotYetSupported(Exception):
    """A real, currently-unreachable-from-the-UI-in-this-engine config
    combination — not a bug, a forward dependency on a later step of this
    same build (named in the message). Raised, never silently degraded."""


def _session_for(state: AgentRunState) -> AgentChatSession:
    # Node functions only receive `state`, not a shared run context object
    # (kept deliberately minimal — see compiler.py) — re-fetching the
    # session per call is simple and correct; a shared-context optimization
    # is a later concern.
    return AgentChatSession.objects.select_related("datasource").get(pk=state["trigger"]["session_id"])


def _message_for(state: AgentRunState) -> AgentChatMessage:
    return AgentChatMessage.objects.get(pk=state["trigger"]["message_id"])


def _find_connected_json_extraction(node: WorkflowNode):
    """Any edge connecting this `catalog_data` node to a `json_extraction`
    node, either direction. A node function only ever receives `(state,
    node)`, not a shared graph edge list — so the edges are queried fresh
    here, the same posture `actions.py`'s `_session_for`/`_message_for`
    take."""
    edges = WorkflowEdge.objects.filter(Q(source_node=node) | Q(target_node=node)).select_related(
        "source_node", "target_node"
    )
    for edge in edges:
        other = edge.target_node if edge.source_node_id == node.id else edge.source_node
        if other.node_type == WorkflowNode.NodeType.JSON_EXTRACTION:
            return other
    return None


def _resolve_filter_comparison_array(state: AgentRunState, node: WorkflowNode):
    """The Filter's real comparison array — the connected `json_extraction`
    node's own resolved value, at *this* call's own current iteration.
    Restricted to the canonical shape only: `json_extraction` a *direct*
    sibling of this `catalog_data` node (same `parent_node`, i.e. both
    nested directly in the same `for_each`) — every other shape raises
    `NotYetSupported` rather than guessing at a mismatched iteration
    context (a `json_extraction` nested in a *different* `for_each` has no
    well-defined "this iteration" relative to this node at all)."""
    json_extraction_node = _find_connected_json_extraction(node)
    loop_stack = state.get("loop_stack") or []
    if json_extraction_node is None or json_extraction_node.parent_node_id != node.parent_node_id or not loop_stack:
        raise NotYetSupported(
            f"catalog_data node {node.label!r}: Filter is only supported when connected to a json_extraction "
            "node nested directly in the same for_each as this node — every other shape isn't supported yet."
        )
    iteration_index = loop_stack[-1]["index"]
    output = state["node_outputs"].get(json_extraction_node.label)
    comparison_array = None
    if output is not None:
        if output.get("kind") == "loop_accumulator":
            per_item = (output.get("by_index") or {}).get(iteration_index)
            if per_item is not None and per_item.get("kind") == "json_extraction":
                comparison_array = per_item.get("value")
        elif output.get("kind") == "json_extraction":
            comparison_array = output.get("value")
    if not isinstance(comparison_array, list):
        raise NotYetSupported(
            f"catalog_data node {node.label!r}: the connected json_extraction node "
            f"{json_extraction_node.label!r} hasn't produced a real array for this iteration."
        )
    return comparison_array


def catalog_data_node(state: AgentRunState, node: WorkflowNode) -> dict:
    """The `catalog_data` input — reads a real catalog
    export (`build_catalog_export`, unchanged) and writes it to
    `node_outputs[label]`. Filter narrowing is real for the canonical shape
    (`_resolve_filter_comparison_array`'s own docstring) — narrowed *once*
    here, per this node's own run, not recalculated per referencing Prompt
    Builder step."""
    filter_config = (node.config or {}).get("filter") or {}
    field = filter_config.get("field")
    operator = filter_config.get("operator")
    filter_enabled = bool(filter_config.get("enabled") and field and operator)

    session = _session_for(state)
    groups = (node.config or {}).get("catalog_data_groups") or []
    data = build_catalog_export(session.datasource, set(groups))
    filtered = False

    if filter_enabled:
        filter_group = catalog_filter_field_group(field)
        records = data.get(filter_group) if filter_group else None
        if filter_group in groups and isinstance(records, list):
            comparison_array = _resolve_filter_comparison_array(state, node)
            data = {**data, filter_group: filter_catalog_records_by_id(records, comparison_array, operator, field)}
            filtered = True
        # else: the Filter's own field doesn't belong to a configured group
        # — nothing to narrow, same as the legacy engine's own posture, not
        # an error.

    return {
        "node_outputs": {
            node.label: CatalogExportOutput(
                kind="catalog_data", datasource_id=session.datasource_id, groups=list(groups), filtered=filtered, data=data
            )
        }
    }


def document_node(state: AgentRunState, node: WorkflowNode) -> dict:
    """The `document` input — the triggering message's file attachments, by
    reference, *and* its text (a Document resolves as a Workflow Input source
    exactly like a Variable does, `_resolve_workflow_input_step`'s DOCUMENT
    branch; `get_answer_node` reads it straight from `node_outputs` rather
    than re-fetching the message)."""
    message = _message_for(state)
    attachments = [AttachmentRef(kind="attachment", id=a.id) for a in message.attachments.all()]
    return {
        "node_outputs": {
            node.label: DocumentOutput(kind="document", attachments=attachments, text=message.content or "")
        }
    }


_TEXT_LIKE_INPUT_TYPES = {"url", "manual_entry", "prompt_input"}


def _for_each_items_for_incremental(for_each_node: WorkflowNode, state: AgentRunState):
    """Re-derives a `for_each`'s own resolved `loop_items` array — the same
    logic `compiler.py`'s own `_resolve_for_each_items`/
    `_loop_items_source_node` apply at dispatch time, duplicated here (not
    imported — `compiler.py` imports *from* this module, not the reverse)
    since an Incremental Variable computes once, over the *whole*
    already-completed loop, rather than being `Send`-dispatched per item
    the way every other body node is."""
    items_key = ((for_each_node.config or {}).get("loop_items") or {}).get("key")
    if not items_key:
        return None
    incoming = WorkflowEdge.objects.filter(target_node=for_each_node).select_related("source_node")
    source_node = next((e.source_node for e in incoming if e.source_node.node_type == WorkflowNode.NodeType.GET_ANSWER), None)
    if source_node is None:
        return None
    output = state["node_outputs"].get(source_node.label)
    if output is None or output.get("kind") != "get_answer":
        return None
    value = (output.get("answer") or {}).get(items_key)
    return value if isinstance(value, list) else None


def _resolve_related_item_step(step: dict, for_each_node: WorkflowNode, siblings_by_label: dict, item, index: int, state: AgentRunState):
    """One Increment Value Editor step's real, per-iteration contribution.
    "Manual" is free text, same every iteration. "Related Item" is either
    the `for_each`'s own current loop item attribute, or a `get_answer`/
    `execute_query`/`catalog_data` node's *whole* resolved value for this
    iteration — restricted to a *direct* sibling of the same `for_each`
    (the canonical scope, same restriction `catalog_data`'s own Filter
    uses)."""
    step_type = step.get("type")
    if step_type == "manual":
        return step.get("text", "")
    if step_type != "related_item":
        return None
    node_type = step.get("nodeType")
    node_label = step.get("nodeLabel")
    if not node_label:
        return None

    if node_type == "for_each":
        if node_label != for_each_node.label or not isinstance(item, dict):
            return None
        attribute = step.get("loopItemAttribute")
        if not attribute or attribute not in item:
            return None
        value = item[attribute]
        return value if isinstance(value, str) else json.dumps(value)

    ref_node = siblings_by_label.get(node_label)
    if ref_node is None or ref_node.node_type != {"get_answer": WorkflowNode.NodeType.GET_ANSWER, "execute_query": WorkflowNode.NodeType.EXECUTE_QUERY, "catalog_data": WorkflowNode.NodeType.CATALOG_DATA}.get(node_type):
        return None
    output = state["node_outputs"].get(node_label)
    if output is None or output.get("kind") != "loop_accumulator":
        return None
    per_item = (output.get("by_index") or {}).get(index)
    if per_item is None:
        return None
    if node_type == "get_answer" and per_item.get("kind") == "get_answer":
        value = per_item.get("answer")
    elif node_type == "execute_query" and per_item.get("kind") == "execute_query":
        value = per_item.get("result")
    elif node_type == "catalog_data" and per_item.get("kind") == "catalog_data":
        value = per_item.get("data")
    else:
        return None
    if value is None:
        return None
    return value if isinstance(value, str) else json.dumps(value)


def _resolve_incremental_value(node: WorkflowNode, for_each_node: WorkflowNode, items: list, siblings_by_label: dict, state: AgentRunState):
    """An Incremental Variable's real value: each
    iteration's own steps assemble into that iteration's single element,
    joined with every other non-empty element into one numbered,
    newline-separated text ("1. ...\\n2. ...")."""
    steps = (node.config or {}).get("increment_value_steps") or []
    if not steps:
        return None
    elements = []
    for index, item in enumerate(items):
        parts = [
            resolved
            for step in steps
            if (resolved := _resolve_related_item_step(step, for_each_node, siblings_by_label, item, index, state))
        ]
        element = "\n".join(parts)
        if element:
            elements.append(element)
    if not elements:
        return None
    return "\n".join(f"{i + 1}. {element}" for i, element in enumerate(elements))


def _incremental_custom_input_node(state: AgentRunState, node: WorkflowNode) -> dict:
    """An Incremental Variable — only supported nested *directly* in a
    `for_each` (the canonical scope, same restriction `catalog_data`'s own Filter uses). Computes once, over
    the whole already-completed loop (`compiler.py`'s own Stage C — a
    single dispatch, never per item) — a value written once into
    `node_outputs`, read from there like any other Variable."""
    for_each_node = node.parent_node
    if for_each_node is None or for_each_node.node_type != WorkflowNode.NodeType.FOR_EACH:
        raise NotYetSupported(
            f"custom_input node {node.label!r}: incremental is only supported nested directly in a for_each."
        )
    items = _for_each_items_for_incremental(for_each_node, state)
    text = ""
    if items:
        siblings_by_label = {
            n.label: n for n in WorkflowNode.objects.filter(workflow=node.workflow_id, parent_node_id=for_each_node.id) if n.label
        }
        text = _resolve_incremental_value(node, for_each_node, items, siblings_by_label, state) or ""
    return {"node_outputs": {node.label: VariableOutput(kind="custom_input", input_type="incremental", text=text)}}


def custom_input_node(state: AgentRunState, node: WorkflowNode) -> dict:
    """The `custom_input` (Variable) input —
    `url`/`manual_entry`/`prompt_input` all resolve identically to the
    triggering message's own text, exactly like every custom_input sub-type
    already does in `_resolve_workflow_input_step` today (the sub-type is a
    Studio-config/labeling distinction, not a different resolved value).
    `incremental` is described in `_incremental_custom_input_node`'s own
    docstring."""
    input_type = (node.config or {}).get("input_type", "manual_entry")
    if input_type == "incremental":
        return _incremental_custom_input_node(state, node)
    if input_type not in _TEXT_LIKE_INPUT_TYPES:
        raise NotYetSupported(f"custom_input node {node.label!r}: input_type={input_type!r} isn't supported by this engine.")
    message = _message_for(state)
    return {
        "node_outputs": {
            node.label: VariableOutput(kind="custom_input", input_type=input_type, text=message.content or "")
        }
    }


def json_extraction_node(state: AgentRunState, node: WorkflowNode) -> dict:
    """The `json_extraction` input — reads
    `loop_stack[-1]`'s current item directly, instead of re-traversing the
    graph to find its enclosing ForEach and re-resolving that loop's whole
    collection on every call — the position in the loop stack *is* the
    information. Testable with a synthetic `loop_stack`."""
    extract_attribute = (node.config or {}).get("extract_attribute") or {}
    key = extract_attribute.get("key")
    value = None
    if state["loop_stack"] and key:
        item = state["loop_stack"][-1]["item"]
        if isinstance(item, dict):
            value = item.get(key)
    return {"node_outputs": {node.label: JsonExtractionOutput(kind="json_extraction", value=value)}}


INPUTS_OUTPUTS_EXECUTORS = {
    WorkflowNode.NodeType.CATALOG_DATA: catalog_data_node,
    WorkflowNode.NodeType.DOCUMENT: document_node,
    WorkflowNode.NodeType.CUSTOM_INPUT: custom_input_node,
    WorkflowNode.NodeType.JSON_EXTRACTION: json_extraction_node,
}
