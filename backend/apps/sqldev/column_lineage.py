"""Column-level lineage of a SELECT: for each output column, the catalogued
source columns (schema.table.column) it is computed from.

Parsed with sqlglot in the datasource's own dialect (PostgreSQL, T-SQL, or
DuckDB for API datasources), never executed and never an LLM call. CTEs,
subqueries, derived tables, UNIONs and aliases are traced through; `*` is
expanded against the catalog (`DsTable`/`DsColumn`).

The never-guess rule of `sql_lineage` holds here too:

- a table reference is pinned to a catalogued table with the same rules as
  `sql_lineage.resolve_references` (schema-qualified → that schema only; bare
  → only when exactly one table carries the name). An ambiguous or
  unknown table is left as written: its columns come back as `ambiguous` /
  `unresolved` sources, and a `*` over it is reported, not expanded;
- an unqualified column the parser cannot attach to exactly one source comes
  back `ambiguous` (several catalogued sources have it) or `unresolved`;
- a statement sqlglot cannot parse is reported (`status: "failed"` with the
  parser's message) — the caller still has the regex-based table-level
  lineage, which does not depend on this module.
"""

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import build_scope
from sqlglot.lineage import to_node
from sqlglot.schema import MappingSchema

from apps.catalog.models import DsColumn

from .sql_lineage import catalog_index

# Connector dialect codes (`Connector.dialect.code`) → sqlglot dialects.
SQLGLOT_DIALECTS = {
    "postgresql": "postgres",
    "postgres": "postgres",
    "mssql": "tsql",
    "tsql": "tsql",
    "duckdb": "duckdb",
}

_MAX_ERROR = 300


def sqlglot_dialect(code):
    return SQLGLOT_DIALECTS.get((code or "").lower())


class ColumnCatalog:
    """The datasource's tables and columns, looked up case-insensitively."""

    def __init__(self, datasource=None, index=None):
        self.index = index if index is not None else catalog_index(datasource)
        tables = [t for group in self.index.values() for t in group]
        self.by_key = {((t.schema_name or "").lower(), t.table_name.lower()): t for t in tables}
        self.columns = {}
        if tables:
            for column in DsColumn.objects.filter(ds_table__in=tables).only("id", "name", "ds_table_id"):
                self.columns.setdefault(column.ds_table_id, {})[column.name.lower()] = column

    def resolve(self, schema, name):
        """(status, table) with `sql_lineage`'s rules."""
        candidates = self.index.get(name.lower(), [])
        if schema:
            candidates = [t for t in candidates if (t.schema_name or "").lower() == schema.lower()]
        if len(candidates) == 1:
            return "resolved", candidates[0]
        return ("ambiguous" if candidates else "unresolved"), None

    def mapping(self, tables, extra=None):
        """sqlglot schema for `tables`. `extra` adds, per table id, column
        names the SQL qualifies with that table but the catalog lacks — so the
        parser can still trace them (they come back `unresolved`, never as
        catalogued columns)."""
        schema = {}
        extra = extra or {}
        for table in tables:
            names = [column.name for column in self.columns.get(table.id, {}).values()]
            known = {name.lower() for name in names}
            names += [name for name in extra.get(table.id, ()) if name.lower() not in known]
            if names:
                schema.setdefault(table.schema_name or "", {})[table.table_name] = {name: "UNKNOWN" for name in names}
        return schema


def _empty(status, error=""):
    return {"status": status, "error": error, "warnings": [], "columns": []}


def _error_message(exc):
    message = str(exc).strip().splitlines()[0] if str(exc).strip() else exc.__class__.__name__
    return message[:_MAX_ERROR]


def _select_of(statement):
    """The query a statement defines: itself for a SELECT/WITH/UNION, the
    body of a `CREATE VIEW … AS SELECT` — None otherwise."""
    if isinstance(statement, exp.Query):
        return statement
    if isinstance(statement, exp.Create) and isinstance(statement.expression, exp.Query):
        return statement.expression
    return None


def _cte_names(query):
    return {cte.alias_or_name.lower() for cte in query.find_all(exp.CTE)}


def column_lineage(sql, datasource=None, dialect_code=None, index=None, catalog=None) -> dict:
    """`{"status", "error", "warnings", "columns": [{"output",
    "transformation", "sources": [{"status", "reference", "table_id",
    "table", "column_id", "column"}]}]}`.

    `status` is `ok` (every source pinned to a catalogued column), `partial`
    (some source unresolved or ambiguous, or a `*` not expanded), `failed`
    (not parsed, or not a single SELECT — `error` says why) or `empty` (no
    SQL). `transformation` is `direct` when the output is a column carried
    through unchanged, `derived` when an expression computes it.
    Never raises."""
    if not sql or not sql.strip():
        return _empty("empty")
    if dialect_code is None and datasource is not None:
        from apps.datasources.connectors import get_connector

        dialect_code = get_connector(datasource).dialect.code
    dialect = sqlglot_dialect(dialect_code)

    try:
        statements = [s for s in sqlglot.parse(sql, read=dialect) if s is not None]
    except Exception as exc:  # noqa: BLE001 — any parser error is reported, never guessed around
        return _empty("failed", f"Could not parse the SQL: {_error_message(exc)}")
    if len(statements) != 1:
        return _empty("failed", "Column lineage needs exactly one statement.")
    query = _select_of(statements[0])
    if query is None:
        return _empty("failed", "Column lineage covers SELECT statements and view definitions only.")

    catalog = catalog or ColumnCatalog(datasource, index)
    try:
        return _trace(query, catalog, dialect)
    except Exception as exc:  # noqa: BLE001 — sqlglot's optimizer can refuse odd SQL; reported as such
        return _empty("failed", f"Could not trace the columns: {_error_message(exc)}")


def _trace(query, catalog, dialect):
    warnings = []
    # Output names as written: qualification normalises identifier case
    # (`Total` → `total`), which would misname the column a reader knows.
    written = query.selects
    original_names = (
        [s.alias_or_name for s in written]
        if not any(isinstance(s, exp.Star) or isinstance(getattr(s, "this", None), exp.Star) for s in written)
        else None
    )
    ctes = _cte_names(query)
    resolved_tables = {}
    # Pin every table reference to its catalogued table before qualifying, so
    # sqlglot's own resolution never reaches past what `sql_lineage` allows.
    unpinned = {}
    by_alias = {}
    for table in list(query.find_all(exp.Table)):
        if not isinstance(table.this, exp.Identifier):
            continue  # a table function (generate_series(…), OPENJSON(…))
        name, schema = table.name, table.db
        if not schema and name.lower() in ctes:
            continue
        status, ds_table = catalog.resolve(schema, name)
        if ds_table is None:
            unpinned[(schema.lower(), name.lower())] = (status, table.sql(dialect=dialect))
            continue
        resolved_tables[ds_table.id] = ds_table
        by_alias[table.alias_or_name.lower()] = ds_table
        table.set("db", exp.to_identifier(ds_table.schema_name or ""))
        table.set("catalog", None)
        table.set("this", exp.to_identifier(ds_table.table_name))

    extra = {}
    for column in query.find_all(exp.Column):
        ds_table = by_alias.get(column.table.lower()) if column.table else None
        if ds_table is not None and column.name and not isinstance(column.this, exp.Star):
            extra.setdefault(ds_table.id, set()).add(column.name)
    mapping = MappingSchema(catalog.mapping(resolved_tables.values(), extra), dialect=dialect)
    qualified = qualify(
        query,
        dialect=dialect,
        schema=mapping,
        validate_qualify_columns=False,
        quote_identifiers=True,
        identify=False,
    )
    scope = build_scope(qualified)
    if scope is None:
        return _empty("failed", "Could not trace the columns: no query scope.")

    # Unqualified names the parser could not attach: ambiguous when several
    # catalogued tables of the query carry them.
    names_in = {}
    for ds_table in resolved_tables.values():
        for column_name in catalog.columns.get(ds_table.id, {}):
            names_in[column_name] = names_in.get(column_name, 0) + 1

    columns = []
    partial = False
    selects = qualified.selects
    if original_names is not None and len(original_names) != len(selects):
        original_names = None
    for position, select in enumerate(selects):
        output = original_names[position] if original_names and original_names[position] else select.alias_or_name
        if isinstance(select, exp.Star) or (isinstance(select, exp.Column) and isinstance(select.this, exp.Star)):
            # A `*` left after qualification: its table's columns are unknown.
            star_table = select.table if isinstance(select, exp.Column) else ""
            warnings.append(
                f"`{select.sql(dialect=dialect)}` could not be expanded: "
                f"{'its table' if star_table else 'a table it covers'} is ambiguous, not in the catalog, "
                "or has no catalogued columns."
            )
            partial = True
            columns.append({"output": select.sql(dialect=dialect), "transformation": "direct", "sources": []})
            continue

        try:
            node = to_node(position, scope, dialect, mapping)
        except Exception:  # noqa: BLE001 — e.g. a column the catalog does not list on a known table
            # This column cannot be traced; report what it references, as
            # written, instead of dropping the whole statement.
            partial = True
            refs = []
            for column in select.find_all(exp.Column):
                reference = ".".join(part.name for part in column.parts)
                if reference not in refs:
                    refs.append(reference)
            columns.append(
                {
                    "output": original_names[position] if original_names and original_names[position] else output,
                    "transformation": "direct" if _is_plain(select) else "derived",
                    "sources": [_unpinned("unresolved", reference) for reference in refs],
                }
            )
            continue
        sources, direct = [], True
        seen = set()
        for leaf, leaf_direct in _leaves(node):
            direct = direct and leaf_direct
            source = _source(leaf, catalog, unpinned, names_in, dialect)
            if source is None:
                continue
            key = (source["status"], source["reference"])
            if key in seen:
                continue
            seen.add(key)
            if source["status"] != "resolved":
                partial = True
            sources.append(source)
        columns.append(
            {
                "output": output,
                "transformation": "direct" if direct and sources else "derived",
                "sources": sources,
            }
        )

    return {"status": "partial" if partial else "ok", "error": "", "warnings": warnings, "columns": columns}


def _is_plain(expression):
    """A projection that only carries a column (aliased or not)."""
    if isinstance(expression, exp.Alias):
        expression = expression.this
    return isinstance(expression, exp.Column) and not isinstance(expression.this, exp.Star)


def _leaves(node, direct=True, seen=None):
    """`(leaf, direct)` pairs below `node` — `direct` while every hop is a
    plain column."""
    seen = seen if seen is not None else set()
    if id(node) in seen:
        return
    seen.add(id(node))
    if not isinstance(node.source, exp.Table) or node.downstream:
        direct = direct and _is_plain(node.expression)
    if not node.downstream:
        yield node, direct
        return
    for child in node.downstream:
        yield from _leaves(child, direct, seen)


def _column_name(leaf):
    try:
        column = exp.maybe_parse(leaf.name, into=exp.Column)
        return column.name if isinstance(column, exp.Column) else leaf.name
    except Exception:  # noqa: BLE001
        return leaf.name.split(".")[-1].strip('"')


def _source(leaf, catalog, unpinned, names_in, dialect):
    if isinstance(leaf.source, exp.Table):
        if not isinstance(leaf.source.this, exp.Identifier):
            return None  # a table function's output: computed, no catalogued source
        column_name = _column_name(leaf)
        schema, name = leaf.source.db, leaf.source.name
        reference = f"{schema}.{name}.{column_name}" if schema else f"{name}.{column_name}"
        ds_table = catalog.by_key.get((schema.lower(), name.lower()))
        if ds_table is None:
            status = unpinned.get((schema.lower(), name.lower()), ("unresolved", ""))[0]
            return _unpinned(status, reference)
        ds_column = catalog.columns.get(ds_table.id, {}).get(column_name.lower())
        if ds_column is None:
            return _unpinned("unresolved", reference)
        return {
            "status": "resolved",
            "reference": f"{ds_table.schema_name}.{ds_table.table_name}.{ds_column.name}",
            "table_id": ds_table.id,
            "table": f"{ds_table.schema_name}.{ds_table.table_name}",
            "column_id": ds_column.id,
            "column": ds_column.name,
        }
    if isinstance(leaf.expression, exp.Placeholder) or isinstance(leaf.source, exp.Placeholder):
        # The parser could not attach an unqualified column to a source.
        reference = leaf.name
        return _unpinned("ambiguous" if names_in.get(reference.lower(), 0) > 1 else "unresolved", reference)
    # A literal or `COUNT(*)`: computed, with no source column.
    return None


def _unpinned(status, reference):
    return {
        "status": status,
        "reference": reference,
        "table_id": None,
        "table": None,
        "column_id": None,
        "column": None,
    }


def lineage_keys(result) -> dict:
    """The two keys a lineage response carries for a query: `columns` (output
    → sources) and `column_lineage` (status, error, warnings)."""
    return {
        "columns": result["columns"],
        "column_lineage": {"status": result["status"], "error": result["error"], "warnings": result["warnings"]},
    }
