"""Structural-shape validation of a *proposed* workflow graph payload
(client_id-keyed dicts, before anything is written), covering the rules the
LangGraph compiler otherwise only raises at **run** time — so an unsupported
shape is caught at save/validate instead of surfacing as a failed run.

This is the Studio graph validator. It
**complements** `WorkflowGraphSaveSerializer`'s own checks (DAG, cycles,
loop_body-back-edge validity, if_condition child type, call_agent project/
cycle) — those stay where they are; this adds the compiler-only shape rules
that were previously discoverable only by running the agent (e.g. an If node's
child carrying its own outgoing edge, which otherwise leaves a run "stuck at
the beginning").

Deliberately pure: takes plain lists of node/edge dicts, returns a list of
`GraphProblem`. **Warn, don't block** — these are surfaced by the live
`validate` endpoint and the Studio's warnings panel, and the run itself now
shows a compile error in the chat; a save is *never* refused on them, so a
work-in-progress graph (an unfinished loop, a node mid-rewire) stays saveable.
The pre-existing hard structural checks in `WorkflowGraphSaveSerializer` (a
cycle, a malformed loop_body edge, a cross-project call_agent) remain
save-blocking — those are wrong regardless of how finished the graph is.
"""

from collections import defaultdict
from dataclasses import dataclass

from .models import WorkflowEdge, WorkflowNode

_CONTAINER_TYPES = {
    WorkflowNode.NodeType.FOR_EACH,
    WorkflowNode.NodeType.IF_CONDITION,
    WorkflowNode.NodeType.REPEAT_UNTIL,
}


@dataclass(frozen=True)
class GraphProblem:
    """One structural problem. `code` is a stable slug for the client to key
    on; `message` is user-facing; `node_client_id` points the Studio at the
    offending node (None when the problem is graph-wide)."""

    code: str
    message: str
    node_client_id: "str | None" = None


def validate_graph_shapes(nodes, edges):
    """Returns a list of `GraphProblem` for a proposed `(nodes, edges)` payload
    — empty when every shape is compilable. Node/edge dicts use the save
    payload's own keys: node `client_id`/`node_type`/`config`/`parent_client_id`,
    edge `source_client_id`/`target_client_id`/`edge_type`."""
    problems: list[GraphProblem] = []

    type_of = {n["client_id"]: n["node_type"] for n in nodes}
    parent_of = {n["client_id"]: n.get("parent_client_id") for n in nodes}
    config_of = {n["client_id"]: (n.get("config") or {}) for n in nodes}

    outgoing = defaultdict(list)  # source_client_id -> [(target, edge_type)]
    for e in edges:
        outgoing[e["source_client_id"]].append(
            (e["target_client_id"], e.get("edge_type", WorkflowEdge.EdgeType.DEFAULT))
        )

    def enclosing_container(client_id):
        """First FOR_EACH/IF_CONDITION/REPEAT_UNTIL ancestor, walking
        `parent_client_id` through GROUPs (which have no execution meaning) —
        mirror of compiler._enclosing_structural_container."""
        current = parent_of.get(client_id)
        while current is not None:
            t = type_of.get(current)
            if t in _CONTAINER_TYPES:
                return current
            if t != WorkflowNode.NodeType.GROUP:
                return None
            current = parent_of.get(current)
        return None

    container_of = {cid: enclosing_container(cid) for cid in type_of}
    body_by_container = defaultdict(list)
    for cid, container in container_of.items():
        if container is not None:
            body_by_container[container].append(cid)

    # --- Rule: condition_true/condition_false only from an if_condition -------
    for e in edges:
        et = e.get("edge_type", WorkflowEdge.EdgeType.DEFAULT)
        if et in (WorkflowEdge.EdgeType.CONDITION_TRUE, WorkflowEdge.EdgeType.CONDITION_FALSE):
            src = e["source_client_id"]
            if type_of.get(src) != WorkflowNode.NodeType.IF_CONDITION:
                problems.append(GraphProblem(
                    "condition_edge_not_from_if",
                    "A condition_true/condition_false edge may only start at an If node.",
                    src,
                ))

    # --- if_condition: its single child must not carry its own outgoing edge --
    # (the compiler routes an If purely via its own condition_true/false pair;
    # a child with an outgoing edge is the real 'stuck at the beginning' case.)
    for cid, t in type_of.items():
        if container_of.get(cid) is not None and type_of.get(container_of[cid]) == WorkflowNode.NodeType.IF_CONDITION:
            if outgoing.get(cid):
                problems.append(GraphProblem(
                    "if_child_has_outgoing_edge",
                    "An If node's action can't have its own outgoing edge — the If routes to the next node via "
                    "its condition_true/condition_false edges instead. Draw those from the If box.",
                    cid,
                ))

    # --- for_each: its only outgoing routing is default (loop dispatch + a -----
    # single optional post-loop continuation) ---------------------------------
    for cid, t in type_of.items():
        if t == WorkflowNode.NodeType.FOR_EACH:
            for _target, et in outgoing.get(cid, []):
                if et != WorkflowEdge.EdgeType.DEFAULT:
                    problems.append(GraphProblem(
                        "for_each_non_default_outgoing",
                        "A ForEach's only outgoing edge is a plain (default) continuation to a post-loop node.",
                        cid,
                    ))
                    break

    # --- repeat_until: the full shape the compiler requires -------------------
    for cid, t in type_of.items():
        if t != WorkflowNode.NodeType.REPEAT_UNTIL:
            continue
        body = body_by_container.get(cid, [])
        label = "Repeat Until"

        if not body:
            problems.append(GraphProblem("repeat_until_empty_body", f"{label} has no body — nothing to repeat.", cid))

        max_iterations = config_of.get(cid, {}).get("max_iterations")
        if not isinstance(max_iterations, int) or isinstance(max_iterations, bool) or max_iterations < 1:
            problems.append(GraphProblem(
                "repeat_until_bad_max_iterations",
                f"{label} needs a Max Iterations of at least 1 — a loop is never unbounded.",
                cid,
            ))

        # A nested container inside a repeat_until body isn't supported (v1).
        for body_cid in body:
            if type_of.get(body_cid) in _CONTAINER_TYPES:
                problems.append(GraphProblem(
                    "repeat_until_nested_container",
                    f"{label} can't contain another loop or If — nested containers aren't supported here yet.",
                    body_cid,
                ))

        # Exactly one loop_body back-edge, and it must start at a Get Answer of
        # this loop's own body (the only node whose response_value a condition
        # can be evaluated against).
        back_edges = [
            e for e in edges
            if e.get("edge_type") == WorkflowEdge.EdgeType.LOOP_BODY and e["target_client_id"] == cid
        ]
        if len(back_edges) != 1:
            problems.append(GraphProblem(
                "repeat_until_back_edge_count",
                f"{label} needs exactly one 'Loop body' edge from its last body node back to itself "
                f"(found {len(back_edges)}).",
                cid,
            ))
        else:
            source = back_edges[0]["source_client_id"]
            if container_of.get(source) != cid:
                problems.append(GraphProblem(
                    "repeat_until_back_edge_source",
                    f"{label}'s Loop body edge must start at one of its own body nodes.",
                    cid,
                ))
            elif type_of.get(source) != WorkflowNode.NodeType.GET_ANSWER:
                problems.append(GraphProblem(
                    "repeat_until_back_edge_not_get_answer",
                    f"{label}'s Loop body edge must start at a Get Answer node — its Response Value is the only "
                    "thing a condition can be checked against.",
                    source,
                ))

    return problems
