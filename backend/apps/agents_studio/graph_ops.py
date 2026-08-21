"""Shared graph read/write helpers — the one full-replace write path and the
snapshot builder, used by both the live graph save (`WorkflowGraphView`) and
the versioning endpoints.

`apply_graph` is the single place a workflow's nodes/edges are replaced: extract
here (rather than inlined in the view) so a version *restore* reuses the exact
same client_id-keyed create logic as a normal save — never a second, subtly
different graph-writing path.
"""

from apps.agents_studio.models import WorkflowDefinition, WorkflowEdge, WorkflowNode


def apply_graph(workflow, nodes, edges):
    """Replace `workflow`'s entire graph with `nodes`/`edges` — the same
    client_id-keyed, two-pass (parent_node after all nodes exist) create the
    full-replace save has always done. Must run inside an outer
    `transaction.atomic()` (the caller owns the transaction, so a restore can
    also snapshot-before-restore in the same atomic block).

    `nodes` items: {client_id, node_type, label, config, position_x,
    position_y, parent_client_id}. `edges` items: {source_client_id,
    target_client_id, edge_type}."""
    workflow.edges.all().delete()
    workflow.nodes.all().delete()

    node_by_client_id = {}
    for node_data in nodes:
        node_by_client_id[node_data["client_id"]] = WorkflowNode.objects.create(
            workflow=workflow,
            node_type=node_data["node_type"],
            label=node_data.get("label", ""),
            config=node_data.get("config", {}),
            position_x=node_data.get("position_x", 0),
            position_y=node_data.get("position_y", 0),
        )

    for node_data in nodes:
        parent_client_id = node_data.get("parent_client_id")
        if not parent_client_id:
            continue
        node = node_by_client_id[node_data["client_id"]]
        node.parent_node = node_by_client_id[parent_client_id]
        node.save(update_fields=["parent_node"])

    for edge_data in edges:
        WorkflowEdge.objects.create(
            source_node=node_by_client_id[edge_data["source_client_id"]],
            target_node=node_by_client_id[edge_data["target_client_id"]],
            edge_type=edge_data.get("edge_type", WorkflowEdge.EdgeType.DEFAULT),
        )
    return node_by_client_id


def clone_workflow_into(source, target_project, name, created_by):
    """Deep-clone `source`'s definition, nodes, edges and parent_node nesting
    into a brand-new `draft` WorkflowDefinition in `target_project` — the single
    clone path shared by list-page Duplicate (same project) and Create-from-
    template (a platform template into another project). Never a template itself
    and never carries the source's status: a clone is a fresh draft to edit.
    Must run inside an outer `transaction.atomic()`."""
    clone = WorkflowDefinition.objects.create(
        project=target_project,
        name=name,
        description=source.description,
        status=WorkflowDefinition.Status.DRAFT,
        is_template=False,
        created_by=created_by,
    )

    node_by_source_id = {
        node.id: WorkflowNode.objects.create(
            workflow=clone,
            node_type=node.node_type,
            label=node.label,
            config=node.config,
            position_x=node.position_x,
            position_y=node.position_y,
        )
        for node in source.nodes.all()
    }

    # Second pass for parent_node — a node's parent may not have existed yet as
    # a new row when it was its own turn to be created above.
    for source_node in source.nodes.all():
        if not source_node.parent_node_id:
            continue
        new_node = node_by_source_id[source_node.id]
        new_node.parent_node = node_by_source_id[source_node.parent_node_id]
        new_node.save(update_fields=["parent_node"])

    for edge in source.edges.all():
        WorkflowEdge.objects.create(
            source_node=node_by_source_id[edge.source_node_id],
            target_node=node_by_source_id[edge.target_node_id],
            edge_type=edge.edge_type,
        )
    return clone


def build_snapshot(workflow):
    """Freeze `workflow`'s current graph into the client_id-keyed
    `{meta, nodes, edges}` payload `apply_graph` consumes — `client_id` is each
    node's real id *at snapshot time* (stable within the snapshot, not across
    saves). Returned dict is plain JSON, ready to store on a
    WorkflowDefinitionVersion.snapshot."""
    nodes = list(workflow.nodes.all())
    edges = list(workflow.edges.all())
    return {
        "meta": {"name": workflow.name, "description": workflow.description},
        "nodes": [
            {
                "client_id": str(n.id),
                "node_type": n.node_type,
                "label": n.label,
                "config": n.config,
                "position_x": n.position_x,
                "position_y": n.position_y,
                "parent_client_id": str(n.parent_node_id) if n.parent_node_id else None,
            }
            for n in nodes
        ],
        "edges": [
            {
                "source_client_id": str(e.source_node_id),
                "target_client_id": str(e.target_node_id),
                "edge_type": e.edge_type,
            }
            for e in edges
        ],
    }
