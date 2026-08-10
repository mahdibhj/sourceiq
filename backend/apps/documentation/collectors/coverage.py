"""Documentation coverage — the guard-rail (spec §5).

Reuses the spirit of ``catalog/readiness.py`` (which only covers grain / business
key / relation acknowledgement) and adds the checks §5 asks for that readiness
doesn't: missing description / business_entity, unvalidated relations, validated
KPIs without lineage. Warns, never blocks.

``compute_coverage(project)`` is reusable by the coverage badge endpoint; the
``coverage_report`` block simply wraps it.
"""

from apps.catalog.models import DsColumn, DsTable, TableRelation
from apps.kpis.models import ProjectKpi

from .registry import register

# Cap the name lists that surface in a snapshot so a huge catalog can't bloat it.
_NAME_CAP = 100


def _label(table):
    return f"{table.schema_name}.{table.table_name}"


def _capped(names):
    names = list(names)
    if len(names) <= _NAME_CAP:
        return names, 0
    return names[:_NAME_CAP], len(names) - _NAME_CAP


def compute_coverage(project):
    tables = list(DsTable.objects.filter(datasource__project=project))
    tables_total = len(tables)
    documented = [t for t in tables if t.documentation_status == DsTable.DocumentationStatus.READY]
    missing_description = [_label(t) for t in tables if not (t.description or t.ai_description)]
    missing_grain = [_label(t) for t in tables if not t.grain]
    missing_business_entity = [_label(t) for t in tables if not t.business_entity]

    columns = DsColumn.objects.filter(ds_table__datasource__project=project)
    columns_total = columns.count()
    columns_missing_description = columns.filter(description="", ai_description="").count()

    relations = TableRelation.objects.filter(from_column__ds_table__datasource__project=project)
    relations_total = relations.count()
    relations_unvalidated = relations.filter(is_validated=False).count()

    validated_kpis = ProjectKpi.objects.filter(
        project=project, is_archived=False, status=ProjectKpi.Status.VALIDATED
    ).select_related("domain")
    kpis_without_lineage = [kpi.name for kpi in validated_kpis if not kpi.lineage.exists()]

    md, md_more = _capped(missing_description)
    mg, mg_more = _capped(missing_grain)
    mbe, mbe_more = _capped(missing_business_entity)

    percent = round(100 * len(documented) / tables_total) if tables_total else 100

    return {
        "score": {
            "tables_documented": len(documented),
            "tables_total": tables_total,
            "percent": percent,
        },
        "tables": {
            "total": tables_total,
            "missing_description": md,
            "missing_description_more": md_more,
            "missing_grain": mg,
            "missing_grain_more": mg_more,
            "missing_business_entity": mbe,
            "missing_business_entity_more": mbe_more,
        },
        "columns": {"total": columns_total, "missing_description": columns_missing_description},
        "relations": {"total": relations_total, "unvalidated": relations_unvalidated},
        "kpis": {"validated_without_lineage": kpis_without_lineage},
    }


@register("coverage_report")
def coverage_report(section, ctx):
    return {"data": compute_coverage(ctx.project)}
