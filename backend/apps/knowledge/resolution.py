"""Resolving the table/column name an LLM proposed against the real catalog.

This runs in Python *after* the model answers — the model never writes a
foreign key. That's what makes a hallucinated table name harmless: it fails to
resolve, the insight keeps `proposed_target` and gets null FKs, and it's shown
as "target not recognised" instead of silently attaching itself to whatever
table sounded closest. Same structural-guardrail reasoning as every other
agent's foreign keys (DATASOURCE_DOC_AGENTS.md, Shared foundations #2).

An **ambiguous** name is treated as unresolved, never guessed. If two schemas
both have an `orders` table, picking one at random would be worse than saying
nothing: the insight would be attached to a real table, plausibly, and wrongly.
"""

from apps.catalog.models import DsColumn, DsTable

# Sentinel for "several rows match this key" — kept in the same dict as real
# matches so lookup stays one dict access, with no second "ambiguous" set to
# keep in sync.
AMBIGUOUS = object()


def _add(index, key, value):
    if not key:
        return
    if key in index:
        if index[key] is not value:
            index[key] = AMBIGUOUS
        return
    index[key] = value


class CatalogIndex:
    """Built once per document analysis, then queried per insight."""

    def __init__(self, datasource):
        self.tables = {}
        self.columns = {}

        tables = list(DsTable.objects.filter(datasource=datasource))
        for table in tables:
            qualified = f"{table.schema_name}.{table.table_name}".lower()
            _add(self.tables, qualified, table)
            # The bare table name is only usable when it's unique across
            # schemas — _add downgrades it to AMBIGUOUS by itself when it isn't.
            _add(self.tables, table.table_name.lower(), table)

        columns = DsColumn.objects.filter(ds_table__datasource=datasource).select_related("ds_table")
        for column in columns:
            table = column.ds_table
            # Every part is lowercased, not just the column name: `resolve`
            # lowercases the whole target, so a key like "dbo.OINV.canceled"
            # could never be hit. (Real bug, found end-to-end against SAP B1 —
            # unit tests used all-lowercase table names, where the two happen
            # to coincide.)
            name = column.name.lower()
            schema = table.schema_name.lower()
            table_name = table.table_name.lower()
            _add(self.columns, f"{schema}.{table_name}.{name}", column)
            _add(self.columns, f"{table_name}.{name}", column)
            # A bare column name is deliberately NOT indexed: "id" or "name"
            # would resolve to a coin flip across dozens of tables, and the
            # AMBIGUOUS downgrade would make it useless anyway. A column-level
            # insight has to say which table it's about.

    def resolve(self, target):
        """Returns (ds_table, ds_column) — either may be None."""
        if not target:
            return None, None
        key = target.strip().strip("`\"[]").lower()
        if not key:
            return None, None

        column = self.columns.get(key)
        if column is not None and column is not AMBIGUOUS:
            return column.ds_table, column

        table = self.tables.get(key)
        if table is not None and table is not AMBIGUOUS:
            return table, None

        # "dbo.OINV.DocTotal" with the schema spelled differently, or a target
        # written as "OINV.DocTotal (invoice total)" — try the last two
        # segments before giving up.
        parts = [p for p in key.replace("/", ".").split(".") if p]
        if len(parts) > 2:
            fallback = ".".join(parts[-2:])
            column = self.columns.get(fallback)
            if column is not None and column is not AMBIGUOUS:
                return column.ds_table, column
        if len(parts) > 1:
            table = self.tables.get(parts[-1])
            if table is not None and table is not AMBIGUOUS:
                return table, None

        return None, None
