"""KPI + cross-cutting blocks (spec §3): kpi_catalog, kpi_lineage,
kpi_source_documents, glossary.

Archived KPIs are excluded. Scope is ``config.scope.domain_ids`` (empty = all)."""

from itertools import groupby

from apps.catalog.models import DsTable
from apps.kpis.models import KpiDomain, ProjectKpi

from .registry import register


def _kpis_qs(section, ctx):
    domain_ids = ctx.scope(section, "domain_ids")
    qs = ProjectKpi.objects.filter(project=ctx.project, is_archived=False)
    if domain_ids:
        qs = qs.filter(domain_id__in=domain_ids)
    return qs


@register("kpi_catalog")
def kpi_catalog(section, ctx):
    domain_ids = ctx.scope(section, "domain_ids")
    kpis = (
        ProjectKpi.objects.filter(project=ctx.project, is_archived=False)
        .select_related("domain")
        .order_by("domain__name", "name")
    )
    if domain_ids:
        kpis = kpis.filter(domain_id__in=domain_ids)

    domains = []
    for domain_name, group in groupby(kpis, key=lambda k: k.domain.name):
        domains.append(
            {
                "domain": domain_name,
                "kpis": [
                    {
                        "name": kpi.name,
                        "description": kpi.description,
                        "formula": kpi.formula or "",
                        "granularity": kpi.granularity or "",
                        "status": kpi.get_status_display(),
                    }
                    for kpi in group
                ],
            }
        )
    return {"data": {"domains": domains}, "status": "ok" if domains else "empty"}


@register("kpi_lineage")
def kpi_lineage(section, ctx):
    """Per validated KPI, the real catalog columns that compute it — the
    business-to-physical traceability the spec calls the product's selling
    point (§3). Only `validated` KPIs: a draft KPI's lineage isn't a claim the
    document should make on the project's behalf.
    """
    kpis = (
        _kpis_qs(section, ctx)
        .filter(status=ProjectKpi.Status.VALIDATED)
        .select_related("domain")
        .prefetch_related("lineage__ds_column__ds_table__datasource")
        .order_by("domain__name", "name")
    )

    entries = []
    missing_lineage = []
    for kpi in kpis:
        rows = [
            {
                "column": (
                    f"{link.ds_column.ds_table.schema_name}."
                    f"{link.ds_column.ds_table.table_name}.{link.ds_column.name}"
                ),
                "datasource": link.ds_column.ds_table.datasource.name,
                "role": link.get_role_display(),
                "aggregation": link.get_aggregation_display(),
            }
            for link in kpi.lineage.all()
        ]
        if not rows:
            # Server-side rules require lineage before a KPI can be validated,
            # so this should be empty — reported rather than hidden if it isn't.
            missing_lineage.append(kpi.name)
            continue
        entries.append(
            {
                "kpi": kpi.name,
                "domain": kpi.domain.name,
                "formula": kpi.formula or "",
                "granularity": kpi.granularity or "",
                "columns": rows,
            }
        )

    if missing_lineage:
        ctx.note(f"kpi_lineage: {len(missing_lineage)} validated KPI(s) have no lineage recorded.")

    return {
        "data": {"entries": entries, "missing_lineage": missing_lineage},
        "status": "ok" if entries else "empty",
    }


@register("kpi_source_documents")
def kpi_source_documents(section, ctx):
    """The business documents the KPIs were extracted from, each with the
    verbatim excerpt that justified its KPIs — what makes a KPI auditable back
    to the client's own wording."""
    kpis = _kpis_qs(section, ctx).select_related("doc_resource").order_by("name")

    documents: dict[int, dict] = {}
    orphans = []
    for kpi in kpis:
        excerpt = {"kpi": kpi.name, "excerpt": kpi.source_excerpt, "status": kpi.get_status_display()}
        resource = kpi.doc_resource
        if resource is None:
            # Hand-written KPIs have no source document; they belong in the
            # block as "no document", not dropped from it.
            orphans.append(excerpt)
            continue
        entry = documents.setdefault(
            resource.id,
            {
                "title": resource.title,
                "file_type": resource.get_file_type_display(),
                "uploaded_at": resource.uploaded_at.date().isoformat() if resource.uploaded_at else "",
                "kpis": [],
            },
        )
        entry["kpis"].append(excerpt)

    return {
        "data": {"documents": list(documents.values()), "without_document": orphans},
        "status": "ok" if documents or orphans else "empty",
    }


@register("glossary")
def glossary(section, ctx):
    project = ctx.project
    entities = sorted(
        {
            table.business_entity
            for table in DsTable.objects.filter(datasource__project=project).exclude(business_entity="")
        }
    )
    domains = [
        {"name": domain.name, "description": domain.description}
        for domain in KpiDomain.objects.filter(kpis__project=project).distinct().order_by("name")
    ]
    return {
        "data": {"business_entities": entities, "domains": domains},
        "status": "ok" if entities or domains else "empty",
    }
