"""Preview execution — runs QueryExec.source_sql against its real DataSource
and records the outcome. Synchronous (SQL_DEV.md §4): this is an interactive
dev-loop action a human is actively waiting on.
"""

from django.utils import timezone

from apps.datasources.connectors import run_read_only_query

from .models import QueryExec


def run_preview(query_exec):
    """A failed preview is a normal, successfully-reported outcome (status
    becomes `failed`, execution_log holds the real error) — never raised as an
    API error. Only a missing SQL string is a caller precondition violation,
    raised as ValueError for the view to turn into a 400."""
    sql = query_exec.source_sql
    if not sql.strip():
        raise ValueError("There is no SQL to preview yet.")

    try:
        result = run_read_only_query(query_exec.datasource, sql)
    except Exception as exc:  # noqa: BLE001 — surfaced verbatim as execution_log (bad SQL or a real DB error)
        query_exec.execution_log = str(exc)
        query_exec.status = QueryExec.Status.FAILED
        query_exec.executed_at = timezone.now()
        query_exec.save()
        return query_exec

    query_exec.preview_sample = result
    query_exec.execution_log = ""
    query_exec.executed_at = timezone.now()
    query_exec.last_previewed_sql = sql
    if query_exec.status in (QueryExec.Status.DRAFT, QueryExec.Status.FAILED):
        query_exec.status = QueryExec.Status.GENERATED
    query_exec.save()
    return query_exec
