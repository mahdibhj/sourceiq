"""Render a plan into a proposed `WorkflowDefinition` (AUTONOMOUS_AGENT.md).

A plan produces a **normal graph** — the whole point of N1. The graph is written
through the *same* full-replace path as a save/clone (`graph_ops.apply_graph`),
never a third writer, so a proposed graph is indistinguishable from a hand-drawn
one to the engine, the validator and the canvas.

Scope (N1 v1): a **linear** pipeline — a `prompt` trigger, then one node per plan
step wired by sequential `default` edges (so every node is reachable from the
trigger). A `filter_relevant_items`/`chunk_input` step is auto-wired to read the
immediately-preceding node (those need a source to do anything). Richer wiring —
a Get Answer's Prompt Builder auto-referencing upstream data — is left for the
human to add in the Studio (a documented v1 limit; N1 is human-in-the-loop).
"""

from django.db import transaction

from apps.agents_studio.graph_ops import apply_graph
from apps.agents_studio.models import WorkflowDefinition, WorkflowEdge, WorkflowNode

from . import tools

_SOURCE_WIRED_TYPES = {WorkflowNode.NodeType.FILTER_RELEVANT_ITEMS, WorkflowNode.NodeType.CHUNK_INPUT}


def plan_to_graph(plan):
    """(nodes, edges) in the client_id-keyed shape `apply_graph` consumes — a
    `prompt` trigger plus one node per step, wired sequentially."""
    nodes = [
        {
            "client_id": "trigger",
            "node_type": WorkflowNode.NodeType.PROMPT,
            "label": "Start",
            "config": {"trigger_type": "explore_data_source"},
            "position_x": 300,
            "position_y": 80,
            "parent_client_id": None,
        }
    ]
    edges = []
    registry = tools.registry()
    used_labels = {"Start"}
    prev_client_id = "trigger"
    prev_node_type = WorkflowNode.NodeType.PROMPT
    prev_label = "Start"

    for i, step in enumerate(plan.get("steps", []), start=1):
        spec = registry[step["tool"]]  # planner validation guarantees it exists
        node_type, config = spec.to_node(step.get("args") or {})

        # Auto-wire a filter/chunk to the immediately-preceding node — those
        # need a source, and in a linear plan the previous node is it.
        if node_type in _SOURCE_WIRED_TYPES:
            config["source"] = {
                "nodeType": prev_node_type,
                "label": prev_label,
                "itemsKey": (step.get("args") or {}).get("items_key", ""),
            }

        label = _unique_label(step.get("intent") or spec.title, used_labels)
        used_labels.add(label)
        client_id = f"step{i}"
        nodes.append(
            {
                "client_id": client_id,
                "node_type": node_type,
                "label": label,
                "config": config,
                "position_x": 300,
                "position_y": 80 + i * 140,
                "parent_client_id": None,
            }
        )
        edges.append(
            {"source_client_id": prev_client_id, "target_client_id": client_id, "edge_type": WorkflowEdge.EdgeType.DEFAULT}
        )
        prev_client_id, prev_node_type, prev_label = client_id, node_type, label

    return nodes, edges


def _unique_label(base, used):
    base = (base or "Step").strip()[:240] or "Step"
    if base not in used:
        return base
    n = 2
    while f"{base} ({n})" in used:
        n += 1
    return f"{base} ({n})"


def _unique_name(project, base):
    base = (base or "Planned agent").strip()[:200] or "Planned agent"
    if not WorkflowDefinition.objects.filter(project=project, name=base).exists():
        return base
    n = 2
    while WorkflowDefinition.objects.filter(project=project, name=f"{base} ({n})").exists():
        n += 1
    return f"{base} ({n})"


def create_proposed_workflow(project, objective, plan, created_by):
    """Create a draft `WorkflowDefinition` from a validated plan, populate its
    graph, and record its provenance. Returns the new workflow."""
    name = _unique_name(project, f"Planned: {objective.strip()[:40]}")
    nodes, edges = plan_to_graph(plan)
    with transaction.atomic():
        workflow = WorkflowDefinition.objects.create(
            project=project,
            name=name,
            description=f"Generated from objective: {objective.strip()[:500]}",
            status=WorkflowDefinition.Status.DRAFT,
            is_agent_generated=True,
            generated_from_objective=objective.strip(),
            generated_plan=plan,
            created_by=created_by,
        )
        apply_graph(workflow, nodes, edges)
    return workflow
