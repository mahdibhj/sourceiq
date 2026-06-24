"""Schema Narrator agent — drafts business-oriented descriptions for datasources,
tables, and columns from real structural + profiling facts. Never invents a
column/relation/value that isn't in the data handed to it. Table-level
classification fields (grain/business_entity/table_role/freshness) are written
directly and fully on every run (they're cheap to regenerate — see
DATASOURCE_DOC_AGENTS.md §1); `description` on every model always goes through
`ai_description` first, since a human may have invested real effort in
`description` and a regenerate must never silently clobber it.
"""

import json

from apps.llm.client import generate_structured

from .data_exposure import policy_for_table
from .models import DsColumn, DsTable, TableRelation

# `apps.knowledge` sits *after* `catalog` in the app dependency order
# (BACKEND_ARCHITECTURE.md) because its models FK into DsTable/DsColumn. So the
# import back into it is local to the function, not module-level — same rule,
# and same reason, as apps/llm/scope_resolver.py's local imports.


def _client_documentation(datasource, tables=None, columns=None, max_items=10, max_chars=2500):
    """Client-provided documentation relevant to what's being narrated
    (DATASOURCE_KNOWLEDGE.md). Returns "" — and so leaves the prompt
    exactly as it was before this module existed — on a datasource where
    nobody has uploaded anything."""
    from apps.knowledge.context import insights_block
    from apps.knowledge.models import UsageTag

    block = insights_block(
        datasource=datasource,
        usage_tag=UsageTag.CATALOG_DOC,
        tables=tables,
        columns=columns,
        max_items=max_items,
        max_chars=max_chars,
    )
    return f"\n\n{block}\n" if block else ""


def _client_document_summaries(datasource, limit=8):
    """The datasource-level narration works from table summaries, not raw
    facts — so the documentation it gets is document summaries, at the same
    altitude, rather than per-table insights."""
    from apps.knowledge.models import UsageTag

    documents = (
        datasource.documents.filter(usage_tags__contains=[UsageTag.CATALOG_DOC])
        .exclude(summary="")
        .order_by("-created_at")[:limit]
    )
    lines = [f"- {d.title}: {d.summary}" for d in documents]
    if not lines:
        return ""
    return (
        "\nDocumentation provided by the client about this database "
        "(use it for business context; never contradict the table list above):\n" + "\n".join(lines) + "\n"
    )

_HEURISTICS = """Heuristics to apply when writing descriptions (from real-world data patterns):
- A column that is the primary key, or is referenced by another table's foreign key, is likely a business identifier — say so.
- A numeric column named like amount/total/qty/price/count that isn't a key is likely a measure — mention what it measures and how it'd typically be aggregated (summed, averaged, etc).
- A date/datetime column named like *_at/*_date/created/occurred marks when something happened.
- A column named like status/type/category/flag with few distinct values is likely a status or category flag — mention its actual observed values, never invented ones.
- A table with a high row count, several outbound foreign keys, and a plural/event-shaped name is likely transactional/event-log data.
- A table with a low row count, mostly inbound foreign keys, and a singular/lookup-shaped name is likely reference/lookup data."""

_TABLE_ROLES = [choice[0] for choice in DsTable.TableRole.choices]
_FRESHNESS = [choice[0] for choice in DsTable.Freshness.choices]


def _column_facts(column, policy):
    # Every value in this block comes through the policy, never from
    # `column.profiling_stats` directly — see data_exposure.py for why the
    # filtering happens on the data and not on the finished prompt.
    stats = policy.column_stats(column)
    parts = [
        f"- id={column.id}, name={column.name}, type={column.data_type}, "
        f"nullable={column.is_nullable}, primary_key={column.is_primary_key}"
    ]
    if stats:
        bits = []
        if "null_count" in stats:
            bits.append(f"null_count={stats['null_count']}")
        if "distinct_count" in stats:
            bits.append(f"distinct_count={stats['distinct_count']}")
        if "min" in stats:
            bits.append(f"min={stats['min']}")
        if "max" in stats:
            bits.append(f"max={stats['max']}")
        if bits:
            parts.append(f"  profiling: {', '.join(bits)}")
        if stats.get("distinct_values"):
            parts.append(f"  observed values: {stats['distinct_values']}")
    if column.description or column.ai_description:
        parts.append(f"  current description: {column.description or column.ai_description}")
    return "\n".join(parts)


def _relations_facts(ds_table):
    column_ids = list(ds_table.columns.values_list("id", flat=True))
    relations = TableRelation.objects.filter(from_column_id__in=column_ids) | TableRelation.objects.filter(
        to_column_id__in=column_ids
    )
    relations = relations.select_related("from_column__ds_table", "to_column__ds_table")
    lines = []
    for r in relations:
        lines.append(
            f"- {r.from_column.ds_table}.{r.from_column.name} -> "
            f"{r.to_column.ds_table}.{r.to_column.name} ({r.relation_type})"
        )
    return "\n".join(lines) if lines else "(none detected)"


SAMPLE_ROWS_IN_PROMPT = 5


def _sample_rows_facts(ds_table, policy):
    if not policy.sends_sample_rows:
        # Deliberately says *why* there are none. "(not profiled yet)" would
        # invite the model to treat the absence as a gap to fill.
        return "(withheld by this datasource's data exposure setting — do not guess at row contents)"
    sample = policy.sample_rows(ds_table, SAMPLE_ROWS_IN_PROMPT)
    if not sample:
        return "(not profiled yet — no sample rows available)"
    return json.dumps(sample, default=str)


def _value_domain_instruction(policy):
    """`value_domain` is written straight onto the column, so at a level where
    no observed value was supplied the only correct answer is "none" — asking
    for one anyway is asking the model to invent the very thing withheld."""
    if not policy.sends_values:
        return (
            'Always use null for "value_domain": no observed values were provided for this datasource, '
            "and inventing one is worse than leaving it empty."
        )
    return (
        'Only set "value_domain" when distinct_count is low and you\'re listing the actual observed values '
        "from the profiling data — otherwise use null."
    )


def _policy_note(policy):
    """An explicit instruction when values are withheld. Without it the model
    reads a schema with no values anywhere and starts filling the silence —
    the exact failure the whole feature is meant to avoid."""
    if policy.sends_values:
        return ""
    return (
        "No sample values are provided for this datasource, by an explicit client setting. "
        "Describe what each column is *for*, from its name, type, keys and relations. "
        "Never state, list or guess at any value it contains."
    )


FULLY_NULL_DESCRIPTION = "No description generated — every value profiled in this column is null."


def _profiled_rows(ds_table):
    """How many rows the column statistics were computed on: every row for a
    database table, the sample for an API table (API_DATASOURCES.md) —
    whose null_count must be compared with the sample, not the full count."""
    basis = (ds_table.profiling_data or {}).get("sample_basis")
    return basis["records"] if basis else ds_table.row_count


def _sample_basis_note(ds_table):
    """Said in the prompt, so a distinct_count over 5 000 records isn't
    presented as a fact about the whole table."""
    basis = (ds_table.profiling_data or {}).get("sample_basis")
    if not basis or basis.get("complete"):
        return ""
    return f" (column statistics below were computed on a sample of {basis['records']} records, not on every row)"


def _is_fully_null(column, ds_table):
    """A column profiling has confirmed is 100% null — nothing real to
    describe, so the LLM would just be inventing a description from an empty
    value set. Requires a real, non-zero row count and null_count actually
    equal to it; an unprofiled column (either stat missing) is never assumed
    null, only a confirmed one is."""
    profiled = _profiled_rows(ds_table)
    if not profiled:
        return False
    if not column.profiling_stats:
        return False
    null_count = column.profiling_stats.get("null_count")
    return null_count is not None and null_count == profiled


def narrate_table(ds_table, provider=None, triggered_by=None):
    # Fully-null columns are excluded here too (not just from column-level
    # narration below) — there's nothing real about them for the table
    # description to reference either, and leaving them in just invites the
    # LLM to speculate about a column that's actually empty.
    columns = [c for c in ds_table.columns.all() if not _is_fully_null(c, ds_table)]
    # Resolved once, here: every fact below is filtered through it, and no
    # extra query is issued (the datasource is already loaded on the table).
    policy = policy_for_table(ds_table)
    columns_block = "\n".join(_column_facts(c, policy) for c in columns)
    prev = f'\nCurrent AI description (reconsider, don\'t just restate it): "{ds_table.ai_description}"' if ds_table.ai_description else ""

    prompt = f"""You are a data documentation assistant. Write a business-oriented description of the database table below, using only the real facts given. Never invent a column, relation, or value not listed here.

Table: {ds_table.schema_name}.{ds_table.table_name}
Row count: {ds_table.row_count if ds_table.row_count is not None else "(not profiled yet)"}{_sample_basis_note(ds_table)}

Columns:
{columns_block}

Relations touching this table:
{_relations_facts(ds_table)}

Sample rows (real data from this table):
{_sample_rows_facts(ds_table, policy)}
{_client_documentation(ds_table.datasource, tables=[ds_table])}
{_policy_note(policy)}
{_HEURISTICS}
{prev}

Respond with ONLY a JSON object, no markdown code fences, no commentary, in exactly this shape:
{{
  "description": "<2-4 sentence business-oriented description of what this table represents>",
  "grain": "<One row per ...>",
  "business_entity": "<short plain-language name of the real-world thing this table represents>",
  "table_role": "<one of: {", ".join(_TABLE_ROLES)}>",
  "freshness": "<one of: {", ".join(_FRESHNESS)}>"
}}

If you aren't confident about table_role or freshness from the data given, use "unknown" rather than guessing."""

    result = generate_structured(
        project=ds_table.datasource.project,
        task_name="narrate_table",
        prompt=prompt,
        provider=provider,
        scope_type="table",
        scope_id=ds_table.id,
        triggered_by=triggered_by,
    )

    ds_table.ai_description = str(result.get("description", "")).strip()
    ds_table.grain = str(result.get("grain", "")).strip()
    ds_table.business_entity = str(result.get("business_entity", "")).strip()
    table_role = result.get("table_role")
    ds_table.table_role = table_role if table_role in _TABLE_ROLES else DsTable.TableRole.UNKNOWN
    freshness = result.get("freshness")
    ds_table.freshness = freshness if freshness in _FRESHNESS else DsTable.Freshness.UNKNOWN
    ds_table.save()
    return ds_table


def narrate_table_columns(ds_table, column_ids=None, provider=None, triggered_by=None):
    columns = list(ds_table.columns.all())
    if column_ids is not None:
        # An explicit selection (currently only narrate_column's single-column
        # call) is a deliberate human choice — never filtered, even if that
        # column happens to be 100% null.
        columns = [c for c in columns if c.id in set(column_ids)]
    else:
        # Bulk mode (datasource-level "Describe all tables' columns" and
        # table-level "Describe this table's columns," both call with
        # column_ids=None) — skip fully-null columns rather than send them to
        # the LLM. Given a placeholder ai_description instead of silence, so
        # they don't look "not yet processed" and get resent on every future
        # bulk run (DataSourceNarrateColumnsView's `ai_description=""` filter)
        # — same Accept/Regenerate/Edit review path as any other AI draft.
        fully_null = [c for c in columns if _is_fully_null(c, ds_table)]
        if fully_null:
            for column in fully_null:
                column.ai_description = FULLY_NULL_DESCRIPTION
            DsColumn.objects.bulk_update(fully_null, ["ai_description"])
        fully_null_ids = {c.id for c in fully_null}
        columns = [c for c in columns if c.id not in fully_null_ids]
    if not columns:
        return []

    policy = policy_for_table(ds_table)
    columns_block = "\n".join(_column_facts(c, policy) for c in columns)
    table_context = ds_table.description or ds_table.ai_description or "(no table-level description yet)"

    prompt = f"""You are a data documentation assistant. Write a business-oriented description for each of the specific columns listed below, using only the real facts given. Never invent a value not listed here.

Table: {ds_table.schema_name}.{ds_table.table_name} — {table_context}
Row count: {ds_table.row_count if ds_table.row_count is not None else "(not profiled yet)"}{_sample_basis_note(ds_table)}

Columns to describe:
{columns_block}

Relations touching this table:
{_relations_facts(ds_table)}
{_client_documentation(ds_table.datasource, tables=[ds_table], columns=columns)}
{_policy_note(policy)}
{_HEURISTICS}

Respond with ONLY a JSON object, no markdown code fences, no commentary, in exactly this shape:
{{
  "columns": [
    {{"column_id": <id>, "description": "<1-2 sentence business description>", "value_domain": [<observed values>] or null}}
  ]
}}

Include one entry per column listed above, using its exact column_id. {_value_domain_instruction(policy)}"""

    result = generate_structured(
        project=ds_table.datasource.project,
        task_name="narrate_table_columns",
        prompt=prompt,
        provider=provider,
        scope_type="table",
        scope_id=ds_table.id,
        triggered_by=triggered_by,
    )

    by_id = {c.id: c for c in columns}
    updated = []
    for entry in result.get("columns", []):
        column = by_id.get(entry.get("column_id"))
        if not column:
            continue
        column.ai_description = str(entry.get("description", "")).strip()
        value_domain = entry.get("value_domain")
        if isinstance(value_domain, list) and value_domain:
            column.value_domain = value_domain
        column.save()
        updated.append(column)
    return updated


def narrate_column(ds_column, provider=None, triggered_by=None):
    updated = narrate_table_columns(
        ds_column.ds_table, column_ids=[ds_column.id], provider=provider, triggered_by=triggered_by
    )
    return updated[0] if updated else ds_column


def narrate_datasource(datasource, provider=None, triggered_by=None):
    tables = DsTable.objects.filter(datasource=datasource)
    if not tables.exists():
        raise ValueError("No introspected tables yet — introspect at least one table before describing the datasource.")

    lines = []
    for t in tables:
        desc = t.description or t.ai_description or "(not yet described)"
        rows = t.row_count if t.row_count is not None else "?"
        lines.append(f"- {t.schema_name}.{t.table_name} ({t.table_role}): {desc} — {rows} rows")

    prompt = f"""You are a data documentation assistant. Write a short, cohesive overview of what this datasource represents as a whole business system, based only on the table summaries given below. Never invent a table or fact not listed here.

Datasource: {datasource.name} ({datasource.db_type.name})
Tables ({tables.count()}):
{chr(10).join(lines)}
{_client_document_summaries(datasource)}
Respond with ONLY a JSON object, no markdown code fences, no commentary:
{{"description": "<2-4 sentence overview of what this datasource contains and represents as a business system>"}}"""

    result = generate_structured(
        project=datasource.project,
        task_name="narrate_datasource",
        prompt=prompt,
        provider=provider,
        scope_type="datasource",
        scope_id=datasource.id,
        triggered_by=triggered_by,
    )

    datasource.ai_description = str(result.get("description", "")).strip()
    datasource.save(update_fields=["ai_description"])
    return datasource
