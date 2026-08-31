from django.db import models


class WorkflowRun(models.Model):
    """A real, persistent execution record — one row per run of a
    LangGraph-compiled workflow (`docs/AGENTS_ENGINE.md`) — the persistent
    "this is a run, here's its status" record, as opposed to the side-effect
    caches (`AgentChatMessageGetAnswer`/`AgentChatMessageExecuteQuery`)
    attached to a chat message.

    A **light Django mirror, not a competing source of truth** — LangGraph's
    own `PostgresSaver` checkpoints the full `AgentRunState` at every
    super-step in its own tables. This model is populated by a listener on
    `.stream(..., stream_mode="updates")`, written for audit/run-history
    purposes only, never read by the engine to decide what runs next.
    """

    class Status(models.TextChoices):
        RUNNING = "running", "Running"
        # A project member (project_intervention) or the chat user
        # (ask_user) hasn't responded to an interrupt() yet.
        PAUSED = "paused", "Paused"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"
        # A human explicitly stopped this run — distinct from ABANDONED
        # below, which is a system-driven TTL transition, never a person's
        # own action.
        CANCELLED = "cancelled", "Cancelled"
        # PAUSED_RUN_TTL_DAYS days with no response to an interrupt() — a
        # real terminal status, never silently reused as CANCELLED.
        ABANDONED = "abandoned", "Abandoned"

    class Kind(models.TextChoices):
        GRAPH = "graph", "Graph"
        # An autonomous reasoning-loop run (AUTONOMOUS_AGENT.md N2) — driven by
        # an AgentCharter, not a drawn WorkflowDefinition, and not tied to a chat
        # session. `workflow`/`session` are null for these; `charter_version`
        # carries the exact contract it ran under.
        AUTONOMOUS = "autonomous", "Autonomous"

    kind = models.CharField(max_length=20, choices=Kind.choices, default=Kind.GRAPH)
    # Nullable: an autonomous run has neither a drawn workflow nor a chat
    # session. Every graph-run path sets both.
    workflow = models.ForeignKey(
        "agents_studio.WorkflowDefinition", on_delete=models.CASCADE, related_name="runs", null=True, blank=True
    )
    session = models.ForeignKey(
        "agents_workspace.AgentChatSession", on_delete=models.CASCADE, related_name="workflow_runs", null=True, blank=True
    )
    # The immutable charter version an autonomous run ran under (§10.5) — null
    # for a graph run.
    charter_version = models.ForeignKey(
        "agents_studio.AgentCharterVersion", on_delete=models.SET_NULL, null=True, blank=True, related_name="runs"
    )
    # The autonomous run's final synthesis ({answer, coverage}) — null for a
    # graph run (whose result lives in the chat message / node caches).
    result = models.JSONField(null=True, blank=True)
    # Resumable-escalation state for an autonomous run. When a rule
    # pauses the loop, its working state (history + counters) is checkpointed
    # here so a resume continues from where it stopped — a hand-rolled JSON
    # checkpoint rather than LangGraph's PostgresSaver, consistent with the
    # Python-loop form (the LangGraph StateGraph form is a future refinement).
    pause_state = models.JSONField(null=True, blank=True)
    # What a human needs to see for a paused autonomous run (the escalation
    # reason + the critic's gaps) — the Ops escalation inbox reads this.
    pending_interrupt = models.JSONField(null=True, blank=True)
    # What this autonomous run actually pursued, when it differs from the pinned
    # charter version's own objective (an eval case may probe a variation). Blank means "the charter version's objective", the normal case.
    # Recorded rather than passed transiently so a run is never audited against
    # an objective it didn't run.
    objective_override = models.TextField(blank=True, default="")
    # The `agents_studio.AgentCharterEvalCase` this run was launched by, if any —
    # a bare id, not a FK, so `agents_runtime` doesn't gain a second dependency
    # direction (same convention as `LLMCallLog.workflow_run_id`). Lets the Ops
    # views tell an eval run apart from a production one.
    eval_case_id = models.PositiveIntegerField(null=True, blank=True)
    # The chat message that triggered this run — set from run_workflow's own
    # `message_id`. Needed so a run *paused* at an
    # `interrupt()` can, on resume, finalize the right chat reply
    # (`_finalize_chat_reply` keys its cached answers by message). Nullable
    # for direct/test callers.
    message = models.ForeignKey(
        "agents_workspace.AgentChatMessage", on_delete=models.CASCADE, null=True, blank=True, related_name="workflow_runs"
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.RUNNING)
    # The real LangGraph checkpoint key. Deliberately never a bare
    # auto-incremented id — derived from this row's own project/session/pk
    # in `save()` below, so a checkpoint can structurally never be resumed
    # cross-project even if this value leaked.
    langgraph_thread_id = models.CharField(max_length=255, unique=True, blank=True)
    # Set when this run is a `call_agent` sub-workflow — an
    # interrupt() in the child remounts and pauses the parent too, LangGraph
    # handles that natively; this field is just what makes the relationship
    # traceable from the Django side. Null for top-level runs.
    parent_run = models.ForeignKey("self", on_delete=models.SET_NULL, null=True, blank=True, related_name="child_runs")
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"Run {self.pk} of {self.workflow} ({self.status})"

    def save(self, *args, **kwargs):
        creating = self._state.adding
        super().save(*args, **kwargs)
        if creating and not self.langgraph_thread_id:
            # Needs a real pk first (the id component), so this is a second
            # write on create — cheap, and only ever happens once per run.
            # An autonomous run has no workflow/session — derive the project
            # from its charter version instead (still project-scoped, the §10
            # multi-tenant guardrail holds).
            if self.workflow_id is not None:
                project_id, scope = self.workflow.project_id, self.session_id
            elif self.charter_version_id is not None:
                project_id, scope = self.charter_version.charter.project_id, "autonomous"
            else:
                project_id, scope = "unknown", "unknown"
            self.langgraph_thread_id = f"{project_id}:{scope}:{self.pk}"
            super().save(update_fields=["langgraph_thread_id"])


class WorkflowNodeRun(models.Model):
    """One row per node execution within a `WorkflowRun` — per loop
    iteration too, not just per node.
    Populated by the same LangGraph event listener as `WorkflowRun`, for
    audit/run-history only — never read by the engine itself to decide what
    runs next (that's LangGraph's own checkpointed state, not this table).
    """

    class Status(models.TextChoices):
        RUNNING = "running", "Running"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"

    run = models.ForeignKey(WorkflowRun, on_delete=models.CASCADE, related_name="node_runs")
    # Not a FK to WorkflowNode — same reasoning as
    # AgentChatMessageGetAnswer.node_id already established: a graph save
    # deletes and recreates every node, reassigning ids, so this row (a
    # historical execution record) resolves its node by label, not id.
    node_label = models.CharField(max_length=255, blank=True, default="")
    node_type = models.CharField(max_length=40)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.RUNNING)
    # Which iteration of an enclosing ForEach, if any — null outside a loop,
    # same convention AgentChatMessageGetAnswer/AgentChatMessageExecuteQuery
    # already use for their own loop_index.
    loop_index = models.IntegerField(null=True, blank=True)
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    error_message = models.TextField(blank=True, default="")
    # An autonomous action's result (N2) — for a graph run this stays null (its
    # outputs live in the AgentChatMessage* caches, keyed by message); an
    # autonomous run has no message, so each step's result is recorded here.
    output = models.JSONField(null=True, blank=True)

    def __str__(self):
        label = self.node_label or self.node_type
        return f"{label} ({self.status}) — run {self.run_id}"
