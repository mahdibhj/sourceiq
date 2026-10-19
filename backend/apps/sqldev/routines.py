"""Views, stored procedures and functions of a source (SQL_DEV.md §18).

`scan_datasource_routines` reads every definition through the datasource's
connector (`Connector.list_routines`, the guarded read-only path), analyses
each one statically (`routine_analysis`) and syncs `SourceRoutine` rows.
`routine_payload` serves one routine with its references resolved against
the catalog *now* (`sql_lineage.resolve_references`), the same never-guess
rules as a query's lineage.
"""

from django.db import transaction
from django.utils import timezone

from apps.datasources.connectors import get_connector

from .column_lineage import ColumnCatalog, column_lineage
from .models import RoutineScan, SourceRoutine
from .routine_analysis import analyse_definition
from .sql_lineage import catalog_index, resolve_references


def scan_datasource_routines(datasource) -> RoutineScan:
    """Fetches, analyses and stores `datasource`'s routines; records the
    outcome on its `RoutineScan`. A failure (unsupported source, connection
    error, timeout) leaves the routines of the previous scan untouched."""
    scan, _ = RoutineScan.objects.get_or_create(datasource=datasource)
    scan.status = RoutineScan.Status.RUNNING
    scan.started_at = timezone.now()
    scan.finished_at = None
    scan.error = ""
    scan.save()

    connector = get_connector(datasource)
    try:
        fetched = connector.list_routines()
    except Exception as exc:  # noqa: BLE001 — surfaced verbatim as the scan's diagnostic
        scan.status = RoutineScan.Status.FAILED
        scan.error = str(exc) or exc.__class__.__name__
        scan.finished_at = timezone.now()
        scan.save()
        return scan

    dialect = connector.dialect.code
    now = timezone.now()
    catalog = None
    with transaction.atomic():
        existing = {
            (r.schema_name, r.name, r.signature, r.kind): r for r in SourceRoutine.objects.filter(datasource=datasource)
        }
        kept = set()
        for item in fetched["routines"]:
            key = (item["schema_name"], item["name"], item["signature"], item["kind"])
            if key in kept:
                continue
            kept.add(key)
            analysis = analyse_definition(item["definition"] or "", dialect)
            routine = existing.get(key) or SourceRoutine(
                datasource=datasource,
                schema_name=item["schema_name"],
                name=item["name"],
                signature=item["signature"],
                kind=item["kind"],
            )
            routine.definition = item["definition"] or ""
            routine.tables_read = analysis["reads"]
            routine.tables_written = analysis["writes"]
            routine.calls = analysis["calls"]
            routine.warnings = analysis["warnings"]
            if item["kind"] == SourceRoutine.Kind.VIEW and item["definition"]:
                # A view is one SELECT: its columns can be traced (§7). A
                # procedure body is not — reads/writes stay table-level.
                catalog = catalog or ColumnCatalog(datasource)
                routine.column_lineage = column_lineage(
                    item["definition"], dialect_code=dialect, catalog=catalog
                )
            else:
                routine.column_lineage = {}
            routine.fetched_at = now
            routine.save()
        stale = [r.id for key, r in existing.items() if key not in kept]
        if stale:
            SourceRoutine.objects.filter(id__in=stale).delete()

    scan.status = RoutineScan.Status.SUCCESS
    scan.routine_count = len(kept)
    scan.truncated = bool(fetched.get("truncated"))
    scan.finished_at = timezone.now()
    scan.save()
    return scan


def _resolved(refs, index):
    """Raw references → `[{"reference", "status", "table_id", "table"}]`, in
    the definition's order."""
    resolution = resolve_references(refs, index=index)
    tables = {raw: table for raw, table in resolution["tables"]}
    ambiguous = set(resolution["ambiguous"])
    out = []
    for raw in refs:
        table = tables.get(raw)
        if table is not None:
            out.append(
                {
                    "reference": raw,
                    "status": "resolved",
                    "table_id": table.id,
                    "table": f"{table.schema_name}.{table.table_name}",
                }
            )
        else:
            out.append(
                {
                    "reference": raw,
                    "status": "ambiguous" if raw in ambiguous else "unresolved",
                    "table_id": None,
                    "table": None,
                }
            )
    return out


def refresh_column_sources(lineage, catalog) -> dict:
    """A stored column lineage with its catalog ids re-read: a source column
    re-introspected since the scan keeps its link, one gone from the catalog
    turns `unresolved` instead of pointing at a deleted row."""
    if not lineage:
        return lineage
    by_name = {
        (f"{t.schema_name}.{t.table_name}".lower(), name): (t, column)
        for t in catalog.by_key.values()
        for name, column in catalog.columns.get(t.id, {}).items()
    }
    columns = []
    for item in lineage.get("columns", []):
        sources = []
        for source in item.get("sources", []):
            if source.get("status") == "resolved":
                found = by_name.get(((source.get("table") or "").lower(), (source.get("column") or "").lower()))
                if found:
                    table, column = found
                    source = {**source, "table_id": table.id, "column_id": column.id}
                else:
                    source = {**source, "status": "unresolved", "table_id": None, "table": None,
                              "column_id": None, "column": None}
            sources.append(source)
        columns.append({**item, "sources": sources})
    return {**lineage, "columns": columns}


def routine_payload(routine, index, with_definition=False, catalog=None) -> dict:
    """One routine as the API serves it. `index` is the datasource's
    `catalog_index`, built once per datasource by the caller; `catalog` (a
    `column_lineage.ColumnCatalog`) likewise, built on demand for views."""
    own_table = None
    if routine.kind == SourceRoutine.Kind.VIEW:
        # A view the catalog introspected as a table: link the two.
        candidates = [
            t
            for t in index.get(routine.name.lower(), [])
            if (t.schema_name or "").lower() == routine.schema_name.lower()
        ]
        own_table = candidates[0].id if len(candidates) == 1 else None
    payload = {
        "id": routine.id,
        "datasource_id": routine.datasource_id,
        "schema_name": routine.schema_name,
        "name": routine.name,
        "signature": routine.signature,
        "kind": routine.kind,
        "table_id": own_table,
        "reads": _resolved(routine.tables_read, index),
        "writes": _resolved(routine.tables_written, index),
        "calls": list(routine.calls),
        "warnings": list(routine.warnings),
        "column_lineage": None,
        "fetched_at": routine.fetched_at,
    }
    if routine.column_lineage:
        catalog = catalog or ColumnCatalog(index=index)
        payload["column_lineage"] = refresh_column_sources(routine.column_lineage, catalog)
    if with_definition:
        payload["definition"] = routine.definition
    return payload


def scan_payload(datasource) -> dict:
    """The datasource's routine-scan state, for a "Scan" button."""
    scan = RoutineScan.objects.filter(datasource=datasource).first()
    return {
        "datasource_id": datasource.id,
        "datasource": datasource.name,
        "supported": get_connector(datasource).supports_routines,
        "status": scan.status if scan else None,
        "error": scan.error if scan else "",
        "routine_count": scan.routine_count if scan else 0,
        "truncated": scan.truncated if scan else False,
        "requested_at": scan.requested_at if scan else None,
        "finished_at": scan.finished_at if scan else None,
    }


def datasource_routines(datasource) -> list[dict]:
    index = catalog_index(datasource)
    routines = list(SourceRoutine.objects.filter(datasource=datasource))
    catalog = ColumnCatalog(index=index) if any(r.column_lineage for r in routines) else None
    return [routine_payload(r, index, catalog=catalog) for r in routines]
