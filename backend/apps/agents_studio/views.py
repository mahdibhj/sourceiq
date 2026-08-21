from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import APIException
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authz.enums import Action, Module
from apps.authz.permissions import HasModulePermission
from apps.llm.client import LLMError
from apps.projects.models import Project

from .config_suggester import suggest_answer_structure, suggest_node_config
from .graph_ops import apply_graph, build_snapshot, clone_workflow_into
from .graph_rules import validate_graph_shapes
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
from .permissions import HasModulePermissionOrLegacyRead
from .serializers import (
    AgentCharterEvalCaseSerializer,
    AgentCharterSerializer,
    AgentCharterVersionSerializer,
    AgentTestCaseSerializer,
    WorkflowDefinitionSerializer,
    WorkflowDefinitionVersionDetailSerializer,
    WorkflowDefinitionVersionSerializer,
    WorkflowGraphSaveSerializer,
    WorkflowGraphSerializer,
    WorkflowGraphValidateSerializer,
    WorkflowNodeAnswerStructureSuggestionRequestSerializer,
    WorkflowNodeConfigSuggestionRequestSerializer,
    WorkflowSecretSerializer,
)


class WorkflowDeleteConflict(APIException):
    """Surfaced when deleting a workflow hits a foreign-key constraint DRF's
    default exception handling doesn't recognize (`IntegrityError` isn't an
    `APIException`/`Http404`/`PermissionDenied`, so it otherwise falls
    through to Django's raw 500 page instead of the `{"detail": ...}` JSON
    every other error path in this API returns — see WorkflowDefinitionDetailViewSet
    .perform_destroy. A non-cascading FK from an orphaned table (e.g. one
    pointing at AgentChatMessage) is the typical cause, which is why this needs
    a real message, not "Request failed."."""

    status_code = status.HTTP_409_CONFLICT
    default_detail = "Couldn't delete this agent — some of its data couldn't be removed. Contact support if this persists."
    default_code = "delete_conflict"


class ProjectScopedMixin:
    def get_project(self):
        if not hasattr(self, "_project"):
            self._project = get_object_or_404(Project, pk=self.kwargs["project_id"])
        return self._project


class WorkflowScopedMixin:
    def get_workflow(self):
        if not hasattr(self, "_workflow"):
            self._workflow = get_object_or_404(
                WorkflowDefinition.objects.select_related("project").prefetch_related("nodes", "edges"),
                pk=self.kwargs["pk"],
            )
        return self._workflow

    def get_project(self):
        return self.get_workflow().project


class WorkflowDefinitionsViewSet(ProjectScopedMixin, mixins.ListModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet):
    permission_classes = (HasModulePermission(Module.AGENTS_STUDIO),)
    serializer_class = WorkflowDefinitionSerializer
    pagination_class = None

    def get_queryset(self):
        return WorkflowDefinition.objects.filter(project=self.get_project()).order_by("-updated_at")

    def perform_create(self, serializer):
        serializer.save(project=self.get_project(), created_by=self.request.user)


class WorkflowDefinitionDetailViewSet(
    WorkflowScopedMixin, mixins.RetrieveModelMixin, mixins.UpdateModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet
):
    serializer_class = WorkflowDefinitionSerializer
    permission_classes = (HasModulePermission(Module.AGENTS_STUDIO),)

    def get_queryset(self):
        return WorkflowDefinition.objects.all()

    def get_object(self):
        obj = self.get_workflow()
        self.check_object_permissions(self.request, obj)
        return obj

    def perform_destroy(self, instance):
        # The `.atomic()` here is deliberate, not incidental — it gives
        # Postgres a savepoint to roll back to on IntegrityError, so the
        # request's own transaction is still usable afterward and DRF can
        # render a normal JSON error response instead of a second failure
        # on top of the first.
        try:
            with transaction.atomic():
                instance.delete()
        except IntegrityError:
            raise WorkflowDeleteConflict()


class WorkflowGraphView(WorkflowScopedMixin, APIView):
    """GET returns the current graph with real ids. PUT is a DAG-validated
    full replace — no execution here,
    just persisting a graph a human is allowed to save.

    Permission is HasModulePermissionOrLegacyRead, not the plain HasModulePermission
    every other view in this module uses — a GET
    against a Status.LEGACY workflow needs to work from Agents Workspace's
    execution view even when the requester isn't a member of the owning
    org, since a Legacy agent is usable from any project in any org. PUT
    (saving edits) stays fully gated by that same org's own manage roles,
    Legacy or not — see permissions.py's own docstring."""

    permission_classes = (HasModulePermissionOrLegacyRead(Module.AGENTS_STUDIO),)

    def get(self, request, *args, **kwargs):
        return Response(WorkflowGraphSerializer(self.get_workflow()).data)

    def put(self, request, *args, **kwargs):
        workflow = self.get_workflow()
        # Context carries the workflow so call_agent validation can
        # scope target lookups to its project and detect cross-workflow cycles.
        serializer = WorkflowGraphSaveSerializer(data=request.data, context={"workflow": workflow})
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            apply_graph(
                workflow,
                serializer.validated_data["nodes"],
                serializer.validated_data.get("edges", []),
            )

        # Re-fetched rather than relying on cache-invalidation semantics of
        # refresh_from_db() for prefetched reverse relations — this object's
        # nodes/edges managers were prefetched before the delete-and-recreate
        # above, so a plain refresh could still serve the stale prefetch.
        workflow = WorkflowDefinition.objects.prefetch_related("nodes", "edges").get(pk=workflow.pk)
        data = WorkflowGraphSerializer(workflow).data
        return Response(data, status=status.HTTP_200_OK)


class WorkflowGraphValidateView(WorkflowScopedMixin, APIView):
    """Live graph validation — the
    Studio POSTs the *current* (possibly unsaved, in-progress) graph and gets
    back the list of structural problems the LangGraph compiler would reject at
    run time, **without persisting anything**. Warn-not-block: these never
    prevent a save; they drive the Studio's warnings panel so a user sees "this
    won't run yet: X" before wasting a run.

    Same manage-role gate as saving — validating an in-progress edit is part of
    authoring, not a public read."""

    permission_classes = (HasModulePermission(Module.AGENTS_STUDIO),)
    # Compiles the graph and reports errors; writes nothing. An execution,
    # which is why it is neither `edit` nor plain `view`.
    required_action = Action.RUN

    def post(self, request, *args, **kwargs):
        self.get_workflow()  # 404s for an unknown workflow; scopes the permission
        serializer = WorkflowGraphValidateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        problems = validate_graph_shapes(
            serializer.validated_data["nodes"], serializer.validated_data["edges"]
        )
        return Response(
            {"problems": [
                {"code": p.code, "message": p.message, "node_client_id": p.node_client_id}
                for p in problems
            ]},
            status=status.HTTP_200_OK,
        )


class WorkflowTestRunView(WorkflowScopedMixin, APIView):
    """Studio « Test Run » — run the
    workflow's *currently saved* graph against a sample input, from the canvas,
    and watch it live. Runs through the exact same path as a real chat message
    (the LangGraph engine via `run_get_answers_for_message_task`), on a
    dedicated **test session** (`is_test`, hidden from the workspace list) so it
    never pollutes the user's real chat history. Returns the session/message ids
    the Studio uses to open the session's realtime socket and, on completion,
    fetch the trace (WorkflowRunTraceView)."""

    permission_classes = (HasModulePermission(Module.AGENTS_STUDIO),)
    # Executes the workflow — tokens, tools, outbound calls.
    required_action = Action.RUN

    def post(self, request, *args, **kwargs):
        from apps.agents_workspace.chat_replies import find_final_get_answer_node
        from apps.agents_workspace.models import AgentChatMessage, AgentChatSession
        from apps.agents_workspace.tasks import run_get_answers_for_message_task
        from apps.datasources.models import DataSource

        workflow = self.get_workflow()
        input_text = (request.data.get("input") or "").strip()
        if not input_text:
            return Response({"detail": "Provide a sample input to test with."}, status=status.HTTP_400_BAD_REQUEST)
        datasource = DataSource.objects.filter(pk=request.data.get("datasource_id"), project=workflow.project).first()
        if datasource is None:
            return Response(
                {"detail": "Pick a data source in this project to test against."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not WorkflowNode.objects.filter(workflow=workflow).exists():
            return Response(
                {"detail": "Save the workflow before running a test."}, status=status.HTTP_400_BAD_REQUEST
            )

        # One reusable test session per (user, workflow, datasource).
        session, _created = AgentChatSession.objects.get_or_create(
            workflow=workflow, created_by=request.user, datasource=datasource, is_test=True,
            defaults={"project": workflow.project},
        )
        user_message = AgentChatMessage.objects.create(
            session=session, role=AgentChatMessage.Role.USER, content=input_text
        )
        nodes = list(WorkflowNode.objects.filter(workflow=workflow))
        edges = list(WorkflowEdge.objects.filter(workflow=workflow))
        get_answer_nodes = [n for n in nodes if n.node_type == WorkflowNode.NodeType.GET_ANSWER]
        final_node = find_final_get_answer_node(get_answer_nodes, edges, {n.id: n for n in nodes})
        assistant_message = AgentChatMessage.objects.create(
            session=session, role=AgentChatMessage.Role.ASSISTANT, content="",
            status=(
                AgentChatMessage.Status.PENDING_WORKFLOW_RESULT if final_node is not None
                else AgentChatMessage.Status.FINAL
            ),
        )
        run_get_answers_for_message_task.delay(session.id, user_message.id, assistant_message.id)
        return Response(
            {
                "session_id": session.id,
                "message_id": user_message.id,
                "assistant_message_id": assistant_message.id,
            },
            status=status.HTTP_201_CREATED,
        )


class WorkflowRunsView(WorkflowScopedMixin, APIView):
    """Per-agent observability — the
    recent runs of this workflow with their status, timing and size, plus a
    status summary. Drills down to a run's full trace (WorkflowRunTraceView).
    Reads the run tables that already exist (`WorkflowRun`/`WorkflowNodeRun`);
    it's the screen those tables were built for."""

    permission_classes = (HasModulePermission(Module.AGENTS_STUDIO),)
    RECENT_LIMIT = 50

    def get(self, request, *args, **kwargs):
        from django.db.models import Count

        from apps.agents_runtime.models import WorkflowRun

        workflow = self.get_workflow()
        base = WorkflowRun.objects.filter(workflow=workflow)

        summary = {"total": base.count()}
        for row in base.values("status").annotate(n=Count("id")):
            summary[row["status"]] = row["n"]

        runs = (
            base.select_related("session")
            .annotate(node_count=Count("node_runs"))
            .order_by("-id")[: self.RECENT_LIMIT]
        )
        from apps.agents_runtime.costs import agent_spend, run_spend_map

        runs = list(runs)
        per_run_spend = run_spend_map([run.id for run in runs])
        runs_data = []
        for run in runs:
            duration = (
                (run.finished_at - run.started_at).total_seconds()
                if run.finished_at and run.started_at
                else None
            )
            spend = per_run_spend.get(run.id, {})
            runs_data.append({
                "id": run.id,
                "status": run.status,
                "started_at": run.started_at,
                "finished_at": run.finished_at,
                "duration_seconds": round(duration, 2) if duration is not None else None,
                "is_test": run.session.is_test,
                "node_count": run.node_count,
                "total_tokens": spend.get("total_tokens", 0),
                "estimated_cost_usd": spend.get("estimated_cost_usd", 0.0),
            })

        return Response({"summary": summary, "runs": runs_data, "spend": agent_spend(workflow)})


class WorkflowRunCancelView(WorkflowScopedMixin, APIView):
    """Kill switch (AUTONOMOUS_AGENT.md) — a human stops a run. v1 cancels a
    **paused** run (one waiting on an interrupt() that the operator abandons):
    the resume path already refuses any non-PAUSED run
    (`agents_realtime.tasks.resume_workflow_task`, `AgentChatAnswerView`), so
    flipping it to CANCELLED reliably prevents a later resume. Cancelling a run
    that's *actively executing* needs the cooperative-cancel checks of the N2
    reasoning loop — out of scope here, returned as a 409 rather than a
    misleading 'cancelled' that keeps running."""

    permission_classes = (HasModulePermission(Module.AGENTS_STUDIO),)
    # Controlling a live execution is part of running it, not of editing
    # the workflow's definition.
    required_action = Action.RUN

    def post(self, request, *args, **kwargs):
        from django.utils import timezone

        from apps.agents_runtime.models import WorkflowRun
        from apps.agents_workspace.models import AgentChatMessage

        workflow = self.get_workflow()
        run = get_object_or_404(WorkflowRun, pk=self.kwargs["run_id"], workflow=workflow)
        if run.status != WorkflowRun.Status.PAUSED:
            return Response(
                {"detail": "Only a paused run can be cancelled.", "code": "not_cancellable"},
                status=status.HTTP_409_CONFLICT,
            )

        run.status = WorkflowRun.Status.CANCELLED
        run.finished_at = timezone.now()
        run.save(update_fields=["status", "finished_at"])

        # Finalize the dangling chat reply so the conversation stops waiting.
        message = run.message
        if message is not None and message.status in (
            AgentChatMessage.Status.PENDING_USER_INPUT,
            AgentChatMessage.Status.PENDING_WORKFLOW_RESULT,
        ):
            message.status = AgentChatMessage.Status.FINAL
            message.content = message.content or "This run was cancelled."
            message.pending_interrupt = None
            message.save(update_fields=["status", "content", "pending_interrupt"])

        return Response({"id": run.id, "status": run.status})


class WorkflowRunTraceView(WorkflowScopedMixin, APIView):
    """The trace of one run — per node execution (and per ForEach
    iteration): status, timing, error, and — for a Get Answer / Execute Query —
    the real prompt/answer/query/result from its cache row."""

    permission_classes = (HasModulePermission(Module.AGENTS_STUDIO),)

    def get(self, request, *args, **kwargs):
        from apps.agents_runtime.models import WorkflowRun
        from apps.agents_workspace.models import AgentChatMessageExecuteQuery, AgentChatMessageGetAnswer

        workflow = self.get_workflow()
        run = get_object_or_404(WorkflowRun, pk=self.kwargs["run_id"], workflow=workflow)

        # Caches key by node *id*; WorkflowNodeRun keys by *label* — bridge via
        # the current graph (the run just executed on it).
        label_to_id = {n.label: n.id for n in WorkflowNode.objects.filter(workflow=workflow)}
        answers = {
            (r.node_id, r.loop_index): r
            for r in AgentChatMessageGetAnswer.objects.filter(message_id=run.message_id)
        }
        queries = {
            (r.node_id, r.loop_index): r
            for r in AgentChatMessageExecuteQuery.objects.filter(message_id=run.message_id)
        }

        trace = []
        for nr in run.node_runs.all().order_by("id"):
            node_id = label_to_id.get(nr.node_label)
            entry = {
                "node_label": nr.node_label,
                "node_type": nr.node_type,
                "loop_index": nr.loop_index,
                "status": nr.status,
                "started_at": nr.started_at,
                "finished_at": nr.finished_at,
                "error": nr.error_message or "",
            }
            answer_row = answers.get((node_id, nr.loop_index)) if node_id is not None else None
            if answer_row is not None:
                entry["prompt"] = answer_row.prompt
                entry["answer"] = answer_row.answer
                if answer_row.error:
                    entry["error"] = answer_row.error
            query_row = queries.get((node_id, nr.loop_index)) if node_id is not None else None
            if query_row is not None:
                entry["query"] = query_row.query
                entry["result"] = query_row.result
                if query_row.error:
                    entry["error"] = query_row.error
            trace.append(entry)

        return Response(
            {
                "run": {
                    "id": run.id,
                    "status": run.status,
                    "started_at": run.started_at,
                    "finished_at": run.finished_at,
                },
                "nodes": trace,
            }
        )


class AgentTestCasesViewSet(
    mixins.ListModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """CRUD + `run` for an agent's evaluation cases. Nested under a workflow; `run` dispatches
    the case to Celery (run_agent_test_case_task) and the Studio polls the case
    for its updated verdict."""

    permission_classes = (HasModulePermission(Module.AGENTS_STUDIO),)
    # Writing a test case is an edit; executing it is not.
    required_action_map = {"run": Action.RUN}
    serializer_class = AgentTestCaseSerializer
    pagination_class = None

    def get_workflow(self):
        if not hasattr(self, "_workflow"):
            self._workflow = get_object_or_404(
                WorkflowDefinition.objects.select_related("project"), pk=self.kwargs["workflow_pk"]
            )
        return self._workflow

    def get_project(self):
        return self.get_workflow().project

    def get_queryset(self):
        return AgentTestCase.objects.filter(workflow=self.get_workflow()).order_by("id")

    def get_serializer_context(self):
        return {**super().get_serializer_context(), "workflow": self.get_workflow()}

    def perform_create(self, serializer):
        serializer.save(workflow=self.get_workflow())

    @action(detail=True, methods=["post"])
    def run(self, request, *args, **kwargs):
        from .tasks import run_agent_test_case_task

        test_case = self.get_object()
        test_case.last_status = AgentTestCase.Status.RUNNING
        test_case.save(update_fields=["last_status"])
        run_agent_test_case_task.delay(test_case.id)
        return Response(AgentTestCaseSerializer(test_case, context=self.get_serializer_context()).data)


def _next_duplicate_name(project, base_name):
    """'{base_name} (copy)', then '(copy 2)', '(copy 3)', ... — the first one
    not already taken in this project, mirroring WorkflowDefinition's
    (project, name) uniqueness constraint. Truncated to the name field's
    max_length so a long source name plus suffix can't overflow it."""
    max_length = WorkflowDefinition._meta.get_field("name").max_length

    def candidate(suffix):
        return f"{base_name} ({suffix})"[:max_length]

    name = candidate("copy")
    n = 2
    while WorkflowDefinition.objects.filter(project=project, name=name).exists():
        name = candidate(f"copy {n}")
        n += 1
    return name


class WorkflowDuplicateView(WorkflowScopedMixin, APIView):
    """POST-only: clones a workflow's definition, nodes, edges and
    parent_node structure into a brand-new WorkflowDefinition in the same
    project — the list page's "Duplicate" action. Always created as
    `draft` regardless of the source's status, never the source's own
    status — cloning an `active` workflow shouldn't silently produce a
    second one already treated as the accepted operational version."""

    permission_classes = (HasModulePermission(Module.AGENTS_STUDIO),)

    def post(self, request, *args, **kwargs):
        source = self.get_workflow()

        with transaction.atomic():
            duplicate = clone_workflow_into(
                source,
                target_project=source.project,
                name=_next_duplicate_name(source.project, source.name),
                created_by=request.user,
            )

        return Response(WorkflowDefinitionSerializer(duplicate).data, status=status.HTTP_201_CREATED)


class _AutonomousRunScopedMixin(ProjectScopedMixin):
    """Fetches an autonomous WorkflowRun scoped to this project (via its charter
    version), for the escalation/cancel/resume endpoints (docs/AUTONOMOUS_AGENT.md)."""

    def get_run(self):
        from apps.agents_runtime.models import WorkflowRun

        return get_object_or_404(
            WorkflowRun.objects.filter(
                kind=WorkflowRun.Kind.AUTONOMOUS, charter_version__charter__project=self.get_project()
            ),
            pk=self.kwargs["run_id"],
        )


class AgentEscalationsView(ProjectScopedMixin, APIView):
    """The Ops escalation inbox (docs/AUTONOMOUS_AGENT.md) — this project's autonomous
    runs paused awaiting a human, with the escalation reason + the critic's gaps
    (their `pending_interrupt`)."""

    permission_classes = (HasModulePermission(Module.AGENTS_STUDIO),)

    def get(self, request, *args, **kwargs):
        from apps.agents_runtime.models import WorkflowRun

        project = self.get_project()
        runs = WorkflowRun.objects.filter(
            kind=WorkflowRun.Kind.AUTONOMOUS,
            status=WorkflowRun.Status.PAUSED,
            charter_version__charter__project=project,
        ).select_related("charter_version__charter").order_by("-id")[:50]
        data = [
            {
                "id": r.id,
                "charter_id": r.charter_version.charter_id if r.charter_version_id else None,
                "charter_name": r.charter_version.charter.name if r.charter_version_id else "",
                "started_at": r.started_at,
                "pending_interrupt": r.pending_interrupt,
                "result": r.result,
            }
            for r in runs
        ]
        return Response(data)


class AutonomousRunCancelView(_AutonomousRunScopedMixin, APIView):
    """Kill switch for an autonomous run (docs/AUTONOMOUS_AGENT.md) — closes the Ops v1
    gap. A PAUSED run is finalized now; a RUNNING run is flagged CANCELLED and
    the reasoning loop honors it at the next turn (a cooperative cancel)."""

    permission_classes = (HasModulePermission(Module.AGENTS_STUDIO),)
    required_action = Action.RUN

    def post(self, request, *args, **kwargs):
        from django.utils import timezone

        from apps.agents_runtime.models import WorkflowRun

        run = self.get_run()
        if run.status not in (WorkflowRun.Status.RUNNING, WorkflowRun.Status.PAUSED):
            return Response(
                {"detail": "Only a running or paused run can be cancelled.", "code": "not_cancellable"},
                status=status.HTTP_409_CONFLICT,
            )
        run.status = WorkflowRun.Status.CANCELLED
        run.pending_interrupt = None
        # A RUNNING loop sets finished_at when it notices; a PAUSED one is done now.
        run.finished_at = timezone.now()
        run.save(update_fields=["status", "pending_interrupt", "finished_at"])
        return Response({"id": run.id, "status": run.status})


class AutonomousRunTraceView(_AutonomousRunScopedMixin, APIView):
    """The live trace of an autonomous run (N2 Phase F) — its reasoning steps
    (one WorkflowNodeRun per action, with the tool's real output), plus status,
    the final synthesis, any escalation context, and the run's estimated spend.
    Same observability as a drawn run; the steps appear as the loop produces
    them (the frontend polls while running)."""

    permission_classes = (HasModulePermission(Module.AGENTS_STUDIO),)

    def get(self, request, *args, **kwargs):
        from apps.agents_runtime.costs import run_spend

        run = self.get_run()
        steps = [
            {
                "node_label": nr.node_label,
                "node_type": nr.node_type,
                "status": nr.status,
                "output": nr.output,
                "error": nr.error_message or "",
                "started_at": nr.started_at,
                "finished_at": nr.finished_at,
            }
            for nr in run.node_runs.all().order_by("id")
        ]
        return Response(
            {
                "id": run.id,
                "status": run.status,
                "result": run.result,
                "pending_interrupt": run.pending_interrupt,
                "spend": run_spend(run),
                "steps": steps,
            }
        )


class AutonomousRunResumeView(_AutonomousRunScopedMixin, APIView):
    """Resume a paused (escalated) autonomous run (docs/AUTONOMOUS_AGENT.md) with optional
    human guidance — reloads its checkpoint and continues the reasoning loop."""

    permission_classes = (HasModulePermission(Module.AGENTS_STUDIO),)
    # The human-in-the-loop escalation gate of AUTONOMOUS_AGENT.md.
    # Releasing a paused autonomous agent is the single clearest instance of
    # `approve` in the product: who may do it is now an authorization fact
    # rather than a convention.
    required_action = Action.APPROVE

    def post(self, request, *args, **kwargs):
        from apps.agents_runtime.models import WorkflowRun
        from apps.agents_runtime.reasoning import resume_autonomous_run
        from apps.agents_runtime.tasks import drive_autonomous_run_task

        run = self.get_run()
        if run.status != WorkflowRun.Status.PAUSED:
            return Response(
                {"detail": "Only a paused run can be resumed.", "code": "not_paused"},
                status=status.HTTP_409_CONFLICT,
            )
        resume_autonomous_run(run, human_answer=(request.data.get("answer") or ""))
        drive_autonomous_run_task.delay(run.id, request.user.id)
        return Response({"id": run.id, "status": run.status})


class AgentToolsView(ProjectScopedMixin, APIView):
    """The tool registry as a menu (AUTONOMOUS_AGENT.md) — what a charter's
    `granted_tools` whitelist can pick from. Read-only; drives the charter UI's
    tool checkboxes so the frontend never duplicates the registry."""

    permission_classes = (HasModulePermission(Module.AGENTS_STUDIO),)

    def get(self, request, *args, **kwargs):
        from apps.agents_runtime import tools

        self.get_project()  # scopes the permission
        menu = [
            {
                "slug": spec.slug,
                "title": spec.title,
                "description": spec.description,
                "authority": spec.authority,
                "output_kind": spec.output_kind,
                "indicative_cost": spec.indicative_cost,
            }
            for spec in tools.registry().values()
        ]
        return Response(menu)


class AgentChartersViewSet(ProjectScopedMixin, viewsets.ModelViewSet):
    """AgentCharter CRUD (AUTONOMOUS_AGENT.md, N2) — project-scoped, gated by
    the same manage roles as the rest of authoring (§10.3). Every create/update
    snapshots an immutable `AgentCharterVersion` (§10.5), so a run can be audited
    against the exact contract it ran under. `write_authority`'s DRAFT_ONLY
    ceiling (§10.2) is enforced structurally by the model choices."""

    permission_classes = (HasModulePermission(Module.AGENTS_STUDIO),)
    # `run` starts an autonomous run against the charter; `versions`/`runs`
    # are reads and stay `view` via the HTTP method.
    required_action_map = {"run": Action.RUN}
    serializer_class = AgentCharterSerializer
    pagination_class = None
    http_method_names = ["get", "post", "patch", "delete"]

    def get_queryset(self):
        return AgentCharter.objects.filter(project=self.get_project())

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        ctx["project"] = self.get_project()  # for data_scope datasource validation
        return ctx

    def perform_create(self, serializer):
        self._reject_duplicate_name(serializer.validated_data.get("name"))
        charter = serializer.save(project=self.get_project(), created_by=self.request.user)
        self._snapshot(charter)

    def perform_update(self, serializer):
        new_name = serializer.validated_data.get("name")
        if new_name is not None:
            self._reject_duplicate_name(new_name, exclude_pk=serializer.instance.pk)
        charter = serializer.save()
        self._snapshot(charter)

    def _reject_duplicate_name(self, name, exclude_pk=None):
        from rest_framework import serializers as drf_serializers

        if name is None:
            return
        qs = AgentCharter.objects.filter(project=self.get_project(), name=name)
        if exclude_pk is not None:
            qs = qs.exclude(pk=exclude_pk)
        if qs.exists():
            raise drf_serializers.ValidationError({"name": "A charter with this name already exists in this project."})

    def _snapshot(self, charter):
        with transaction.atomic():
            last = (
                AgentCharterVersion.objects.select_for_update()
                .filter(charter=charter)
                .order_by("-version_number")
                .first()
            )
            next_number = (last.version_number + 1) if last else 1
            AgentCharterVersion.objects.create(
                charter=charter,
                version_number=next_number,
                snapshot=charter.snapshot(),
                created_by=self.request.user,
            )

    @action(detail=True, methods=["get"])
    def versions(self, request, *args, **kwargs):
        charter = self.get_object()
        return Response(AgentCharterVersionSerializer(charter.versions.all(), many=True).data)

    @action(detail=True, methods=["post"])
    def run(self, request, *args, **kwargs):
        """Launch an autonomous run of this charter (N2 Phase B). Creates the
        run (returning its id at once) and dispatches the reasoning loop to
        Celery — the run is observable through the existing run tables."""
        from apps.agents_runtime.reasoning import create_autonomous_run
        from apps.agents_runtime.tasks import drive_autonomous_run_task

        charter = self.get_object()
        if not charter.versions.exists():
            return Response(
                {"detail": "This charter has no version to run.", "code": "no_version"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        refusal = _period_budget_refusal(charter)
        if refusal is not None:
            return refusal
        run = create_autonomous_run(charter, triggered_by=request.user)
        drive_autonomous_run_task.delay(run.id, request.user.id)
        return Response({"run_id": run.id, "status": run.status}, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["get"])
    def runs(self, request, *args, **kwargs):
        """This charter's autonomous runs (N2 Phase B) — status, timing, and the
        final synthesis. The full live view is Phase F; this makes a run
        observable now."""
        from django.db.models import Count

        charter = self.get_object()
        version_ids = list(charter.versions.values_list("id", flat=True))
        runs = (
            self._autonomous_run_model()
            .objects.filter(charter_version_id__in=version_ids)
            .annotate(node_count=Count("node_runs"))
            .order_by("-id")[:25]
        )
        data = [
            {
                "id": r.id,
                "status": r.status,
                "started_at": r.started_at,
                "finished_at": r.finished_at,
                "node_count": r.node_count,
                "result": r.result,
                # Non-null when this run was launched by an eval case (Phase G) —
                # an eval run is a real run and is deliberately listed here, but
                # Ops should be able to tell the two apart.
                "eval_case_id": r.eval_case_id,
            }
            for r in runs
        ]
        # Critic PASS rate (§7.7 — a critic at ~98% PASS is broken, not
        # excellent): over runs that reached a critic verdict.
        verdicts = [(r.result or {}).get("critic_verdict") for r in runs]
        judged = [v for v in verdicts if v]
        pass_rate = round(sum(1 for v in judged if v == "PASS") / len(judged), 3) if judged else None
        return Response({"runs": data, "pass_rate": pass_rate})

    @staticmethod
    def _autonomous_run_model():
        from apps.agents_runtime.models import WorkflowRun

        return WorkflowRun


def _period_budget_refusal(charter):
    """The 429 to return when this charter's per-period spend ceiling is already
    reached (§10.4 admission control), or None. One implementation shared by the
    production `run/` endpoint and the eval harness — an evaluation that could
    outspend what a real run is allowed would measure the wrong system."""
    from apps.agents_runtime.costs import charter_period_spend

    if charter_period_spend(charter) < charter.period_max_cost_usd:
        return None
    return Response(
        {
            "detail": f"This charter's {charter.period} budget (${charter.period_max_cost_usd}) is exhausted.",
            "code": "period_budget_exhausted",
        },
        status=status.HTTP_429_TOO_MANY_REQUESTS,
    )


class AgentCharterEvalCasesViewSet(
    ProjectScopedMixin,
    mixins.ListModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """CRUD + `run`/`run_all` for a charter's evaluation cases (N2 Phase G,
    AUTONOMOUS_AGENT.md phase 4) — the non-regression harness that turns a
    prompt or budget tweak from an opinion into a measurement, and the gate to
    N3. Nested under a charter; a `run` dispatches the case to Celery
    (`run_charter_eval_case_task`) and the Studio polls the case for its verdict.

    Deliberately the same shape as `AgentTestCasesViewSet` — a
    second harness, not a second concept."""

    permission_classes = (HasModulePermission(Module.AGENTS_STUDIO),)
    required_action_map = {"run": Action.RUN, "run_all": Action.RUN}
    serializer_class = AgentCharterEvalCaseSerializer
    pagination_class = None

    def get_charter(self):
        if not hasattr(self, "_charter"):
            self._charter = get_object_or_404(
                AgentCharter.objects.select_related("project").filter(project=self.get_project()),
                pk=self.kwargs["charter_pk"],
            )
        return self._charter

    def get_queryset(self):
        return AgentCharterEvalCase.objects.filter(charter=self.get_charter())

    def perform_create(self, serializer):
        serializer.save(charter=self.get_charter())

    def _dispatch(self, cases):
        from .tasks import run_charter_eval_case_task

        ids = [c.id for c in cases]
        AgentCharterEvalCase.objects.filter(id__in=ids).update(last_status=AgentCharterEvalCase.Status.RUNNING)
        for case_id in ids:
            run_charter_eval_case_task.delay(case_id, self.request.user.id)

    def _guard(self):
        """Both run paths share the charter's own gates: a charter with no
        version has no contract to run under, and the period ceiling is
        admission control, not a mid-run cut-off."""
        charter = self.get_charter()
        if not charter.versions.exists():
            return Response(
                {"detail": "This charter has no version to run.", "code": "no_version"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return _period_budget_refusal(charter)

    @action(detail=True, methods=["post"])
    def run(self, request, *args, **kwargs):
        case = self.get_object()
        refusal = self._guard()
        if refusal is not None:
            return refusal
        self._dispatch([case])
        case.refresh_from_db()
        return Response(self.get_serializer(case).data)

    @action(detail=False, methods=["post"], url_path="run-all")
    def run_all(self, request, *args, **kwargs):
        """Replay the whole suite — what makes this a regression harness rather
        than a collection of one-off probes. Each case is its own Celery task, so
        one failing case never stops the others."""
        refusal = self._guard()
        if refusal is not None:
            return refusal
        cases = list(self.get_queryset())
        self._dispatch(cases)
        return Response(self.get_serializer(self.get_queryset(), many=True).data)


class PlanAgentView(ProjectScopedMixin, APIView):
    """Plan an agent (AUTONOMOUS_AGENT.md N1, "assisted planning"). POST an
    objective + a datasource; the planner PERCEIVEs the catalog, PLANs a linear
    pipeline, and renders it as a proposed *draft* WorkflowDefinition the human
    reviews/edits/runs in the existing Studio. Nothing executes here — the output
    is a graph, produced at request time instead of drawn by hand.

    LLMError -> 502 (like suggest-node-config); an invalid plan -> 400."""

    permission_classes = (HasModulePermission(Module.AGENTS_STUDIO),)
    # The Agent Builder's planner — an LLM call.
    required_action = Action.RUN

    def post(self, request, *args, **kwargs):
        from apps.agents_runtime import planner, render, tools
        from apps.agents_runtime.perception import relevant_catalog_context
        from apps.datasources.models import DataSource

        project = self.get_project()
        objective = (request.data.get("objective") or "").strip()
        if not objective:
            return Response({"detail": "Describe what the agent should do."}, status=status.HTTP_400_BAD_REQUEST)
        datasource = DataSource.objects.filter(pk=request.data.get("datasource_id"), project=project).first()
        if datasource is None:
            return Response(
                {"detail": "Pick a data source in this project to plan against."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        granted_tools = request.data.get("granted_tools") or tools.default_read_only_slugs()

        perception = relevant_catalog_context(datasource, objective, triggered_by=request.user)
        try:
            plan = planner.plan(
                objective=objective,
                perception=perception,
                granted_tools=granted_tools,
                project=project,
                triggered_by=request.user,
            )
        except planner.PlanError as exc:
            return Response({"detail": str(exc), "code": "plan_error"}, status=status.HTTP_400_BAD_REQUEST)
        except LLMError as exc:
            return Response({"detail": str(exc), "code": "llm_error"}, status=status.HTTP_502_BAD_GATEWAY)

        workflow = render.create_proposed_workflow(project, objective, plan, request.user)
        return Response(WorkflowDefinitionSerializer(workflow).data, status=status.HTTP_201_CREATED)


class WorkflowSecretsViewSet(ProjectScopedMixin, viewsets.ModelViewSet):
    """Project-scoped secret store. CRUD for
    `{{secrets.NAME}}` values an HTTP Tool node references — encrypted at rest,
    write-only (`WorkflowSecretSerializer` never returns a value). Same manage-
    role gate as the rest of authoring."""

    permission_classes = (HasModulePermission(Module.AGENTS_STUDIO),)
    # Agent secrets. `manage` is the verb that reaches secrets (§D-3);
    # `required_write_action` so that listing which secrets exist (never
    # their values — the serializer is write_only) stays a plain read.
    required_write_action = Action.MANAGE
    serializer_class = WorkflowSecretSerializer
    pagination_class = None
    http_method_names = ["get", "post", "patch", "delete"]

    def get_queryset(self):
        return WorkflowSecret.objects.filter(project=self.get_project())

    def perform_create(self, serializer):
        # `project` is excluded from the serializer (set here), so DRF drops the
        # (project, name) UniqueTogetherValidator — enforce it explicitly rather
        # than let a duplicate surface as a raw IntegrityError 500.
        self._reject_duplicate_name(serializer.validated_data.get("name"))
        serializer.save(project=self.get_project(), created_by=self.request.user)

    def perform_update(self, serializer):
        new_name = serializer.validated_data.get("name")
        if new_name is not None:
            self._reject_duplicate_name(new_name, exclude_pk=serializer.instance.pk)
        serializer.save()

    def _reject_duplicate_name(self, name, exclude_pk=None):
        from rest_framework import serializers as drf_serializers

        if name is None:
            return
        qs = WorkflowSecret.objects.filter(project=self.get_project(), name=name)
        if exclude_pk is not None:
            qs = qs.exclude(pk=exclude_pk)
        if qs.exists():
            raise drf_serializers.ValidationError({"name": "A secret with this name already exists in this project."})


class WorkflowTemplatesView(ProjectScopedMixin, APIView):
    """Agent template library. GET
    lists the templates available to this project: its **own** templates plus
    **platform** templates (a template that's also Status.LEGACY — visible from
    every project, same cross-tenant reach a Legacy agent has). The "New
    workflow" flow's "Start from template" picker reads this."""

    permission_classes = (HasModulePermission(Module.AGENTS_STUDIO),)

    def get(self, request, *args, **kwargs):
        from django.db.models import Q

        project = self.get_project()
        templates = (
            WorkflowDefinition.objects.filter(is_template=True)
            .filter(Q(project=project) | Q(status=WorkflowDefinition.Status.LEGACY))
            .order_by("name")
        )
        return Response(WorkflowDefinitionSerializer(templates, many=True).data)


class CreateFromTemplateView(ProjectScopedMixin, APIView):
    """POST clones a template into *this* project as a fresh draft — reuses the
    same deep-clone as list-page Duplicate (`graph_ops.clone_workflow_into`).
    The template must be available to this project (its own, or a platform
    LEGACY template); anything else 404s, so a project can't clone another
    project's non-platform template by guessing its id."""

    permission_classes = (HasModulePermission(Module.AGENTS_STUDIO),)

    def post(self, request, *args, **kwargs):
        from django.db.models import Q

        project = self.get_project()
        template = get_object_or_404(
            WorkflowDefinition.objects.filter(is_template=True).filter(
                Q(project=project) | Q(status=WorkflowDefinition.Status.LEGACY)
            ),
            pk=self.kwargs["template_id"],
        )
        with transaction.atomic():
            clone = clone_workflow_into(
                template,
                target_project=project,
                name=_next_duplicate_name(project, template.name),
                created_by=request.user,
            )
        return Response(WorkflowDefinitionSerializer(clone).data, status=status.HTTP_201_CREATED)


class WorkflowVersionsView(WorkflowScopedMixin, APIView):
    """Versioning. GET lists this
    workflow's saved versions (metadata only); POST snapshots the current graph
    as a new version (optional `label`). The snapshot is the same client_id-keyed
    payload the full-replace save speaks (`graph_ops.build_snapshot`), so a
    restore reuses that exact write path."""

    permission_classes = (HasModulePermission(Module.AGENTS_STUDIO),)

    def get(self, request, *args, **kwargs):
        workflow = self.get_workflow()
        versions = workflow.versions.all()  # -version_number ordering from Meta
        return Response(WorkflowDefinitionVersionSerializer(versions, many=True).data)

    def post(self, request, *args, **kwargs):
        workflow = self.get_workflow()
        snapshot = build_snapshot(workflow)
        label = (request.data.get("label") or "").strip()[:255]
        with transaction.atomic():
            # max()+1 under the row lock so two concurrent saves can't collide on
            # the unique (workflow, version_number) — the loser retries the next.
            last = (
                WorkflowDefinitionVersion.objects.select_for_update()
                .filter(workflow=workflow)
                .order_by("-version_number")
                .first()
            )
            next_number = (last.version_number + 1) if last else 1
            version = WorkflowDefinitionVersion.objects.create(
                workflow=workflow,
                version_number=next_number,
                label=label,
                snapshot=snapshot,
                node_count=len(snapshot["nodes"]),
                edge_count=len(snapshot["edges"]),
                created_by=request.user,
            )
        return Response(WorkflowDefinitionVersionSerializer(version).data, status=status.HTTP_201_CREATED)


class WorkflowVersionDetailView(WorkflowScopedMixin, APIView):
    """GET returns one version incl. its full snapshot (the diff/preview view
    reads two of these and diffs them client-side)."""

    permission_classes = (HasModulePermission(Module.AGENTS_STUDIO),)

    def get(self, request, *args, **kwargs):
        workflow = self.get_workflow()
        version = get_object_or_404(WorkflowDefinitionVersion, pk=self.kwargs["version_id"], workflow=workflow)
        return Response(WorkflowDefinitionVersionDetailSerializer(version).data)


class WorkflowVersionRestoreView(WorkflowScopedMixin, APIView):
    """POST restores a version: replaces the live graph with its snapshot. Never
    destructive — the current graph is snapshotted first (an auto-labeled
    version) in the same transaction, so a restore can itself be undone."""

    permission_classes = (HasModulePermission(Module.AGENTS_STUDIO),)

    def post(self, request, *args, **kwargs):
        workflow = self.get_workflow()
        version = get_object_or_404(WorkflowDefinitionVersion, pk=self.kwargs["version_id"], workflow=workflow)
        snapshot = version.snapshot or {}

        with transaction.atomic():
            # Auto-snapshot the current graph before overwriting it, so the
            # restore is reversible (the "roll back my roll back" safety net).
            current = build_snapshot(workflow)
            last = (
                WorkflowDefinitionVersion.objects.select_for_update()
                .filter(workflow=workflow)
                .order_by("-version_number")
                .first()
            )
            next_number = (last.version_number + 1) if last else 1
            WorkflowDefinitionVersion.objects.create(
                workflow=workflow,
                version_number=next_number,
                label=f"Auto-saved before restoring v{version.version_number}",
                snapshot=current,
                node_count=len(current["nodes"]),
                edge_count=len(current["edges"]),
                created_by=request.user,
            )
            apply_graph(workflow, snapshot.get("nodes", []), snapshot.get("edges", []))

        workflow = WorkflowDefinition.objects.prefetch_related("nodes", "edges").get(pk=workflow.pk)
        return Response(WorkflowGraphSerializer(workflow).data, status=status.HTTP_200_OK)


class WorkflowNodeConfigSuggestionView(WorkflowScopedMixin, APIView):
    """POST-only "chat with AI" affordance in the node inspector's Config
    (JSON) section — a single-shot proposal, never persisted here. The
    frontend only writes it into the node's real config (and only to the
    graph-save endpoint above) once the human clicks Accept."""

    permission_classes = (HasModulePermission(Module.AGENTS_STUDIO),)
    required_action = Action.RUN

    def post(self, request, *args, **kwargs):
        workflow = self.get_workflow()
        serializer = WorkflowNodeConfigSuggestionRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            config = suggest_node_config(
                workflow=workflow,
                node_type=serializer.validated_data["node_type"],
                current_config=serializer.validated_data["config"],
                user_prompt=serializer.validated_data["prompt"],
                triggered_by=request.user,
            )
        except LLMError as exc:
            return Response({"detail": str(exc), "code": "llm_error"}, status=status.HTTP_502_BAD_GATEWAY)

        return Response({"config": config}, status=status.HTTP_200_OK)


class WorkflowNodeAnswerStructureSuggestionView(WorkflowScopedMixin, APIView):
    """POST-only "chat with AI" affordance under Get Answer's Answer
    Expected Structure field (separate from the generic Config (JSON)
    section's affordance above). Same
    single-shot, never-persisted-here posture as
    WorkflowNodeConfigSuggestionView."""

    permission_classes = (HasModulePermission(Module.AGENTS_STUDIO),)
    required_action = Action.RUN

    def post(self, request, *args, **kwargs):
        workflow = self.get_workflow()
        serializer = WorkflowNodeAnswerStructureSuggestionRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            structure = suggest_answer_structure(
                workflow=workflow,
                current_structure=serializer.validated_data["structure"],
                user_prompt=serializer.validated_data["prompt"],
                triggered_by=request.user,
            )
        except LLMError as exc:
            return Response({"detail": str(exc), "code": "llm_error"}, status=status.HTTP_502_BAD_GATEWAY)

        return Response({"structure": structure}, status=status.HTTP_200_OK)
