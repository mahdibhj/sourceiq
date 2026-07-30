"""Best-effort, deterministic identifier check — a second guardrail alongside
whatever the LLM itself self-reports (SQL_DEV.md §3/§7). Not a full SQL parser:
flags FROM/JOIN targets that don't match any table already introspected for
the datasource. This is a head start, not the real guardrail — the real one
is that a human is about to preview-run the query against actual data anyway.

The FROM/JOIN extraction is shared with the worksheet lineage
(`sql_lineage.py`), so both read a statement the same way.
"""

from apps.catalog.models import DsTable

from .sql_lineage import extract_table_refs, strip_quoting


def find_unknown_table_references(sql: str, datasource) -> list:
    """Returns human-readable warnings for FROM/JOIN targets that don't match
    any table introspected under `datasource`. CTE names are excluded. Never
    raises, never blocks — purely advisory."""
    if not sql:
        return []
    known_tables = {t.lower() for t in DsTable.objects.filter(datasource=datasource).values_list("table_name", flat=True)}
    if not known_tables:
        return []  # nothing introspected yet — nothing meaningful to check against

    warnings = []
    for raw in extract_table_refs(sql):
        table_part = strip_quoting(raw.split(".")[-1]).lower()
        if table_part in known_tables:
            continue
        warnings.append(f"'{raw}' doesn't match any documented table for this datasource — did you mean one of them?")
    return warnings
