"""The in-memory DuckDB an API preview runs in (API_DATASOURCES.md).

DuckDB can read files and URLs from SQL (`read_csv('/etc/passwd')`,
`read_json('https://…')`), install extensions, attach databases. On a server
that is a hole, not a feature. So every connection is opened already locked
down — the settings are part of `connect()`, never a statement the query could
race — and `lock_configuration` makes the query unable to undo any of them.
Verified against DuckDB 1.5: file and URL table functions, ATTACH, COPY,
INSTALL, LOAD and SET all fail on such a connection.

Nothing touches the disk: the database is `:memory:`, spilling is off
(`temp_directory` empty), and data goes in through a bound JSON parameter
rather than a file.
"""

import datetime
import json
import re
import threading

import duckdb

MEMORY_LIMIT = "512MB"
THREADS = 2

SANDBOX_CONFIG = {
    "enable_external_access": False,
    "autoinstall_known_extensions": False,
    "autoload_known_extensions": False,
    "memory_limit": MEMORY_LIMIT,
    "threads": THREADS,
    # No spilling to disk: a query that doesn't fit fails instead.
    "temp_directory": "",
    "lock_configuration": True,
}

# Catalog `data_type` → DuckDB column type. `decimal` is DOUBLE because the
# values are JSON numbers, parsed as floats long before DuckDB sees them;
# `json` and anything unknown stay text.
DUCKDB_TYPES = {
    "bigint": "BIGINT",
    "decimal": "DOUBLE",
    "boolean": "BOOLEAN",
    "date": "DATE",
    "timestamp": "TIMESTAMP",
    "time": "TIME",
    "varchar": "VARCHAR",
    "uuid": "VARCHAR",
    "json": "VARCHAR",
}

# Keywords refused in a preview on top of `readonly._DISALLOWED_KEYWORDS`,
# for DuckDB only: statements that reach outside the query. The sandbox
# already blocks them; this rejects them before DuckDB is even opened.
DISALLOWED_KEYWORDS = frozenset(
    {"ATTACH", "DETACH", "COPY", "INSTALL", "LOAD", "PRAGMA", "EXPORT", "IMPORT", "SET", "RESET", "CHECKPOINT"}
)


class QueryTimeout(Exception):
    pass


def duckdb_type(data_type):
    return DUCKDB_TYPES.get((data_type or "").lower(), "VARCHAR")


def quote(identifier):
    return '"' + identifier.replace('"', '""') + '"'


def open_sandbox():
    return duckdb.connect(":memory:", config=SANDBOX_CONFIG)


# OData v2's JSON forms: `/Date(1700000000000)/` (ms since epoch, with an
# optional ±HHMM offset) and `PT13H20M5S` durations for Edm.Time.
_ODATA_V2_DATE = re.compile(r"^/Date\((-?\d+)([+-]\d{4})?\)/$")
_ISO_DURATION = re.compile(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?$")


def _utc_timestamp(value):
    """DuckDB drops an ISO offset when casting to TIMESTAMP rather than
    applying it. Convert to naive UTC first; leave anything unparseable for
    DuckDB to turn into NULL."""
    if not isinstance(value, str):
        return value
    v2 = _ODATA_V2_DATE.match(value)
    if v2:
        # The ticks are UTC already; the offset only says where the value was written.
        moment = datetime.datetime(1970, 1, 1) + datetime.timedelta(milliseconds=int(v2.group(1)))
        return moment.isoformat()
    try:
        parsed = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return value
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return parsed.isoformat()


def _time_of_day(value):
    match = _ISO_DURATION.match(value) if isinstance(value, str) else None
    if not match:
        return value
    hours, minutes, seconds = (float(g or 0) for g in match.groups())
    whole = int(seconds)
    fraction = f"{seconds - whole:.6f}"[1:] if seconds != whole else ""
    return f"{int(hours):02d}:{int(minutes):02d}:{whole:02d}{fraction}"


def _number(value):
    """OData v2 sends Edm.Int64 and Edm.Decimal as JSON strings ("12.50")."""
    if isinstance(value, str):
        try:
            return float(value) if any(c in value for c in ".eE") else int(value)
        except ValueError:
            return value
    return value


_NORMALIZERS = {"TIMESTAMP": _utc_timestamp, "TIME": _time_of_day, "BIGINT": _number, "DOUBLE": _number}


def load_table(con, schema, table, columns, rows):
    """Creates `schema.table` with `columns` ([(name, catalog data_type)]) and
    loads `rows` (dicts keyed by column name; a missing key is NULL).

    One bound JSON string, parsed and typed by DuckDB's own JSON reader —
    about 0.3 s for 10 000 rows, where row-by-row parameters took over a
    minute. The reader is lenient: a value that doesn't fit its column type
    becomes NULL instead of failing the load. Returns how many non-null values
    that turned into NULL, so the preview can say so."""
    con.execute(f"CREATE SCHEMA IF NOT EXISTS {quote(schema)}")
    definitions = ", ".join(f"{quote(name)} {duckdb_type(data_type)}" for name, data_type in columns)
    target = f"{quote(schema)}.{quote(table)}"
    con.execute(f"CREATE TABLE {target} ({definitions})")
    if not rows:
        return 0

    # Positional keys (c0, c1…) in the JSON: column names never reach the
    # structure string, whatever they contain.
    keys = [f"c{i}" for i in range(len(columns))]
    normalizers = [_NORMALIZERS.get(duckdb_type(data_type)) for _, data_type in columns]
    payload, non_null = [], 0
    for row in rows:
        item = {}
        for i, (name, _) in enumerate(columns):
            value = row.get(name)
            if normalizers[i] is not None:
                value = normalizers[i](value)
            if value is not None:
                non_null += 1
            item[keys[i]] = value
        payload.append(item)

    structure = json.dumps([{key: duckdb_type(data_type) for key, (_, data_type) in zip(keys, columns)}])
    con.execute(
        f"INSERT INTO {target} SELECT {', '.join(keys)} FROM (SELECT unnest(from_json(?::JSON, ?), recursive := true))",
        [json.dumps(payload, default=str), structure],
    )
    counts = ", ".join(f"count({quote(name)})" for name, _ in columns)
    loaded = sum(con.execute(f"SELECT {counts} FROM {target}").fetchone())
    return non_null - loaded


def run_query(con, sql, row_limit, timeout_seconds):
    """Runs `sql` with the same result contract as the SQL connectors. DuckDB
    has no statement timeout, so a timer interrupts the connection."""
    if timeout_seconds <= 0:
        raise QueryTimeout("The time budget ran out before the query could run.")
    timer = threading.Timer(timeout_seconds, con.interrupt)
    timer.start()
    try:
        cursor = con.execute(sql)
        columns = [d[0] for d in cursor.description] if cursor.description else []
        rows = cursor.fetchmany(row_limit + 1)
    except duckdb.InterruptException as exc:
        raise QueryTimeout(f"The query ran longer than the {int(timeout_seconds)} s left in its time budget.") from exc
    finally:
        timer.cancel()
    return {
        "columns": columns,
        "rows": [list(row) for row in rows[:row_limit]],
        "row_count": min(len(rows), row_limit),
        "truncated": len(rows) > row_limit,
    }
