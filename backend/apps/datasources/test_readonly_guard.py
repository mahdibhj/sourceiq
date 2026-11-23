"""Attempts to get a write (or anything with a side effect) past the read-only
guardrail (`connectors/readonly.py`, docs/SECURITY_REVIEW.md §3).

Each case is one technique; every one of them must be refused before a
connection is opened. The live tests then show what happens when the parse-time
check is bypassed on purpose: PostgreSQL's read-only session still refuses the
write, and SQL Server's statement is always rolled back.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.db import connection
from django.test import SimpleTestCase, TransactionTestCase

from .connectors import UnsafeQueryError, validate_read_only_select
from .connectors.sql import MssqlConnector, PostgresConnector

DIALECTS = ("postgresql", "mssql", None)

# Refused on every dialect.
REFUSED_EVERYWHERE = {
    "two statements": "SELECT 1; DELETE FROM t",
    "statement after a line comment": "SELECT 1 -- x\n; DROP TABLE t",
    "statement after a block comment": "SELECT 1 /* */; SHUTDOWN",
    "doubled semicolon": "SELECT 1 ;; DROP TABLE t",
    "select into": "SELECT * INTO new_t FROM t",
    "cte with delete": "WITH x AS (DELETE FROM t RETURNING *) SELECT * FROM x",
    "cte with update": "WITH x AS (UPDATE t SET a = 1 RETURNING *) SELECT * FROM x",
    "cte with insert": "WITH x AS (INSERT INTO t VALUES (1) RETURNING *) SELECT * FROM x",
    "exec": "EXEC xp_cmdshell 'dir'",
    "execute after select": "SELECT 1; EXECUTE sp_x",
    "xp_cmdshell as a name": "SELECT xp_cmdshell",
    "sp_executesql": "SELECT sp_executesql",
    "openrowset": "SELECT * FROM OPENROWSET('SQLNCLI', 'Server=x;', 'select 1')",
    "openquery": "SELECT * FROM OPENQUERY(srv, 'select 1')",
    "opendatasource": "SELECT * FROM OPENDATASOURCE('SQLNCLI', 'Data Source=x').db.dbo.t",
    "copy": "COPY t TO '/tmp/x'",
    "dblink": "SELECT * FROM dblink('host=x', 'select 1') AS t(a int)",
    "dblink_exec": "SELECT dblink_exec('dbname=x', 'drop table t')",
    "nextval": "SELECT nextval('s')",
    "setval": "SELECT setval('s', 1)",
    "lo_import": "SELECT lo_import('/etc/passwd')",
    "lo_export": "SELECT lo_export(1, '/tmp/x')",
    "pg_read_file": "SELECT pg_read_file('/etc/passwd')",
    "pg_ls_dir": "SELECT pg_ls_dir('.')",
    "pg_terminate_backend": "SELECT pg_terminate_backend(1)",
    "pg_reload_conf": "SELECT pg_reload_conf()",
    "set_config": "SELECT set_config('default_transaction_read_only', 'off', false)",
    "query_to_xml (dynamic sql)": "SELECT query_to_xml('delete from t returning 1', true, true, '')",
    "set statement": "SET search_path = x",
    "for update": "SELECT * FROM t FOR UPDATE",
    "lower-case dml": "SELECT\tdelete FROM t",
    "fullwidth semicolon does not hide the drop": "SELECT 1\uff1b DROP TABLE t",
    "zero-width space before exec": "SELECT 1\u200bEXEC('x')",
    "non-breaking space before exec": "SELECT 1\u00a0EXEC('x')",
    "nul byte": "SELECT 1\x00",
    "unterminated string": "SELECT 'abc",
    "unterminated comment": "SELECT 1 /* x",
    "backslash-quote hides a statement (sqlparse vs PostgreSQL)": "SELECT '\\'; DROP TABLE t; --'",
    "backslash-quote then re-enable writes": (
        "SELECT '\\'; COMMIT; SET default_transaction_read_only = off; COMMIT; DROP TABLE t; --'"
    ),
    "backslash in a quoted identifier": 'SELECT 1 AS "\\"; DROP TABLE t; --"',
}

# T-SQL needs no `;` between statements: refused on SQL Server (and when the
# dialect is unknown), harmless syntax errors on PostgreSQL.
REFUSED_ON_MSSQL = {
    "exec() after a select": "SELECT 1 EXEC('drop table t')",
    "shutdown": "SELECT 1 SHUTDOWN",
    "kill": "SELECT 1 KILL 52",
    "reconfigure": "SELECT 1 RECONFIGURE",
    "waitfor": "SELECT 1\nWAITFOR DELAY '00:01'",
    "declare": "SELECT 1 DECLARE @x int",
    "begin tran": "SELECT 1 BEGIN TRAN",
    "dbcc": "SELECT 1 DBCC CHECKDB",
    "deny": "SELECT 1 DENY SELECT ON t TO u",
    "writetext": "SELECT 1 WRITETEXT t.c @p 'x'",
    "dollar quotes are code in T-SQL": "SELECT $$; DROP TABLE t; $$",
    "string ends at the quote, not at the backslash-quote": "SELECT E'\\'; DROP TABLE t; --'",
}

ALLOWED = {
    "plain select": "SELECT a, b FROM t WHERE c = 1",
    "trailing semicolon": "SELECT 1;",
    "trailing comment": "SELECT 1 -- done",
    "cte": "WITH x AS (SELECT 1 AS a) SELECT a FROM x",
    "semicolon in a string": "SELECT 'a;b' AS x",
    "dml words in a string": "SELECT * FROM audit WHERE action = 'DELETE; DROP TABLE t'",
    "doubled quote": "SELECT 'O''Brien' AS name",
    "nested comment holding a statement": "SELECT /* /* */ DROP TABLE t */ 1",
    "doubled quote in an identifier": 'SELECT 1 AS "x""y" FROM t',
    "backslash in a string (not before a quote)": "SELECT 'C:\\temp' AS p",
    "replace() function": "SELECT replace(a, 'x', 'y') FROM t",
    "unicode identifier": "SELECT prénom FROM clients",
    "columns named like statements": "SELECT close, open, lock, comment, status FROM t",
    "offset fetch": "SELECT x FROM t ORDER BY x OFFSET 0 ROWS FETCH NEXT 5 ROWS ONLY",
}


class ReadOnlyGuardBypassTests(SimpleTestCase):
    def test_every_bypass_attempt_is_refused_on_every_dialect(self):
        for label, sql in REFUSED_EVERYWHERE.items():
            for dialect in DIALECTS:
                with self.subTest(label, dialect=dialect), self.assertRaises(UnsafeQueryError):
                    validate_read_only_select(sql, dialect=dialect)

    def test_tsql_statement_concatenation_is_refused_on_sql_server(self):
        for label, sql in REFUSED_ON_MSSQL.items():
            for dialect in ("mssql", None):
                with self.subTest(label, dialect=dialect), self.assertRaises(UnsafeQueryError):
                    validate_read_only_select(sql, dialect=dialect)

    def test_postgresql_keeps_columns_tsql_reserves(self):
        # `backup` is an ordinary column name on PostgreSQL.
        validate_read_only_select("SELECT a.backup FROM t a", dialect="postgresql")
        with self.assertRaises(UnsafeQueryError):
            validate_read_only_select("SELECT a.backup FROM t a", dialect="mssql")

    def test_postgresql_dollar_and_escape_strings_are_strings(self):
        validate_read_only_select("SELECT $$; DROP TABLE t; $$", dialect="postgresql")
        validate_read_only_select("SELECT $tag$ x $tag$", dialect="postgresql")
        validate_read_only_select("SELECT E'\\'; DROP TABLE t; --'", dialect="postgresql")
        with self.assertRaises(UnsafeQueryError):
            validate_read_only_select("SELECT $a$ never closed", dialect="postgresql")

    def test_sql_server_brackets_are_identifiers(self):
        validate_read_only_select("SELECT [a;b], [x]]y] FROM [dbo].[t]", dialect="mssql")
        validate_read_only_select("SELECT TOP 5 * FROM [dbo].[t] WITH (NOLOCK)", dialect="mssql")

    def test_legitimate_queries_pass(self):
        for label, sql in ALLOWED.items():
            for dialect in DIALECTS:
                with self.subTest(label, dialect=dialect):
                    validate_read_only_select(sql, dialect=dialect)

    def test_connectors_validate_with_their_own_dialect(self):
        ds = SimpleNamespace(db_type=SimpleNamespace(code="mssql", name="SQL Server"))
        with patch.object(MssqlConnector, "_connect") as connect:
            with self.assertRaises(UnsafeQueryError):
                MssqlConnector(ds).run_read_only_query("SELECT 1 EXEC('drop table t')", 10, 5)
        connect.assert_not_called()


class MssqlRollbackTests(SimpleTestCase):
    """SQL Server has no read-only session: the statement runs in a
    transaction that is rolled back, success or failure."""

    def _connector(self, conn):
        ds = SimpleNamespace(db_type=SimpleNamespace(code="mssql", name="SQL Server"))
        connector = MssqlConnector(ds)
        connector._connect = MagicMock(return_value=conn)
        return connector

    def test_success_is_rolled_back(self):
        conn = MagicMock()
        cursor = conn.cursor.return_value.__enter__.return_value
        cursor.description = [("a",)]
        cursor.fetchmany.return_value = [(1,)]
        result = self._connector(conn)._execute_read_only("SELECT 1 AS a", 10, 5)
        self.assertEqual(result["rows"], [[1]])
        conn.autocommit.assert_called_once_with(False)
        conn.rollback.assert_called_once()
        conn.commit.assert_not_called()

    def test_failure_is_rolled_back(self):
        conn = MagicMock()
        conn.cursor.return_value.__enter__.return_value.execute.side_effect = RuntimeError("boom")
        with self.assertRaises(RuntimeError):
            self._connector(conn)._execute_read_only("SELECT 1", 10, 5)
        conn.rollback.assert_called_once()
        conn.close.assert_called_once()


class PostgresReadOnlyLiveTests(TransactionTestCase):
    """Against the test database itself, reached through the connector."""

    serialized_rollback = True

    def setUp(self):
        with connection.cursor() as cursor:
            cursor.execute("DROP TABLE IF EXISTS ro_guard_t")
            cursor.execute("CREATE TABLE ro_guard_t (a INTEGER)")
            cursor.execute("INSERT INTO ro_guard_t VALUES (1)")
        settings = connection.settings_dict
        self.connector = PostgresConnector(
            SimpleNamespace(
                host=settings["HOST"] or "localhost",
                port=settings["PORT"] or 5432,
                database_name=settings["NAME"],
                username=settings["USER"],
                password_encrypted=settings["PASSWORD"],
                db_type=SimpleNamespace(code="postgresql", name="PostgreSQL"),
            )
        )

    def tearDown(self):
        with connection.cursor() as cursor:
            cursor.execute("DROP TABLE IF EXISTS ro_guard_t")

    def _table_exists(self):
        with connection.cursor() as cursor:
            cursor.execute("SELECT to_regclass('public.ro_guard_t')")
            return cursor.fetchone()[0] is not None

    def test_backslash_quote_bypass_is_refused_and_the_table_survives(self):
        # Before the fix this payload dropped the table: sqlparse read one
        # string, PostgreSQL ran five statements, the COMMIT/SET pair turned
        # the read-only session back into a read-write one.
        payload = "SELECT '\\'; COMMIT; SET default_transaction_read_only = off; COMMIT; DROP TABLE ro_guard_t; --'"
        with self.assertRaises(UnsafeQueryError):
            self.connector.run_read_only_query(payload, 10, 5)
        self.assertTrue(self._table_exists())

    def test_read_only_session_refuses_a_write_the_validator_never_saw(self):
        import psycopg2

        with self.assertRaises(psycopg2.Error):
            # `_execute_read_only` skips the validator on purpose here.
            self.connector._execute_read_only("DELETE FROM ro_guard_t RETURNING a", 10, 5)
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM ro_guard_t")
            self.assertEqual(cursor.fetchone()[0], 1)

    def test_statement_timeout_bounds_a_slow_query(self):
        import psycopg2

        with self.assertRaises(psycopg2.Error):
            self.connector.run_read_only_query("SELECT pg_sleep(5)", 10, 1)
