"""SQL block (spec §3): sql_queries.

The project's finalized SQL worksheets — each a dialect-native query that was
proven against its real datasource (`SQL_DEV.md` §5) — grouped by datasource.
Scope is ``config.scope.datasource_ids`` (empty = all).
"""

from apps.datasources.connectors import get_connector
from apps.sqldev.models import QueryExec

from .registry import register


@register("sql_queries")
def sql_queries(section, ctx):
    ds_ids = ctx.scope(section, "datasource_ids")
    queries = (
        QueryExec.objects.filter(project=ctx.project, status=QueryExec.Status.FINAL, is_archived=False)
        .select_related("datasource__db_type")
        .order_by("datasource__name", "datasource_id", "table_seq")
    )
    if ds_ids:
        queries = queries.filter(datasource_id__in=ds_ids)

    entries = []
    dialects = {}
    for query in queries:
        datasource = query.datasource
        if datasource.id not in dialects:
            dialects[datasource.id] = get_connector(datasource).dialect.label
        entries.append(
            {
                # Same "Query n" name the SQL Dev tree and tabs use (SQL_DEV.md
                # §17), so a reader can find the query in the app from the
                # document. table_seq is per datasource, hence the datasource
                # name alongside it.
                "name": f"Query {query.table_seq}",
                "datasource": datasource.name,
                "dialect": dialects[datasource.id],
                "status": query.get_status_display(),
                "prompt": query.prompt,
                "source_sql": query.source_sql,
            }
        )

    return {"data": {"queries": entries}, "status": "ok" if entries else "empty"}
