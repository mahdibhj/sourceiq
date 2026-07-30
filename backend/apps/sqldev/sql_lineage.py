"""Table-level lineage of a SQL statement: which catalogued source tables it
reads from.

Deterministic, not a full SQL parser and never an LLM call. It finds
FROM/JOIN targets with a regular expression, drops CTE names, and resolves
what remains against the tables introspected for one datasource. Two
consumers:

- `identifiers.find_unknown_table_references`, the advisory guardrail on
  generated SQL (flags references that resolve to nothing);
- the worksheet lineage endpoint (`QueryExecLineageView`), which reports the
  tables a query reads, so a reader can trace a result back to its sources;
- `routine_analysis`, the static read/write analysis of view and procedure
  definitions, which resolves its references with `resolve_references`.

Resolution is conservative. A schema-qualified reference matches only that
schema's table. A bare name matches only when exactly one introspected table
carries it; a name present in several schemas is reported as ambiguous rather
than guessed, the same rule `knowledge.resolution` applies to insight targets.
"""

import re

from apps.catalog.models import DsTable

_FROM_JOIN_RE = re.compile(r"\b(?:FROM|JOIN)\s+([A-Za-z0-9_\"\[\].`]+)", re.IGNORECASE)
# A CTE name, then its optional column list — `WITH [BOM_cte]([ProductAssemblyID],
# [ComponentID]) AS (` is how T-SQL writes a recursive CTE (AdventureWorks'
# uspGetBillOfMaterials), and without the list in the pattern the CTE was
# reported as a table the procedure reads.
_CTE_NAME = r"([A-Za-z0-9_\"\[\]`]+)(?:\s*\([^()]*\)\s*|\s+)AS\s*\("
_WITH_NAME_RE = re.compile(r"\bWITH\s+(?:RECURSIVE\s+)?" + _CTE_NAME, re.IGNORECASE)
_COMMA_CTE_RE = re.compile(r"\)\s*,\s*" + _CTE_NAME, re.IGNORECASE)


def strip_quoting(name: str) -> str:
    return name.strip().strip('"').strip("`").strip("[").strip("]")


def _name_parts(raw: str) -> list[str]:
    return [strip_quoting(p) for p in raw.strip().rstrip(",").split(".") if strip_quoting(p)]


def extract_table_refs(sql: str) -> list[str]:
    """Raw FROM/JOIN targets of `sql`, in order of first appearance, CTE names
    and duplicates (by table name) excluded."""
    if not sql:
        return []
    cte_names = {strip_quoting(m).lower() for m in _WITH_NAME_RE.findall(sql) + _COMMA_CTE_RE.findall(sql)}
    refs = []
    seen = set()
    for match in _FROM_JOIN_RE.findall(sql):
        raw = match.strip().rstrip(",")
        parts = _name_parts(raw)
        if not parts:
            continue
        key = ".".join(p.lower() for p in parts[-2:])
        if parts[-1].lower() in cte_names or key in seen:
            continue
        seen.add(key)
        refs.append(raw)
    return refs


def catalog_index(datasource) -> dict[str, list[DsTable]]:
    """`datasource`'s introspected tables keyed by lower-cased table name —
    built once and handed to `resolve_references` when many statements of
    the same datasource are resolved in a row (a routine scan, the project
    lineage)."""
    by_name: dict[str, list[DsTable]] = {}
    for table in DsTable.objects.filter(datasource=datasource):
        by_name.setdefault(table.table_name.lower(), []).append(table)
    return by_name


def resolve_references(refs, datasource=None, index=None) -> dict:
    """Resolves raw table references (as `extract_table_refs` returns them)
    against `datasource`'s catalog, or against a prebuilt `catalog_index`.
    Same shape and same rules as `resolve_table_refs`."""
    result = {"tables": [], "unresolved": [], "ambiguous": []}
    if not refs:
        return result
    by_name = index if index is not None else catalog_index(datasource)

    for raw in refs:
        parts = _name_parts(raw)
        candidates = by_name.get(parts[-1].lower(), [])
        if len(parts) >= 2:
            schema = parts[-2].lower()
            candidates = [t for t in candidates if (t.schema_name or "").lower() == schema]
        if len(candidates) == 1:
            result["tables"].append((raw, candidates[0]))
        elif candidates:
            result["ambiguous"].append(raw)
        else:
            result["unresolved"].append(raw)
    return result


def resolve_table_refs(sql: str, datasource) -> dict:
    """Resolves every FROM/JOIN target of `sql` against `datasource`'s
    introspected tables.

    Returns `{"tables": [(raw, DsTable)], "unresolved": [raw], "ambiguous":
    [raw]}`. Never raises: a statement the regex can't read simply yields
    nothing."""
    return resolve_references(extract_table_refs(sql), datasource)
