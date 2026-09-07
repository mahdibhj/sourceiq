from django.conf import settings
from django.db import models

from apps.agents_studio.models import WorkflowDefinition
from apps.datasources.models import DataSource
from apps.projects.models import Project


def agent_chat_attachment_upload_path(instance, filename):
    return f"agent-chat-attachments/session_{instance.message.session_id}/{filename}"


class AgentChatSession(models.Model):
    """One 'Agents Workspace' conversation — a user chatting with an "Agent"
    (a WorkflowDefinition whose Prompt trigger's Type is Explore Data Source,
    see AGENT_BUILDER.md) against one DataSource. Sending a message
    persists it and dispatches the workflow run through the LangGraph engine
    (`agents_runtime`)."""

    class EngineVersion(models.TextChoices):
        # Historical flag: every session runs LANGGRAPH, and nothing
        # dispatches on this field any more. Kept (defaulting to LANGGRAPH,
        # existing rows migrated) only until the column itself is dropped;
        # LEGACY remains a valid choice value purely so old rows/migrations
        # stay loadable.
        LEGACY = "legacy", "Legacy (get_answer_runner)"
        LANGGRAPH = "langgraph", "LangGraph (agents_runtime)"

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="agent_chat_sessions")
    workflow = models.ForeignKey(WorkflowDefinition, on_delete=models.CASCADE, related_name="chat_sessions")
    datasource = models.ForeignKey(DataSource, on_delete=models.CASCADE, related_name="agent_chat_sessions")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="agent_chat_sessions"
    )
    engine_version = models.CharField(max_length=20, choices=EngineVersion.choices, default=EngineVersion.LANGGRAPH)
    # A Studio "Test Run" session —
    # used to run an agent from the canvas and watch the live trace, without
    # polluting the user's real chat history. One reusable test session per
    # (user, workflow, datasource); excluded from the Agents Workspace session
    # list.
    is_test = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    # Bumped explicitly (not just via auto_now) whenever a message is added —
    # see AgentChatMessageView — so the session list's "most recently active
    # first" ordering reflects conversation activity, not just session
    # creation.
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]

    def __str__(self):
        return f"{self.workflow.name} / {self.datasource.name}"


class AgentChatMessage(models.Model):
    class Role(models.TextChoices):
        USER = "user", "User"
        ASSISTANT = "assistant", "Assistant"

    class Status(models.TextChoices):
        # Every user message, and an assistant reply whose content is
        # already settled — either the old fixed placeholder (no
        # determinable "final step", see chat_replies.find_final_get_answer_node)
        # or a real workflow result that already landed.
        FINAL = "final", "Final"
        # An assistant reply created for a workflow whose "final step" — the
        # one top-level Get Answer node with no outgoing edges, i.e. nothing
        # else runs after it — is still being resolved by the Celery task
        # dispatched alongside this message. `content` is blank while this status holds; the
        # Executor/chat screen show a "thinking" indicator instead of
        # rendering it, and poll (`useChatSession`'s refetchInterval) until
        # agents_runtime.chat_reply.run_workflow_for_message flips this row to
        # FINAL with the real (or gracefully-failed) result as `content`.
        PENDING_WORKFLOW_RESULT = "pending_workflow_result", "Pending workflow result"
        # An assistant reply whose run PAUSED at an interrupt() waiting on the
        # chat user (an `ask_user` node — or a `project_intervention` a reviewer
        # answers; see docs/AGENTS_ENGINE.md). `pending_interrupt`
        # below carries what to ask (question + choices + run id); the chat screen
        # renders an answer control, and posting the answer resumes the run (which
        # then flips this back to PENDING_WORKFLOW_RESULT, or FINAL once it
        # completes). Surfaced over the existing REST polling — no WebSocket
        # needed for the interaction itself (that's a real-time enhancement).
        PENDING_USER_INPUT = "pending_user_input", "Pending user input"

    session = models.ForeignKey(AgentChatSession, on_delete=models.CASCADE, related_name="messages")
    role = models.CharField(max_length=10, choices=Role.choices)
    # Blank allowed — a user message can be attachment-only, and so can an
    # assistant reply still awaiting its workflow's final result (Status
    # .PENDING_WORKFLOW_RESULT above).
    content = models.TextField(blank=True, default="")
    status = models.CharField(max_length=30, choices=Status.choices, default=Status.FINAL)
    # A short, human-readable label of whatever the run is currently doing
    # for this reply, so the chat shows real progress rather than animated
    # dots — e.g. "Running “Extract Line Items”…" or "Preparing the final
    # answer…". Only meaningful while status is PENDING_WORKFLOW_RESULT;
    # updated in place (never appended/history-kept) as the run progresses
    # through phases, polled the same way `content` itself already is
    # (useChatSession's refetchInterval). Blank for every other message —
    # a user message, or an assistant reply that was never dispatched to
    # the real run engine at all (the old fixed-placeholder shape).
    current_step = models.CharField(max_length=200, blank=True, default="")
    # What a paused run is asking the chat user — the ask_user
    # node's own interrupt() payload (`node_label`, `question`, `answer_mode`,
    # `choices`) plus the `run_id` to resume. Only set while status is
    # PENDING_USER_INPUT; cleared (back to null) once the user answers. `null`
    # for every other message.
    pending_interrupt = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]

    def __str__(self):
        return f"{self.role}: {self.content[:40]}"


class AgentChatAttachment(models.Model):
    """A file attached to a chat message, stored alongside it and exposed to
    the agent engine's document inputs."""

    message = models.ForeignKey(AgentChatMessage, on_delete=models.CASCADE, related_name="attachments")
    file = models.FileField(upload_to=agent_chat_attachment_upload_path)
    original_filename = models.CharField(max_length=255)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.original_filename


class AgentChatMessageGetAnswer(models.Model):
    """The result of actually running one `get_answer` node's Prompt Builder
    against the LLM for one specific user message (real, non-preview
    execution).
    Triggered automatically right when the triggering user message is sent
    (`agents_runtime.chat_reply.run_workflow_for_message`), once per `get_answer`
    node found in the workflow's current graph, and cached here — reopening
    the execution view later shows this same result rather than re-calling
    the LLM (a real, billed call) on every view.

    `node_id` is a plain int, not a FK to WorkflowNode: `WorkflowGraphView.put`
    deletes and recreates every node on every graph save, so a node's real id
    is only guaranteed stable *between* saves, not forever — a workflow
    edited after this message was sent can leave `node_id` pointing at a row
    that no longer exists. That's treated the same way the execution view
    already treats a Prompt Builder "workflow_input" step's dangling
    reference: gracefully ("not computed for this node"), not as a crash."""

    message = models.ForeignKey(AgentChatMessage, on_delete=models.CASCADE, related_name="get_answer_results")
    node_id = models.IntegerField()
    # Which loop iteration this result is for (per-iteration Get Answer
    # execution). Null for a `get_answer` node that isn't nested inside a
    # ForEach — runs exactly once per message. A `get_answer` node nested
    # directly inside a ForEach (parent_node, possibly through Group
    # containers — see chat_replies._enclosing_for_each) runs once per real,
    # resolved loop item instead of once per message (the engine's fan-out),
    # each iteration getting its own row here — mirrors
    # `WorkflowNodeRun.loop_index`'s same-named, same-purpose field.
    loop_index = models.IntegerField(null=True, blank=True)
    prompt = models.TextField()
    answer = models.JSONField(null=True, blank=True)
    # Set instead of `answer` if the LLM call failed (e.g. no active
    # provider configured) — surfaced as-is in the execution view rather than
    # silently discarded, same as every other LLMError surfaced in this app.
    error = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("message", "node_id", "loop_index")

    def __str__(self):
        return f"get_answer node {self.node_id} for message {self.message_id}"


class AgentChatMessageExecuteQuery(models.Model):
    """The result of actually running one `execute_query` node's "Query
    Content" against the session's own Trigger Prompt datasource, for one
    specific user message (real, non-preview execution).
    Triggered automatically alongside Get Answer execution
    (`agents_runtime.chat_reply.run_workflow_for_message`), once per `execute_query`
    node found in the workflow's current graph (or once per real loop item
    for one nested inside a ForEach — same real per-iteration shape
    `AgentChatMessageGetAnswer.loop_index` already established), and cached
    here — reopening the execution view later shows this same result rather
    than re-running the query (a real query against a real client database)
    on every view.

    Reuses `apps.datasources.connectors.run_read_only_query`'s exact
    guardrails (single read-only SELECT/WITH statement only, row-capped,
    timeout-bounded) — the same primitive SQL Dev's own query preview already
    calls (`apps.sqldev.preview.run_preview`) — rather than a new execution
    path, since "Query Content" can be LLM-produced (a linked Get Answer
    node's Response Value) and therefore isn't guaranteed to be safe or even
    valid SQL by construction.

    `node_id` is a plain int, not a FK to WorkflowNode — same reasoning as
    `AgentChatMessageGetAnswer.node_id`'s own docstring (`WorkflowGraphView.put`
    reassigns real ids on every graph save)."""

    message = models.ForeignKey(AgentChatMessage, on_delete=models.CASCADE, related_name="execute_query_results")
    node_id = models.IntegerField()
    # Same meaning as AgentChatMessageGetAnswer.loop_index — null for an
    # execute_query node not nested inside a ForEach (runs once per message);
    # one row per real loop item for one nested directly inside a ForEach.
    loop_index = models.IntegerField(null=True, blank=True)
    # The actual resolved SQL text that was run (or attempted) — Manual text
    # as typed, or the linked Get Answer node's real Response Value for this
    # message/iteration, never the Studio's static sample snapshot.
    query = models.TextField()
    # run_read_only_query's own return shape verbatim:
    # {"columns": [...], "rows": [[...], ...], "row_count": N, "truncated": bool}.
    result = models.JSONField(null=True, blank=True)
    # Set instead of `result` if the query failed — an UnsafeQueryError (bad/
    # disallowed SQL) or a real driver exception (connection/execution
    # failure) — surfaced as-is, same graceful-error posture every other real
    # execution feature in this app already takes.
    error = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("message", "node_id", "loop_index")

    def __str__(self):
        return f"execute_query node {self.node_id} for message {self.message_id}"
