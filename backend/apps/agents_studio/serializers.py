from rest_framework import serializers

from .config_suggester import ASSISTABLE_NODE_TYPES
from .dag import find_cycle, find_workflow_call_cycle, repeat_until_back_edges
from .models import (
    AgentCharter,
    AgentCharterEvalCase,
    AgentCharterVersion,
    AgentTestCase,
    WorkflowDefinition,
    WorkflowDefinitionVersion,
    WorkflowEdge,
    WorkflowNode,
    WorkflowSecret,
)


class WorkflowDefinitionSerializer(serializers.ModelSerializer):
    node_count = serializers.IntegerField(source="nodes.count", read_only=True)
    edge_count = serializers.IntegerField(source="edges.count", read_only=True)

    class Meta:
        model = WorkflowDefinition
        fields = (
            "id",
            "project",
            "name",
            "description",
            "status",
            "is_template",
            "is_agent_generated",
            "generated_from_objective",
            "generated_plan",
            "node_count",
            "edge_count",
            "created_by",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "id",
            "project",
            "is_agent_generated",
            "generated_from_objective",
            "generated_plan",
            "node_count",
            "edge_count",
            "created_by",
            "created_at",
            "updated_at",
        )

    def validate_status(self, value):
        """Only a superuser may set or clear Status.LEGACY — a Legacy workflow is visible and runnable from
        every project in every organization (agents_workspace.views
        ._agent_queryset, AgentChatSessionsViewSet.create,
        agents_studio.permissions's cross-org read bypass), so promoting or
        demoting one is a platform-wide decision, not a per-project one —
        HasModulePermission(Module.AGENTS_STUDIO) (this endpoint's own permission class)
        only ever proves the requester manages *this* project, which isn't
        the right authority for a change with that much reach. Draft/Active/
        Archived stay exactly as permissive as before this existed — this
        only narrows the one new value."""
        request = self.context.get("request")
        is_superuser = bool(request and request.user and request.user.is_superuser)
        already_legacy = self.instance is not None and self.instance.status == WorkflowDefinition.Status.LEGACY
        becoming_legacy = value == WorkflowDefinition.Status.LEGACY
        if (becoming_legacy or (already_legacy and value != WorkflowDefinition.Status.LEGACY)) and not is_superuser:
            raise serializers.ValidationError("Only a superuser can set or clear Legacy status.")
        return value


class WorkflowNodeSerializer(serializers.ModelSerializer):
    class Meta:
        model = WorkflowNode
        fields = ("id", "node_type", "label", "config", "position_x", "position_y", "parent_node")
        read_only_fields = fields


class WorkflowEdgeSerializer(serializers.ModelSerializer):
    class Meta:
        model = WorkflowEdge
        fields = ("id", "source_node", "target_node", "edge_type")
        read_only_fields = fields


class WorkflowGraphSerializer(serializers.ModelSerializer):
    """Read shape for a workflow's current graph — real database ids only.
    The client-supplied `client_id`s used to wire a save (see
    WorkflowGraphSaveSerializer below) never persist; a client re-keys its
    local nodes to the real `id`s this returns after a save."""

    nodes = WorkflowNodeSerializer(many=True, read_only=True)
    edges = WorkflowEdgeSerializer(many=True, read_only=True)

    class Meta:
        model = WorkflowDefinition
        fields = ("id", "name", "status", "is_agent_generated", "generated_from_objective", "nodes", "edges", "updated_at")
        read_only_fields = fields


class WorkflowNodeInputSerializer(serializers.Serializer):
    """`client_id` is an ephemeral, request-scoped string the frontend
    invents to wire edges within the same save payload (a new node has no
    real id yet) — never stored, see WorkflowGraphView."""

    client_id = serializers.CharField(max_length=64)
    node_type = serializers.ChoiceField(choices=WorkflowNode.NodeType.choices)
    label = serializers.CharField(max_length=255, allow_blank=True, required=False, default="")
    config = serializers.JSONField(required=False, default=dict)
    position_x = serializers.FloatField(required=False, default=0)
    position_y = serializers.FloatField(required=False, default=0)
    # Another node's client_id in this same save, or null/omitted for a
    # top-level node — resolved to a real parent_node FK in the view's second
    # pass (WorkflowGraphView.put), after every node already has a real id.
    parent_client_id = serializers.CharField(max_length=64, required=False, allow_null=True, default=None)


class WorkflowEdgeInputSerializer(serializers.Serializer):
    source_client_id = serializers.CharField(max_length=64)
    target_client_id = serializers.CharField(max_length=64)
    edge_type = serializers.ChoiceField(choices=WorkflowEdge.EdgeType.choices, required=False, default=WorkflowEdge.EdgeType.DEFAULT)


class WorkflowGraphValidateSerializer(serializers.Serializer):
    """Field-level parse of a proposed graph for the live validate endpoint
    — deliberately *without* `WorkflowGraphSaveSerializer`'s own
    graph-level `validate()` (which raises on the hard, save-blocking checks).
    The endpoint runs `graph_rules.validate_graph_shapes` on the parsed payload
    and returns the warn-only problems, so a work-in-progress graph can be
    validated live without a save being attempted."""

    nodes = WorkflowNodeInputSerializer(many=True)
    edges = WorkflowEdgeInputSerializer(many=True, required=False, default=list)


class WorkflowGraphSaveSerializer(serializers.Serializer):
    """Full-replace save ('snapshot replaced integrally') —
    simpler and less error-prone than reconciling a partial diff against
    existing rows, and the whole point of step 1 is a validated save, not a
    diffing engine."""

    nodes = WorkflowNodeInputSerializer(many=True)
    edges = WorkflowEdgeInputSerializer(many=True, required=False, default=list)

    def validate(self, attrs):
        nodes = attrs["nodes"]
        edges = attrs.get("edges", [])

        client_ids = [node["client_id"] for node in nodes]
        if len(client_ids) != len(set(client_ids)):
            raise serializers.ValidationError({"nodes": "client_id must be unique per node within a single save."})
        client_id_set = set(client_ids)
        node_by_client_id = {node["client_id"]: node for node in nodes}

        # Only one Prompt trigger per workflow —
        # mirrored client-side (the palette's Prompt entry disables itself
        # once one exists on the canvas), checked again here for the same
        # reason as the if_condition restriction below: a save must never
        # persist a graph the UI failed to prevent.
        prompt_count = sum(1 for node in nodes if node["node_type"] == WorkflowNode.NodeType.PROMPT)
        if prompt_count > 1:
            raise serializers.ValidationError({"nodes": "Only one Prompt trigger is allowed per workflow."})

        children_by_parent_client_id = {}
        for node in nodes:
            parent_client_id = node.get("parent_client_id")
            if parent_client_id is None:
                continue
            if parent_client_id not in client_id_set:
                raise serializers.ValidationError(
                    {"nodes": f"Unknown parent_client_id '{parent_client_id}'."}
                )
            if parent_client_id == node["client_id"]:
                raise serializers.ValidationError({"nodes": "A node cannot be its own parent group."})
            children_by_parent_client_id.setdefault(parent_client_id, []).append(node)

        # if_condition may only ever hold a single child, and only a
        # Get Answer or Execute Query action —
        # mirrored client-side (workflow-canvas.tsx blocks the nest before it
        # happens), checked again here since a save is the one path that
        # must never be allowed to persist a graph the UI failed to prevent.
        for parent_client_id, children in children_by_parent_client_id.items():
            parent = node_by_client_id[parent_client_id]
            if parent["node_type"] != WorkflowNode.NodeType.IF_CONDITION:
                continue
            if len(children) > 1:
                raise serializers.ValidationError({"nodes": "An If node can only contain a single action."})
            if children[0]["node_type"] not in (WorkflowNode.NodeType.GET_ANSWER, WorkflowNode.NodeType.EXECUTE_QUERY):
                raise serializers.ValidationError(
                    {"nodes": "An If node can only contain a Get Answer or Execute Query action."}
                )

        # (source, target, edge_type) uniqueness is also a DB-level
        # unique_together on WorkflowEdge — checked here too so a duplicate
        # surfaces as a clean 400 with a real message, not an unhandled
        # IntegrityError once the frontend canvas can actually produce one
        # (e.g. connecting the same two nodes twice with the same edge type).
        seen_edges = set()
        for edge in edges:
            if edge["source_client_id"] not in client_id_set:
                raise serializers.ValidationError(
                    {"edges": f"Unknown source_client_id '{edge['source_client_id']}'."}
                )
            if edge["target_client_id"] not in client_id_set:
                raise serializers.ValidationError(
                    {"edges": f"Unknown target_client_id '{edge['target_client_id']}'."}
                )
            if edge["source_client_id"] == edge["target_client_id"]:
                raise serializers.ValidationError({"edges": "A node cannot have an edge to itself."})
            edge_key = (
                edge["source_client_id"],
                edge["target_client_id"],
                edge.get("edge_type", WorkflowEdge.EdgeType.DEFAULT),
            )
            if edge_key in seen_edges:
                raise serializers.ValidationError(
                    {"edges": f"Duplicate edge {edge_key[0]} -> {edge_key[1]} ({edge_key[2]})."}
                )
            seen_edges.add(edge_key)

        # A `repeat_until`'s back-edge is the one intended cycle a graph may
        # contain (see docs/AGENTS_ENGINE.md) — excluded from cycle
        # detection below. Any *other* loop_body edge is rejected outright,
        # with its own message: letting it through would either save a graph
        # the compiler can only refuse later, or (worse) surface as a
        # confusing "cycle detected" pointing at the wrong problem.
        typed_edges = [
            (
                edge["source_client_id"],
                edge["target_client_id"],
                edge.get("edge_type", WorkflowEdge.EdgeType.DEFAULT),
            )
            for edge in edges
        ]
        node_types = {node["client_id"]: node["node_type"] for node in nodes}
        parent_by_client_id = {node["client_id"]: node.get("parent_client_id") for node in nodes}
        back_edges = repeat_until_back_edges(node_types, parent_by_client_id, typed_edges)
        for source_id, target_id, edge_type in typed_edges:
            if edge_type == WorkflowEdge.EdgeType.LOOP_BODY and (source_id, target_id) not in back_edges:
                raise serializers.ValidationError(
                    {"edges": (
                        f"Loop body edge {source_id} -> {target_id} is invalid — a loop body edge may only run "
                        "from a node inside a Repeat Until back to that same Repeat Until."
                    )}
                )

        cycle = find_cycle(
            client_ids,
            [(source_id, target_id) for source_id, target_id, _ in typed_edges if (source_id, target_id) not in back_edges],
        )
        if cycle:
            raise serializers.ValidationError(
                {"edges": f"Graph must be a DAG — cycle detected: {' -> '.join(cycle)}."}
            )

        self._validate_call_agent_targets(nodes)

        return attrs

    def _validate_call_agent_targets(self, nodes):
        """call_agent guardrails (see docs/AGENTS_ENGINE.md). Two,
        both enforced at save rather than only at execution:
          - a target_workflow must belong to the **same project** (never
            cross-project — mirrored by the Studio picker / views query scope),
          - the cross-workflow call graph must stay acyclic (A→B→A, or A→A,
            would recurse forever).
        A `call_agent` with no target yet (still being authored) is simply
        skipped — it just won't run until configured."""
        workflow = self.context.get("workflow")
        if workflow is None:
            return  # direct/unit callers without a workflow in context

        proposed_targets = []
        for node in nodes:
            if node["node_type"] != WorkflowNode.NodeType.CALL_AGENT:
                continue
            target_id = (node.get("config") or {}).get("target_workflow_id")
            if target_id is None:
                continue
            proposed_targets.append(target_id)

        if not proposed_targets:
            return

        # Same-project scope — the one query that both proves each target
        # exists and that it's in this workflow's project.
        valid_ids = set(
            WorkflowDefinition.objects.filter(
                project_id=workflow.project_id, id__in=proposed_targets
            ).values_list("id", flat=True)
        )
        for target_id in proposed_targets:
            if target_id not in valid_ids:
                raise serializers.ValidationError(
                    {"nodes": f"Call Agent target workflow {target_id} isn't an agent in this project."}
                )

        # Every other workflow's already-saved call edges in this project —
        # this workflow's own are being replaced by `proposed_targets`.
        existing_call_edges = [
            (n.workflow_id, (n.config or {}).get("target_workflow_id"))
            for n in WorkflowNode.objects.filter(
                workflow__project_id=workflow.project_id, node_type=WorkflowNode.NodeType.CALL_AGENT
            ).exclude(workflow_id=workflow.id)
        ]
        existing_call_edges = [(s, t) for s, t in existing_call_edges if t is not None]

        cycle = find_workflow_call_cycle(workflow.id, proposed_targets, existing_call_edges)
        if cycle:
            raise serializers.ValidationError(
                {"nodes": "Call Agent would create a loop between workflows: "
                          f"{' -> '.join(str(w) for w in cycle)}."}
            )


class WorkflowNodeConfigSuggestionRequestSerializer(serializers.Serializer):
    """Request shape for the inspector's "chat with AI" affordance — see
    config_suggester.suggest_node_config. Only ACTIONS node types are
    assistable; the frontend already restricts which nodes show the button,
    this is the server-side half of that same restriction."""

    node_type = serializers.ChoiceField(choices=WorkflowNode.NodeType.choices)
    config = serializers.JSONField(required=False, default=dict)
    prompt = serializers.CharField(max_length=2000, allow_blank=False, trim_whitespace=True)

    def validate_node_type(self, value):
        if value not in ASSISTABLE_NODE_TYPES:
            raise serializers.ValidationError("AI config suggestions are only available for ACTIONS node types.")
        return value


class WorkflowNodeAnswerStructureSuggestionRequestSerializer(serializers.Serializer):
    """Request shape for Get Answer's "Chat with AI" affordance under Answer
    Expected Structure (separate from the generic Config (JSON) one
    above) — see
    config_suggester.suggest_answer_structure. No node_type field: this
    endpoint only ever drafts a Get Answer node's Answer Expected Structure,
    so there's nothing to validate against ASSISTABLE_NODE_TYPES."""

    structure = serializers.JSONField(required=False, default=dict)
    prompt = serializers.CharField(max_length=2000, allow_blank=False, trim_whitespace=True)


class AgentTestCaseSerializer(serializers.ModelSerializer):
    """A saved evaluation case. `workflow` is set from the URL by
    the view (never client-supplied); the datasource must belong to the
    workflow's project."""

    class Meta:
        model = AgentTestCase
        fields = (
            "id",
            "name",
            "input",
            "datasource",
            "assert_operator",
            "assert_value",
            "last_status",
            "last_actual",
            "last_run_at",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("last_status", "last_actual", "last_run_at", "created_at", "updated_at")

    def validate_datasource(self, datasource):
        workflow = self.context["workflow"]
        if datasource.project_id != workflow.project_id:
            raise serializers.ValidationError("The data source must belong to this agent's project.")
        return datasource


class WorkflowDefinitionVersionSerializer(serializers.ModelSerializer):
    """List/row shape for a saved version — metadata only, never
    the full snapshot (that's WorkflowDefinitionVersionDetailSerializer), so the
    versions panel stays light."""

    class Meta:
        model = WorkflowDefinitionVersion
        fields = ("id", "version_number", "label", "node_count", "edge_count", "created_by", "created_at")
        read_only_fields = fields


class WorkflowDefinitionVersionDetailSerializer(serializers.ModelSerializer):
    """Full version incl. its frozen `snapshot` — read by the diff/preview view,
    which compares two snapshots (or a version against the live graph) entirely
    client-side, matching nodes by (node_type, label)."""

    class Meta:
        model = WorkflowDefinitionVersion
        fields = ("id", "version_number", "label", "node_count", "edge_count", "snapshot", "created_by", "created_at")
        read_only_fields = fields


class WorkflowSecretSerializer(serializers.ModelSerializer):
    """Write-only `value` (secret store): a secret's value goes in
    (mapped onto the encrypted column) but is NEVER serialized back out — only
    its name and metadata are ever readable. `has_value` lets the UI show that a
    secret is set without revealing it."""

    value = serializers.CharField(write_only=True, source="value_encrypted", trim_whitespace=False)
    has_value = serializers.SerializerMethodField()

    class Meta:
        model = WorkflowSecret
        fields = ("id", "name", "value", "has_value", "created_by", "created_at", "updated_at")
        read_only_fields = ("id", "has_value", "created_by", "created_at", "updated_at")

    def get_has_value(self, obj):
        return bool(obj.value_encrypted)


class AgentCharterSerializer(serializers.ModelSerializer):
    """The authority contract (AUTONOMOUS_AGENT.md, N2). `write_authority`'s
    ceiling is enforced by the model choices themselves (WRITE_WITH_APPROVAL
    isn't a choice), so a value above DRAFT_ONLY can't even be submitted —
    §10.2's invariant is structural, not a runtime check. `granted_tools` is
    validated against the real ToolSpec registry (deny by default)."""

    class Meta:
        model = AgentCharter
        fields = (
            "id",
            "project",
            "name",
            "objective",
            "success_definition",
            "out_of_scope",
            "granted_tools",
            "data_scope",
            "write_authority",
            "max_iterations",
            "max_tool_calls",
            "max_tokens",
            "max_wall_clock_s",
            "max_cost_usd",
            "period",
            "period_max_cost_usd",
            "escalation_target",
            "on_budget_exhausted",
            "created_by",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "project", "created_by", "created_at", "updated_at")

    def validate_granted_tools(self, value):
        from apps.agents_runtime import tools

        if not isinstance(value, list):
            raise serializers.ValidationError("granted_tools must be a list of tool slugs.")
        registry = tools.registry()
        unknown = [slug for slug in value if slug not in registry]
        if unknown:
            raise serializers.ValidationError(f"Unknown tool(s): {', '.join(map(str, unknown))}.")
        return value

    def validate_data_scope(self, value):
        if not isinstance(value, dict):
            raise serializers.ValidationError("data_scope must be an object.")
        datasource_ids = value.get("datasource_ids")
        if datasource_ids is not None:
            from apps.datasources.models import DataSource

            workflow_or_project = self.context.get("project") or (self.instance.project if self.instance else None)
            if workflow_or_project is not None:
                valid = set(
                    DataSource.objects.filter(project=workflow_or_project, id__in=datasource_ids).values_list(
                        "id", flat=True
                    )
                )
                bad = [ds_id for ds_id in datasource_ids if ds_id not in valid]
                if bad:
                    raise serializers.ValidationError(f"Data source(s) not in this project: {bad}.")
        return value


class AgentCharterVersionSerializer(serializers.ModelSerializer):
    class Meta:
        model = AgentCharterVersion
        fields = ("id", "version_number", "snapshot", "created_by", "created_at")
        read_only_fields = fields


class AgentCharterEvalCaseSerializer(serializers.ModelSerializer):
    """One eval case of a charter (N2 Phase G). `charter` is set from the URL by
    the view (never client-supplied); every verdict field is written by the
    runner alone, never by a client."""

    class Meta:
        model = AgentCharterEvalCase
        fields = (
            "id",
            "name",
            "objective",
            "assert_operator",
            "assert_value",
            "last_status",
            "last_actual",
            "last_run_at",
            "last_run_id",
            "last_critic_verdict",
            "last_cost_usd",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "last_status",
            "last_actual",
            "last_run_at",
            "last_run_id",
            "last_critic_verdict",
            "last_cost_usd",
            "created_at",
            "updated_at",
        )
