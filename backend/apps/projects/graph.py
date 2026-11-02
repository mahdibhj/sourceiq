"""Knowledge Graph — one project's catalog, KPIs, final SQL and accepted
documentation insights as nodes and edges (`GET /projects/<id>/graph/`).

The graph is not a new store: it is assembled on every request from links the
catalog already holds — datasource → table, table ↔ table relations, KPI →
source columns (`KpiMetricLineage`), final SQL → tables read
(`apps.sqldev.sql_lineage.resolve_table_refs`, which parses the SQL and never
runs it) and documentation insight → table. Read-only and catalog-only: no
query reaches a datasource.

Node ids are strings `"<kind>:<pk>"` so ids of different kinds never collide.
Edge kinds: `contains` (datasource → table), `relation` (table → table, the
`TableRelation` direction), `measures` (KPI → table), `reads` (query → table),
`describes` (insight → table).
Datasources and tables are the backbone; a KPI, a query or an insight appears
only when it links to a table kept in the graph — an isolated node would say
nothing a list doesn't. The node count is capped (`GRAPH_NODE_CAP`): nodes are
kept in backbone-first order (datasources, tables, KPIs, queries, insights),
the rest is dropped with `truncated: true`, and edges whose ends were dropped
go with them.
"""

from django.db.models import Count
from django.shortcuts import get_object_or_404
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authz.enums import Module
from apps.authz.permissions import HasModulePermission

from .models import Project

GRAPH_NODE_CAP = 500
NODE_KINDS = ("datasource", "table", "kpi", "query", "insight")
_INSIGHT_LABEL_CHARS = 80


def _node_id(kind, pk):
    return f"{kind}:{pk}"


def _table_label(table):
    return f"{table.schema_name}.{table.table_name}"


def _int_params(values):
    ids = []
    for raw in values:
        try:
            ids.append(int(raw))
        except (TypeError, ValueError):
            continue
    return ids


def _kinds_param(values):
    """`?kinds=table,kpi` or `?kinds=table&kinds=kpi`; unknown kinds are
    ignored and an empty result means every kind."""
    kinds = set()
    for raw in values:
        kinds.update(part.strip() for part in raw.split(",") if part.strip())
    kinds &= set(NODE_KINDS)
    return kinds or set(NODE_KINDS)


def build_project_graph(project, datasource_ids=None, kinds=None, node_cap=None):
    """Returns `{"nodes": [...], "edges": [...], "truncated": bool}` for
    `project`. `datasource_ids` narrows to some datasources (tables, and what
    links to them); `kinds` restricts the node kinds returned."""
    # Imported here, not at module level: `projects` sits below these apps
    # (docs/ARCHITECTURE.md), only aggregated reads look upward.
    from apps.catalog.models import DsTable, TableRelation
    from apps.datasources.models import DataSource
    from apps.knowledge.models import DocInsight
    from apps.kpis.models import KpiMetricLineage, ProjectKpi
    from apps.sqldev.models import QueryExec
    from apps.sqldev.sql_lineage import resolve_table_refs

    kinds = set(kinds or NODE_KINDS)
    node_cap = GRAPH_NODE_CAP if node_cap is None else node_cap

    datasources = DataSource.objects.filter(project=project).select_related("db_type").order_by("name", "id")
    if datasource_ids:
        datasources = datasources.filter(id__in=datasource_ids)
    datasources = list(datasources)
    datasource_by_id = {ds.id: ds for ds in datasources}

    tables = list(
        DsTable.objects.filter(datasource_id__in=datasource_by_id)
        .select_related("datasource")
        .order_by("datasource__name", "datasource_id", "schema_name", "table_name", "id")
    )
    table_by_id = {table.id: table for table in tables}

    # Candidate nodes, grouped by kind in backbone-first order, and every edge
    # between them; both are trimmed to the requested kinds and the cap below.
    candidates = {kind: [] for kind in NODE_KINDS}
    edges = []

    for ds in datasources:
        candidates["datasource"].append(
            {
                "id": _node_id("datasource", ds.id),
                "kind": "datasource",
                "ref_id": ds.id,
                "label": ds.name,
                "datasource_id": ds.id,
                "db_type": ds.db_type.code,
                "source_kind": ds.db_type.kind,
            }
        )

    column_counts = {}
    for row in (
        DsTable.objects.filter(id__in=table_by_id).annotate(n=Count("columns")).values("id", "n")
    ):
        column_counts[row["id"]] = row["n"]

    for table in tables:
        node_id = _node_id("table", table.id)
        candidates["table"].append(
            {
                "id": node_id,
                "kind": "table",
                "ref_id": table.id,
                "label": _table_label(table),
                "datasource_id": table.datasource_id,
                "datasource": table.datasource.name,
                "row_count": table.row_count,
                "profiled": table.row_count is not None,
                "column_count": column_counts.get(table.id, 0),
                "documentation_status": table.documentation_status,
            }
        )
        edges.append(
            {
                "id": f"contains:{table.datasource_id}:{table.id}",
                "kind": "contains",
                "source": _node_id("datasource", table.datasource_id),
                "target": node_id,
            }
        )

    relations = (
        TableRelation.objects.filter(
            from_column__ds_table_id__in=table_by_id, to_column__ds_table_id__in=table_by_id
        )
        .select_related("from_column", "to_column")
        .order_by("id")
    )
    for relation in relations:
        edges.append(
            {
                "id": f"relation:{relation.id}",
                "kind": "relation",
                "source": _node_id("table", relation.from_column.ds_table_id),
                "target": _node_id("table", relation.to_column.ds_table_id),
                "relation_id": relation.id,
                "validated": relation.is_validated,
                "relation_type": relation.relation_type,
                "from_column": relation.from_column.name,
                "to_column": relation.to_column.name,
            }
        )

    # KPI → table, one edge per (KPI, table) carrying the columns and roles.
    kpi_nodes = {}
    kpi_edges = {}
    lineage = (
        KpiMetricLineage.objects.filter(
            kpi__project=project, kpi__is_archived=False, ds_column__ds_table_id__in=table_by_id
        )
        .exclude(kpi__status=ProjectKpi.Status.REJECTED)
        .select_related("kpi", "ds_column")
        .order_by("kpi__name", "kpi_id", "id")
    )
    for row in lineage:
        kpi = row.kpi
        kpi_nodes.setdefault(
            kpi.id,
            {
                "id": _node_id("kpi", kpi.id),
                "kind": "kpi",
                "ref_id": kpi.id,
                "label": kpi.name,
                "status": kpi.status,
            },
        )
        table_id = row.ds_column.ds_table_id
        edge = kpi_edges.setdefault(
            (kpi.id, table_id),
            {
                "id": f"measures:{kpi.id}:{table_id}",
                "kind": "measures",
                "source": _node_id("kpi", kpi.id),
                "target": _node_id("table", table_id),
                "columns": [],
                "roles": [],
            },
        )
        edge["columns"].append(row.ds_column.name)
        if row.role not in edge["roles"]:
            edge["roles"].append(row.role)
    candidates["kpi"].extend(kpi_nodes.values())
    edges.extend(kpi_edges.values())

    finals = (
        QueryExec.objects.filter(
            project=project,
            status=QueryExec.Status.FINAL,
            is_archived=False,
            datasource_id__in=datasource_by_id,
        )
        .select_related("datasource")
        .order_by("datasource__name", "datasource_id", "table_seq")
    )
    for query in finals:
        refs = resolve_table_refs(query.source_sql, query.datasource)
        read_ids = []
        for _raw, table in refs["tables"]:
            if table.id in table_by_id and table.id not in read_ids:
                read_ids.append(table.id)
        if not read_ids:
            continue
        query_node_id = _node_id("query", query.id)
        candidates["query"].append(
            {
                "id": query_node_id,
                "kind": "query",
                "ref_id": query.id,
                "label": f"Query {query.table_seq}",
                "datasource_id": query.datasource_id,
                "datasource": query.datasource.name,
                "unresolved": refs["unresolved"],
                "ambiguous": refs["ambiguous"],
            }
        )
        for table_id in read_ids:
            edges.append(
                {
                    "id": f"reads:{query.id}:{table_id}",
                    "kind": "reads",
                    "source": query_node_id,
                    "target": _node_id("table", table_id),
                }
            )

    insights = (
        DocInsight.objects.filter(document__datasource_id__in=datasource_by_id)
        .exclude(status=DocInsight.Status.REJECTED)
        .select_related("ds_column", "document")
        .order_by("document__datasource_id", "id")
    )
    for insight in insights:
        table_id = insight.ds_table_id or (insight.ds_column.ds_table_id if insight.ds_column_id else None)
        if table_id not in table_by_id:
            continue
        statement = insight.statement.strip()
        if len(statement) > _INSIGHT_LABEL_CHARS:
            statement = statement[: _INSIGHT_LABEL_CHARS - 1].rstrip() + "…"
        insight_node_id = _node_id("insight", insight.id)
        candidates["insight"].append(
            {
                "id": insight_node_id,
                "kind": "insight",
                "ref_id": insight.id,
                "label": statement,
                "insight_kind": insight.kind,
                "status": insight.status,
                "statement": insight.statement,
                "column": insight.ds_column.name if insight.ds_column_id else None,
                "document": insight.document.title,
                "datasource_id": insight.document.datasource_id,
            }
        )
        edges.append(
            {
                "id": f"describes:{insight.id}:{table_id}",
                "kind": "describes",
                "source": insight_node_id,
                "target": _node_id("table", table_id),
            }
        )

    nodes = []
    truncated = False
    for kind in NODE_KINDS:
        if kind not in kinds:
            continue
        for node in candidates[kind]:
            if len(nodes) >= node_cap:
                truncated = True
                break
            nodes.append(node)

    kept = {node["id"] for node in nodes}
    edges = [edge for edge in edges if edge["source"] in kept and edge["target"] in kept]
    return {"nodes": nodes, "edges": edges, "truncated": truncated}


class ProjectGraphView(APIView):
    """Knowledge Graph of a project. Filters: `?datasource=<id>` (repeatable)
    and `?kinds=` (comma-separated or repeated) among `NODE_KINDS`."""

    permission_classes = (HasModulePermission(Module.CATALOG),)

    def get_project(self):
        if not hasattr(self, "_project"):
            self._project = get_object_or_404(Project, pk=self.kwargs["pk"])
        return self._project

    def get(self, request, *args, **kwargs):
        project = self.get_project()
        graph = build_project_graph(
            project,
            datasource_ids=_int_params(request.query_params.getlist("datasource")),
            kinds=_kinds_param(request.query_params.getlist("kinds")),
        )
        return Response(graph)
