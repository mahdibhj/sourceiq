"""Data Profiling overview — project-wide profiling coverage
(`GET /projects/<project_id>/profiling/`).

Reads what profiling already stored (`DsTable.row_count`,
`DsColumn.profiling_stats`) and nothing else: no query reaches a datasource.
Running profiling stays on the existing endpoints (`tables/<id>/profile/`,
`datasources/<id>/profile-all/`); column-level statistics stay on
`tables/<id>/`, which applies the data-exposure policy to what it returns.

A table counts as profiled once it has a row count — the same rule as the
Schema Explorer dashboard, `profile-all`'s `unprofiled` scope and Quality &
Integrity. There is no "profiled at" timestamp on the catalog, so none is
reported.
"""

from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authz.enums import Module
from apps.authz.permissions import HasModulePermission
from apps.datasources.models import DataSource

from .models import DsTable
from .quality import HIGH_NULL_RATIO
from .views import ProjectScopedMixin


def _column_facts(table, columns):
    profiled = 0
    null_heavy = 0
    for column in columns:
        stats = column.profiling_stats if isinstance(column.profiling_stats, dict) else None
        if not stats:
            continue
        profiled += 1
        null_count = stats.get("null_count")
        if null_count is not None and table.row_count and null_count / table.row_count >= HIGH_NULL_RATIO:
            null_heavy += 1
    return profiled, null_heavy


class ProjectProfilingView(ProjectScopedMixin, APIView):
    """Per datasource and per table: row count, profiled or not, column count,
    profiled and null-heavy column counts. `?datasource=<id>` (repeatable)
    narrows to some datasources."""

    permission_classes = (HasModulePermission(Module.CATALOG),)

    def get(self, request, *args, **kwargs):
        project = self.get_project()
        datasources = DataSource.objects.filter(project=project).select_related("db_type").order_by("name", "id")
        datasource_ids = self.datasource_ids()
        if datasource_ids:
            datasources = datasources.filter(id__in=datasource_ids)
        datasources = list(datasources)

        tables = (
            DsTable.objects.filter(datasource__in=datasources)
            .select_related("api_binding")
            .prefetch_related("columns")
            .order_by("schema_name", "table_name", "id")
        )
        by_datasource = {ds.id: [] for ds in datasources}
        for table in tables:
            columns = list(table.columns.all())
            profiled_columns, null_heavy = _column_facts(table, columns)
            binding = getattr(table, "api_binding", None)
            by_datasource[table.datasource_id].append(
                {
                    "id": table.id,
                    "schema_name": table.schema_name,
                    "table_name": table.table_name,
                    "row_count": table.row_count,
                    "profiled": table.row_count is not None,
                    "column_count": len(columns),
                    "profiled_column_count": profiled_columns,
                    "null_heavy_column_count": null_heavy,
                    "documentation_status": table.documentation_status,
                    "is_api_child": bool(binding is not None and binding.parent_id),
                }
            )

        payload = []
        for ds in datasources:
            rows = by_datasource[ds.id]
            payload.append(
                {
                    "id": ds.id,
                    "name": ds.name,
                    "db_type": ds.db_type.code,
                    "source_kind": ds.db_type.kind,
                    "table_count": len(rows),
                    "profiled_count": sum(1 for row in rows if row["profiled"]),
                    "null_heavy_column_count": sum(row["null_heavy_column_count"] for row in rows),
                    "tables": rows,
                }
            )
        return Response(
            {
                "null_heavy_threshold_percent": round(HIGH_NULL_RATIO * 100),
                "table_count": sum(ds["table_count"] for ds in payload),
                "profiled_count": sum(ds["profiled_count"] for ds in payload),
                "datasources": payload,
            }
        )
