from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import mixins, status, viewsets
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authz.enums import Action, Module
from apps.authz.permissions import HasModulePermission
from apps.datasources.connectors import get_connector
from apps.datasources.models import DataSource
from apps.llm.client import LLMError
from apps.projects.models import Project

from .agent import chat_turn, suggest_relevant_tables
from .models import QueryExec, RoutineScan, SourceRoutine
from .preview import run_preview
from .column_lineage import column_lineage, lineage_keys
from .routines import datasource_routines, routine_payload, scan_payload
from .serializers import QueryExecListSerializer, QueryExecSerializer
from .sql_lineage import catalog_index, resolve_table_refs
from .tasks import scan_routines as scan_routines_task

class ProjectScopedMixin:
    def get_project(self):
        if not hasattr(self, "_project"):
            self._project = get_object_or_404(Project, pk=self.kwargs["project_id"])
        return self._project


class QueryExecsViewSet(ProjectScopedMixin, mixins.ListModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet):
    """List/create worksheets within a project — mounted at
    /projects/{project_id}/query-execs/. Archived worksheets (SQL_DEV.md §14)
    are excluded by default, same "hidden, not deleted" convention as KPIs
    (KPI_PROCESSING.md); pass ?archived=true for the dedicated "Archived"
    view instead, which shows only archived rows."""

    permission_classes = (HasModulePermission(Module.SQLDEV),)

    def get_serializer_class(self):
        return QueryExecSerializer if self.action == "create" else QueryExecListSerializer

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["project"] = self.get_project()
        return context

    def get_queryset(self):
        qs = (
            QueryExec.objects.filter(project=self.get_project())
            .select_related("datasource__db_type")
            .order_by("-updated_at")
        )
        want_archived = self.request.query_params.get("archived") == "true"
        return qs.filter(is_archived=want_archived)

    def perform_create(self, serializer):
        serializer.save(project=self.get_project(), created_by=self.request.user)


class QueryExecDetailViewSet(
    mixins.RetrieveModelMixin, mixins.UpdateModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet
):
    """Retrieve/edit/delete a single worksheet, plus chat/preview/finalize/
    lineage actions — mounted at /query-execs/{pk}/."""

    serializer_class = QueryExecSerializer
    permission_classes = (HasModulePermission(Module.SQLDEV),)
    # The distinction the `run` verb exists to make: renaming, archiving or
    # editing a worksheet is `edit`; asking the agent a question, executing the
    # SQL against the client's database are executions that
    # cost money and touch the client's data.
    required_action_map = {
        "chat": Action.RUN,
        "suggest_tables": Action.RUN,
        "preview": Action.RUN,
    }

    def get_query_exec(self):
        if not hasattr(self, "_query_exec"):
            self._query_exec = get_object_or_404(
                QueryExec.objects.select_related("project", "datasource__db_type").prefetch_related(
                    "messages", "relevant_tables"
                ),
                pk=self.kwargs["pk"],
            )
        return self._query_exec

    def get_project(self):
        return self.get_query_exec().project

    def get_object(self):
        obj = self.get_query_exec()
        self.check_object_permissions(self.request, obj)
        # An archived worksheet is inaccessible everywhere except the two
        # actions that read/flip its own archived state — same "hidden, not
        # deleted" design as KPIs (KPI_PROCESSING.md). archive/unarchive
        # do their own is_archived check and reply with a clean 400, so
        # they're exempted here rather than surfacing as a bare 404.
        if obj.is_archived and self.action not in ("archive", "unarchive"):
            raise Http404
        return obj

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["project"] = self.get_project()
        return context

    def chat(self, request, *args, **kwargs):
        query_exec = self.get_object()
        message = request.data.get("message")
        provider = request.data.get("provider") or query_exec.llm_provider or None
        try:
            chat_turn(query_exec, message=message, provider=provider, triggered_by=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc), "code": "invalid_input"}, status=status.HTTP_400_BAD_REQUEST)
        except LLMError as exc:
            return Response({"detail": str(exc), "code": "llm_error"}, status=status.HTTP_502_BAD_GATEWAY)
        query_exec.refresh_from_db()
        return Response(self.get_serializer(query_exec).data)

    def related_knowledge(self, request, *args, **kwargs):
        """The client-documentation insights this worksheet's next prompt will
        carry — the same set `agent.documented_rules` injects, not a second
        selection with its own rules.

        Read-only, and `Action.VIEW` rather than `RUN`: it costs nothing and
        calls no provider. Exposed because the worksheet's right rail lists
        them next to the relevant tables (SQL_DEV.md §3.1), so a human can see
        which documented rules are shaping the SQL instead of taking it on
        faith (DATASOURCE_KNOWLEDGE.md). Scoped by `relevant_tables`, so
        adding or removing a table changes this list too.
        """
        from apps.knowledge.serializers import DocInsightSerializer

        from .agent import documented_rules

        query_exec = self.get_object()
        insights = documented_rules(query_exec)
        return Response(DocInsightSerializer(insights, many=True).data)

    def suggest_tables(self, request, *args, **kwargs):
        """Re-runs the first-pass table relevance filter (SQL_DEV.md §3.1),
        overwriting relevant_tables with AI's fresh best guess — the explicit
        "Suggest relevant tables" action in the worksheet's right-hand panel,
        as distinct from the implicit seeding chat_turn does on a worksheet's
        first turn."""
        query_exec = self.get_object()
        provider = request.data.get("provider") or query_exec.llm_provider or None
        try:
            suggest_relevant_tables(query_exec, provider=provider, triggered_by=request.user)
        except LLMError as exc:
            return Response({"detail": str(exc), "code": "llm_error"}, status=status.HTTP_502_BAD_GATEWAY)
        query_exec.refresh_from_db()
        return Response(self.get_serializer(query_exec).data)

    def preview(self, request, *args, **kwargs):
        query_exec = self.get_object()
        try:
            run_preview(query_exec)
        except ValueError as exc:
            return Response({"detail": str(exc), "code": "invalid_input"}, status=status.HTTP_400_BAD_REQUEST)
        query_exec.refresh_from_db()
        # Always 200: a failed preview is a normal, successfully-reported
        # outcome — the frontend distinguishes success/failure via `status`,
        # not the HTTP status (same convention as datasources' test-connection).
        return Response(self.get_serializer(query_exec).data)

    def finalize(self, request, *args, **kwargs):
        query_exec = self.get_object()
        if not (
            query_exec.source_sql
            and query_exec.status == QueryExec.Status.GENERATED
            and query_exec.execution_log == ""
            and query_exec.last_previewed_sql == query_exec.source_sql
        ):
            return Response(
                {
                    "detail": "Run a successful preview against the current SQL before marking it final.",
                    "code": "not_previewed",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        query_exec.status = QueryExec.Status.FINAL
        query_exec.save()
        return Response(self.get_serializer(query_exec).data)

    def lineage(self, request, *args, **kwargs):
        """Lineage of the worksheet's current SQL: the catalogued source tables
        it reads (`sql_lineage.resolve_table_refs`, regex) and, per output
        column, the source columns it comes from (`column_lineage`, sqlglot —
        `column_lineage.status` says when it could not be traced). Parsed from
        the stored SQL, never executed — a read, so `view` is enough."""
        query_exec = self.get_object()
        resolved = resolve_table_refs(query_exec.source_sql, query_exec.datasource)
        return Response(
            {
                "tables": [
                    {
                        "id": table.id,
                        "schema_name": table.schema_name,
                        "table_name": table.table_name,
                        "reference": raw,
                    }
                    for raw, table in resolved["tables"]
                ],
                "unresolved": resolved["unresolved"],
                "ambiguous": resolved["ambiguous"],
                **lineage_keys(column_lineage(query_exec.source_sql, query_exec.datasource)),
            }
        )

    def archive(self, request, *args, **kwargs):
        query_exec = self.get_object()
        if query_exec.is_archived:
            return Response(
                {"detail": "This worksheet is already archived.", "code": "already_archived"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        query_exec.is_archived = True
        query_exec.archived_at = timezone.now()
        query_exec.save(update_fields=["is_archived", "archived_at"])
        return Response(self.get_serializer(query_exec).data)

    def unarchive(self, request, *args, **kwargs):
        query_exec = self.get_object()
        if not query_exec.is_archived:
            return Response(
                {"detail": "This worksheet is not archived.", "code": "not_archived"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        query_exec.is_archived = False
        query_exec.archived_at = None
        query_exec.save(update_fields=["is_archived", "archived_at"])
        return Response(self.get_serializer(query_exec).data)


class DatasourceRoutinesMixin:
    def get_datasource(self):
        if not hasattr(self, "_datasource"):
            self._datasource = get_object_or_404(
                DataSource.objects.select_related("project", "db_type"), pk=self.kwargs["datasource_id"]
            )
        return self._datasource

    def get_project(self):
        return self.get_datasource().project


class DatasourceRoutinesView(DatasourceRoutinesMixin, APIView):
    """`GET /datasources/{id}/routines/` — the views, procedures and functions
    last read from the source, each with the tables it reads and writes
    (SQL_DEV.md §18), plus the scan state. Definitions are left out of the
    list; `GET /routines/{id}/` serves one."""

    permission_classes = (HasModulePermission(Module.SQLDEV),)

    def get(self, request, *args, **kwargs):
        datasource = self.get_datasource()
        return Response({"scan": scan_payload(datasource), "routines": datasource_routines(datasource)})


class DatasourceRoutineScanView(DatasourceRoutinesMixin, APIView):
    """`POST /datasources/{id}/routines/scan/` — queues a (re)read of the
    source's views, procedures and functions. `run`, not `edit`: it connects
    to the client's database. The read goes through the connector's
    read-only path; no definition is ever executed."""

    permission_classes = (HasModulePermission(Module.SQLDEV),)
    required_action = Action.RUN

    def post(self, request, *args, **kwargs):
        datasource = self.get_datasource()
        if not get_connector(datasource).supports_routines:
            return Response(
                {
                    "detail": "This datasource has no views or stored procedures to read.",
                    "code": "routines_unsupported",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        RoutineScan.objects.update_or_create(
            datasource=datasource,
            defaults={
                "status": RoutineScan.Status.QUEUED,
                "error": "",
                "requested_by": request.user,
                "requested_at": timezone.now(),
                "started_at": None,
                "finished_at": None,
            },
        )
        scan_routines_task.delay(datasource.id)
        return Response(scan_payload(datasource), status=status.HTTP_202_ACCEPTED)


class SourceRoutineDetailView(APIView):
    """`GET /routines/{id}/` — one routine with its full definition."""

    permission_classes = (HasModulePermission(Module.SQLDEV),)

    def get_routine(self):
        if not hasattr(self, "_routine"):
            self._routine = get_object_or_404(
                SourceRoutine.objects.select_related("datasource__project"), pk=self.kwargs["pk"]
            )
        return self._routine

    def get_project(self):
        return self.get_routine().datasource.project

    def get(self, request, *args, **kwargs):
        routine = self.get_routine()
        payload = routine_payload(routine, catalog_index(routine.datasource), with_definition=True)
        payload["datasource"] = routine.datasource.name
        return Response(payload)
