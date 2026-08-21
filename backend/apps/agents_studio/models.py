from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models

from apps.projects.models import Project
from config.encryption import EncryptedTextField


class WorkflowDefinition(models.Model):
    """A user-composed Agents Studio graph (AGENT_BUILDER.md): the
    definition itself — nodes/edges — with a DAG-validated save. Execution
    (WorkflowRun/WorkflowNodeRun) is modeled in `apps.agents_runtime`."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        ACTIVE = "active", "Active"
        ARCHIVED = "archived", "Archived"
        # Superuser-only — a platform-wide default
        # agent: visible and usable from every project, in every organization,
        # not just the one that owns the row. See agents_workspace.views
        # (_agent_queryset, AgentChatSessionsViewSet.create) for where that
        # cross-tenant visibility is actually granted, and
        # agents_studio.permissions (WorkflowGraphView's read bypass) for how
        # a session in a *different* org can still read the graph. Only a
        # superuser may set or clear this value — WorkflowDefinitionSerializer
        # .validate_status enforces that; nothing below this model assumes it
        # any other way.
        LEGACY = "legacy", "Legacy"

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="agent_workflows")
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True, default="")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    # A reusable starting point (agent template library) —
    # offered in the "New workflow" flow's "Start from template" picker, then
    # deep-cloned into a fresh draft. A template scoped to its own project by
    # default; combined with Status.LEGACY (superuser-only) it becomes a
    # platform-wide template, visible from every project — same cross-tenant
    # reach mechanism a Legacy agent already uses.
    is_template = models.BooleanField(default=False)
    # Provenance for an agent-*planned* graph (AUTONOMOUS_AGENT.md, N1) — this
    # graph was proposed by the planner from an objective, not drawn by hand.
    # It's still a normal `kind="graph"` draft a human reviews/edits/runs; these
    # only record where it came from (the objective and the raw plan JSON), so
    # the Studio can show "generated from: …". NOT the N2 `kind="autonomous"`
    # (a runtime reasoning loop) — that's a separate, later concept.
    is_agent_generated = models.BooleanField(default=False)
    generated_from_objective = models.TextField(blank=True, default="")
    generated_plan = models.JSONField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="created_workflows"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("project", "name")

    def __str__(self):
        return f"{self.name} ({self.project})"


class WorkflowNode(models.Model):
    """One node on the canvas. `config` is node-type-specific (AGENT_BUILDER.md
    §3) — e.g. which agent function to call, a condition, a loop collection —
    and is deliberately unvalidated JSON at the model level; per-node-type
    config is interpreted by the execution engine, not here.
    For `GROUP`, `FOR_EACH` and `IF_CONDITION`, `config` also carries
    `width`/`height` — all three render as the same resizable container/
    regrouping-zone form, reusing the same generic JSON slot rather than
    adding dedicated columns for one node type."""

    class NodeType(models.TextChoices):
        PROMPT = "prompt", "Prompt"
        CATALOG_DATA = "catalog_data", "Catalog Data"
        # Document is a standalone palette element, not a Variable config
        # choice (see migrations/0011_split_document_node_types.py and
        # 0012_merge_document_node_types.py): resolves to the triggering
        # message's text as a Workflow Input source and shows its file
        # attachments in the Executor.
        DOCUMENT = "document", "Document"
        CUSTOM_INPUT = "custom_input", "Variable"
        # Lives in the INPUTS/OUTPUTS palette section — see PALETTE_SECTIONS
        # in types/agentsStudio.ts.
        JSON_EXTRACTION = "json_extraction", "JSON Extraction"
        FILTER_RELEVANT_ITEMS = "filter_relevant_items", "Filter Relevant Items"
        CHUNK_INPUT = "chunk_input", "Chunk Input"
        GET_ANSWER = "get_answer", "Get Answer"
        EXECUTE_QUERY = "execute_query", "Execute Query"
        PROJECT_INTERVENTION = "project_intervention", "Project Intervention"
        # The interactive-agent node (see docs/AGENTS_ENGINE.md) — the agent
        # asks the *chat user* a question mid-run and waits for their answer,
        # via the same interrupt() primitive as project_intervention (which
        # targets an internal reviewer instead).
        ASK_USER = "ask_user", "Ask User"
        # Invokes another WorkflowDefinition (same project, status=active) as a
        # sub-workflow (see docs/AGENTS_ENGINE.md) —
        # multi-agent composition. Runs as a nested WorkflowRun (parent_run set,
        # its own langgraph_thread_id) on the same message/session; the sub-
        # workflow's own final Get Answer answer becomes this node's output. A
        # target_workflow can never form a cross-workflow cycle (A→B→A),
        # rejected at save by an inter-workflow extension of dag.py.
        CALL_AGENT = "call_agent", "Call Agent"
        # An outbound HTTP call — lets an agent *act* on an external
        # API, not just read the catalogued sources. Its response (or an extracted field)
        # becomes a referenceable output. Bounded: domain allowlist, no private/
        # loopback targets (SSRF), timeout, retry_policy.
        HTTP_TOOL = "http_tool", "HTTP Tool"
        FOR_EACH = "for_each", "ForEach"
        IF_CONDITION = "if_condition", "If"
        # A loop with real cycle semantics (see docs/AGENTS_ENGINE.md) —
        # repeats its body subgraph until its repeat_condition is met against
        # the loop-tail get_answer's response_value, or a mandatory
        # max_iterations cap (a hard failure, never an unbounded run). The only node type that compiles to a real
        # cycle (a loop_body back-edge) in the StateGraph.
        REPEAT_UNTIL = "repeat_until", "Repeat Until"
        GROUP = "group", "Group"

    workflow = models.ForeignKey(WorkflowDefinition, on_delete=models.CASCADE, related_name="nodes")
    node_type = models.CharField(max_length=40, choices=NodeType.choices)
    label = models.CharField(max_length=255, blank=True, default="")
    config = models.JSONField(default=dict, blank=True)
    position_x = models.FloatField(default=0)
    position_y = models.FloatField(default=0)
    # Visual/organizational nesting only (GROUP nodes) — no execution
    # semantics, see AGENT_BUILDER.md's Group entry. Nullable self-FK
    # rather than a separate join table since a node has at most one visual
    # parent group at a time.
    parent_node = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True, related_name="child_nodes"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.label or self.get_node_type_display()

    def save(self, *args, **kwargs):
        if self.parent_node_id is not None:
            if self.parent_node_id == self.id:
                raise ValidationError("A node cannot be its own parent group.")
            if self.parent_node.workflow_id != self.workflow_id:
                raise ValidationError("parent_node must belong to the same workflow.")
        super().save(*args, **kwargs)


class WorkflowEdge(models.Model):
    """A wire between two nodes of the same workflow. `edge_type` carries the
    outcome semantics (AGENT_BUILDER.md): `default` always follows,
    `on_success`/`on_failure` are outcome-gated, `loop_body`/`condition_true`/
    `condition_false` are structural — none of that branching is interpreted
    yet in step 1, only stored and validated as a DAG.

    `workflow` duplicates what `source_node.workflow` already points to, but
    is kept as a real stored FK (not derived) so `WorkflowDefinition.edges`
    works as a normal reverse manager — needed for `prefetch_related` and the
    full-replace save in `views.py`. This is a plain ownership pointer, not a
    computed classification, so the drift concern that would justify deriving
    it doesn't apply here: `save()` below sets/validates it from `source_node` every time, so it
    can never disagree with its source of truth in practice."""

    class EdgeType(models.TextChoices):
        DEFAULT = "default", "Default"
        ON_SUCCESS = "on_success", "On success"
        ON_FAILURE = "on_failure", "On failure"
        LOOP_BODY = "loop_body", "Loop body"
        CONDITION_TRUE = "condition_true", "Condition true"
        CONDITION_FALSE = "condition_false", "Condition false"

    workflow = models.ForeignKey(WorkflowDefinition, on_delete=models.CASCADE, related_name="edges")
    source_node = models.ForeignKey(WorkflowNode, on_delete=models.CASCADE, related_name="outgoing_edges")
    target_node = models.ForeignKey(WorkflowNode, on_delete=models.CASCADE, related_name="incoming_edges")
    edge_type = models.CharField(max_length=20, choices=EdgeType.choices, default=EdgeType.DEFAULT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("source_node", "target_node", "edge_type")

    def __str__(self):
        return f"{self.source_node} -[{self.edge_type}]-> {self.target_node}"

    def save(self, *args, **kwargs):
        if self.source_node.workflow_id != self.target_node.workflow_id:
            raise ValidationError("source_node and target_node must belong to the same workflow.")
        if self.source_node_id == self.target_node_id:
            raise ValidationError("A node cannot have an edge to itself.")
        self.workflow_id = self.source_node.workflow_id
        super().save(*args, **kwargs)


class AgentTestCase(models.Model):
    """A saved evaluation case for one agent — a sample input plus an
    assertion on the agent's final reply, replayable in one click. Anti-regression: a re-save
    that changes an agent's behavior turns a green case red. The assertion
    reuses the very operators the if_condition / repeat_until condition builder
    already uses (`evaluate_success_condition_operator`), never a second
    matching language."""

    class Operator(models.TextChoices):
        EQUALS = "equals", "is equal"
        CONTAINS = "contains", "contains"
        STARTS_WITH = "starts_with", "starts with"
        ENDS_WITH = "ends_with", "ends with"
        GTE = "gte", ">="
        LTE = "lte", "<="
        LT = "lt", "<"
        GT = "gt", ">"

    class Status(models.TextChoices):
        UNKNOWN = "unknown", "Not run yet"
        RUNNING = "running", "Running"
        PASSED = "passed", "Passed"
        FAILED = "failed", "Failed"
        ERROR = "error", "Errored"

    workflow = models.ForeignKey(WorkflowDefinition, on_delete=models.CASCADE, related_name="test_cases")
    datasource = models.ForeignKey("datasources.DataSource", on_delete=models.CASCADE, related_name="agent_test_cases")
    name = models.CharField(max_length=255, blank=True, default="")
    input = models.TextField()
    assert_operator = models.CharField(max_length=20, choices=Operator.choices, default=Operator.CONTAINS)
    assert_value = models.TextField(blank=True, default="")

    # Last-run verdict — the whole point of the "replay" affordance.
    last_status = models.CharField(max_length=20, choices=Status.choices, default=Status.UNKNOWN)
    last_actual = models.TextField(blank=True, default="")
    last_run_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"TestCase {self.name or self.pk} of {self.workflow} ({self.last_status})"


class WorkflowDefinitionVersion(models.Model):
    """An immutable snapshot of a workflow's graph — the whole nodes+edges
    definition frozen at a point in time, so a user can see what changed and roll back. Created on
    demand ("Save version"); a restore replaces the live graph from a snapshot
    (snapshotting the current graph first, so a restore is never destructive).

    `snapshot` is exactly the client_id-keyed `{meta, nodes, edges}` shape the
    full-replace save already speaks (`graph_ops.apply_graph` /
    `WorkflowGraphSaveSerializer`), so a restore is just that same replace fed
    the frozen payload — no second graph-writing path. `client_id`s are the real
    node ids *at snapshot time*; they don't survive a save (which reassigns ids),
    so the frontend diff matches nodes across versions by `(node_type, label)`,
    not by id — a documented heuristic, not an identity guarantee."""

    workflow = models.ForeignKey(WorkflowDefinition, on_delete=models.CASCADE, related_name="versions")
    # 1-based, contiguous per workflow — assigned as max(existing)+1 in a
    # transaction (WorkflowVersionsView). A plain stored int, not derived from
    # count(), so deleting an old version never renumbers the survivors.
    version_number = models.PositiveIntegerField()
    label = models.CharField(max_length=255, blank=True, default="")
    snapshot = models.JSONField(default=dict)
    # Denormalized for the list row, so listing versions never has to walk each
    # snapshot's nodes/edges arrays.
    node_count = models.PositiveIntegerField(default=0)
    edge_count = models.PositiveIntegerField(default=0)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="created_workflow_versions"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("workflow", "version_number")
        ordering = ["-version_number"]

    def __str__(self):
        return f"{self.workflow} v{self.version_number}"


class AgentCharter(models.Model):
    """The authority contract for an autonomous agent (AUTONOMOUS_AGENT.md,
    N2). When the graph stops being drawn, this is the *explicit* place where
    what the agent may do is written — readable, versionable, auditable.

    Three non-negotiable principles:
      - **Deny by default**: `granted_tools` is a whitelist of ToolSpec slugs; a
        tool absent from it is never presented to the model.
      - **Budget is a hard ceiling, enforced by the runtime**, never the LLM.
      - **Write authority is graded and capped at DRAFT_ONLY** (§10.2) — the
        product invariant, not a setting: WRITE_WITH_APPROVAL is deliberately
        absent from the choices, so it can't even be stored.
    """

    class WriteAuthority(models.TextChoices):
        NONE = "none", "None (read-only)"
        DRAFT_ONLY = "draft_only", "Draft only"
        # WRITE_WITH_APPROVAL is intentionally NOT a choice — DRAFT_ONLY is the
        # ceiling (§10.2). An agent is free on its *path*, never on its *effect*.

    class BudgetPeriod(models.TextChoices):
        DAY = "day", "Per day"
        WEEK = "week", "Per week"
        MONTH = "month", "Per month"

    class OnBudgetExhausted(models.TextChoices):
        HALT = "halt", "Halt"
        ESCALATE = "escalate", "Escalate"
        RETURN_PARTIAL = "return_partial", "Return partial"

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="agent_charters")
    name = models.CharField(max_length=255)

    # --- Intention ---
    objective = models.TextField()
    success_definition = models.TextField(blank=True, default="")
    out_of_scope = models.TextField(blank=True, default="")

    # --- Authority (deny by default) ---
    granted_tools = models.JSONField(default=list, blank=True)  # ToolSpec slugs
    # Flexible v1 shape: {"datasource_ids": [...], "domains": [...]}.
    data_scope = models.JSONField(default=dict, blank=True)
    write_authority = models.CharField(
        max_length=20, choices=WriteAuthority.choices, default=WriteAuthority.DRAFT_ONLY
    )

    # --- Per-run hard budgets (each ceiling is terminal, not a warning) ---
    max_iterations = models.PositiveIntegerField(default=20)
    max_tool_calls = models.PositiveIntegerField(default=50)
    max_tokens = models.PositiveIntegerField(default=200_000)
    max_wall_clock_s = models.PositiveIntegerField(default=600)
    max_cost_usd = models.FloatField(default=1.0)

    # --- Per-charter/period budget (admission control) ---
    period = models.CharField(max_length=10, choices=BudgetPeriod.choices, default=BudgetPeriod.MONTH)
    period_max_cost_usd = models.FloatField(default=50.0)

    # --- Escalation ---
    escalation_target = models.CharField(max_length=50, blank=True, default="")  # a project role
    on_budget_exhausted = models.CharField(
        max_length=20, choices=OnBudgetExhausted.choices, default=OnBudgetExhausted.ESCALATE
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="created_agent_charters"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("project", "name")

    def __str__(self):
        return f"Charter {self.name} ({self.project})"

    def snapshot(self):
        """The authority-relevant fields frozen as plain JSON — stored on an
        AgentCharterVersion so a run can reference the exact contract it ran
        under (§10.5). Excludes ids/timestamps (identity, not authority)."""
        return {
            "name": self.name,
            "objective": self.objective,
            "success_definition": self.success_definition,
            "out_of_scope": self.out_of_scope,
            "granted_tools": list(self.granted_tools or []),
            "data_scope": dict(self.data_scope or {}),
            "write_authority": self.write_authority,
            "max_iterations": self.max_iterations,
            "max_tool_calls": self.max_tool_calls,
            "max_tokens": self.max_tokens,
            "max_wall_clock_s": self.max_wall_clock_s,
            "max_cost_usd": self.max_cost_usd,
            "period": self.period,
            "period_max_cost_usd": self.period_max_cost_usd,
            "escalation_target": self.escalation_target,
            "on_budget_exhausted": self.on_budget_exhausted,
        }


class AgentCharterVersion(models.Model):
    """An immutable snapshot of an `AgentCharter` (§10.5) — one per edit, so a
    run can be audited against the exact contract it ran under. Same pattern as
    `WorkflowDefinitionVersion`."""

    charter = models.ForeignKey(AgentCharter, on_delete=models.CASCADE, related_name="versions")
    version_number = models.PositiveIntegerField()
    snapshot = models.JSONField(default=dict)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="created_charter_versions"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("charter", "version_number")
        ordering = ["-version_number"]

    def __str__(self):
        return f"{self.charter} v{self.version_number}"


class AgentCharterEvalCase(models.Model):
    """One replayable evaluation case for an autonomous agent (AUTONOMOUS_AGENT.md
    §9) — **an objective plus an assertion on the run's final answer**. It is
    the `AgentTestCase` non-regression harness applied to charters instead of
    drawn graphs: without it, every prompt or
    budget tweak is an opinion rather than a measurement, and N3 (sub-agents,
    procedural memory) stays gated.

    Deliberately the *same* shape as `AgentTestCase`, and deliberately reusing
    its very operator language (`Operator`, evaluated by
    `evaluate_success_condition_operator`) — never a second matching language.
    What differs is what gets run: a case launches the **reasoning loop** under
    this charter's contract (same budgets, same critic, same escalation), not a
    chat message through a drawn graph.

    `objective` is an *override*: blank means "run the charter's own objective",
    which is the regression case that matters most (did this charter still do
    its job after an edit?). A non-blank one lets a suite probe variations
    without minting a charter version per case — the run records what it
    actually pursued in `WorkflowRun.objective_override`, so an eval run is
    never audited against an objective it didn't run.
    """

    # The same operator language as AgentTestCase — referenced, not
    # redeclared, so the two can never drift apart.
    Operator = AgentTestCase.Operator

    class Status(models.TextChoices):
        UNKNOWN = "unknown", "Not run yet"
        RUNNING = "running", "Running"
        PASSED = "passed", "Passed"
        FAILED = "failed", "Failed"
        ERROR = "error", "Errored"

    charter = models.ForeignKey(AgentCharter, on_delete=models.CASCADE, related_name="eval_cases")
    name = models.CharField(max_length=255, blank=True, default="")
    objective = models.TextField(blank=True, default="")
    assert_operator = models.CharField(
        max_length=20, choices=AgentTestCase.Operator.choices, default=AgentTestCase.Operator.CONTAINS
    )
    assert_value = models.TextField(blank=True, default="")

    # --- Last-run verdict (the whole point of the "replay" affordance) ---
    last_status = models.CharField(max_length=20, choices=Status.choices, default=Status.UNKNOWN)
    last_actual = models.TextField(blank=True, default="")
    last_run_at = models.DateTimeField(null=True, blank=True)
    # A bare id, not a FK — same convention as `LLMCallLog.workflow_run_id`:
    # `agents_runtime` already points at `agents_studio` (charter_version), so a
    # FK back the other way would close a dependency cycle between the two apps.
    last_run_id = models.PositiveIntegerField(null=True, blank=True)
    # What the adversarial critic said about that run (§7.7) — a suite whose
    # cases pass while the critic never says PASS is a suite measuring nothing.
    last_critic_verdict = models.CharField(max_length=20, blank=True, default="")
    # What that run cost, so a suite reports quality *and* price per case.
    last_cost_usd = models.FloatField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return f"EvalCase {self.name or self.pk} of {self.charter} ({self.last_status})"


class WorkflowSecret(models.Model):
    """A project-scoped secret — an API token/header value an HTTP Tool node
    references as `{{secrets.NAME}}` instead of hard-coding it in clear in the
    node's `config`. The value is **encrypted at rest** (`EncryptedTextField`,
    the same Fernet mechanism as DataSource.password_encrypted) and **never
    returned by the API** (write-only serializer): a secret goes in, only its
    name ever comes back. Resolution happens server-side at execution
    (`agents_runtime/http_tool.py`), never echoed into a run's output or logs."""

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="agent_secrets")
    # The reference key used in `{{secrets.NAME}}` — restricted to a safe
    # charset so the placeholder grammar stays unambiguous.
    name = models.CharField(
        max_length=100,
        validators=[
            RegexValidator(
                r"^[A-Za-z0-9_-]+$",
                "A secret name may only contain letters, digits, underscores and dashes.",
            )
        ],
    )
    value_encrypted = EncryptedTextField()
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="created_agent_secrets"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("project", "name")
        ordering = ["name"]

    def __str__(self):
        return f"Secret {self.name} ({self.project})"
