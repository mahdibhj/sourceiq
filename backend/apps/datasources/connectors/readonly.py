"""The read-only guardrail every connector's query runner goes through, whatever
the connector: single-SELECT validation (SQL_DEV.md §4) and JSON-safe cell
coercion. Dialect-independent on purpose — `Connector.run_read_only_query`
(`base.py`) applies both around each connector's own execution, so a new
connector can't forget either.
"""

import datetime
import decimal
import unicodedata
import uuid

import sqlparse
from sqlparse.tokens import DDL, DML, Keyword, Name

CONNECT_TIMEOUT_SECONDS = 5
PREVIEW_ROW_CAP = 1000
PREVIEW_TIMEOUT_SECONDS = 30
# Listing a source's views/procedures/functions (`Connector.list_routines`):
# one catalog query, so a larger cap and a longer timeout than a preview.
ROUTINES_ROW_CAP = 5000
ROUTINES_TIMEOUT_SECONDS = 60

# Keywords that must never appear in a preview query, beyond the DML/DDL token
# types sqlparse already classifies — these are real client databases, not
# sandboxes (SQL_DEV.md §4).
_DISALLOWED_KEYWORDS = {
    "INSERT",
    "UPDATE",
    "DELETE",
    "MERGE",
    "DROP",
    "ALTER",
    "CREATE",
    "TRUNCATE",
    "GRANT",
    "REVOKE",
    "EXEC",
    "EXECUTE",
    "CALL",
    "REPLACE",
    "INTO",  # catches "SELECT ... INTO new_table" (Postgres/MSSQL table-creation form)
}


#: Function and procedure names refused wherever they appear (as a name or a
#: keyword), on every dialect: each one reaches outside the query (another
#: server, the file system, other sessions, server configuration) or writes
#: through a path a read-only transaction does not cover (`dblink` opens a
#: second, read-write connection). None of them is a plausible column name.
_DISALLOWED_NAMES = frozenset(
    {
        # SQL Server: dynamic SQL and pass-through queries to linked servers.
        "SP_EXECUTESQL",
        "OPENROWSET",
        "OPENQUERY",
        "OPENDATASOURCE",
        # PostgreSQL: other connections, files, sessions, configuration.
        "DBLINK",
        "DBLINK_EXEC",
        "DBLINK_CONNECT",
        "DBLINK_CONNECT_U",
        "DBLINK_SEND_QUERY",
        "DBLINK_OPEN",
        "DBLINK_FETCH",
        "PG_READ_FILE",
        "PG_READ_BINARY_FILE",
        "PG_LS_DIR",
        "PG_LS_LOGDIR",
        "PG_LS_WALDIR",
        "PG_LS_TMPDIR",
        "PG_LS_ARCHIVE_STATUSDIR",
        "PG_STAT_FILE",
        "PG_FILE_WRITE",
        "PG_FILE_RENAME",
        "PG_FILE_UNLINK",
        "PG_FILE_SYNC",
        "LO_IMPORT",
        "LO_EXPORT",
        "LO_UNLINK",
        "LO_PUT",
        "LO_FROM_BYTEA",
        "LO_CREATE",
        "LO_CREAT",
        "LO_TRUNCATE",
        "PG_TERMINATE_BACKEND",
        "PG_CANCEL_BACKEND",
        "PG_RELOAD_CONF",
        "PG_ROTATE_LOGFILE",
        "PG_PROMOTE",
        "PG_SWITCH_WAL",
        "PG_CREATE_RESTORE_POINT",
        "PG_CREATE_PHYSICAL_REPLICATION_SLOT",
        "PG_CREATE_LOGICAL_REPLICATION_SLOT",
        "PG_DROP_REPLICATION_SLOT",
        "PG_BACKUP_START",
        "PG_BACKUP_STOP",
        "PG_START_BACKUP",
        "PG_STOP_BACKUP",
        "PG_LOGICAL_EMIT_MESSAGE",
        "SET_CONFIG",
        "NEXTVAL",
        "SETVAL",
        # Runs a query given as a string — dynamic SQL inside a SELECT.
        "QUERY_TO_XML",
        "QUERY_TO_XMLSCHEMA",
        "QUERY_TO_XML_AND_XMLSCHEMA",
        "CURSOR_TO_XML",
    }
)
#: Extended stored procedures (`xp_cmdshell`, `xp_regwrite`…).
_DISALLOWED_NAME_PREFIXES = ("XP_",)

#: T-SQL needs no `;` between statements: `SELECT 1 EXEC('…')` is a batch of
#: two. These words start a statement with a side effect, and all of them are
#: reserved in T-SQL — an unquoted column can't be called that — so refusing
#: them on SQL Server costs no legitimate query. Not applied to PostgreSQL,
#: where `backup` or `kill` are ordinary column names and a statement can't
#: follow another without a `;`.
_MSSQL_DISALLOWED_WORDS = frozenset(
    {
        "EXEC",
        "EXECUTE",
        "WAITFOR",
        "SHUTDOWN",
        "KILL",
        "RECONFIGURE",
        "DBCC",
        "BACKUP",
        "RESTORE",
        "DENY",
        "CHECKPOINT",
        "REVERT",
        "SETUSER",
        "WRITETEXT",
        "UPDATETEXT",
        "BULK",
        "BEGIN",
        "DECLARE",
        "RECEIVE",
        "SEND",
        "ENABLE",
        "DISABLE",
    }
)

_SQL_DIALECTS = ("postgresql", "mssql")

# Characters a database may treat as a token separator that Python's `\s`
# (and so sqlparse) doesn't, or that make a keyword look like something else.
_SUSPICIOUS_CATEGORIES = ("Zs", "Zl", "Zp", "Cf", "Cc")
_PLAIN_WHITESPACE = " \t\r\n\f\v"


class UnsafeQueryError(Exception):
    """Raised when a query fails the read-only/single-statement guardrail."""


def _is_ident_char(char):
    return char.isalnum() or char in "_$"


def _neutralize(sql, dialect):
    """`sql` with every string literal, quoted identifier and comment replaced
    by a neutral placeholder, lexed with the *target database's* quoting rules.

    Why this exists: sqlparse's lexer is not the database's. It treats `\\'` as
    an escaped quote inside any string, PostgreSQL (with
    `standard_conforming_strings = on`, the default since 9.1) does not — so
    `SELECT '\\'; DROP TABLE t; --'` was one string to the validator and three
    statements to the server, and the third ran. The validator now checks the
    text this function returns, in which nothing is hidden inside a quote the
    database would close earlier.

    Refuses (UnsafeQueryError) what it can't lex unambiguously: an
    unterminated quote or comment, and on PostgreSQL a backslash right before
    a quote in a plain string, whose meaning depends on a server setting.
    """
    postgres_like = dialect != "mssql"
    out = []
    i, n = 0, len(sql)
    while i < n:
        char = sql[i]
        following = sql[i + 1] if i + 1 < n else ""

        if char == "-" and following == "-":
            end = sql.find("\n", i)
            i = n if end == -1 else end
            out.append(" ")
            continue

        if char == "/" and following == "*":
            # Both PostgreSQL and SQL Server nest block comments.
            depth, j = 1, i + 2
            while j < n and depth:
                if sql.startswith("/*", j):
                    depth, j = depth + 1, j + 2
                elif sql.startswith("*/", j):
                    depth, j = depth - 1, j + 2
                else:
                    j += 1
            if depth:
                raise UnsafeQueryError("Unterminated comment.")
            out.append(" ")
            i = j
            continue

        if char == "'":
            escapes = (
                postgres_like
                and i > 0
                and sql[i - 1] in "eE"
                and (i < 2 or not _is_ident_char(sql[i - 2]))
            )
            j = i + 1
            while True:
                if j >= n:
                    raise UnsafeQueryError("Unterminated string literal.")
                current = sql[j]
                if current == "\\" and postgres_like:
                    after = sql[j + 1] if j + 1 < n else ""
                    if escapes or after == "\\":
                        j += 2
                        continue
                    if after == "'":
                        raise UnsafeQueryError(
                            "A backslash before a quote is ambiguous in a SQL string — write the quote as '' instead."
                        )
                    j += 1
                    continue
                if current == "'":
                    if j + 1 < n and sql[j + 1] == "'":
                        j += 2
                        continue
                    break
                j += 1
            out.append("''")
            i = j + 1
            continue

        if char == '"' or (char == "[" and not postgres_like):
            closing = '"' if char == '"' else "]"
            j = i + 1
            while True:
                if j >= n:
                    raise UnsafeQueryError("Unterminated quoted identifier.")
                if sql[j] == closing:
                    if j + 1 < n and sql[j + 1] == closing:
                        j += 2
                        continue
                    break
                j += 1
            out.append('"q"')
            i = j + 1
            continue

        if char == "$" and postgres_like and not (i > 0 and _is_ident_char(sql[i - 1])):
            # Dollar quoting: $$…$$ or $tag$…$tag$ ($1 is a parameter, not a quote).
            j = i + 1
            while j < n and (sql[j].isalnum() or sql[j] == "_"):
                j += 1
            tag = sql[i : j + 1]
            if j < n and sql[j] == "$" and not (len(tag) > 2 and tag[1].isdigit()):
                end = sql.find(tag, j + 1)
                if end == -1:
                    raise UnsafeQueryError("Unterminated dollar-quoted string.")
                out.append("''")
                i = end + len(tag)
                continue

        if char == "$" and not postgres_like:
            # Not a quote in T-SQL — kept apart so sqlparse can't read a
            # `$$…$$` that SQL Server sees as code as one PostgreSQL string.
            out.append(" $ ")
            i += 1
            continue

        if (ord(char) > 127 or char not in _PLAIN_WHITESPACE) and unicodedata.category(char) in _SUSPICIOUS_CATEGORIES:
            raise UnsafeQueryError(f"Unexpected control or space character U+{ord(char):04X} in the query.")

        out.append(char)
        i += 1
    return "".join(out)


def _check_statement(text, extra_disallowed_keywords, dialect):
    # `text` holds no literal, quoted name or comment any more: a `;` left in
    # it, other than trailing ones, separates statements whatever sqlparse
    # makes of the rest.
    if ";" in text.rstrip(" \t\r\n;"):
        raise UnsafeQueryError("Only a single statement is allowed in preview.")
    statements = [s for s in sqlparse.parse(text) if str(s).strip(" \t\r\n;") != ""]
    if not statements:
        raise UnsafeQueryError("No SQL statement found.")
    if len(statements) > 1:
        raise UnsafeQueryError("Only a single statement is allowed in preview.")

    statement = statements[0]
    first_token = statement.token_first(skip_cm=True)
    first_word = (first_token.value or "").upper() if first_token else ""
    if first_word not in ("SELECT", "WITH"):
        raise UnsafeQueryError("Only a SELECT statement (optionally with WITH/CTEs) may be previewed.")

    words = _MSSQL_DISALLOWED_WORDS if dialect == "mssql" else frozenset()
    for token in statement.flatten():
        value = token.value.upper()
        if token.ttype in (DML, DDL) and value != "SELECT":
            raise UnsafeQueryError(f"'{value}' is not allowed in a preview query.")
        if token.ttype is Keyword and (value in _DISALLOWED_KEYWORDS or value in extra_disallowed_keywords):
            raise UnsafeQueryError(f"'{value}' is not allowed in a preview query.")
        if token.ttype is Name or token.ttype in Keyword:
            if value in _DISALLOWED_NAMES or value in words or value.startswith(_DISALLOWED_NAME_PREFIXES):
                raise UnsafeQueryError(f"'{value}' is not allowed in a preview query.")


def validate_read_only_select(sql: str, extra_disallowed_keywords=frozenset(), dialect=None) -> None:
    """Enforces SQL_DEV.md §4's preview guardrail: exactly one SELECT statement
    (optionally with leading WITH/CTEs), no DDL/DML anywhere in it, none of
    the functions that reach outside the query (`_DISALLOWED_NAMES`), and on
    SQL Server none of the statement words T-SQL lets follow a SELECT without
    a `;` (`_MSSQL_DISALLOWED_WORDS`).

    `dialect` (`postgresql`, `mssql`, `duckdb`) selects the quoting rules the
    query is lexed with (`_neutralize`). Unknown (None), the query must pass
    under both SQL dialects' rules — the strictest reading.

    Parse-time enforcement: PostgreSQL adds a read-only session and SQL Server
    a rolled-back transaction (`sql.py`), but the real guarantee is a login
    that can only read — see docs/SECURITY_REVIEW.md.
    """
    if not isinstance(sql, str):
        raise UnsafeQueryError("No SQL statement found.")
    dialects = (dialect,) if dialect else _SQL_DIALECTS
    for each in dialects:
        _check_statement(_neutralize(sql, each), extra_disallowed_keywords, each if dialect else "mssql")


def _json_safe(value):
    """Coerces one raw DB-API cell value into something Django's JSONField
    can actually store. Besides bytes/bytearray, any column typed
    datetime/date/time or a fixed-point numeric (decimal.Decimal — MSSQL's
    money/decimal types, Postgres's numeric) would otherwise make
    `run_read_only_query`'s own successful result un-JSON-serializable, which
    (for Agents Studio's Execute Query) would turn a real, successful query
    execution into a cached "Object of type datetime is not JSON serializable"
    error — the rows would be lost before ever being stored."""
    if isinstance(value, (bytes, bytearray)):
        return value.hex()
    if isinstance(value, (datetime.datetime, datetime.date, datetime.time)):
        return value.isoformat()
    if isinstance(value, decimal.Decimal):
        # A string, not float(value) — floats lose precision a decimal/money
        # column's exact value shouldn't silently lose (e.g. currency totals).
        return str(value)
    if isinstance(value, uuid.UUID):
        # pymssql returns SQL Server's UNIQUEIDENTIFIER as uuid.UUID — every
        # AdventureWorks table has one (`rowguid`), and a plain JSONField
        # (quality-check samples, cached agent results) refuses it.
        return str(value)
    return value
