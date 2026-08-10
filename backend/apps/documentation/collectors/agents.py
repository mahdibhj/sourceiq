"""Agents block (spec §3): agent_workflows.

Workflow definitions from Agents Studio — name, status, description, node
count, and the graph itself drawn from the node positions the builder arranged
on the canvas (`diagrams.py`).
"""

from apps.agents_studio.models import WorkflowDefinition

from ..diagrams import render_workflow
from .registry import register

# A document showing every workflow's full graph gets unreadable fast; the block
# draws the first few and lists the rest.
WORKFLOW_DIAGRAM_CAP = 6


@register("agent_workflows")
def agent_workflows(section, ctx):
    workflows = (
        WorkflowDefinition.objects.filter(project=ctx.project)
        .prefetch_related("nodes", "edges__source_node", "edges__target_node")
        .order_by("name")
    )

    entries = []
    for index, workflow in enumerate(workflows):
        nodes = list(workflow.nodes.all())
        edges = list(workflow.edges.all())
        entry = {
            "name": workflow.name,
            "status": workflow.get_status_display(),
            "description": workflow.description,
            "node_count": len(nodes),
            "edge_count": len(edges),
            "svg": "",
            # Word fallback: the graph as a step list, so the Word reader still
            # knows what runs after what (diagrams.py explains why no SVG).
            "steps": [
                {
                    "label": node.label or node.get_node_type_display(),
                    "node_type": node.get_node_type_display(),
                    "next": ", ".join(
                        sorted(
                            edge.target_node.label or edge.target_node.get_node_type_display()
                            for edge in edges
                            if edge.source_node_id == node.id
                        )
                    ),
                }
                for node in nodes
            ],
        }
        if index < WORKFLOW_DIAGRAM_CAP and nodes:
            entry["svg"] = render_workflow(
                [
                    {
                        "id": node.id,
                        "label": node.label or node.get_node_type_display(),
                        "sublabel": node.get_node_type_display(),
                        "x": node.position_x,
                        "y": node.position_y,
                    }
                    for node in nodes
                ],
                [{"from_id": edge.source_node_id, "to_id": edge.target_node_id} for edge in edges],
            )
        entries.append(entry)

    if len(entries) > WORKFLOW_DIAGRAM_CAP:
        ctx.note(
            f"agent_workflows: {len(entries) - WORKFLOW_DIAGRAM_CAP} workflow(s) are listed without a diagram."
        )

    return {"data": {"workflows": entries}, "status": "ok" if entries else "empty"}
