import csv
import io

from django.db.models import F, IntegerField, Q
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Cast
from django.shortcuts import get_object_or_404
from rest_framework import generics, mixins, status, viewsets
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authz.enums import Action, Module
from apps.authz.permissions import HasModulePermission
from apps.datasources.connectors import UnsafeQueryError, build_select_top_n, run_read_only_query
from apps.datasources.models import DataSource
from apps.projects.models import Project

from .introspection import get_schema_preview
from . import quality_checks
from .models import DsColumn, DsTable, QualityCheckResult, QualityRule, SqlQueryConfig, TableRelation
from .quality import assess_quality, project_tables
from .serializers import (
    DsColumnSerializer,
    DsTableListSerializer,
    DsTableSerializer,
    QualityCheckResultSerializer,
    QualityRuleSerializer,
    SqlQueryConfigSerializer,
    TableRelationSerializer,
)
from .services import CATALOG_EXPORT_GROUPS, build_catalog_export
from .tasks import interpret_relations as interpret_relations_task
from .tasks import introspect_datasource as introspect_datasource_task
from .tasks import narrate_column as narrate_column_task
from .tasks import narrate_datasource as narrate_datasource_task
from .tasks import narrate_table as narrate_table_task
from .tasks import narrate_table_columns as narrate_table_columns_task
from .tasks import profile_table as profile_table_task
from .tasks import run_quality_checks as run_quality_checks_task


class DatasourceScopedMixin:
    def get_datasource(self):
        if not hasattr(self, "_datasource"):
            self._datasource = get_object_or_404(
                DataSource.objects.select_related("project"), pk=self.kwargs["datasource_id"]
            )
        return self._datasource

    def get_project(self):
        return self.get_datasource().project


class ProjectScopedMixin:
    """Project-wide read views (`/projects/<project_id>/...`). The optional
    `?datasource=<id>` query param (repeatable) narrows to some datasources."""

    def get_project(self):
        if not hasattr(self, "_project"):
            self._project = get_object_or_404(Project, pk=self.kwargs["project_id"])
        return self._project

    def datasource_ids(self):
        ids = []
        for raw in self.request.query_params.getlist("datasource"):
            try:
                ids.append(int(raw))
            except (TypeError, ValueError):
                continue
        return ids


class TableScopedMixin:
    def get_table(self):
        if not hasattr(self, "_table"):
            self._table = get_object_or_404(
                DsTable.objects.select_related("datasource__project").prefetch_related("columns"),
                pk=self.kwargs["pk"],
            )
        return self._table

    def get_project(self):
        return self.get_table().datasource.project


class SchemaPreviewView(DatasourceScopedMixin, APIView):
    """Read-only listing of schemas/tables the datasource actually exposes — no
    catalog rows are created. Powers the "pick tables to introspect" dialog."""

    permission_classes = (HasModulePermission(Module.CATALOG),)

    def get(self, request, *args, **kwargs):
        datasource = self.get_datasource()
        try:
            schemas = get_schema_preview(datasource)
        except Exception as exc:
            return Response(
                {"detail": f"Could not read schema: {exc}", "code": "schema_preview_failed"},
                status=status.HTTP_502_BAD_GATEWAY,
            )
        return Response({"schemas": schemas})


class DataSourceIntrospectView(DatasourceScopedMixin, APIView):
    """The submitted `tables` list is the *complete* desired set for this
    datasource: anything currently in the catalog but not in that list is
    deleted (cascading to its columns/relations) before the (re-)introspection
    of the submitted tables is queued. This is a deliberate sync semantic, not
    an accident — the frontend picker always pre-checks every existing table and
    requires an explicit extra confirmation before submitting with anything
    unchecked, specifically because this is destructive and irreversible."""

    permission_classes = (HasModulePermission(Module.CATALOG),)
    # Queues an introspection that connects to the client's database and
    # rewrites the catalog from it — an execution, not a content edit.
    required_action = Action.RUN

    def post(self, request, *args, **kwargs):
        datasource = self.get_datasource()
        raw_tables = request.data.get("tables")
        if not raw_tables:
            return Response(
                {"detail": "tables is required — select at least one table to introspect.", "code": "tables_required"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            tables = [[t["schema_name"], t["table_name"]] for t in raw_tables]
        except (KeyError, TypeError):
            return Response(
                {"detail": "tables must be a list of {schema_name, table_name} objects.", "code": "tables_invalid"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        selected_keys = {(schema_name, table_name) for schema_name, table_name in tables}
        existing = DsTable.objects.filter(datasource=datasource).select_related("api_binding__endpoint")
        to_delete_ids = [
            dst.id
            for dst in existing
            if (dst.schema_name, dst.table_name) not in selected_keys and _endpoint_key(dst) not in selected_keys
        ]
        deleted_count = len(to_delete_ids)
        if to_delete_ids:
            DsTable.objects.filter(id__in=to_delete_ids).delete()

        introspect_datasource_task.delay(datasource.id, tables)
        return Response({"status": "queued", "deleted_count": deleted_count}, status=status.HTTP_202_ACCEPTED)


def _endpoint_key(ds_table):
    """For a table read from an API, the (group, name) of its endpoint — what
    the picker lists. A child table (`orders__lines`) is never in the picker,
    so without this every re-introspection would delete it, and the
    documentation written on it with it (API_DATASOURCES.md)."""
    binding = getattr(ds_table, "api_binding", None)
    return (binding.endpoint.group, binding.endpoint.name) if binding is not None else None


class DataSourceDashboardView(DatasourceScopedMixin, APIView):
    """Summary stats for a datasource's Catalog dashboard tab. The schema/table counts
    from the live connection are best-effort — if the connection is down, the
    DsTable-based counts (which don't need a live connection) are still returned."""

    permission_classes = (HasModulePermission(Module.CATALOG),)

    def get(self, request, *args, **kwargs):
        datasource = self.get_datasource()
        tables = DsTable.objects.filter(datasource=datasource)
        introspected_table_count = tables.count()
        profiled_table_count = tables.filter(row_count__isnull=False).count()
        empty_table_count = tables.filter(row_count=0).count()
        narrated_table_count = tables.exclude(ai_description="").count()

        columns = DsColumn.objects.filter(ds_table__datasource=datasource)
        total_column_count = columns.count()
        narrated_column_count = columns.exclude(ai_description="").count()
        # Pushed to the DB as one COUNT(*), same as every other stat here —
        # pulling every column's profiling_stats into Python (as a prior
        # version of this did, via narration._is_fully_null per row) meant
        # deserializing every column's JSON just to answer a yes/no, which
        # is what made this endpoint slow on datasources with real column
        # counts. `null_count` is extracted from the JSON and cast so it can
        # be compared against the sibling table's row_count in SQL directly;
        # row_count__gt=0 mirrors _is_fully_null's "falsy row_count never
        # counts" rule (also excludes never-profiled columns, whose cast
        # comes back NULL and never equals a real row_count).
        fully_null_column_count = (
            columns.filter(ds_table__row_count__gt=0)
            .annotate(_null_count=Cast(KeyTextTransform("null_count", "profiling_stats"), IntegerField()))
            .filter(_null_count=F("ds_table__row_count"))
            .count()
        )

        relations = (
            TableRelation.objects.filter(from_column__ds_table__datasource=datasource)
            | TableRelation.objects.filter(to_column__ds_table__datasource=datasource)
        ).distinct()
        relations_total = relations.count()
        relations_acknowledged = relations.filter(
            Q(is_validated=True) | Q(relationship_role=TableRelation.RelationshipRole.UNKNOWN)
        ).count()

        schema_count = None
        total_tables_in_source = None
        schema_preview_error = None
        try:
            preview = get_schema_preview(datasource)
            schema_count = len(preview)
            total_tables_in_source = sum(len(s["tables"]) for s in preview)
        except Exception as exc:
            schema_preview_error = str(exc)

        return Response(
            {
                "description": datasource.description,
                "description_source": datasource.description_source,
                "ai_description": datasource.ai_description,
                "schema_count": schema_count,
                "total_tables_in_source": total_tables_in_source,
                "schema_preview_error": schema_preview_error,
                "introspected_table_count": introspected_table_count,
                "profiled_table_count": profiled_table_count,
                "not_profiled_table_count": introspected_table_count - profiled_table_count,
                "empty_table_count": empty_table_count,
                "narrated_table_count": narrated_table_count,
                "total_column_count": total_column_count,
                "narrated_column_count": narrated_column_count,
                "fully_null_column_count": fully_null_column_count,
                "relations_total": relations_total,
                "relations_acknowledged": relations_acknowledged,
                "relations_pending": relations_total - relations_acknowledged,
            }
        )


class DataSourceCatalogExportView(DatasourceScopedMixin, APIView):
    """Raw JSON export of a datasource's catalog data, scoped to whichever
    `groups` are requested — built for Agents
    Studio's Catalog Data node: its config picks a subset of these same four
    groups, and Agents Workspace's execution view links here ("See all
    data") with exactly that node's selected groups, so what a user sees
    matches what the node is actually configured to hold. Each group is
    atomic (not nested) by design: `columns` is a flat list of
    every column in the datasource, not columns nested under `tables` — so
    picking `columns` alone doesn't pull in table rows too.

    `GET /datasources/{id}/catalog-export/?groups=ds,tables,columns,relations`
    — omit a group to leave it out of the response entirely (no key at all,
    not an empty list). The actual group-building logic lives in
    `services.build_catalog_export` — `apps.agents_workspace`'s Get Answer
    runner calls it directly to embed real catalog data in a prompt, without
    going through this HTTP layer at all."""

    permission_classes = (HasModulePermission(Module.CATALOG),)

    def get(self, request, *args, **kwargs):
        datasource = self.get_datasource()
        raw_groups = request.query_params.get("groups", "")
        requested = {g.strip() for g in raw_groups.split(",") if g.strip()}
        unknown = requested - CATALOG_EXPORT_GROUPS
        if unknown:
            return Response(
                {"detail": f"Unknown group(s): {', '.join(sorted(unknown))}.", "code": "groups_invalid"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        return Response(build_catalog_export(datasource, requested))


class DataSourcePendingDescriptionsView(DatasourceScopedMixin, APIView):
    """Every table/column in this datasource with an AI-drafted description that
    hasn't been accepted (or written manually) yet — i.e. `ai_description` is set
    but `description` is still empty. Powers the "Pending AI Descriptions" review
    queue on the Datasource Dashboard tab."""

    permission_classes = (HasModulePermission(Module.CATALOG),)

    def get(self, request, *args, **kwargs):
        datasource = self.get_datasource()
        tables = (
            DsTable.objects.filter(datasource=datasource, description="")
            .exclude(ai_description="")
            .order_by("schema_name", "table_name")
        )
        columns = (
            DsColumn.objects.filter(ds_table__datasource=datasource, description="")
            .exclude(ai_description="")
            .select_related("ds_table")
            .order_by("ds_table__schema_name", "ds_table__table_name", "ordinal_position")
        )
        return Response(
            {
                "tables": [
                    {
                        "id": t.id,
                        "schema_name": t.schema_name,
                        "table_name": t.table_name,
                        "ai_description": t.ai_description,
                    }
                    for t in tables
                ],
                "columns": [
                    {
                        "id": c.id,
                        "ds_table": c.ds_table_id,
                        "schema_name": c.ds_table.schema_name,
                        "table_name": c.ds_table.table_name,
                        "name": c.name,
                        "ai_description": c.ai_description,
                    }
                    for c in columns
                ],
            }
        )


class DataSourceApproveAllDescriptionsView(DatasourceScopedMixin, APIView):
    """Bulk-accepts every currently-pending AI-drafted description (tables and
    columns, same `ai_description` set/`description` empty definition as
    DataSourcePendingDescriptionsView above) exactly as drafted — the same
    outcome as clicking "Accept" on each one in the Pending AI Descriptions
    dialog without editing it, just all at once. A single bulk UPDATE per
    model (via F()), not a per-row Python loop — this can cover hundreds of
    rows at this app's real scale, and a query-per-row here would be exactly
    the kind of pattern already flagged as a backend-load risk."""

    permission_classes = (HasModulePermission(Module.CATALOG),)
    # Bulk validation of AI-written descriptions. The one endpoint in this
    # module whose whole purpose is approval, hence the only clean anchor for
    # the verb here — elsewhere accepting is a PATCH of a status field on the
    # same endpoint as editing.
    required_action = Action.APPROVE

    def post(self, request, *args, **kwargs):
        datasource = self.get_datasource()
        table_count = (
            DsTable.objects.filter(datasource=datasource, description="")
            .exclude(ai_description="")
            .update(description=F("ai_description"), description_source=DsTable.DescriptionSource.GENERATED)
        )
        column_count = (
            DsColumn.objects.filter(ds_table__datasource=datasource, description="")
            .exclude(ai_description="")
            .update(description=F("ai_description"), description_source=DsTable.DescriptionSource.GENERATED)
        )
        return Response({"tables": table_count, "columns": column_count})


class DataSourceProfileAllView(DatasourceScopedMixin, APIView):
    """Bulk-trigger profiling. scope='all' (default) profiles every introspected
    table; scope='unprofiled' only the ones with no row_count yet."""

    permission_classes = (HasModulePermission(Module.CATALOG),)
    # Profiling reads the client's data, table by table.
    required_action = Action.RUN

    def post(self, request, *args, **kwargs):
        datasource = self.get_datasource()
        scope = request.data.get("scope", "all")
        tables = DsTable.objects.filter(datasource=datasource)
        if scope == "unprofiled":
            tables = tables.filter(row_count__isnull=True)
        elif scope != "all":
            return Response(
                {"detail": "scope must be 'all' or 'unprofiled'.", "code": "scope_invalid"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        table_ids = list(tables.values_list("id", flat=True))
        for table_id in table_ids:
            profile_table_task.delay(table_id)
        return Response({"status": "queued", "count": len(table_ids)}, status=status.HTTP_202_ACCEPTED)


def _parse_max_rows(raw):
    """Shared validation for the small-tables endpoints below — `max_rows`
    (the user-facing "X") must be a non-negative integer, default 0 (the
    original "empty tables only" behavior this feature generalizes from).
    Returns (max_rows, error_response); error_response is None on success."""
    if raw is None:
        return 0, None
    try:
        max_rows = int(raw)
    except (TypeError, ValueError):
        return None, Response(
            {"detail": "max_rows must be a whole number.", "code": "max_rows_invalid"},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if max_rows < 0:
        return None, Response(
            {"detail": "max_rows can't be negative.", "code": "max_rows_invalid"},
            status=status.HTTP_400_BAD_REQUEST,
        )
    return max_rows, None


def _small_tables_queryset(datasource, max_rows):
    # Only tables profiling has *confirmed* have at most max_rows rows are
    # touched — a never-profiled table (row_count is null) is left alone
    # rather than guessed at, same reasoning this had when it was strictly
    # "empty tables only" (row_count == 0, i.e. max_rows' default).
    return DsTable.objects.filter(datasource=datasource, row_count__isnull=False, row_count__lte=max_rows)


class DataSourceSmallTablesCountView(DatasourceScopedMixin, APIView):
    """Read-only preview for the confirmation dialog below — how many tables
    a given `max_rows` threshold would delete, without deleting anything.
    Mounted at /datasources/{id}/small-tables-count/?max_rows=X."""

    permission_classes = (HasModulePermission(Module.CATALOG),)

    def get(self, request, *args, **kwargs):
        datasource = self.get_datasource()
        max_rows, error = _parse_max_rows(request.query_params.get("max_rows"))
        if error:
            return error
        return Response({"count": _small_tables_queryset(datasource, max_rows).count()})


class DataSourceDeleteSmallTablesView(DatasourceScopedMixin, APIView):
    """Bulk-deletes introspected tables profiling has confirmed have at most
    `max_rows` rows (default 0 — the original "empty tables" behavior this
    generalizes) — a plain, synchronous delete (no Celery task, same
    reasoning as the rest of this module's short/deterministic operations):
    each cascades to its own DsColumn/TableRelation rows (on_delete=CASCADE)
    exactly like deleting one table already would."""

    permission_classes = (HasModulePermission(Module.CATALOG),)

    def post(self, request, *args, **kwargs):
        datasource = self.get_datasource()
        max_rows, error = _parse_max_rows(request.data.get("max_rows"))
        if error:
            return error
        small_tables = _small_tables_queryset(datasource, max_rows)
        # `.delete()`'s own return value counts every cascaded row (DsColumn,
        # TableRelation, ...), not just DsTable — count the tables themselves
        # first so the response reflects "N tables removed," not "N rows".
        count = small_tables.count()
        small_tables.delete()
        return Response({"count": count})


class DataSourceNarrateView(DatasourceScopedMixin, APIView):
    """Describe datasource — a cohesive overview synthesized from already-documented
    tables, not a fresh DB read."""

    permission_classes = (HasModulePermission(Module.CATALOG),)
    # Schema Narrator — an LLM call, billed and rate-limited.
    required_action = Action.RUN

    def post(self, request, *args, **kwargs):
        datasource = self.get_datasource()
        provider = request.data.get("provider")
        narrate_datasource_task.delay(datasource.id, provider, request.user.id)
        return Response({"status": "queued"}, status=status.HTTP_202_ACCEPTED)


class DataSourceNarrateTablesView(DatasourceScopedMixin, APIView):
    """Describe all tables — bulk-triggers per-table narration. Default skips
    tables already narrated (non-empty ai_description); force=true redoes all."""

    permission_classes = (HasModulePermission(Module.CATALOG),)
    # Schema Narrator — an LLM call, billed and rate-limited.
    required_action = Action.RUN

    def post(self, request, *args, **kwargs):
        datasource = self.get_datasource()
        provider = request.data.get("provider")
        force = bool(request.data.get("force"))
        tables = DsTable.objects.filter(datasource=datasource)
        if not force:
            tables = tables.filter(ai_description="")
        table_ids = list(tables.values_list("id", flat=True))
        for table_id in table_ids:
            narrate_table_task.delay(table_id, provider, request.user.id)
        return Response({"status": "queued", "count": len(table_ids)}, status=status.HTTP_202_ACCEPTED)


class DataSourceNarrateColumnsView(DatasourceScopedMixin, APIView):
    """Describe all tables' columns (whole datasource) — bulk-triggers one
    narrate_table_columns task per table (each call still covers every column of
    that table in one go, not one call per column). Default skips tables whose
    columns are all already narrated; force=true redoes all."""

    permission_classes = (HasModulePermission(Module.CATALOG),)
    # Schema Narrator — an LLM call, billed and rate-limited.
    required_action = Action.RUN

    def post(self, request, *args, **kwargs):
        datasource = self.get_datasource()
        provider = request.data.get("provider")
        force = bool(request.data.get("force"))
        tables = DsTable.objects.filter(datasource=datasource)
        if not force:
            tables = tables.filter(columns__ai_description="").distinct()
        table_ids = list(tables.values_list("id", flat=True))
        for table_id in table_ids:
            narrate_table_columns_task.delay(table_id, None, provider, request.user.id)
        return Response({"status": "queued", "count": len(table_ids)}, status=status.HTTP_202_ACCEPTED)


class DataSourceTablesViewSet(DatasourceScopedMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    """Unpaginated by design — the Tree and introspect picker both need the
    *complete* table list for a datasource (the picker's pre-check/delete-on-
    uncheck logic is only safe if it sees every existing table, not just page 1).
    A datasource realistically has at most a few hundred tables; the payload is
    small (no per-table heavy fields in the list serializer)."""

    serializer_class = DsTableListSerializer
    permission_classes = (HasModulePermission(Module.CATALOG),)
    pagination_class = None

    def get_queryset(self):
        return (
            DsTable.objects.filter(datasource=self.get_datasource())
            .select_related("api_binding__endpoint", "api_binding__parent__ds_table")
            .order_by("schema_name", "table_name")
        )


class DsTableViewSet(TableScopedMixin, mixins.RetrieveModelMixin, mixins.UpdateModelMixin, viewsets.GenericViewSet):
    serializer_class = DsTableSerializer
    permission_classes = (HasModulePermission(Module.CATALOG),)

    def get_queryset(self):
        return DsTable.objects.select_related(
            "datasource", "api_binding__endpoint", "api_binding__parent__ds_table"
        ).prefetch_related("columns")

    def get_object(self):
        obj = self.get_table()
        self.check_object_permissions(self.request, obj)
        return obj

    def profile(self, request, *args, **kwargs):
        table = self.get_object()
        profile_table_task.delay(table.id)
        return Response({"status": "queued"}, status=status.HTTP_202_ACCEPTED)

    def narrate(self, request, *args, **kwargs):
        table = self.get_object()
        provider = request.data.get("provider")
        narrate_table_task.delay(table.id, provider, request.user.id)
        return Response({"status": "queued"}, status=status.HTTP_202_ACCEPTED)

    def narrate_columns(self, request, *args, **kwargs):
        table = self.get_object()
        provider = request.data.get("provider")
        narrate_table_columns_task.delay(table.id, None, provider, request.user.id)
        return Response({"status": "queued"}, status=status.HTTP_202_ACCEPTED)

    def quick_preview(self, request, *args, **kwargs):
        """SQL Studio's "Select top 100 rows" — runs synchronously (a human is
        actively waiting), same reasoning as sqldev's own preview execution
        (SQL_DEV.md §4). No QueryExec row involved; nothing is persisted."""
        table = self.get_object()
        datasource = table.datasource
        try:
            sql = build_select_top_n(datasource, table.schema_name, table.table_name, n=100)
            result = run_read_only_query(datasource, sql)
        except UnsafeQueryError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as exc:  # noqa: BLE001 — driver/connection failure, surfaced verbatim
            return Response({"detail": str(exc)}, status=status.HTTP_502_BAD_GATEWAY)
        return Response(result, status=status.HTTP_200_OK)


class DsColumnViewSet(mixins.UpdateModelMixin, viewsets.GenericViewSet):
    serializer_class = DsColumnSerializer
    permission_classes = (HasModulePermission(Module.CATALOG),)

    def get_column(self):
        if not hasattr(self, "_column"):
            self._column = get_object_or_404(
                DsColumn.objects.select_related("ds_table__datasource__project"), pk=self.kwargs["pk"]
            )
        return self._column

    def get_object(self):
        obj = self.get_column()
        self.check_object_permissions(self.request, obj)
        return obj

    def get_project(self):
        return self.get_column().ds_table.datasource.project

    def narrate(self, request, *args, **kwargs):
        column = self.get_object()
        provider = request.data.get("provider")
        narrate_column_task.delay(column.id, provider, request.user.id)
        return Response({"status": "queued"}, status=status.HTTP_202_ACCEPTED)


class TableRelationsViewSet(TableScopedMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    serializer_class = TableRelationSerializer
    permission_classes = (HasModulePermission(Module.CATALOG),)

    def get_queryset(self):
        table = self.get_table()
        column_ids = table.columns.values_list("id", flat=True)
        qs = TableRelation.objects.filter(from_column_id__in=column_ids) | TableRelation.objects.filter(
            to_column_id__in=column_ids
        )
        return qs.select_related("from_column__ds_table", "to_column__ds_table")

    def validate_all(self, request, *args, **kwargs):
        """Bulk human sign-off — marks every relation touching this table (on
        either side) as validated, whatever its current relationship_role.
        Doesn't touch classification itself, only the separate is_validated
        flag (same distinction the Relationship Interpreter's own guardrails
        already draw — see DATASOURCE_DOC_AGENTS.md §2)."""
        relations = list(
            self.get_queryset().select_related("from_column__ds_table", "to_column__ds_table")
        )
        # documentation_status is only recomputed on DsTable.save() (readiness.py's
        # relations_acknowledged reads is_validated fresh each time) — a relation
        # touches two tables, so both sides need re-saving, not just this one.
        affected_tables = {}
        for relation in relations:
            affected_tables[relation.from_column.ds_table_id] = relation.from_column.ds_table
            affected_tables[relation.to_column.ds_table_id] = relation.to_column.ds_table

        to_update_ids = [r.pk for r in relations if not r.is_validated]
        if to_update_ids:
            TableRelation.objects.filter(pk__in=to_update_ids).update(is_validated=True)
        for table in affected_tables.values():
            table.save()

        return Response({"updated": len(to_update_ids)}, status=status.HTTP_200_OK)


class RelationViewSet(mixins.CreateModelMixin, mixins.UpdateModelMixin, viewsets.GenericViewSet):
    serializer_class = TableRelationSerializer
    permission_classes = (HasModulePermission(Module.CATALOG),)

    def get_relation(self):
        if not hasattr(self, "_relation"):
            self._relation = get_object_or_404(
                TableRelation.objects.select_related("from_column__ds_table__datasource__project"),
                pk=self.kwargs.get("pk"),
            )
        return self._relation

    def get_object(self):
        obj = self.get_relation()
        self.check_object_permissions(self.request, obj)
        return obj

    def get_project(self):
        if self.action == "create":
            column = get_object_or_404(
                DsColumn.objects.select_related("ds_table__datasource__project"),
                pk=self.request.data.get("from_column"),
            )
            return column.ds_table.datasource.project
        return self.get_relation().from_column.ds_table.datasource.project


class RelationImportView(APIView):
    permission_classes = (HasModulePermission(Module.CATALOG),)

    def get_project(self):
        datasource = get_object_or_404(DataSource.objects.select_related("project"), pk=self.request.data.get("datasource_id"))
        return datasource.project

    def post(self, request, *args, **kwargs):
        datasource = get_object_or_404(DataSource, pk=request.data.get("datasource_id"))
        csv_file = request.FILES.get("file")
        if not csv_file:
            return Response(
                {"detail": "file is required.", "code": "file_required"}, status=status.HTTP_400_BAD_REQUEST
            )

        reader = csv.DictReader(io.TextIOWrapper(csv_file.file, encoding="utf-8"))
        created = 0
        errors = []
        touched_table_ids = set()
        for row_number, row in enumerate(reader, start=2):
            try:
                from_table = DsTable.objects.get(
                    datasource=datasource, schema_name=row["from_schema"], table_name=row["from_table"]
                )
                to_table = DsTable.objects.get(
                    datasource=datasource, schema_name=row["to_schema"], table_name=row["to_table"]
                )
                from_column = DsColumn.objects.get(ds_table=from_table, name=row["from_column"])
                to_column = DsColumn.objects.get(ds_table=to_table, name=row["to_column"])
            except (DsTable.DoesNotExist, DsColumn.DoesNotExist, KeyError) as exc:
                errors.append({"row": row_number, "error": str(exc)})
                continue
            _, was_created = TableRelation.objects.get_or_create(
                from_column=from_column,
                to_column=to_column,
                defaults={
                    "relation_type": row.get("relation_type", TableRelation.RelationType.MANY_TO_ONE),
                    "source": TableRelation.Source.IMPORTED,
                },
            )
            if was_created:
                created += 1
                touched_table_ids.update({from_table.id, to_table.id})

        # Relationship Interpreter runs automatically right after import too,
        # same as after introspection — no standalone trigger (CATALOG_APP.md).
        for table_id in touched_table_ids:
            interpret_relations_task.delay(table_id, None, request.user.id)

        return Response({"created": created, "errors": errors}, status=status.HTTP_200_OK)


class DataSourceQueryConfigsViewSet(
    DatasourceScopedMixin, mixins.ListModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet
):
    serializer_class = SqlQueryConfigSerializer
    permission_classes = (HasModulePermission(Module.CATALOG),)

    def get_queryset(self):
        return SqlQueryConfig.objects.filter(datasource=self.get_datasource()).order_by("name")

    def perform_create(self, serializer):
        serializer.save(datasource=self.get_datasource())


class ProjectQualityView(ProjectScopedMixin, APIView):
    """Quality & Integrity findings for a project (`apps.catalog.quality`).
    Reads stored profiling only — never queries a datasource."""

    permission_classes = (HasModulePermission(Module.CATALOG),)

    def get(self, request, *args, **kwargs):
        project = self.get_project()
        datasource_ids = self.datasource_ids()
        payload = assess_quality(project_tables(project, datasource_ids)).as_dict()
        # Additive: the profiling-derived keys above are a contract (the
        # documentation block `data_quality` reads them); configured rules and
        # orphan checks are summarised under their own key.
        payload["checks"] = quality_checks.checks_summary(project, datasource_ids)
        return Response(payload)


class ProjectRelationsView(ProjectScopedMixin, APIView):
    """Every detected or declared relation of a project, across its datasources
    — the Relationships screen. Filters: `?datasource=<id>` (either side),
    `?validated=true|false`, `?source=<TableRelation.Source>`."""

    permission_classes = (HasModulePermission(Module.CATALOG),)

    def get(self, request, *args, **kwargs):
        project = self.get_project()
        relations = TableRelation.objects.filter(from_column__ds_table__datasource__project=project).select_related(
            "from_column__ds_table__datasource", "to_column__ds_table__datasource"
        )
        datasource_ids = self.datasource_ids()
        if datasource_ids:
            relations = relations.filter(
                Q(from_column__ds_table__datasource_id__in=datasource_ids)
                | Q(to_column__ds_table__datasource_id__in=datasource_ids)
            )
        validated = request.query_params.get("validated")
        if validated in ("true", "false"):
            relations = relations.filter(is_validated=validated == "true")
        source = request.query_params.get("source")
        if source:
            if source not in TableRelation.Source.values:
                return Response(
                    {"detail": f"Unknown source {source!r}.", "code": "invalid_source"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            relations = relations.filter(source=source)
        relations = relations.order_by(
            "from_column__ds_table__datasource__name",
            "from_column__ds_table__schema_name",
            "from_column__ds_table__table_name",
            "from_column__name",
            "id",
        )
        rows = []
        for relation, data in zip(relations, TableRelationSerializer(relations, many=True).data):
            data["from_datasource_id"] = relation.from_column.ds_table.datasource_id
            data["from_datasource_name"] = relation.from_column.ds_table.datasource.name
            data["to_datasource_id"] = relation.to_column.ds_table.datasource_id
            data["to_datasource_name"] = relation.to_column.ds_table.datasource.name
            rows.append(data)
        return Response(rows)


class QualityRuleInvalid(APIException):
    """A refused rule, as one readable `detail` (the project's error shape)
    plus the per-field messages under `fields` for a form to place."""

    status_code = status.HTTP_400_BAD_REQUEST
    default_code = "quality_rule_invalid"

    def __init__(self, errors):
        parts = []
        for field, messages in errors.items():
            text = " ".join(str(m) for m in messages) if isinstance(messages, list) else str(messages)
            parts.append(text if field == "non_field_errors" else f"{field}: {text}")
        super().__init__("; ".join(parts) or "Invalid rule.")
        self.extra_fields = {"fields": errors}


class FlatRuleErrorsMixin:
    def handle_exception(self, exc):
        if isinstance(exc, ValidationError) and isinstance(exc.detail, dict):
            exc = QualityRuleInvalid(exc.detail)
        return super().handle_exception(exc)


def _rules_queryset():
    return QualityRule.objects.select_related("ds_table__datasource__db_type", "column", "created_by")


class ProjectQualityRulesView(FlatRuleErrorsMixin, ProjectScopedMixin, generics.ListCreateAPIView):
    """Configured quality rules of a project (`?datasource=` narrows), each
    with its latest result. Creating one is a catalog edit; it runs nothing."""

    serializer_class = QualityRuleSerializer
    permission_classes = (HasModulePermission(Module.CATALOG),)
    pagination_class = None

    def get_queryset(self):
        qs = _rules_queryset().filter(ds_table__datasource__project=self.get_project())
        datasource_ids = self.datasource_ids()
        if datasource_ids:
            qs = qs.filter(ds_table__datasource_id__in=datasource_ids)
        return qs

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["project"] = self.get_project()
        return context

    def list(self, request, *args, **kwargs):
        rules = list(self.get_queryset())
        latest = quality_checks.latest_results(QualityCheckResult.Kind.RULE, [rule.id for rule in rules])
        context = {**self.get_serializer_context(), "latest_results": latest}
        return Response(QualityRuleSerializer(rules, many=True, context=context).data)

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user)


class QualityRuleViewSet(
    FlatRuleErrorsMixin,
    mixins.RetrieveModelMixin, mixins.UpdateModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet
):
    """`/quality-rules/<pk>/` — read, edit (params, severity, enabled,
    description), delete, and `run/`: execute this one rule now and return
    its result (synchronous — a human is waiting for the verdict)."""

    serializer_class = QualityRuleSerializer
    permission_classes = (HasModulePermission(Module.CATALOG),)
    # Running a rule queries the client's database: an execution, not an edit.
    required_action_map = {"run": Action.RUN}

    def get_rule(self):
        if not hasattr(self, "_rule"):
            self._rule = get_object_or_404(_rules_queryset(), pk=self.kwargs["pk"])
        return self._rule

    def get_project(self):
        return self.get_rule().ds_table.datasource.project

    def get_object(self):
        obj = self.get_rule()
        self.check_object_permissions(self.request, obj)
        return obj

    def get_serializer_context(self):
        context = super().get_serializer_context()
        if "pk" in self.kwargs:
            context["latest_results"] = quality_checks.latest_results(
                QualityCheckResult.Kind.RULE, [self.kwargs["pk"]]
            )
        return context

    def run(self, request, *args, **kwargs):
        rule = self.get_object()
        result = quality_checks.run_rule(rule, request.user)
        return Response(QualityCheckResultSerializer(result).data, status=status.HTTP_200_OK)


class DataSourceQualityChecksRunView(DatasourceScopedMixin, APIView):
    """Queues every enabled rule and every checkable orphan check of a
    datasource (`tasks.run_quality_checks`)."""

    permission_classes = (HasModulePermission(Module.CATALOG),)
    required_action = Action.RUN

    def post(self, request, *args, **kwargs):
        datasource = self.get_datasource()
        rule_count = QualityRule.objects.filter(ds_table__datasource=datasource, is_enabled=True).count()
        run_quality_checks_task.delay(datasource.id, request.user.id)
        return Response({"status": "queued", "rule_count": rule_count}, status=status.HTTP_202_ACCEPTED)


class ProjectQualityChecksView(ProjectScopedMixin, APIView):
    """Latest check results of a project: `rules` (each rule with its latest
    result) and `relations` (each relation with whether its orphan check can
    run — cross-datasource relations can't — and its latest result)."""

    permission_classes = (HasModulePermission(Module.CATALOG),)

    def get(self, request, *args, **kwargs):
        project = self.get_project()
        datasource_ids = self.datasource_ids()
        rules = _rules_queryset().filter(ds_table__datasource__project=project)
        if datasource_ids:
            rules = rules.filter(ds_table__datasource_id__in=datasource_ids)
        rules = list(rules)
        rule_latest = quality_checks.latest_results(QualityCheckResult.Kind.RULE, [rule.id for rule in rules])

        relations = list(quality_checks.datasource_relations(datasource_ids, project=project))
        relation_latest = quality_checks.latest_results(
            QualityCheckResult.Kind.REFERENTIAL_INTEGRITY, [relation.id for relation in relations]
        )
        relation_rows = []
        for relation in relations:
            child, parent = quality_checks.relation_sides(relation)
            checkable, reason = quality_checks.integrity_status(relation)
            latest = relation_latest.get(relation.id) if checkable else None
            relation_rows.append(
                {
                    "relation_id": relation.id,
                    "relation_type": relation.relation_type,
                    "is_validated": relation.is_validated,
                    "child": _column_ref(child),
                    "parent": _column_ref(parent),
                    "checkable": checkable,
                    "not_checkable_reason": reason,
                    "latest_result": QualityCheckResultSerializer(latest).data if latest else None,
                }
            )

        context = {"request": request, "project": project, "latest_results": rule_latest}
        return Response(
            {
                "rules": QualityRuleSerializer(rules, many=True, context=context).data,
                "relations": relation_rows,
            }
        )


def _column_ref(column):
    table = column.ds_table
    return {
        "datasource_id": table.datasource_id,
        "datasource": table.datasource.name,
        "table_id": table.id,
        "table": f"{table.schema_name}.{table.table_name}",
        "column_id": column.id,
        "column": column.name,
    }
