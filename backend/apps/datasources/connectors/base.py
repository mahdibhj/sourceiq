"""The interface every datasource connector implements (API_DATASOURCES.md).

Callers never branch on `db_type.code` themselves: they ask `get_connector`
for the datasource's connector and call one of the methods below. A new kind
of source (an API, another database engine) is then one new class, not one
new `elif` in every module that touches a connection.
"""

from dataclasses import dataclass

from .readonly import (
    ROUTINES_ROW_CAP,
    ROUTINES_TIMEOUT_SECONDS,
    UnsafeQueryError,
    _json_safe,
    validate_read_only_select,
)


@dataclass(frozen=True)
class Dialect:
    """The SQL dialect queries against this source are written in — what SQL
    Dev states to the model as a fact, never infers."""

    code: str
    label: str


class Connector:
    """Base connector. The defaults describe a datasource whose type no
    connector supports: every live operation reports "Unsupported database
    type" exactly as the old per-function `if/elif` chains did."""

    # Schema used when the datasource names none (`catalog.connections.resolve_schema`).
    default_schema = None
    # Engine/catalog schemas never worth showing in the introspection picker.
    system_schemas = frozenset()
    # Refused in a preview on top of the shared list — for a dialect whose
    # SQL can reach outside the query (DuckDB's ATTACH, COPY, INSTALL…).
    extra_disallowed_keywords = frozenset()
    # Whose quoting rules `validate_read_only_select` lexes a query with
    # (`postgresql`, `mssql`, `duckdb`). None: unknown — the query must then
    # pass under every SQL dialect's rules.
    sql_dialect = None

    def __init__(self, datasource):
        self.datasource = datasource

    @property
    def code(self):
        return self.datasource.db_type.code

    @property
    def dialect(self):
        return Dialect(code=self.code, label=self.datasource.db_type.name)

    def _unsupported(self):
        return f"Unsupported database type: {self.code}"

    # --- live connection -------------------------------------------------

    def test_connection(self) -> tuple[bool, str]:
        """(ok, message) — message is empty on success, or a short
        human-readable error on failure."""
        return False, self._unsupported()

    # --- catalog ---------------------------------------------------------

    def list_objects(self) -> list[dict]:
        """`[{"schema_name": ..., "tables": [...]}]` — what the "pick tables
        to introspect" dialog offers. Creates no catalog rows."""
        raise NotImplementedError(self._unsupported())

    def introspect(self, tables=None) -> None:
        """Writes DsTable/DsColumn/TableRelation for `tables` ((schema, table)
        pairs), or for the default schema when None."""
        raise NotImplementedError(self._unsupported())

    def profile_table(self, ds_table) -> None:
        raise NotImplementedError(self._unsupported())

    # --- read-only execution ----------------------------------------------

    def run_read_only_query(self, sql: str, row_limit: int, timeout_seconds: int) -> dict:
        """Validates, executes and JSON-coerces — the guardrail lives here, not
        in each connector, so no connector can skip it. Returns
        `{"columns": [...], "rows": [[...], ...], "row_count": N, "truncated": bool}`.
        Raises UnsafeQueryError (bad SQL, unsupported type) or the underlying
        driver's exception (connection/execution failure)."""
        validate_read_only_select(sql, self.extra_disallowed_keywords, dialect=self.sql_dialect)
        result = self._execute_read_only(sql, row_limit, timeout_seconds)
        result["rows"] = [[_json_safe(v) for v in row] for row in result["rows"]]
        return result

    def _execute_read_only(self, sql: str, row_limit: int, timeout_seconds: int) -> dict:
        raise UnsafeQueryError(self._unsupported())

    def build_select_top_n(self, schema_name: str, table_name: str, n: int) -> str:
        """Dialect-correct "peek at this table" query for SQL Studio's quick
        preview."""
        raise UnsafeQueryError(self._unsupported())

    # --- object definitions (views, procedures, functions) -----------------

    # Whether `list_routines` can answer for this source. False by default: an
    # API source has no server-side views or procedures, and an engine without
    # a connector has nothing to ask.
    supports_routines = False

    def routines_query(self) -> str | None:
        """The catalog query that lists this source's views, procedures and
        functions with their definitions — in the source's own dialect, or
        None when unsupported. Kept separate from `list_routines` so the SQL
        each dialect sends can be checked without a live connection."""
        return None

    def list_routines(self) -> dict:
        """`{"routines": [{"schema_name", "name", "kind", "signature",
        "definition"}], "truncated": bool}` — `kind` is `view`, `procedure` or `function`; `signature` tells
        overloads apart (empty where the engine has none). Read through
        `run_read_only_query`, so the same guardrail, row cap and timeout
        apply as to any preview. Definitions are read, never executed."""
        sql = self.routines_query()
        if not sql:
            raise NotImplementedError(self._unsupported())
        result = self.run_read_only_query(sql, ROUTINES_ROW_CAP, ROUTINES_TIMEOUT_SECONDS)
        routines = []
        for schema_name, name, kind, signature, definition in result["rows"]:
            routines.append(
                {
                    "schema_name": schema_name or "",
                    "name": name,
                    "kind": kind,
                    "signature": signature or "",
                    "definition": definition,
                }
            )
        return {"routines": routines, "truncated": result["truncated"]}
