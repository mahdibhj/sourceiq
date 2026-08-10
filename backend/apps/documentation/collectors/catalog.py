"""Catalog blocks (spec §3): catalog_summary, catalog_table_list,
catalog_table_detail, catalog_relations, data_quality, catalog_erd.

Blocks point at data by scope (``config.scope.datasource_ids``); empty = all.
``catalog_table_detail`` carries an explicit cap and reports what it truncated —
never a silent drop (spec §10 #2)."""

from django.db.models import Count, Q, Sum

from apps.catalog.models import DsColumn, DsTable, TableRelation
from apps.catalog.quality import assess_quality

from .registry import register

# Default cap for the heaviest block; overridable via config.limit.
TABLE_DETAIL_CAP = 150


def _tables_qs(section, ctx):
    ds_ids = ctx.scope(section, "datasource_ids")
    qs = DsTable.objects.filter(datasource__project=ctx.project)
    if ds_ids:
        qs = qs.filter(datasource_id__in=ds_ids)
    return qs.select_related("datasource").order_by("datasource__name", "schema_name", "table_name")


def _table_label(table):
    return f"{table.schema_name}.{table.table_name}"


@register("catalog_summary")
def catalog_summary(section, ctx):
    tables = _tables_qs(section, ctx)
    table_count = tables.count()
    columns = DsColumn.objects.filter(ds_table__in=tables)
    column_count = columns.count()
    total_rows = tables.aggregate(total=Sum("row_count"))["total"] or 0

    column_ids = list(columns.values_list("id", flat=True))
    relation_count = (
        TableRelation.objects.filter(Q(from_column_id__in=column_ids) | Q(to_column_id__in=column_ids))
        .distinct()
        .count()
    )

    role_labels = dict(DsTable.TableRole.choices)
    roles = [
        {"role": role_labels.get(row["table_role"], row["table_role"]), "count": row["count"]}
        for row in tables.values("table_role").annotate(count=Count("id")).order_by("-count")
    ]

    return {
        "data": {
            "table_count": table_count,
            "column_count": column_count,
            "relation_count": relation_count,
            "total_rows": total_rows,
            "roles": roles,
        },
        "status": "ok" if table_count else "empty",
    }


@register("catalog_table_list")
def catalog_table_list(section, ctx):
    tables = _tables_qs(section, ctx)
    rows = [
        {
            "table": _table_label(table),
            "datasource": table.datasource.name,
            "business_entity": table.business_entity,
            "grain": table.grain,
            "role": table.get_table_role_display(),
            "freshness": table.get_freshness_display(),
            "row_count": table.row_count,
            "documentation_status": table.get_documentation_status_display(),
        }
        for table in tables
    ]
    return {"data": {"tables": rows}, "status": "ok" if rows else "empty"}


@register("catalog_table_detail")
def catalog_table_detail(section, ctx):
    limit = (section.config or {}).get("limit") or TABLE_DETAIL_CAP
    tables = list(_tables_qs(section, ctx).prefetch_related("columns")[: limit + 1])
    truncated = len(tables) > limit
    if truncated:
        tables = tables[:limit]
        ctx.note(f"catalog_table_detail: showing the first {limit} tables; more were omitted.")

    cards = []
    for table in tables:
        columns = [
            {
                "name": column.name,
                "data_type": column.data_type,
                "is_primary_key": column.is_primary_key,
                "is_nullable": column.is_nullable,
                "description": column.description or column.ai_description,
                "profiling": _column_profiling(column),
            }
            for column in table.columns.all()
        ]
        cards.append(
            {
                "table": _table_label(table),
                "datasource": table.datasource.name,
                "description": table.description or table.ai_description,
                "grain": table.grain,
                "role": table.get_table_role_display(),
                "business_entity": table.business_entity,
                "is_append_only": table.is_append_only,
                "row_count": table.row_count,
                "columns": columns,
            }
        )
    return {
        "data": {"tables": cards, "truncated": truncated},
        "status": "ok" if cards else "empty",
    }


def _column_profiling(column):
    stats = column.profiling_stats or {}
    if not isinstance(stats, dict):
        return {}
    # Allow-list of the profiling keys the catalog writes.
    return {
        key: stats.get(key)
        for key in ("null_count", "distinct_count", "min", "max")
        if stats.get(key) is not None
    }


@register("catalog_relations")
def catalog_relations(section, ctx):
    tables = _tables_qs(section, ctx)
    column_ids = list(DsColumn.objects.filter(ds_table__in=tables).values_list("id", flat=True))
    relations = (
        TableRelation.objects.filter(Q(from_column_id__in=column_ids) | Q(to_column_id__in=column_ids))
        .select_related("from_column__ds_table", "to_column__ds_table")
        .distinct()
    )
    rows = []
    for relation in relations:
        rows.append(
            {
                "from_table": _table_label(relation.from_column.ds_table),
                "from_column": relation.from_column.name,
                "to_table": _table_label(relation.to_column.ds_table),
                "to_column": relation.to_column.name,
                "relation_type": relation.get_relation_type_display(),
                "role": relation.get_relationship_role_display(),
                "confidence": float(relation.confidence) if relation.confidence is not None else None,
                "is_validated": relation.is_validated,
            }
        )
    return {"data": {"relations": rows}, "status": "ok" if rows else "empty"}


# Each findings list is capped so one bad datasource can't turn the document
# into 400 rows of noise; what was cut is always reported (spec §10 #2).
FINDINGS_CAP = 25


@register("data_quality")
def data_quality(section, ctx):
    """Aggregated profiling (spec §3): mostly-null columns, constant columns,
    tables with no primary key, empty tables — the same findings as the
    Quality & Integrity screen (`apps.catalog.quality`), capped for print.

    Reads only what profiling already computed — this block runs no query
    against a datasource.
    """
    report = assess_quality(_tables_qs(section, ctx))

    def _cap(items, name):
        if len(items) <= FINDINGS_CAP:
            return items, 0
        ctx.note(f"data_quality: showing {FINDINGS_CAP} of {len(items)} {name}.")
        return items[:FINDINGS_CAP], len(items) - FINDINGS_CAP

    mostly_null, mostly_null_more = _cap(
        [{"column": f"{row['table']}.{row['column']}", "null_percent": row["null_percent"]} for row in report.mostly_null],
        "mostly-null columns",
    )
    constant_columns, constant_more = _cap(
        [f"{row['table']}.{row['column']}" for row in report.constant_columns], "constant columns"
    )
    without_primary_key, no_pk_more = _cap(
        [row["table"] for row in report.without_primary_key], "tables without a primary key"
    )

    if report.not_profiled:
        ctx.note(f"data_quality: {len(report.not_profiled)} table(s) have never been profiled.")

    return {
        "data": {
            "table_count": report.table_count,
            "not_profiled_count": len(report.not_profiled),
            "empty_tables": [row["table"] for row in report.empty_tables],
            "without_primary_key": without_primary_key,
            "without_primary_key_more": no_pk_more,
            "mostly_null": mostly_null,
            "mostly_null_more": mostly_null_more,
            "constant_columns": constant_columns,
            "constant_columns_more": constant_more,
        },
        "status": "ok" if report.table_count else "empty",
    }


# Beyond this many tables an ERD stops being a diagram and becomes a wall; the
# block draws the first N and says how many it left out (spec §10 #2).
ERD_TABLE_CAP = 40


@register("catalog_erd")
def catalog_erd(section, ctx):
    """Catalog ERD (spec §3) — an SVG, plus the same graph as a textual edge
    list so the Word export loses the picture but not the information
    (`diagrams.py` explains why Word gets no SVG).
    """
    from ..diagrams import render_erd

    tables = list(_tables_qs(section, ctx))
    truncated = 0
    if len(tables) > ERD_TABLE_CAP:
        truncated = len(tables) - ERD_TABLE_CAP
        tables = tables[:ERD_TABLE_CAP]
        ctx.note(f"catalog_erd: drawing {ERD_TABLE_CAP} tables, {truncated} omitted.")

    drawn_ids = {table.id for table in tables}
    column_to_table = {}
    for column in DsColumn.objects.filter(ds_table__in=tables).values("id", "ds_table_id"):
        column_to_table[column["id"]] = column["ds_table_id"]

    relations = (
        TableRelation.objects.filter(from_column_id__in=column_to_table, to_column_id__in=column_to_table)
        .select_related("from_column__ds_table", "to_column__ds_table")
        .distinct()
    )

    edges = []
    edge_rows = []
    for relation in relations:
        from_table = column_to_table.get(relation.from_column_id)
        to_table = column_to_table.get(relation.to_column_id)
        if from_table not in drawn_ids or to_table not in drawn_ids:
            continue
        edges.append({"from_id": from_table, "to_id": to_table})
        edge_rows.append(
            {
                "from": f"{_table_label(relation.from_column.ds_table)}.{relation.from_column.name}",
                "to": f"{_table_label(relation.to_column.ds_table)}.{relation.to_column.name}",
                "relation_type": relation.get_relation_type_display(),
            }
        )

    svg = render_erd(
        [
            {"id": table.id, "label": _table_label(table), "datasource": table.datasource.name}
            for table in tables
        ],
        edges,
    )

    return {
        "data": {
            "svg": svg,
            "table_count": len(tables),
            "truncated": truncated,
            # The Word fallback, and a readable index under the picture in HTML.
            "edges": edge_rows,
        },
        "status": "ok" if tables else "empty",
    }
