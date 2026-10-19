"""Static analysis of a view, procedure or function definition: which tables
it reads, which it writes, which procedures it calls.

The definition is read as text — it is never executed, and nothing here
connects to the source. Deterministic and regex-based like `sql_lineage`
(no full SQL parser is installed): string literals and comments are blanked
first so a table named inside a message or a comment is not reported, then:

- **writes** are the targets of INSERT [INTO], UPDATE … SET, DELETE [FROM],
  MERGE [INTO], TRUNCATE [TABLE], CREATE/ALTER/DROP TABLE and, in T-SQL only,
  SELECT … INTO (in PL/pgSQL `SELECT … INTO` assigns variables);
- **reads** are FROM/JOIN/USING targets not followed by `(` (a table
  function or a subquery), CTE names excluded, the DELETE/UPDATE/MERGE
  targets themselves excluded;
- **calls** are EXEC/EXECUTE/CALL of another procedure.

What it cannot see is said, not guessed: dynamic SQL (EXEC(@sql),
sp_executesql, PL/pgSQL EXECUTE) adds a warning, temporary tables and table
variables are left out, and an UPDATE/DELETE alias is mapped to its table
only when the same statement declares it.
"""

import re

from .sql_lineage import _COMMA_CTE_RE, _WITH_NAME_RE, _name_parts, strip_quoting

_NAME = r"(?:\[[^\]]+\]|\"[^\"]+\"|`[^`]+`|[A-Za-z0-9_#@$]+)(?:\s*\.\s*(?:\[[^\]]+\]|\"[^\"]+\"|`[^`]+`|[A-Za-z0-9_#@$]+)){0,3}"
_TOP = r"(?:TOP\s*\([^)]*\)\s*(?:PERCENT\s+)?)?"

# Words that can follow INSERT/UPDATE/DELETE without being a table: trigger
# events (`AFTER INSERT ON`), MERGE actions (`THEN UPDATE SET`, `THEN DELETE`),
# ON CONFLICT … DO UPDATE SET, etc.
_NOT_A_TABLE = {
    "ON",
    "OR",
    "OF",
    "SET",
    "INTO",
    "FROM",
    "WHERE",
    "WHEN",
    "THEN",
    "VALUES",
    "DEFAULT",
    "SELECT",
    "TOP",
    "AS",
    "AND",
    "END",
    "OUTPUT",
    "RETURNING",
    "TABLE",
    "IF",
    "EXISTS",
    "ONLY",
    "STRICT",
    "WITH",
    "CASCADE",
    "RESTRICT",
    "NO",
    "NOWAIT",
    "SKIP",
}
# Words that can follow a FROM/JOIN target without being its alias.
_NOT_AN_ALIAS = _NOT_A_TABLE | {
    "JOIN",
    "INNER",
    "LEFT",
    "RIGHT",
    "FULL",
    "CROSS",
    "OUTER",
    "APPLY",
    "GROUP",
    "ORDER",
    "HAVING",
    "LIMIT",
    "UNION",
    "EXCEPT",
    "INTERSECT",
    "USING",
    "OPTION",
    "FOR",
    "NATURAL",
    "LATERAL",
    "WINDOW",
    "OFFSET",
    "FETCH",
    "BEGIN",
    "COMMIT",
    "RETURN",
    "DECLARE",
    "INSERT",
    "UPDATE",
    "DELETE",
    "MERGE",
    "EXEC",
    "EXECUTE",
    "PERFORM",
    "RAISE",
    "LOOP",
    "ELSE",
    "ELSIF",
    "IS",
    "NOT",
    "NULL",
}

_INSERT_RE = re.compile(rf"\bINSERT\s+{_TOP}(?:INTO\s+)?({_NAME})", re.IGNORECASE)
# SET is required: `SELECT … FOR UPDATE` and `FOR UPDATE NOWAIT` lock rows,
# they write nothing.
_UPDATE_RE = re.compile(
    rf"\bUPDATE\s+{_TOP}(?:ONLY\s+)?({_NAME})(?:\s+(?:AS\s+)?[A-Za-z_][A-Za-z0-9_]*)?\s+SET\b", re.IGNORECASE
)
_DELETE_RE = re.compile(rf"\bDELETE\s+{_TOP}(?:FROM\s+)?(?:ONLY\s+)?({_NAME})", re.IGNORECASE)
_MERGE_RE = re.compile(rf"\bMERGE\s+{_TOP}(?:INTO\s+)?({_NAME})", re.IGNORECASE)
_TRUNCATE_RE = re.compile(rf"\bTRUNCATE\s+(?:TABLE\s+)?(?:ONLY\s+)?({_NAME})", re.IGNORECASE)
_DDL_TABLE_RE = re.compile(
    rf"\b(CREATE|ALTER|DROP)\s+(?:(?:GLOBAL|LOCAL)\s+)?((?:TEMP|TEMPORARY|UNLOGGED)\s+)?TABLE\s+"
    rf"(?:IF\s+(?:NOT\s+)?EXISTS\s+)?({_NAME})",
    re.IGNORECASE,
)
# T-SQL `SELECT … INTO new_table` / `OUTPUT … INTO log_table` — any INTO
# not directly preceded by INSERT [TOP (n)] or MERGE.
_INTO_RE = re.compile(rf"\bINTO\s+({_NAME})", re.IGNORECASE)

_READ_RE = re.compile(rf"\b(FROM|JOIN|USING)\s+({_NAME})(\s*\()?", re.IGNORECASE)
_ALIAS_RE = re.compile(rf"\b(?:FROM|JOIN|USING)\s+({_NAME})\s+(?:AS\s+)?([A-Za-z_][A-Za-z0-9_]*)\b", re.IGNORECASE)

# FROM inside these is not a table reference: EXTRACT(year FROM d),
# SUBSTRING(s FROM 2), TRIM(BOTH ' ' FROM s), POSITION('a' IN s) has none
# but OVERLAY(… PLACING … FROM n) does; IS [NOT] DISTINCT FROM x; a cursor
# FETCH … FROM c.
_FROM_FUNCTIONS_RE = re.compile(r"\b(?:EXTRACT|SUBSTRING|TRIM|OVERLAY)\s*\(", re.IGNORECASE)
_DISTINCT_FROM_RE = re.compile(r"\bDISTINCT\s+FROM\b", re.IGNORECASE)
_FETCH_FROM_RE = re.compile(
    r"\bFETCH\s+(?:(?:NEXT|PRIOR|FIRST|LAST|ABSOLUTE\s+\S+|RELATIVE\s+\S+|FORWARD|BACKWARD|ALL)\s+)*(?:FROM|IN)\b",
    re.IGNORECASE,
)

_TSQL_DYNAMIC_RE = re.compile(r"\bEXEC(?:UTE)?\s*\(|\bsp_executesql\b", re.IGNORECASE)
_PG_DYNAMIC_RE = re.compile(r"\bEXECUTE\b(?!\s+(?:FUNCTION|PROCEDURE)\b)", re.IGNORECASE)
_TSQL_CALL_RE = re.compile(rf"\bEXEC(?:UTE)?\s+(?:@\w+\s*=\s*)?({_NAME})", re.IGNORECASE)
_PG_CALL_RE = re.compile(rf"\bCALL\s+({_NAME})\s*\(", re.IGNORECASE)
_DOLLAR_TAG_RE = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)?\$")

TSQL_DIALECTS = {"mssql", "tsql", "sqlserver"}
POSTGRES_DIALECTS = {"postgresql", "postgres"}


def strip_literals_and_comments(sql: str, dialect: str = "") -> str:
    """`sql` with every comment replaced by a space and every string literal
    by an empty one (`''`), identifiers and code untouched. In PostgreSQL a
    dollar-quoted block is a function *body* in `pg_get_functiondef` output,
    so its delimiters are dropped and its content kept as code."""
    out = []
    i, n = 0, len(sql)
    postgres = dialect in POSTGRES_DIALECTS
    while i < n:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""
        if ch == "-" and nxt == "-":
            end = sql.find("\n", i)
            i = n if end == -1 else end
            out.append(" ")
            continue
        if ch == "/" and nxt == "*":
            depth, j = 1, i + 2
            while j < n and depth:
                if sql.startswith("/*", j):
                    depth, j = depth + 1, j + 2
                elif sql.startswith("*/", j):
                    depth, j = depth - 1, j + 2
                else:
                    j += 1
            i = j
            out.append(" ")
            continue
        if ch == "'":
            j = i + 1
            while j < n:
                if sql[j] == "'" and j + 1 < n and sql[j + 1] == "'":
                    j += 2
                elif sql[j] == "'":
                    break
                else:
                    j += 1
            i = j + 1
            out.append("''")
            continue
        if ch in "\"[`":
            close = {"\"": "\"", "[": "]", "`": "`"}[ch]
            end = sql.find(close, i + 1)
            end = n - 1 if end == -1 else end
            out.append(sql[i : end + 1])
            i = end + 1
            continue
        if postgres and ch == "$":
            match = _DOLLAR_TAG_RE.match(sql, i)
            if match and not (i > 0 and (sql[i - 1].isalnum() or sql[i - 1] == "_")):
                out.append(" ")
                i = match.end()
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def _blank_function_froms(sql: str) -> str:
    """Replaces the FROM inside EXTRACT(…)/SUBSTRING(…)/TRIM(…)/OVERLAY(…)
    with spaces, matching parentheses so nested calls stay intact."""
    chars = list(sql)
    for match in _FROM_FUNCTIONS_RE.finditer(sql):
        depth, j = 1, match.end()
        while j < len(sql) and depth:
            if sql[j] == "(":
                depth += 1
            elif sql[j] == ")":
                depth -= 1
            elif depth == 1 and sql[j : j + 4].upper() == "FROM" and not sql[j - 1].isalnum():
                chars[j : j + 4] = "    "
            j += 1
    text = "".join(chars)
    text = _DISTINCT_FROM_RE.sub(lambda m: " " * len(m.group(0)), text)
    return _FETCH_FROM_RE.sub(lambda m: " " * len(m.group(0)), text)


def _key(raw: str) -> str:
    return ".".join(p.lower() for p in _name_parts(raw)[-2:])


def _is_local(raw: str) -> bool:
    """A T-SQL temporary table (#t, ##t) or table variable (@t)."""
    parts = _name_parts(raw)
    return bool(parts) and parts[-1].startswith(("#", "@"))


def _statement_window(text: str, start: int) -> str:
    """From `start` to the end of its statement: the next `;` or the next
    write keyword, whichever comes first — where an alias may be declared."""
    rest = text[start:]
    end = len(rest)
    semi = rest.find(";")
    if semi != -1:
        end = semi
    nxt = re.search(r"\b(?:INSERT|UPDATE|DELETE|MERGE)\b", rest[6:], re.IGNORECASE)
    if nxt:
        end = min(end, nxt.start() + 6)
    return rest[:end]


def _resolve_alias(raw: str, window: str) -> str:
    """`raw` if it is a real name, or the table it aliases when the same
    statement declares it (`UPDATE o SET … FROM sales.orders o`)."""
    parts = _name_parts(raw)
    if len(parts) != 1:
        return raw
    for table, alias in _ALIAS_RE.findall(window):
        if alias.lower() == parts[0].lower() and alias.upper() not in _NOT_AN_ALIAS:
            if _key(table) != _key(raw):
                return table.strip()
    return raw


def analyse_definition(definition: str, dialect: str = "") -> dict:
    """`{"reads": [raw], "writes": [raw], "calls": [raw], "warnings": [str]}`
    for one view/procedure/function definition. Raw references keep their
    source spelling and are resolved against the catalog later
    (`sql_lineage.resolve_references`), so a re-introspection is reflected
    without re-scanning."""
    result = {"reads": [], "writes": [], "calls": [], "warnings": []}
    if not definition:
        result["warnings"].append(
            "No definition available (encrypted object, or the connection lacks permission to read it)."
        )
        return result

    tsql = dialect in TSQL_DIALECTS
    postgres = dialect in POSTGRES_DIALECTS
    code = strip_literals_and_comments(definition, dialect)

    if tsql and _TSQL_DYNAMIC_RE.search(code) or postgres and _PG_DYNAMIC_RE.search(code):
        result["warnings"].append(
            "Dynamic SQL (EXEC/EXECUTE of a string) is not analysed: tables it touches are not listed."
        )

    # Temporary tables created by the routine itself are scratch space, not
    # source tables.
    temp_names = set()
    for _verb, temp, raw in _DDL_TABLE_RE.findall(code):
        if temp or _is_local(raw):
            temp_names.add(_key(raw))

    writes = []
    write_spans = []

    def add_write(raw, span=None, window_start=None):
        raw = raw.strip()
        name = _name_parts(raw)
        if not name or name[-1].upper() in _NOT_A_TABLE:
            return
        if window_start is not None:
            raw = _resolve_alias(raw, _statement_window(code, window_start))
        if _is_local(raw) or _key(raw) in temp_names:
            return
        writes.append(raw)
        if span:
            write_spans.append(span)

    for regex in (_INSERT_RE, _MERGE_RE, _TRUNCATE_RE):
        for m in regex.finditer(code):
            add_write(m.group(1))
    for m in _UPDATE_RE.finditer(code):
        add_write(m.group(1), window_start=m.start())
    for m in _DELETE_RE.finditer(code):
        # The DELETE target's own FROM is not a read.
        add_write(m.group(1), span=(m.start(), m.end()), window_start=m.start())
    for m in _DDL_TABLE_RE.finditer(code):
        if not m.group(2):
            add_write(m.group(3))
    if tsql:
        for m in _INTO_RE.finditer(code):
            before = code[: m.start()].rstrip()
            previous = re.search(r"(\w+)(?:\s*\([^)]*\))?\s*$", before)
            # `INSERT INTO`, `MERGE INTO`, `INSERT TOP (n) INTO`.
            if previous and previous.group(1).upper() in ("INSERT", "MERGE", "TOP"):
                continue
            add_write(m.group(1))

    # Reads.
    text = _blank_function_froms(code)
    chars = list(text)
    for start, end in write_spans:
        chars[start:end] = " " * (end - start)
    text = "".join(chars)
    cte_names = {strip_quoting(m).lower() for m in _WITH_NAME_RE.findall(text) + _COMMA_CTE_RE.findall(text)}
    reads = []
    for _keyword, raw, paren in _READ_RE.findall(text):
        raw = raw.strip()
        parts = _name_parts(raw)
        if paren or not parts or parts[-1].upper() in _NOT_AN_ALIAS:
            continue
        if parts[-1].lower() in cte_names and len(parts) == 1:
            continue
        if _is_local(raw) or _key(raw) in temp_names:
            continue
        # A T-SQL trigger's `inserted`/`deleted` pseudo-tables.
        if tsql and len(parts) == 1 and parts[0].lower() in ("inserted", "deleted"):
            continue
        reads.append(raw)

    # Calls to other procedures.
    calls = []
    if tsql:
        for m in _TSQL_CALL_RE.finditer(code):
            raw = m.group(1).strip()
            if raw.lower().endswith("sp_executesql") or raw.startswith("@") or raw.upper() in _NOT_A_TABLE:
                continue
            calls.append(raw)
    elif postgres:
        calls = [m.group(1).strip() for m in _PG_CALL_RE.finditer(code)]

    result["reads"] = _dedupe(reads)
    result["writes"] = _dedupe(writes)
    result["calls"] = _dedupe(calls)
    if calls:
        result["warnings"].append(
            "Calls other procedures: their own reads and writes are listed on those procedures, not here."
        )
    return result


def _dedupe(refs):
    seen, out = set(), []
    for raw in refs:
        key = _key(raw)
        if key and key not in seen:
            seen.add(key)
            out.append(raw)
    return out
