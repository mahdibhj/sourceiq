"""Client-provided documentation blocks (DATASOURCE_KNOWLEDGE.md):
`datasource_documents` and `doc_insights`.

`doc_insights` publishes **accepted insights only**. A deliverable is not the
place to print an LLM's unreviewed hypothesis under a client's letterhead — the
same reason `kpi_lineage` only covers validated KPIs. What the block is really
for is the same argument that block makes: every rule shown carries the
document and page it came from.
"""

from apps.knowledge.models import DocInsight, DsDocument

from .registry import register

INSIGHT_CAP = 200


def _documents_qs(section, ctx):
    ds_ids = ctx.scope(section, "datasource_ids")
    queryset = DsDocument.objects.filter(datasource__project=ctx.project)
    if ds_ids:
        queryset = queryset.filter(datasource_id__in=ds_ids)
    return queryset.select_related("datasource").order_by("datasource__name", "-created_at")


@register("datasource_documents")
def datasource_documents(section, ctx):
    documents = _documents_qs(section, ctx)
    kind_labels = dict(DsDocument.SourceKind.choices)
    type_labels = dict(DsDocument.ContentType.choices)

    rows = [
        {
            "datasource": document.datasource.name,
            "title": document.title,
            "source_kind": kind_labels.get(document.source_kind, document.source_kind),
            "content_type": type_labels.get(document.content_type, document.content_type),
            "url": document.url,
            "summary": document.summary,
            "usage_tags": document.usage_tags or [],
            "insight_count": document.insights.filter(status=DocInsight.Status.ACCEPTED).count(),
            "created_at": document.created_at.date().isoformat(),
        }
        for document in documents
    ]
    return {"data": {"documents": rows}}


@register("doc_insights")
def doc_insights(section, ctx):
    documents = _documents_qs(section, ctx)
    queryset = (
        DocInsight.objects.filter(document__in=documents, status=DocInsight.Status.ACCEPTED)
        .select_related("document", "section", "ds_table", "ds_column__ds_table")
        .order_by("kind", "-confidence")
    )

    total = queryset.count()
    notes = []
    if total > INSIGHT_CAP:
        notes.append(f"{total - INSIGHT_CAP} further documented rules were not included (cap: {INSIGHT_CAP}).")

    kind_labels = dict(DocInsight.Kind.choices)
    grouped = {}
    for insight in queryset[:INSIGHT_CAP]:
        table = insight.ds_table or (insight.ds_column.ds_table if insight.ds_column_id else None)
        target = ""
        if insight.ds_column_id:
            target = f"{table.schema_name}.{table.table_name}.{insight.ds_column.name}"
        elif table:
            target = f"{table.schema_name}.{table.table_name}"

        source = insight.document.title
        if insight.section and insight.section.page_ref:
            source = f"{source} ({insight.section.page_ref})"

        grouped.setdefault(kind_labels.get(insight.kind, insight.kind), []).append(
            {
                "statement": insight.statement,
                "evidence": insight.evidence,
                "target": target,
                "source": source,
            }
        )

    return {
        "data": {"groups": [{"kind": kind, "insights": items} for kind, items in grouped.items()]},
        "notes": notes,
    }
