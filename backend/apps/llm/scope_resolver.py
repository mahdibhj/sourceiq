"""Resolves an LLMCallLog's (scope_type, scope_id) pair — a plain IntegerField,
not a real FK, since a single log row can point at any of several unrelated
models — into a human-readable name and a frontend URL, for the AI Logs tab
(ARCHITECTURE.md's `LLMCallLog`; see ProjectSettings' AI Logs tab).

Imports are deliberately local to each branch, not top-level: `apps.llm` sits
early in the app dependency order (BACKEND_ARCHITECTURE.md's
`... datasources → llm → catalog → kpis → sqldev → agents_*`) — everything downstream already imports `apps.llm.client`, so a
module-level import here of `catalog`/`kpis`/`sqldev` models would
risk the reverse edge turning into a real import cycle.

Never raises on a stale/deleted target — a log row referencing an object
that's since been deleted is expected (logs outlive the things they
describe), so a lookup miss just means "no name/link to show", not an error.
"""


def _table_name(table):
    return f"{table.schema_name}.{table.table_name}"


def resolve_scope(log):
    """Returns (name, url) — url is project-relative (e.g. "/orgs/acme/projects/3/catalog?openTable=9"),
    or (None, None) if there's no scope, or the scope no longer resolves to a real row."""
    if not log.scope_type or log.scope_id is None:
        return None, None

    org_slug = log.project.organization.slug
    base = f"/orgs/{org_slug}/projects/{log.project_id}"
    scope_id = log.scope_id

    if log.scope_type == "datasource":
        from apps.datasources.models import DataSource

        obj = DataSource.objects.filter(pk=scope_id).first()
        if not obj:
            return None, None
        return obj.name, f"{base}/catalog?openDatasource={scope_id}"

    if log.scope_type == "table":
        from apps.catalog.models import DsTable

        obj = DsTable.objects.filter(pk=scope_id).first()
        if not obj:
            return None, None
        return _table_name(obj), f"{base}/catalog?openTable={scope_id}"

    if log.scope_type == "column":
        from apps.catalog.models import DsColumn

        obj = DsColumn.objects.filter(pk=scope_id).select_related("ds_table").first()
        if not obj:
            return None, None
        # Columns have no detail view of their own — the column lives inside
        # its table's tab, so the link opens that table (not scrolled/highlighted
        # to the exact column, same "land on the right screen" bar as the other
        # scope types without a dedicated per-item route).
        return f"{_table_name(obj.ds_table)}.{obj.name}", f"{base}/catalog?openTable={obj.ds_table_id}"

    if log.scope_type == "document":
        from apps.kpis.models import DocResource

        obj = DocResource.objects.filter(pk=scope_id).first()
        if not obj:
            return None, None
        return obj.title, f"{base}/kpis/documents?openDocument={scope_id}"

    if log.scope_type == "ds_document":
        from apps.knowledge.models import DsDocument

        obj = DsDocument.objects.filter(pk=scope_id).select_related("datasource").first()
        if not obj:
            return None, None
        # Datasource documentation lives inside the Catalog explorer's
        # datasource dashboard, not in a route of its own.
        return obj.title, f"{base}/catalog?openDatasource={obj.datasource_id}&openDocument={scope_id}"

    if log.scope_type == "kpi":
        from apps.kpis.models import ProjectKpi

        obj = ProjectKpi.objects.filter(pk=scope_id).first()
        if not obj:
            return None, None
        return obj.name, f"{base}/kpis?openKpi={scope_id}"

    if log.scope_type == "project":
        return log.project.name, base

    if log.scope_type == "query_exec":
        from apps.sqldev.models import QueryExec

        obj = QueryExec.objects.filter(pk=scope_id).select_related("datasource").first()
        if not obj:
            return None, None
        return f"Query on {obj.datasource.name} #{scope_id}", f"{base}/sqldev?openQueryExec={scope_id}"

    if log.scope_type == "workflow_node":
        from apps.agents_studio.models import WorkflowDefinition

        # scope_id is the *workflow's* id, not a node id — the "chat with AI"
        # config assist (AGENT_BUILDER.md) can be called for a node that
        # only exists in the canvas's local state and has no real row yet, so
        # there's nothing more specific to point at than the workflow itself.
        obj = WorkflowDefinition.objects.filter(pk=scope_id).first()
        if not obj:
            return None, None
        return obj.name, f"{base}/agents-studio/{scope_id}"

    return None, None
