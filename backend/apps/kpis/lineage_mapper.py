"""Lineage Mapper agent — bridges a KPI's free-text formula/description to
actual DsColumns, proposing (unsaved) lineage suggestions. Synchronous, not a
Celery task — run inline when a human moves a KPI toward validation. See
KPI_PROCESSING.md for why this reads profiling_stats + description text
directly instead of a pre-classified column_role field, and for why table
relevance is filtered *and* top-N capped before the column prompt is built
(otherwise the column-level prompt scales with every documented column
project-wide, heavy enough on large catalogs to push the request worker's
memory past its limit; a percentage floor alone doesn't bound it either,
since a catalog can have many tables that are all plausibly relevant).
"""

from django.db.models import Q

from apps.catalog.models import DsColumn, DsTable
from apps.llm.client import generate_structured

from .models import KpiMetricLineage

# A table only needs to be plausible, not likely, to be worth inspecting at
# the column level — this is a cheap net-widener before the expensive step,
# not a second guess at the final answer.
TABLE_RELEVANCE_THRESHOLD = 5

# Hard cap applied on top of the floor above. The floor alone doesn't bound
# the column-level prompt on a catalog with many plausibly-relevant tables —
# hit live on a 247-table project where 72 tables cleared a 5% floor, still
# carrying 10k+ documented columns into stage two (a ~517k-token prompt, ~80s
# round trip, and a source of "backend eventually succeeds, frontend already
# timed out" failures). Keeping only the model's top-scored candidates bounds
# the worst case regardless of how many tables clear the floor.
TABLE_TOP_N = 15


def _ready_tables(project):
    return DsTable.objects.filter(
        datasource__project=project,
        documentation_status=DsTable.DocumentationStatus.READY,
    )


def _tables_summary(tables):
    lines = []
    for t in tables:
        description = t.description or t.ai_description or "(no description)"
        bits = [b for b in (t.business_entity, t.grain) if b]
        extra = f" ({'; '.join(bits)})" if bits else ""
        lines.append(f"- id={t.id}, {t.schema_name}.{t.table_name}{extra}: {description}")
    return "\n".join(lines) if lines else "(no ready tables in this project yet)"


def _filter_relevant_tables(kpi, tables, provider, triggered_by):
    """First-pass LLM call: rate each ready table's likelihood of containing
    columns needed for this KPI, using only table-level description/grain —
    not the full column list — so the second, column-level prompt only has to
    summarize columns from tables actually in play instead of every documented
    column in the project."""
    prompt = f"""You are a business analyst assistant helping locate which database tables are relevant to a KPI.

KPI: {kpi.name}
Description: {kpi.description}
Formula (business language): {kpi.formula or "(not stated)"}
Granularity: {kpi.granularity or "(not stated)"}

Tables available (only refer to a table by its exact id — never invent one):
{_tables_summary(tables)}

For each table, estimate the likelihood (0-100) that one or more of its columns are needed to compute this KPI (as a numerator, denominator, filter, or grouping dimension). Err on the side of including a table if it's plausibly relevant — a second, more detailed pass will do the precise column-level selection.

Respond with ONLY a JSON object, no markdown code fences, no commentary, in exactly this shape:
{{
  "tables": [
    {{"table_id": <id from the list above>, "likelihood": <0-100 integer>}}
  ]
}}"""

    result = generate_structured(
        project=kpi.project,
        task_name="suggest_lineage_table_filter",
        prompt=prompt,
        provider=provider,
        scope_type="kpi",
        scope_id=kpi.id,
        triggered_by=triggered_by,
    )

    tables_by_id = {t.id: t for t in tables}
    scored = []
    for row in result.get("tables", []):
        table = tables_by_id.get(row.get("table_id"))
        likelihood = row.get("likelihood")
        if table is not None and isinstance(likelihood, (int, float)) and likelihood >= TABLE_RELEVANCE_THRESHOLD:
            scored.append((likelihood, table))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [table for _, table in scored[:TABLE_TOP_N]]


def _documented_columns(tables):
    return (
        DsColumn.objects.filter(ds_table__in=tables)
        .exclude(Q(description="") & Q(ai_description=""))
        .select_related("ds_table")
    )


def _columns_summary(columns):
    lines = []
    for c in columns:
        description = c.description or c.ai_description
        stats = c.profiling_stats or {}
        stat_bits = [f"{key}={stats[key]}" for key in ("distinct_count", "null_count") if key in stats]
        stat_str = f" ({', '.join(stat_bits)})" if stat_bits else ""
        lines.append(
            f"- id={c.id}, {c.ds_table.schema_name}.{c.ds_table.table_name}.{c.name} "
            f"[{c.data_type}]{stat_str}: {description}"
        )
    return "\n".join(lines) if lines else "(no documented columns on ready tables yet)"


def _client_documentation(project, tables, columns):
    """How the client says a metric is computed (DATASOURCE_KNOWLEDGE.md).
    Scoped to the columns already filtered as relevant, so the block stays
    small on the prompt that's already the heaviest one here."""
    from apps.knowledge.context import insights_block
    from apps.knowledge.models import DocInsight, UsageTag

    block = insights_block(
        project=project,
        usage_tag=UsageTag.KPI,
        tables=tables,
        columns=columns,
        kinds=[
            DocInsight.Kind.CALCULATION,
            DocInsight.Kind.KPI_DEFINITION,
            DocInsight.Kind.BUSINESS_RULE,
            DocInsight.Kind.GLOSSARY,
        ],
        max_items=10,
        max_chars=2000,
    )
    return f"\n{block}\n" if block else ""


def suggest_lineage(kpi, provider=None, triggered_by=None):
    tables = list(_ready_tables(kpi.project))
    if not tables:
        return {
            "lineage": [],
            "insufficient_data_reason": "No documented columns on ready tables yet in this project.",
        }

    relevant_tables = _filter_relevant_tables(kpi, tables, provider, triggered_by)
    if not relevant_tables:
        return {
            "lineage": [],
            "insufficient_data_reason": "No ready table looked relevant enough to this KPI to inspect its columns.",
        }

    columns = list(_documented_columns(relevant_tables))
    if not columns:
        return {
            "lineage": [],
            "insufficient_data_reason": "No documented columns on ready tables yet in this project.",
        }

    columns_by_id = {c.id: c for c in columns}

    prompt = f"""You are a business analyst assistant. A KPI has been defined in business terms below; your job is to identify which real, already-documented database columns compute it.

KPI: {kpi.name}
Description: {kpi.description}
Formula (business language): {kpi.formula or "(not stated)"}
Granularity: {kpi.granularity or "(not stated)"}

Documented columns available (only pick from this list by its exact id — never invent a column id):
{_columns_summary(columns)}
{_client_documentation(kpi.project, relevant_tables, columns)}
For each column you select, assign it a role:
- numerator / denominator: a measure directly used in the formula's calculation
- filter: restricts which rows count (e.g. a status column limiting to "completed" orders)
- grouping: the dimension the KPI is broken down by (e.g. region, customer)

And an aggregation (only meaningful for numerator/denominator): sum, avg, count, count_distinct, min, max, or none.

If no combination of the columns above can plausibly compute this KPI, return an empty "lineage" list and explain why in "insufficient_data_reason" rather than forcing a bad match.

Respond with ONLY a JSON object, no markdown code fences, no commentary, in exactly this shape:
{{
  "lineage": [
    {{"column_id": <id from the list above>, "role": "<numerator|denominator|filter|grouping>", "aggregation": "<sum|avg|count|count_distinct|min|max|none>"}}
  ],
  "insufficient_data_reason": "<explanation, or null if lineage is non-empty>"
}}"""

    result = generate_structured(
        project=kpi.project,
        task_name="suggest_lineage",
        prompt=prompt,
        provider=provider,
        scope_type="kpi",
        scope_id=kpi.id,
        triggered_by=triggered_by,
    )

    valid_roles = {choice[0] for choice in KpiMetricLineage.Role.choices}
    valid_aggregations = {choice[0] for choice in KpiMetricLineage.Aggregation.choices}
    suggestions = []
    for row in result.get("lineage", []):
        column = columns_by_id.get(row.get("column_id"))
        role = row.get("role")
        aggregation = row.get("aggregation", "none")
        # Guardrail: never suggest a column outside the exact set we handed the
        # model, or a role/aggregation outside the real enum.
        if not column or role not in valid_roles or aggregation not in valid_aggregations:
            continue
        suggestions.append(
            {
                "ds_column": column.id,
                "ds_column_name": f"{column.ds_table.schema_name}.{column.ds_table.table_name}.{column.name}",
                "role": role,
                "aggregation": aggregation,
            }
        )

    return {
        "lineage": suggestions,
        "insufficient_data_reason": result.get("insufficient_data_reason") if not suggestions else None,
    }
