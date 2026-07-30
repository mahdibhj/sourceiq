"""SQL Intelligence agent — the one agent in this pipeline with a real chat
history. Two synchronous entry points (SQL_DEV.md §3, DATASOURCE_DOC_AGENTS.md
§6): `suggest_relevant_tables` narrows the datasource to a working set, and
`chat_turn` drafts/refines `source_sql` in the datasource's native dialect.

See SQL_DEV.md §3.1 for why the chat prompt's catalog summary is built from
`QueryExec.relevant_tables` (a curated, human-editable subset) rather than
every table in the datasource — the same "table filter pass before the
expensive prompt" shape as `kpis.lineage_mapper`, hit for the same reason:
on a large datasource, a catalog summary listing every table's every column
was heavy enough to push requests past the LLM provider's size limit.
"""

from apps.datasources.connectors import get_connector
from apps.llm.client import generate_structured
from apps.llm.models import LLMCallLog

from .identifiers import find_unknown_table_references
from .models import QueryExec, QueryExecMessage

# Mirrors kpis.lineage_mapper's TABLE_RELEVANCE_THRESHOLD/TABLE_TOP_N — a
# table only needs to be plausible, not likely, to be worth showing the
# column-drafting prompt; the hard cap on top of that floor is what actually
# bounds the worst case on a datasource where many tables clear the floor.
TABLE_RELEVANCE_THRESHOLD = 5
TABLE_TOP_N = 15

# Stated to the model for an API datasource, the same way the dialect is —
# how the tables it sees were built, so it joins and filters them correctly
# (API_DATASOURCES.md).
_API_SOURCE_FACTS = """
This datasource is an API, not a database (a stated fact). Its tables are the API's resources flattened into relational tables:
- A nested object's fields are columns named with "__" (customer__address__city).
- A nested list of objects is its own child table, named <parent>__<field> (orders__lines). Join a child to its parent with child._parent_row_key = parent._row_key; _list_idx is the item's position in its list.
- Every table has a _row_key column: the record's own key.
- Columns typed json hold raw JSON text. Avoid them in joins and filters.
- The query runs on DuckDB over a sample of the API's records. Prefer standard SQL (CAST, COALESCE, CASE, EXTRACT, standard string functions) to DuckDB-only syntax (the :: cast, strftime, list_* functions, GROUP BY ALL), so the query stays portable.
- A preview's filters and aggregates only cover the sampled records, not the whole API.
"""


def _source_facts(connector, facts):
    return facts if connector.dialect.code == "duckdb" else ""


def _all_tables_summary(tables):
    lines = []
    for t in tables:
        description = t.description or t.ai_description or "(no description)"
        lines.append(f"- id={t.id}, {t.schema_name}.{t.table_name}: {description}")
    return "\n".join(lines) if lines else "(no tables introspected yet for this datasource)"


def _documentation_hints(datasource):
    """Table-level hints for the relevance pass. A table the client's own
    documentation talks about is a strong signal it matters to a request
    phrased in that same business vocabulary — and this pass only has table
    descriptions to work with otherwise."""
    from apps.knowledge.context import insights_block
    from apps.knowledge.models import UsageTag

    block = insights_block(
        datasource=datasource,
        usage_tag=UsageTag.SQL_DEV,
        max_items=10,
        max_chars=1500,
    )
    return f"\n{block}\n" if block else ""


def documented_rules(query_exec):
    """The client-documentation insights this worksheet's next prompt will
    carry. Public because the worksheet UI shows the count as a badge — "N
    documented rules applied" — so a human can see what's shaping the SQL
    instead of having to take it on faith (DATASOURCE_KNOWLEDGE.md)."""
    from apps.knowledge.context import select_insights
    from apps.knowledge.models import UsageTag

    tables = list(query_exec.relevant_tables.all())
    return select_insights(
        datasource=query_exec.datasource,
        usage_tag=UsageTag.SQL_DEV,
        tables=tables,
        max_items=12,
    )


def client_documentation(query_exec):
    """Mandatory filters, status codes and dialect gotchas the client wrote
    down — the highest-value injection of the lot, since these are exactly the
    facts that make a query run correctly rather than merely run."""
    from apps.knowledge.context import render_insights

    block = render_insights(documented_rules(query_exec), max_chars=3000)
    return f"\n{block}\n" if block else ""


def suggest_relevant_tables(query_exec, provider=None, triggered_by=None):
    """First-pass LLM call: rate each of the datasource's tables' likelihood
    of being needed for this worksheet's request, using only table-level
    description — not columns — so the chat prompt only has to summarize
    columns from tables actually in play. Overwrites `relevant_tables` with
    the result (SQL_DEV.md §3.1) — a deliberate reset, not a merge, since
    it's an explicit "start over with AI's best guess" action."""
    datasource = query_exec.datasource
    tables = list(datasource.tables.order_by("schema_name", "table_name"))
    if not tables:
        query_exec.relevant_tables.set([])
        return []

    intent = query_exec.prompt or "(no prompt stated — infer intent from the worksheet's chat history and current SQL, if any)"

    prompt = f"""You are a senior data engineer helping locate which database tables are relevant to a SQL request.

Request: {intent}

Tables available in this datasource (only refer to a table by its exact id — never invent one):
{_all_tables_summary(tables)}
{_documentation_hints(datasource)}
For each table, estimate the likelihood (0-100) that it's needed to satisfy this request (as a source of columns to select, join, or filter on). Err on the side of including a table if it's plausibly relevant — a human can remove it from the working set afterward.

Respond with ONLY a JSON object, no markdown code fences, no commentary, in exactly this shape:
{{
  "tables": [
    {{"table_id": <id from the list above>, "likelihood": <0-100 integer>}}
  ]
}}"""

    result = generate_structured(
        project=query_exec.project,
        task_name="suggest_sqldev_relevant_tables",
        prompt=prompt,
        provider=provider,
        scope_type=LLMCallLog.ScopeType.QUERY_EXEC,
        scope_id=query_exec.id,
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
    relevant = [table for _, table in scored[:TABLE_TOP_N]]

    query_exec.relevant_tables.set(relevant)
    return relevant


def _catalog_summary(query_exec):
    tables = list(
        query_exec.relevant_tables.prefetch_related("columns").order_by("schema_name", "table_name")
    )
    if not tables:
        return "(no tables selected for this worksheet yet — use \"Suggest relevant tables\" or add tables manually from the Relevant tables panel)"
    lines = []
    for t in tables:
        table_desc = t.description or t.ai_description
        lines.append(f"- {t.schema_name}.{t.table_name}" + (f": {table_desc}" if table_desc else ""))
        for c in t.columns.all():
            col_desc = c.description or c.ai_description
            lines.append(f"    - {c.name} ({c.data_type})" + (f": {col_desc}" if col_desc else ""))
    return "\n".join(lines)


def _history_text(query_exec):
    messages = list(query_exec.messages.all())
    if not messages:
        return "(no prior messages — this is the first turn)"
    return "\n".join(f"{m.get_role_display()}: {m.content}" for m in messages)


def _last_error_section(query_exec):
    if query_exec.status == QueryExec.Status.FAILED and query_exec.execution_log:
        return (
            "\nThe last time this query was previewed against the real database, it failed with this error "
            f"— take it into account:\n{query_exec.execution_log}\n"
        )
    return ""


def _merge_warnings(llm_warnings, sql, datasource):
    warnings = list(llm_warnings or [])
    warnings.extend(find_unknown_table_references(sql, datasource))
    return list(dict.fromkeys(w for w in warnings if w))  # dedupe, preserve order


def chat_turn(query_exec, message=None, provider=None, triggered_by=None):
    """First turn (message omitted) uses query_exec.prompt; every later turn
    passes the human's new chat message. Appends a user + assistant
    QueryExecMessage, overwrites source_sql, sets status=generated."""
    message = (message or query_exec.prompt or "").strip()
    if not message:
        raise ValueError("A message (or an initial prompt) is required to start the conversation.")

    datasource = query_exec.datasource
    connector = get_connector(datasource)
    dialect_label = connector.dialect.label

    # Seed relevant_tables from the first-pass table filter the first time
    # this worksheet needs a catalog summary — every later turn reuses
    # whatever the human has since curated in the Relevant tables panel
    # (SQL_DEV.md §3.1), rather than silently re-filtering underneath them.
    if not query_exec.relevant_tables.exists():
        suggest_relevant_tables(query_exec, provider=provider, triggered_by=triggered_by)

    prompt = f"""You are a senior data engineer helping a human write correct SQL through a live chat conversation. This is the one agent in this pipeline that keeps real conversation history — the turns below already happened; treat them as real context, not something to re-derive.

Datasource dialect: {dialect_label} (a stated fact — never guess or infer a different dialect).
{_source_facts(connector, _API_SOURCE_FACTS)}
Documented tables and columns available (this is a curated subset of the datasource, editable in the "Relevant tables" panel — if something you need is missing, say so in your reply rather than inventing it):
{_catalog_summary(query_exec)}
{client_documentation(query_exec)}
Conversation so far:
{_history_text(query_exec)}

Current SQL (refine this in place unless the human's message clearly calls for starting over):
```
{query_exec.source_sql or "(none yet)"}
```
{_last_error_section(query_exec)}
Human's latest message: "{message}"

Respond with ONLY a JSON object, no markdown code fences, no commentary, in exactly this shape:
{{"sql": "<the updated SQL in {dialect_label}'s dialect, a single SELECT statement (CTEs allowed), literal newlines>", "message": "<a short, conversational reply explaining what changed or why>", "warnings": ["<any identifier you are not fully sure exists exactly as named, if any>"]}}"""

    result = generate_structured(
        project=query_exec.project,
        task_name="sqldev_chat",
        prompt=prompt,
        provider=provider,
        scope_type=LLMCallLog.ScopeType.QUERY_EXEC,
        scope_id=query_exec.id,
        triggered_by=triggered_by,
    )

    sql = str(result.get("sql", "")).strip()
    reply = str(result.get("message", "")).strip() or "Here's the updated query."
    warnings = _merge_warnings(result.get("warnings"), sql, datasource)
    if warnings:
        reply = reply + "\n\nWarnings:\n" + "\n".join(f"- {w}" for w in warnings)

    user_message = QueryExecMessage.objects.create(
        query_exec=query_exec, role=QueryExecMessage.Role.USER, content=message
    )
    assistant_message = QueryExecMessage.objects.create(
        query_exec=query_exec, role=QueryExecMessage.Role.ASSISTANT, content=reply
    )

    query_exec.source_sql = sql
    query_exec.status = QueryExec.Status.GENERATED
    query_exec.save()

    return query_exec, user_message, assistant_message
