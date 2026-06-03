"""Connectors for relational databases.

Catalog work (listing, introspection, profiling) goes through SQLAlchemy and
is the same for every engine — it lives in `apps.catalog` and is shared by
`SqlConnector`. Only the live operations (connection test, preview query,
top-N) are driver-specific, and those are what the subclasses override.

Both live operations run synchronously with a short timeout — used by actions
the UI expects to answer immediately (unlike introspection/profiling, which run
as Celery tasks).
"""

from .base import Connector
from .readonly import CONNECT_TIMEOUT_SECONDS


class SqlConnector(Connector):
    # `apps.catalog` imports this package, so these imports stay local.

    def list_objects(self):
        from apps.catalog.introspection import sql_schema_preview

        return sql_schema_preview(self.datasource)

    def introspect(self, tables=None):
        from apps.catalog.introspection import introspect_sql_datasource

        introspect_sql_datasource(self.datasource, tables=tables)

    def profile_table(self, ds_table):
        from apps.catalog.profiling import profile_sql_table

        profile_sql_table(ds_table)


class PostgresConnector(SqlConnector):
    default_schema = "public"
    sql_dialect = "postgresql"
    system_schemas = frozenset({"information_schema", "pg_toast"})

    def _connect(self):
        import psycopg2

        ds = self.datasource
        return psycopg2.connect(
            host=ds.host,
            port=ds.port,
            dbname=ds.database_name,
            user=ds.username,
            password=ds.password_encrypted,
            connect_timeout=CONNECT_TIMEOUT_SECONDS,
        )

    def test_connection(self):
        try:
            self._connect().close()
            return True, ""
        except Exception as exc:  # noqa: BLE001 — surfaced verbatim to the caller as a diagnostic
            return False, str(exc)

    def _execute_read_only(self, sql, row_limit, timeout_seconds):
        conn = self._connect()
        try:
            # A real database-level guardrail on top of the parse-time check
            # (SQL_DEV.md §4) — MSSQL has no equivalent.
            conn.set_session(readonly=True, autocommit=True)
            with conn.cursor() as cur:
                cur.execute("SET statement_timeout = %s", (timeout_seconds * 1000,))
                cur.execute(sql)
                columns = [d.name for d in cur.description] if cur.description else []
                return _capped_result(columns, cur.fetchmany(row_limit + 1), row_limit)
        finally:
            conn.close()

    def build_select_top_n(self, schema_name, table_name, n):
        # Quoted defensively even though the names come from our own
        # introspected DsTable rows, not raw user input.
        schema = schema_name.replace('"', '""')
        table = table_name.replace('"', '""')
        return f'SELECT * FROM "{schema}"."{table}" LIMIT {n}'

    supports_routines = True

    def routines_query(self):
        # Views (plain and materialised) through `pg_get_viewdef`, the function
        # `pg_views` itself uses; functions and procedures through
        # `pg_get_functiondef`. Aggregates and window functions (prokind a/w)
        # have no body to read; C/internal functions neither. Objects owned by
        # an extension (pg_depend deptype 'e') are the extension's, not the
        # client's. Read-only catalog reads — nothing is executed.
        return (
            "SELECT n.nspname AS schema_name, c.relname AS name, 'view' AS kind, "
            "'' AS signature, pg_catalog.pg_get_viewdef(c.oid, true) AS definition "
            "FROM pg_catalog.pg_class c "
            "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
            "WHERE c.relkind IN ('v', 'm') "
            "AND n.nspname NOT IN ('pg_catalog', 'information_schema') AND n.nspname NOT LIKE 'pg\\_%' "
            "AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_depend d "
            "WHERE d.classid = 'pg_catalog.pg_class'::regclass AND d.objid = c.oid AND d.deptype = 'e') "
            "UNION ALL "
            "SELECT n.nspname, p.proname, CASE WHEN p.prokind = 'p' THEN 'procedure' ELSE 'function' END, "
            "pg_catalog.pg_get_function_identity_arguments(p.oid), pg_catalog.pg_get_functiondef(p.oid) "
            "FROM pg_catalog.pg_proc p "
            "JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace "
            "JOIN pg_catalog.pg_language l ON l.oid = p.prolang "
            "WHERE p.prokind IN ('f', 'p') AND l.lanname NOT IN ('c', 'internal') "
            "AND n.nspname NOT IN ('pg_catalog', 'information_schema') AND n.nspname NOT LIKE 'pg\\_%' "
            "AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_depend d "
            "WHERE d.classid = 'pg_catalog.pg_proc'::regclass AND d.objid = p.oid AND d.deptype = 'e') "
            "ORDER BY 1, 2, 4"
        )


class MssqlConnector(SqlConnector):
    default_schema = "dbo"
    sql_dialect = "mssql"
    system_schemas = frozenset(
        {
            "information_schema",
            "guest",
            "db_accessadmin",
            "db_backupoperator",
            "db_datareader",
            "db_datawriter",
            "db_ddladmin",
            "db_denydatareader",
            "db_denydatawriter",
            "db_owner",
            "db_securityadmin",
        }
    )

    def _connect(self, timeout):
        import pymssql

        ds = self.datasource
        return pymssql.connect(
            server=ds.host,
            port=str(ds.port),
            database=ds.database_name,
            user=ds.username,
            password=ds.password_encrypted,
            login_timeout=CONNECT_TIMEOUT_SECONDS,
            timeout=timeout,
        )

    def test_connection(self):
        try:
            self._connect(CONNECT_TIMEOUT_SECONDS).close()
            return True, ""
        except Exception as exc:  # noqa: BLE001
            return False, str(exc)

    def _execute_read_only(self, sql, row_limit, timeout_seconds):
        conn = self._connect(timeout_seconds)
        try:
            # SQL Server has no read-only session. The next best thing: run
            # inside a transaction that is always rolled back, so a write that
            # got past the validator is undone rather than committed. Not a
            # guarantee (a sequence increment or a non-transactional command
            # survives a rollback) — a login with read rights only is.
            conn.autocommit(False)
            try:
                with conn.cursor() as cur:
                    cur.execute(sql)
                    columns = [d[0] for d in cur.description] if cur.description else []
                    return _capped_result(columns, cur.fetchmany(row_limit + 1), row_limit)
            finally:
                conn.rollback()
        finally:
            conn.close()

    def build_select_top_n(self, schema_name, table_name, n):
        schema = schema_name.replace("]", "]]")
        table = table_name.replace("]", "]]")
        return f"SELECT TOP {n} * FROM [{schema}].[{table}]"

    supports_routines = True

    def routines_query(self):
        # `sys.sql_modules` holds the T-SQL text of every module; joined to
        # `sys.objects` for views (V), procedures (P) and scalar/inline/table
        # functions (FN/IF/TF). `is_ms_shipped` drops the engine's own.
        # `definition` is NULL for an encrypted module or when the login lacks
        # VIEW DEFINITION — reported as such, never guessed.
        return (
            "SELECT OBJECT_SCHEMA_NAME(o.object_id) AS schema_name, o.name AS name, "
            "CASE WHEN o.type = 'V' THEN 'view' WHEN o.type = 'P' THEN 'procedure' ELSE 'function' END AS kind, "
            "'' AS signature, m.definition AS definition "
            "FROM sys.sql_modules m "
            "JOIN sys.objects o ON o.object_id = m.object_id "
            "WHERE o.type IN ('V', 'P', 'FN', 'IF', 'TF') AND o.is_ms_shipped = 0 "
            "ORDER BY 1, 2"
        )


def _capped_result(columns, rows, row_limit):
    """`rows` was read with `fetchmany(row_limit + 1)`: the extra row, if it
    exists, only proves the result was truncated (SQL_DEV.md §4's app-enforced
    cap, never trusted to a LIMIT/TOP in the query)."""
    return {
        "columns": columns,
        "rows": [list(row) for row in rows[:row_limit]],
        "row_count": min(len(rows), row_limit),
        "truncated": len(rows) > row_limit,
    }
