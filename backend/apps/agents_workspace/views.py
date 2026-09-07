from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import mixins, status, viewsets
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.agents_studio.models import WorkflowDefinition, WorkflowEdge, WorkflowNode
from apps.authz.enums import Action, Module
from apps.authz.permissions import HasModulePermission
from apps.projects.models import Project

from .chat_replies import find_final_get_answer_node
from .models import (
    AgentChatAttachment,
    AgentChatMessage,
    AgentChatMessageExecuteQuery,
    AgentChatMessageGetAnswer,
    AgentChatSession,
)
from .serializers import (
    AgentChatMessageSerializer,
    AgentChatSessionCreateSerializer,
    AgentChatSessionDetailSerializer,
    AgentChatSessionListSerializer,
    AgentListItemSerializer,
)
from .tasks import run_get_answers_for_message_task


class ProjectScopedMixin:
    def get_project(self):
        if not hasattr(self, "_project"):
            self._project = get_object_or_404(Project, pk=self.kwargs["project_id"])
        return self._project


class SessionScopedMixin:
    def get_session(self):
        if not hasattr(self, "_session"):
            self._session = get_object_or_404(
                AgentChatSession.objects.select_related("project", "workflow", "datasource").prefetch_related(
                    "messages__attachments"
                ),
                pk=self.kwargs["pk"],
            )
        return self._session

    def get_project(self):
        return self.get_session().project


def _agent_queryset(project):
    """Workflows eligible as an "Agent" in Agents Workspace: active status, with a Prompt trigger whose Type is
    Explore Data Source (`config.trigger_type`, the "Type" dropdown added to
    `prompt` nodes — AGENT_BUILDER.md).

    A Prompt node with no `trigger_type` at all counts as Explore Data Source
    too, not just an exact match on the string: the inspector already shows
    Explore Data Source as that dropdown's displayed default, and Prompt nodes
    placed before `defaultConfigForNewNode` started baking that default into
    `config` (or never re-saved since) still have `config == {}`. Without this,
    those legitimately-active, Prompt-having workflows silently never showed up
    as Agents — real bug, not hypothetical, hit by the user testing this
    feature.

    **Also includes every Status.LEGACY workflow, regardless of which
    project (or organization) owns it** — a
    superuser-only status meaning "a platform-wide default agent," visible
    and usable from every project by design, not just the one it was built
    in. Same Prompt-trigger-type requirement applies to a Legacy workflow as
    to an in-project Active one — Legacy widens *which projects* can see it,
    not what makes something eligible as an Agent to begin with."""
    trigger_is_explore_data_source = Q(nodes__node_type=WorkflowNode.NodeType.PROMPT) & (
        Q(nodes__config__trigger_type="explore_data_source") | Q(nodes__config__trigger_type__isnull=True)
    )
    return (
        WorkflowDefinition.objects.filter(
            Q(project=project, status=WorkflowDefinition.Status.ACTIVE) | Q(status=WorkflowDefinition.Status.LEGACY)
        )
        .filter(trigger_is_explore_data_source)
        .distinct()
    )


class AgentListView(ProjectScopedMixin, APIView):
    """Read-only list backing the workspace's Agent dropdown."""

    permission_classes = (HasModulePermission(Module.AGENTS_WORKSPACE),)

    def get(self, request, *args, **kwargs):
        agents = _agent_queryset(self.get_project()).order_by("name")
        return Response(AgentListItemSerializer(agents, many=True).data)


class AgentChatSessionsViewSet(ProjectScopedMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    """List + create for chat sessions within a project. Create is a custom
    override (not perform_create) because it needs to validate the chosen
    workflow/datasource both belong to this project *and* that the workflow
    still qualifies as an Agent — the dropdown already filters to this, but a
    session-create request is the one path that must never trust the client
    to have re-checked that between listing and submitting."""

    permission_classes = (HasModulePermission(Module.AGENTS_WORKSPACE),)
    serializer_class = AgentChatSessionListSerializer
    pagination_class = None

    def get_queryset(self):
        # Studio Test Run sessions (is_test) are hidden from the workspace list.
        return (
            AgentChatSession.objects.filter(project=self.get_project(), is_test=False)
            .select_related("workflow", "datasource")
        )

    def create(self, request, *args, **kwargs):
        input_serializer = AgentChatSessionCreateSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        project = self.get_project()
        workflow = input_serializer.validated_data["workflow"]
        datasource = input_serializer.validated_data["datasource"]

        # Datasource must always belong to this project — Legacy doesn't
        # relax that, only the *workflow*'s own project can differ (below).
        if datasource.project_id != project.id:
            return Response(
                {"detail": "The Data Source must belong to this project."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        # A Legacy workflow is explicitly usable
        # from any project in any org — only a non-Legacy workflow still has
        # to belong to this exact project. `_agent_queryset` below is the
        # real authority on eligibility either way; this is just the cheap
        # early rejection for the common "picked someone else's non-Legacy
        # workflow" mistake, same as before Legacy existed.
        if workflow.project_id != project.id and workflow.status != WorkflowDefinition.Status.LEGACY:
            return Response(
                {"detail": "The Agent must belong to this project, or be a Legacy agent."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not _agent_queryset(project).filter(pk=workflow.pk).exists():
            return Response(
                {
                    "detail": "This workflow isn't a valid Agent — it must be active with a Prompt trigger "
                    "whose Type is Explore Data Source."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Every session runs the LangGraph engine; `engine_version` is set explicitly
        # here only so the field carries a truthful value until it's dropped.
        session = AgentChatSession.objects.create(
            project=project, workflow=workflow, datasource=datasource, created_by=request.user,
            engine_version=AgentChatSession.EngineVersion.LANGGRAPH,
        )
        return Response(AgentChatSessionDetailSerializer(session).data, status=status.HTTP_201_CREATED)


class AgentChatSessionDetailViewSet(
    SessionScopedMixin, mixins.RetrieveModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet
):
    serializer_class = AgentChatSessionDetailSerializer
    permission_classes = (HasModulePermission(Module.AGENTS_WORKSPACE),)

    def get_queryset(self):
        return AgentChatSession.objects.all()

    def get_object(self):
        obj = self.get_session()
        self.check_object_permissions(self.request, obj)
        return obj


class AgentChatMessageView(SessionScopedMixin, APIView):
    """POST-only: appends a user message (optionally with file attachments)
    and an assistant reply. Every `get_answer` node in the Agent's workflow
    actually runs against the LLM — see `agents_runtime.chat_reply`. Its
    results are
    cached, not part of this response; the execution view reads them via
    `GetAnswerResultView`.

    **The assistant reply is the workflow's real "final step" result when
    the graph has one** — `find_final_get_answer_node`
    (`chat_replies.py`) identifies the workflow's single unambiguous
    final Get Answer node up front, synchronously, purely from graph shape
    (cheap — no LLM call). When one exists, the assistant reply is created
    blank with `Status.PENDING_WORKFLOW_RESULT` (the chat screen shows a
    "thinking" indicator instead of rendering it) and its real content gets
    filled in later, once the dispatched Celery task actually finishes
    running that node (see `chat_replies._finalize_chat_reply`). Otherwise
    (zero or several candidate final nodes — an ambiguous shape) the reply
    stays the fixed placeholder text, `Status.FINAL` immediately.

    **Dispatched to Celery, not called synchronously** — per-iteration
    fan-out execution means a single ForEach with several real items makes
    several sequential LLM calls per message; running that in-request could
    exceed gunicorn's worker timeout and kill the whole request outright
    ("Request failed"). `run_get_answers_for_message_task`
    (same `@shared_task` pattern `apps.kpis.tasks.extract_kpis` already uses
    for its own real LLM work) decouples message-send from Get Answer
    completion entirely — this response returns as soon as the message and
    reply are persisted."""

    permission_classes = (HasModulePermission(Module.AGENTS_WORKSPACE),)
    # Posting a message runs the agent: tokens, tools, and possibly SQL
    # against the client's database. The one endpoint in this module whose
    # verb matters most.
    required_action = Action.RUN
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request, *args, **kwargs):
        session = self.get_session()
        content = (request.data.get("content") or "").strip()
        files = request.FILES.getlist("files")
        if not content and not files:
            return Response(
                {"detail": "A message needs text or at least one attachment."}, status=status.HTTP_400_BAD_REQUEST
            )

        user_message = AgentChatMessage.objects.create(
            session=session, role=AgentChatMessage.Role.USER, content=content
        )
        for uploaded_file in files:
            AgentChatAttachment.objects.create(
                message=user_message, file=uploaded_file, original_filename=uploaded_file.name
            )

        nodes = list(WorkflowNode.objects.filter(workflow=session.workflow))
        nodes_by_id = {n.id: n for n in nodes}
        get_answer_nodes = [n for n in nodes if n.node_type == WorkflowNode.NodeType.GET_ANSWER]
        edges = list(WorkflowEdge.objects.filter(workflow=session.workflow))
        final_node = find_final_get_answer_node(get_answer_nodes, edges, nodes_by_id)

        if final_node is not None:
            assistant_message = AgentChatMessage.objects.create(
                session=session,
                role=AgentChatMessage.Role.ASSISTANT,
                content="",
                status=AgentChatMessage.Status.PENDING_WORKFLOW_RESULT,
            )
        else:
            assistant_message = AgentChatMessage.objects.create(
                session=session,
                role=AgentChatMessage.Role.ASSISTANT,
                content=(
                    "This agent has no single final Get Answer step, so it doesn't produce a chat reply. "
                    "Add one in Agents Studio to get answers here."
                ),
            )

        run_get_answers_for_message_task.delay(session.id, user_message.id, assistant_message.id)

        # auto_now still applies with an explicit update_fields save — this
        # is what makes the session list's ordering reflect the most
        # recently *active* conversation, not just its creation time.
        session.save(update_fields=["updated_at"])

        return Response(
            {
                "user_message": AgentChatMessageSerializer(user_message).data,
                "assistant_message": AgentChatMessageSerializer(assistant_message).data,
            },
            status=status.HTTP_201_CREATED,
        )


class AgentChatAnswerView(SessionScopedMixin, APIView):
    """POST-only: the chat user's answer to a paused run (an `ask_user` node's
    interrupt(), see docs/AGENTS_ENGINE.md). Validates the run
    belongs to this session and is genuinely `paused`, then dispatches the
    resume to Celery — the run continues with the answer, and the assistant
    reply (flipped back to "thinking" here for immediate UI feedback) fills in
    once it completes. Surfaced over the existing REST polling, no WebSocket
    needed for the interaction itself."""

    permission_classes = (HasModulePermission(Module.AGENTS_WORKSPACE),)
    # Answering a pending question resumes the same run.
    required_action = Action.RUN

    def post(self, request, *args, **kwargs):
        from apps.agents_realtime.tasks import resume_workflow_task
        from apps.agents_runtime.models import WorkflowRun

        session = self.get_session()
        run_id = request.data.get("run_id")
        answer = request.data.get("answer")
        run = WorkflowRun.objects.filter(pk=run_id, session=session).first()
        if run is None:
            return Response({"detail": "No such run for this session."}, status=status.HTTP_404_NOT_FOUND)
        if run.status != WorkflowRun.Status.PAUSED:
            return Response({"detail": "This run isn't waiting for an answer."}, status=status.HTTP_409_CONFLICT)

        resume_workflow_task.delay(run.id, {"answer": answer})
        return Response(status=status.HTTP_202_ACCEPTED)


class GetAnswerResultView(SessionScopedMixin, APIView):
    """Read-only: the cached prompt+answer for one `get_answer` node, for one
    message — computed once, automatically, when that message was sent
    (`AgentChatMessageView.post`). Never triggers a new LLM call itself; a
    404 here just means this node/iteration hasn't been run for this message
    (e.g. it was empty at send time, its ForEach's Loop Items never
    resolved, or the workflow was edited/resaved since — `node_id` isn't a
    stable FK across a graph save, see `AgentChatMessageGetAnswer`'s
    docstring).

    An optional `?loop_index=` query param (per-iteration Get Answer
    execution) selects one specific loop iteration's
    cached result for a node nested inside a ForEach; omitted (the default,
    and every pre-existing caller) means "the non-looped result"
    (`loop_index IS NULL`) — unchanged behavior for a `get_answer` node that
    isn't nested in a loop at all. A looped node has no such row (the engine
    never writes `loop_index=None` for a nested node), so this still 404s
    for it exactly as it would for any other "hasn't run" case, rather than needing special handling."""

    permission_classes = (HasModulePermission(Module.AGENTS_WORKSPACE),)

    def get(self, request, *args, **kwargs):
        session = self.get_session()
        loop_index_param = request.query_params.get("loop_index")
        loop_index = int(loop_index_param) if loop_index_param is not None else None
        result = get_object_or_404(
            AgentChatMessageGetAnswer,
            message__session=session,
            message_id=self.kwargs["message_id"],
            node_id=self.kwargs["node_id"],
            loop_index=loop_index,
        )
        return Response({"prompt": result.prompt, "answer": result.answer, "error": result.error, "loop_index": result.loop_index})


class ExecuteQueryResultView(SessionScopedMixin, APIView):
    """Read-only: the cached query+result for one `execute_query` node, for
    one message — same shape and same posture as
    `GetAnswerResultView` above, just for Execute Query's own cached model.
    Never re-runs the query itself; a 404 here just means this node/iteration
    hasn't run for this message yet (unresolved Query Content, its ForEach's
    Loop Items never resolved, or the workflow was edited/resaved since).
    Same optional `?loop_index=` query param, same default (omitted means the
    non-looped result)."""

    permission_classes = (HasModulePermission(Module.AGENTS_WORKSPACE),)

    def get(self, request, *args, **kwargs):
        session = self.get_session()
        loop_index_param = request.query_params.get("loop_index")
        loop_index = int(loop_index_param) if loop_index_param is not None else None
        result = get_object_or_404(
            AgentChatMessageExecuteQuery,
            message__session=session,
            message_id=self.kwargs["message_id"],
            node_id=self.kwargs["node_id"],
            loop_index=loop_index,
        )
        return Response(
            {"query": result.query, "result": result.result, "error": result.error, "loop_index": result.loop_index}
        )
