"""Perception (AUTONOMOUS_AGENT.md)
— a **compact, bounded** view of a project's catalog for the planner, never the
53k-token raw export. In N1 this is a single planning-time context (a human
reviews the plan), not the continuous re-perception loop of N2.

Two levels:
  - `summarize_catalog` — a compact schema summary (tables + key columns +
    descriptions), bounded and truncation-flagged.
  - `relevant_catalog_context` — that summary optionally narrowed to the tables
    an LLM judges relevant to the objective (§4.1). Degrades gracefully to the
    full (bounded) summary — never an error, never nothing.
"""

import json

from apps.catalog.models import DsColumn, DsTable
from apps.llm.client import LLMError, generate_structured
from apps.llm.models import LLMCallLog

_MAX_TABLES = 80
_MAX_COLS_PER_TABLE = 30
_MAX_CHARS = 12_000
_DESC_CHARS = 120


def _table_line(table, columns):
    cols = ", ".join(f"{c.name}:{c.data_type}{'*' if c.is_primary_key else ''}" for c in columns)
    line = f"{table.schema_name}.{table.table_name}({cols})"
    if table.description:
        line += f" — {table.description[:_DESC_CHARS]}"
    return line


def summarize_catalog(datasource, only_tables=None):
    """A compact schema summary string, bounded to `_MAX_CHARS` (truncation is
    explicit, never silent). `only_tables` (a set of `schema.table` names) keeps
    just those — used after relevance narrowing."""
    tables = DsTable.objects.filter(datasource=datasource).order_by("schema_name", "table_name")
    lines = []
    for table in tables[:_MAX_TABLES]:
        full_name = f"{table.schema_name}.{table.table_name}"
        if only_tables is not None and full_name not in only_tables:
            continue
        columns = list(
            DsColumn.objects.filter(ds_table=table).order_by("ordinal_position")[:_MAX_COLS_PER_TABLE]
        )
        lines.append(_table_line(table, columns))
    text = "\n".join(lines)
    if len(text) > _MAX_CHARS:
        text = text[:_MAX_CHARS] + "\n… (catalog summary truncated)"
    return text


def _all_table_names(datasource):
    return [
        f"{t.schema_name}.{t.table_name}"
        for t in DsTable.objects.filter(datasource=datasource).order_by("schema_name", "table_name")[:_MAX_TABLES]
    ]


def relevant_catalog_context(datasource, objective, triggered_by=None):
    """The catalog summary, narrowed to the tables relevant to `objective` when
    an LLM can say which — otherwise the full bounded summary. Never raises: a
    provider failure or an unusable answer falls back to the full summary, the
    same graceful posture the rest of the engine takes."""
    full_summary = summarize_catalog(datasource)
    objective = (objective or "").strip()
    table_names = _all_table_names(datasource)
    if not objective or not table_names:
        return full_summary

    prompt = (
        "You are scoping a data task. Given an objective and a list of table names, "
        "return ONLY the tables relevant to the objective as JSON "
        '{"relevant_tables": ["schema.table", ...]}. Be inclusive when unsure.\n\n'
        f"Objective:\n{objective}\n\nTables:\n" + "\n".join(table_names)
    )
    try:
        result = generate_structured(
            project=datasource.project,
            task_name="agent_perception",
            prompt=prompt,
            scope_type=LLMCallLog.ScopeType.AGENT_PERCEPTION,
            scope_id=datasource.id,
            triggered_by=triggered_by,
        )
    except LLMError:
        return full_summary

    relevant = result.get("relevant_tables") if isinstance(result, dict) else None
    if not isinstance(relevant, list) or not relevant:
        return full_summary
    keep = {name for name in relevant if isinstance(name, str)}
    narrowed = summarize_catalog(datasource, only_tables=keep)
    # If narrowing produced nothing usable (e.g. the model returned names that
    # don't exist), fall back rather than hand the planner an empty context.
    return narrowed or full_summary
